"""Radar's menu: four entries, each covering several pages, and a small switch under the entry that has views."""
UPGRADE_MODES = ("quick", "deep")

# (href, label, path prefixes the entry covers)
MAIN = [
    ("/", "Digest", ("/", "/archive", "/trends", "/digests", "/c")),
    ("/upgrade", "Upgrade check", ("/upgrade", "/agent")),
    ("/ask", "Ask", ("/ask",)),
    ("/sources", "Sources", ("/sources", "/feed")),
]


def _under(path: str, prefix: str) -> bool:
    return path == prefix or (prefix != "/" and path.startswith(prefix + "/"))


def _digest_view(path: str) -> str:
    if path == "/":
        return "/"
    return "/trends" if _under(path, "/trends") else "/archive"


def nav(path: str, mode: str | None) -> dict:
    """{'main': [(href, label, current)], 'sub': None | {'label', 'links': [(href, label, current)]}} for one page."""
    main = [(href, label, any(_under(path, p) for p in prefixes)) for href, label, prefixes in MAIN]
    section = next((label for _, label, here in main if here), None)
    sub = None
    if section == "Digest":
        view = _digest_view(path)
        sub = {"label": "Digest views",
               "links": [(href, label, href == view) for href, label in
                         (("/", "Latest"), ("/archive", "Past digests"), ("/trends", "Trends"))]}
    elif section == "Upgrade check" and path == "/upgrade":
        deep = mode == "deep"
        sub = {"label": "Upgrade check mode",
               "links": [("/upgrade", "Quick check", not deep), ("/upgrade?mode=deep", "Scan my repo", deep)]}
    return {"main": main, "sub": sub}
