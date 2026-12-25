"""The libraries Radar follows, ready for the first page and for the page of one library. Plain data from the published
upgrade.json: no model, no network. Every number is worked out here, for each version, so the browser only shows them."""
import re
from datetime import date

from markupsafe import Markup, escape

from radar.distinct import change_count, distinct
from radar.versions import sort_key

LANGUAGES = {"pypi": "Python", "npm": "JavaScript"}
BEHIND = 5                                       # the example version on the first page: five releases behind the latest
EXAMPLES = 3
ADVISORY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _dicts(value) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def library(key: str, pkg, registry) -> dict | None:
    """One library as {key, name, language, versions, latest, releases, advisories}; None when Radar has no version data."""
    ecosystem, _, package = key.partition(":")
    versions = [str(v) for v in pkg.get("versions") or []] if isinstance(pkg, dict) else []
    latest = str(pkg.get("latest_stable") or "") if versions else ""
    if ecosystem not in LANGUAGES or latest not in versions:
        return None
    at = {v: i for i, v in enumerate(versions)}
    releases = []
    for d in _dicts(pkg.get("diffs")):
        if d.get("to") in at:
            names = _dicts(d.get("breaking"))
            releases.append({"version": d["to"], "from": str(d.get("from") or ""), "at": at[d["to"]], "count": change_count(d),
                             "changes": distinct(names), "raw": names, "deprecations": distinct(_dicts(d.get("deprecations")))})
    releases.sort(key=lambda r: r["at"])
    advisories = sorted(_dicts(pkg.get("advisories")), key=lambda a: ADVISORY_RANK.get(a.get("severity"), 2))
    tag = registry.resolve(package) or next(iter(registry.mentions(package)), "")
    return {"key": key, "ecosystem": ecosystem, "package": package, "language": LANGUAGES[ecosystem], "tag": tag,
            "name": tag if tag and package.startswith("@") else package, "versions": versions, "latest": latest,
            "releases": releases, "advisories": advisories, "migrations": _dicts(pkg.get("migrations")),
            # Radar can only compare from the first release it has a comparison for.
            "first": min((at[r["from"]] for r in releases if r["from"] in at), default=len(versions) - 1)}


def libraries(upgrade: dict, registry) -> list[dict]:
    found = (library(k, p, registry) for k, p in sorted((upgrade.get("packages") or {}).items()))
    return [lib for lib in found if lib]


def affecting(lib: dict, version: str) -> list[dict]:
    return [a for a in lib["advisories"] if version in (a.get("affected_versions") or [])]


def strip(lib: dict) -> dict:
    """What the first page needs: for each version i, how many changes and advisories lie between it and the latest."""
    first, versions = lib["first"], lib["versions"][lib["first"]:]
    changes = [sum(r["count"] for r in lib["releases"] if r["at"] > first + i) for i in range(len(versions))]
    hits = [affecting(lib, v) for v in versions]
    examples: dict[str, dict] = {}
    for r in reversed(lib["releases"]):
        for c in r["changes"]:                    # one line per name, from the newest release that changed it
            if len(examples) < EXAMPLES:
                examples.setdefault(c["name"], {"name": c["name"], "detail": c["detail"], "version": r["version"], "at": r["at"] - first})
    return {"key": lib["key"], "name": lib["name"], "language": lib["language"], "tag": lib["tag"], "latest": lib["latest"],
            "versions": versions, "changes": changes, "advisories": [len(h) for h in hits],
            "worst": [str(h[0].get("summary") or h[0].get("id") or "") if h else "" for h in hits], "examples": list(examples.values())}


def state(row: dict, i: int) -> dict:
    """The strip of one library at version i, in words. radar-home.js says the same when the visitor picks a version."""
    changes, advisories = row["changes"][i], row["advisories"][i]
    kind = "break" if changes else ("alert" if advisories else "clear")
    return {"at": i, "version": row["versions"][i], "current": i == len(row["versions"]) - 1, "changes": changes, "advisories": advisories,
            "kind": kind, "worst": row["worst"][i], "examples": [e for e in row["examples"] if e["at"] > i]}


