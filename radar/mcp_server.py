# radar/mcp_server.py
"""Radar as an MCP server: four read-only tools over the published data. No model, nothing stored, no login.
The web app serves it at /mcp and the upgrade agent connects to it in memory, so both use the same tools."""
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from radar.agent.grounding import ground
from radar.agent.types import Dependency

TOOL_NAMES = ("packages", "api_changes", "migration_notes", "advisories")
MAX_PACKAGES, MAX_CHANGES, MAX_NOTES, MAX_ADVISORIES = 200, 50, 5, 20
MAX_CODE = 4000
WORST_FIRST = {"critical": 0, "high": 1, "medium": 2, "unknown": 2, "low": 3}      # unscored may be serious: above low

Package = Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9@][A-Za-z0-9@/._:-]*$",
                               description="Package as listed by the packages tool, for example pypi:langgraph or npm:openai")]
Version = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9.+!_-]+$",
                               description="Exact version in use, for example 1.2.0")]
Symbol = Annotated[str, Field(max_length=200, description="Only changes whose name contains this text; empty for all")]


class TrackedPackage(BaseModel):
    package: str
    latest: str | None
    versions: int = Field(description="How many versions Radar has compared")


class Packages(BaseModel):
    packages: list[TrackedPackage]
    left_out: int


class Change(BaseModel):
    symbol: str
    kind: Literal["breaking", "deprecation"]
    change: str
    detail: str
    from_version: str
    to_version: str


class ApiChanges(BaseModel):
    package: str
    from_version: str
    latest: str | None
    status: str = Field(description="outdated, current, or no_data")
    note: str
    changes: list[Change]
    left_out: int


class MigrationNote(BaseModel):
    title: str
    from_version: str
    to_version: str
    language: str
    before: str
    after: str


class MigrationNotes(BaseModel):
    package: str
    notes: list[MigrationNote]
    left_out: int


class Advisory(BaseModel):
    id: str
    severity: str
    summary: str
    affected_versions: list[str]
    unclear_versions: list[str] = Field(description="Versions Radar cannot settle: check them by hand")
    fixed_in: list[str]


class Advisories(BaseModel):
    package: str
    advisories: list[Advisory]
    left_out: int


def _text(value) -> str:
    return "" if value is None else str(value)


def _known(package: str, *sources: dict) -> str:
    """The tracked name for `package`. A bare name works when only one tracked package has it."""
    names = {name for source in sources for name in source}
    if package in names:
        return package
    found = sorted(n for n in names if n.partition(":")[2] == package)
    if len(found) == 1:
        return found[0]
    if found:
        raise ToolError(f"{package!r} is ambiguous: use one of {', '.join(found)}")
    raise ToolError(f"Radar does not track {package!r}. Call the packages tool for the list; not tracked does not mean safe.")


def build_server(data) -> MCPServer:
    """`data` has api_changes() and upgrade(), like the web app's RadarData. It is read on every call, so a newly
    published release is served without a restart."""
    server = MCPServer("radar", title="Radar", log_level=None,
                       instructions="Recorded API changes, migration notes and advisories for the AI libraries Radar tracks.")
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

    def changes_data() -> dict:
        return data.api_changes().get("packages") or {}

    def upgrade_data() -> dict:
        return data.upgrade().get("packages") or {}

    @server.tool(annotations=read_only)
    def packages() -> Packages:
        """List the packages Radar tracks and the latest version it has seen of each."""
        api, upgrade = changes_data(), upgrade_data()
        rows = [TrackedPackage(package=name, latest=(api.get(name) or {}).get("latest") or (upgrade.get(name) or {}).get("latest_stable"),
                               versions=len((api.get(name) or upgrade.get(name) or {}).get("versions") or []))
                for name in sorted({*api, *upgrade})]
        return Packages(packages=rows[:MAX_PACKAGES], left_out=max(0, len(rows) - MAX_PACKAGES))

    @server.tool(annotations=read_only)
    def api_changes(package: Package, from_version: Version, symbol: Symbol = "") -> ApiChanges:
        """List the breaking changes and deprecations between one version of a package and the latest version Radar tracks."""
        api = changes_data()
        name = _known(package, api, upgrade_data())
        ecosystem, _, bare = name.partition(":")
        found = ground([Dependency(ecosystem, bare, from_version, from_version, "")], {"packages": {name: api.get(name) or {}}})[0]
        if found["status"] == "unpinned":
            raise ToolError(found["note"])
        rows = [c for c in found["changes"] if symbol.lower() in c["symbol"].lower()]
        rows.sort(key=lambda c: c["kind"] != "breaking")
        return ApiChanges(package=name, from_version=from_version, latest=found["latest"], status=found["status"], note=found["note"],
                          changes=[Change(symbol=c["symbol"], kind=c["kind"], change=c["change"], detail=c["detail"],
                                          from_version=c["from"], to_version=c["to"]) for c in rows[:MAX_CHANGES]],
                          left_out=max(0, len(rows) - MAX_CHANGES))

    @server.tool(annotations=read_only)
    def migration_notes(package: Package) -> MigrationNotes:
        """Get the before and after code examples Radar has published for a package."""
        upgrade = upgrade_data()
        name = _known(package, upgrade, changes_data())
        rows = (upgrade.get(name) or {}).get("migrations") or []
        return MigrationNotes(package=name, left_out=max(0, len(rows) - MAX_NOTES), notes=[
            MigrationNote(title=_text(m.get("title")), from_version=_text(m.get("from")), to_version=_text(m.get("to")),
                          language=_text(m.get("language")), before=_text(m.get("before"))[:MAX_CODE],
                          after=_text(m.get("after"))[:MAX_CODE]) for m in rows[:MAX_NOTES]])

    @server.tool(annotations=read_only)
    def advisories(package: Package) -> Advisories:
        """List the known security advisories for a package, worst first, with the affected and the fixed versions."""
        upgrade = upgrade_data()
        name = _known(package, upgrade, changes_data())
        entry = upgrade.get(name) or {}
        rows = sorted(entry.get("advisories") or [], key=lambda a: WORST_FIRST.get(a.get("severity"), 2))
        return Advisories(package=name, left_out=max(0, len(rows) - MAX_ADVISORIES) + int(entry.get("advisories_omitted") or 0),
                          advisories=[Advisory(id=_text(a.get("id")), severity=_text(a.get("severity")), summary=_text(a.get("summary")),
                                               affected_versions=a.get("affected_versions") or [],
                                               unclear_versions=a.get("undetermined_versions") or [],
                                               fixed_in=a.get("fixed_in") or []) for a in rows[:MAX_ADVISORIES]])

    return server
