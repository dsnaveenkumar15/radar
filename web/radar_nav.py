"""Radar's menu: five entries, and a small switch under Updates, which has three views."""
# (href, label, path prefixes the entry covers)
MAIN = [
    ("/", "Libraries", ("/", "/library")),
    ("/upgrade", "Check my code", ("/upgrade", "/agent")),
    ("/digest", "Updates", ("/digest", "/digests", "/c", "/archive", "/trends")),
    ("/ask", "Ask", ("/ask",)),
    ("/sources", "Sources", ("/sources", "/feed")),
]
DIGEST_VIEWS = (("/digest", "Latest"), ("/archive", "Past updates"), ("/trends", "Trends"))


def _under(path: str, prefix: str) -> bool:
    return path == prefix or (prefix != "/" and path.startswith(prefix + "/"))


def nav(path: str) -> dict:
    """{'main': [(href, label, current)], 'sub': None | {'label', 'links': [(href, label, current)]}} for one page."""
    main = [(href, label, any(_under(path, p) for p in prefixes)) for href, label, prefixes in MAIN]
    if not any(here and label == "Updates" for _, label, here in main):
        return {"main": main, "sub": None}
    view = next((href for href, _ in DIGEST_VIEWS if _under(path, href)), "/archive")       # one digest or change: a past one
    return {"main": main, "sub": {"label": "Updates views", "links": [(h, label, h == view) for h, label in DIGEST_VIEWS]}}
