"""One change, counted once. A Python name is often importable from several nested modules (mcp.Client, mcp.client.Client,
mcp.client.client.Client), and the API diff lists every path. Readers need the change, not each path to it.
web/static/radar-distinct.js holds the same rule for the file check in the browser; tests compare the two."""
import re

_RENAMED = re.compile(r"^likely renamed to (\S+)$")


def _split(symbol: str) -> tuple[str, str]:
    """(module, name), where the name starts at the first capitalised part: 'a.b.Client.run' -> ('a.b', 'Client.run')."""
    parts = symbol.split(".")
    at = next((i for i, p in enumerate(parts) if p[:1].isupper()), len(parts) - 1)
    return ".".join(parts[:at]), ".".join(parts[at:])


def _nested(a: str, b: str) -> bool:
    return a == b or a == "" or b == "" or a.startswith(b + ".") or b.startswith(a + ".")


def _kind(detail: str) -> str:
    """A name that moved away reads as 'renamed' on one path and 'removed' on another: that is one change."""
    return "gone" if detail == "removed from the public API" or _RENAMED.match(detail) else detail


def _plain(detail: str) -> str:
    m = _RENAMED.match(detail)
    return f"probably renamed to {_split(m.group(1))[1]}" if m else detail


def _shown(name: str) -> str:
    return name[:-len(".__init__")] + "()" if name.endswith(".__init__") else name


def distinct(changes: list[dict]) -> list[dict]:
    """[{name, symbol, detail, paths}] in the order found; paths is how many import paths showed the same change."""
    groups: dict[tuple[str, str], list[dict]] = {}
    out = []
    for c in changes:
        symbol, detail = str(c.get("symbol") or ""), str(c.get("detail") or "")
        module, name = _split(symbol)
        same = groups.setdefault((name, _kind(detail)), [])
        found = next((g for g in same if _nested(g["module"], module)), None)
        if found is None:
            found = {"module": module, "row": {"name": _shown(name), "symbol": symbol, "detail": _plain(detail), "paths": 0}}
            same.append(found)
            out.append(found["row"])
        row = found["row"]
        row["paths"] += 1
        if len(module) < len(found["module"]):
            found["module"], row["symbol"] = module, symbol
        if _RENAMED.match(detail):
            row["detail"] = _plain(detail)
    return out


def _int(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def change_count(diff: dict) -> int:
    """How many breaking changes one published diff holds. Files published before 'changes' existed list only some names:
    the ones left out are then counted one by one."""
    counts = diff.get("counts") if isinstance(diff.get("counts"), dict) else {}
    if isinstance(counts.get("changes"), int):
        return _int(counts["changes"])
    listed = [c for c in diff.get("breaking") or [] if isinstance(c, dict)]
    return len(distinct(listed)) + max(0, _int(counts.get("breaking")) - len(listed))