def board(upgrade: dict, registry) -> dict:
    """{'work': [...], 'clear': [...], 'data': [...]}: strips for the example versions, most changes first."""
    rows = [strip(lib) for lib in libraries(upgrade, registry)]
    shown = [{**row, "state": state(row, max(0, len(row["versions"]) - 1 - BEHIND))} for row in rows]
    shown.sort(key=lambda r: (-r["state"]["changes"], -r["state"]["advisories"], r["name"]))
    return {"work": [r for r in shown if r["state"]["kind"] != "clear"], "clear": [r for r in shown if r["state"]["kind"] == "clear"],
            "data": [{**{k: v for k, v in r.items() if k != "state"}, "at": r["state"]["at"]} for r in shown]}


def nearest(lib: dict, version: str | None, default: int) -> tuple[int, bool]:
    """(index, exact): the newest known version that is not newer than the one asked for."""
    versions, wanted = lib["versions"], sort_key(lib["ecosystem"], version) if version else None
    if version in versions:
        return max(versions.index(version), lib["first"]), versions.index(version) >= lib["first"]
    if wanted is None:
        return default, not version
    below = [i for i, v in enumerate(versions) if sort_key(lib["ecosystem"], v) <= wanted]
    return max(below[-1] if below else 0, lib["first"]), False


def compare(lib: dict, start: str | None, end: str | None, query: str = "") -> dict:
    """Everything that changed between two versions, newest release first; `query` keeps only names that contain it."""
    last = len(lib["versions"]) - 1
    a, exact = nearest(lib, start, max(lib["first"], last - BEHIND))
    b = max(a, nearest(lib, end, last)[0])
    needle, releases = query.strip().lower(), []
    span = [r for r in reversed(lib["releases"]) if a < r["at"] <= b]
    for r in span:
        changes = [c for c in r["changes"] if needle in c["symbol"].lower() or needle in c["name"].lower()] if needle else r["changes"]
        deprecated = [] if needle else r["deprecations"]
        code = [m for m in lib["migrations"] if m.get("to") == r["version"] and m.get("before") and m.get("after")]
        if changes or deprecated or (r["count"] and not needle):
            releases.append({**r, "changes": changes, "deprecations": deprecated, "code": code[:1],
                             "unlisted": max(0, r["count"] - len(r["changes"])) if not needle else 0})
    hits = affecting(lib, lib["versions"][a])
    fixed = [x for x in hits if x not in affecting(lib, lib["versions"][b])]
    return {"from": lib["versions"][a], "to": lib["versions"][b], "exact": exact, "asked": start or "", "query": query.strip(),
            "choices": lib["versions"][lib["first"]:][::-1], "total": sum(r["count"] for r in span),
            "found": sum(len(r["changes"]) for r in releases), "releases": releases,
            "advisories": [{**x, "goes": x in fixed} for x in hits]}


def day(text: str) -> date | None:
    try:
        return date.fromisoformat(str(text))
    except ValueError:
        return None


def long_date(text: str) -> str:
    d = day(text)
    return f"{d.day} {d:%B}" if d else str(text)


def code(text) -> Markup:
    """Escaped text with `name` shown as code, the way release notes write it."""
    return Markup(re.sub(r"`([^`\n]+)`", r"<code>\1</code>", str(escape(text or ""))))


def calendar(entries: list[dict]) -> list[dict]:
    """The digests as weeks, Monday to Sunday, newest week first: [{'label', 'days': [entry or None] * 7}]."""
    weeks: dict[date, list] = {}
    for e in entries:
        d = day(e.get("date"))
        if d is None:
            continue
        monday = date.fromordinal(d.toordinal() - d.weekday())
        cell = {"date": d.isoformat(), "day": d.day, "long": long_date(e["date"]), "updates": e.get("clusters") or 0, "breaking": e.get("breaking") or 0}
        weeks.setdefault(monday, [None] * 7)[d.weekday()] = cell
    return [{"label": f"{m.day} {m:%b}", "days": weeks[m]} for m in sorted(weeks, reverse=True)]
