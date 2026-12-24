# radar/agent/tools.py
"""Read-only tools the investigator may call. The local ones see only the fetched snapshot, which never leaves this
process; Radar's own data comes over MCP (mcp_client.py). No web, no writes, no code execution. Tool errors are returned
as text so a bad call costs one turn, not the run."""
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from core.agent import tracing

MAX_LINES = 60


class ReadLines(BaseModel):
    """Read numbered lines of a file in the repo snapshot (at most 60 lines)."""
    path: str
    start: int = Field(ge=1)
    end: int = Field(ge=1)


class FindUsages(BaseModel):
    """List every place in the repo that uses a library symbol (exact dotted or export path)."""
    symbol: str


class EvidenceItem(BaseModel):
    path: str
    line: int = Field(ge=1)
    quote: str = Field(min_length=3, max_length=400)


class SubmitVerdict(BaseModel):
    """Finish this candidate: confirmed (the code breaks) or dismissed (it does not), with exact quoted evidence."""
    verdict: Literal["confirmed", "dismissed"]
    explanation: str = Field(max_length=800)
    evidence: list[EvidenceItem] = Field(default_factory=list, max_length=5)


TOOLS = [ReadLines, FindUsages, SubmitVerdict]
_SCHEMAS = {t.__name__: t for t in TOOLS}


class Toolbox:
    def __init__(self, files: dict, usages: list[dict], radar):
        self.files, self.usages, self.radar = files, usages, radar        # radar: mcp_client.RadarTools
        self.tools = [*TOOLS, *radar.schemas]

    def run(self, name: str, args: dict) -> str:
        if name in self.radar.names:
            with tracing.tool(name, "mcp"):
                return self.radar.call(name, args)
        schema = _SCHEMAS.get(name)
        if schema is None or name == "SubmitVerdict":
            return f"unknown tool {name!r}"
        with tracing.tool(name, "local"):
            return self._local(name, schema, args)

    def _local(self, name: str, schema, args: dict) -> str:
        try:
            a = schema.model_validate(args)
        except ValidationError as exc:
            return f"invalid arguments: {exc.errors()[0]['msg']}"
        if name == "ReadLines":
            text = self.files.get(a.path)
            if text is None:
                return f"{a.path!r} is not in the snapshot"
            lines = text.splitlines()
            end = min(a.end, a.start + MAX_LINES - 1, len(lines))
            return "\n".join(f"{n}: {lines[n - 1]}" for n in range(a.start, end + 1)) or "(no lines)"
        hits = [u for u in self.usages if u["symbol"] == a.symbol or u["symbol"].startswith(a.symbol + ".")]
        return "\n".join(f"{u['path']}:{u['line']}: {u['text']}" for u in hits[:30]) or "no usages"
