"""Radar planet pages. Data comes only from the current verified 'radar/digests' release."""
import hashlib
import json
import os
import re
import time
from datetime import date, datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from core import review
from core.db import connect
from radar import store as radar_store
from radar.distinct import distinct
from web import radar_board
from web.published import PublishedData
from web.ratelimit import enforce
from web.security import client_ip, same_origin

DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
CLUSTER = re.compile(r"c\d{1,12}")
IMPACTS = ("breaking", "notable", "minor")
EMPTY_INDEX = {"digests": []}


class RadarData(PublishedData):
    PLANET, DATASET = "radar", "digests"

    def index(self) -> dict:
        data = self._json("index.json", EMPTY_INDEX)
        return data if isinstance(data, dict) and isinstance(data.get("digests"), list) else EMPTY_INDEX

    def digest(self, date: str) -> dict | None:
        if not DATE.fullmatch(date):
            return None
        data = self._json(f"digests/{date}.json", None)
        return data if isinstance(data, dict) and isinstance(data.get("clusters"), list) else None

    def latest(self) -> dict | None:
        digests = self.index()["digests"]
        first = digests[0] if digests else None
        return self.digest(first["date"]) if isinstance(first, dict) and isinstance(first.get("date"), str) else None

    def api_changes(self) -> dict:
        data = self._json("api_changes.json", {})
        if not isinstance(data, dict) or not isinstance(data.get("packages"), dict):
            return {"generated_at": 0, "packages": {}}
        return data

    def upgrade(self) -> dict:
        data = self._json("upgrade.json", {})
        if not isinstance(data, dict) or not isinstance(data.get("packages"), dict):
            return {"generated_at": 0, "packages": {}}
        return data

    def supersessions(self) -> list[dict]:
        data = self._json("supersessions.json", [])
        return [s for s in data if isinstance(s, dict)] if isinstance(data, list) else []

    def sources(self) -> dict:
        data = self._json("sources.json", {})
        return data if isinstance(data, dict) else {}

    def errata(self) -> list[dict]:
        data = self._json("errata.json", [])
        return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def _synthesis(value) -> dict | None:
    if not isinstance(value, dict):
        return None
    return {"what_changed": "", "affects": [], "impact": "minor", "migration_effort": "", "action": "", "citations": [],
            "quote": None, "versions": [], "entities": [], "migration": None, **value}


def normalise(digest: dict) -> dict:
    """Fill every field the templates read, so a sparse or odd digest degrades to a sparse page, not an error."""
    d = {**digest}
    d["date"] = str(d.get("date") or "")
    d["status"] = d.get("status") or "partial"
    d["synthesis"] = d.get("synthesis") or "unsynthesized"
    d["generated_at"] = d.get("generated_at") or 0
    d["sources"] = {"checked": 0, "total": 0, "failed": [], **(d.get("sources") or {})}
    d["provenance"] = d.get("provenance") or {}
    d["new_servers"] = [s for s in (d.get("new_servers") or []) if isinstance(s, dict)]
    clusters = []
    for c in d.get("clusters") or []:
        if not isinstance(c, dict) or not CLUSTER.fullmatch(str(c.get("id", ""))):
            continue
        facts = {"api_breaking": [], "api_deprecations": [], "advisories": [], "packages": [], "versions": [],
                 **(c.get("facts") or {})}
        clusters.append({**c, "title": c.get("title") or c["id"],
                         "impact": c["impact"] if c.get("impact") in IMPACTS else "minor",
                         "signal": c.get("signal") or {"score": 0}, "facts": facts,
                         "items": [i for i in (c.get("items") or []) if isinstance(i, dict)],
                         "synthesis": _synthesis(c.get("synthesis"))})
    d["clusters"] = clusters
    return d


def radar_only(request: Request) -> None:
    if request.state.planet != "radar":
        raise HTTPException(404)


router = APIRouter(dependencies=[Depends(radar_only)])


def _corrections(request: Request, date: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for e in request.app.state.radar_data.errata():
        if e.get("date") == date:
            out.setdefault(str(e.get("cluster")), []).append(e)
    return out


def derive_tags(cluster: dict, registry) -> list[str]:
    """Stack tags for a cluster, from its own affects when synthesized, else from its packages and titles."""
    if cluster["synthesis"] and cluster["synthesis"]["affects"]:
        return list(cluster["synthesis"]["affects"])
    stack = set(registry.stack_tags())
    found: set[str] = set()
    for i in cluster["items"]:
        name = str(i.get("package") or "").partition(":")[2]
        text = f"{name} {i.get('title') or ''}"
        entity = registry.resolve(name) if name else None
        found |= ({entity} if entity else set()) | set(registry.mentions(text))
    return sorted(found & stack)


def _updates(request: Request, date: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for s in request.app.state.radar_data.supersessions():
        if s.get("date") == date:
            out.setdefault(str(s.get("cluster")), []).append(s)
    return out


RECENT_BREAKING = 5


def _recent_breaking(request: Request, skip: str = "") -> list[dict]:
    """The newest breaking changes from earlier digests, so a quiet day still shows what matters."""
    data, found = request.app.state.radar_data, []
    for row in data.index()["digests"]:
        if len(found) >= RECENT_BREAKING:
            break
        if not isinstance(row, dict) or not row.get("breaking") or row.get("date") == skip:
            continue
        digest = data.digest(str(row.get("date")))
        clusters = normalise(digest)["clusters"] if digest else []
        found += [{**c, "date": digest["date"]} for c in clusters if c["impact"] == "breaking"]
    return found[:RECENT_BREAKING]


def _digest_context(request: Request, digest: dict, latest: bool) -> dict:
    d = normalise(digest)
    ids = {c["id"] for c in d["clusters"]}
    errata = {k: v for k, v in _corrections(request, d["date"]).items() if k in ids}
    registry = request.app.state.radar_registry
    for c in d["clusters"]:
        c["affects"] = derive_tags(c, registry)
    libs = radar_board.libraries(request.app.state.radar_data.upgrade(), registry)
    return {"d": d, "latest": latest, "important": [c for c in d["clusters"] if c["impact"] != "minor"],
            "smaller": [c for c in d["clusters"] if c["impact"] == "minor"],
            "breaking_before": _recent_breaking(request, d["date"]) if latest else [],
            "lib_tags": {lib["key"]: lib["tag"] for lib in libs if lib["tag"]},
            "corrected": set(errata), "updated": set(_updates(request, d["date"])) & ids,
            "errata_total": sum(len(v) for v in errata.values())}


def _digest_response(request: Request, digest: dict, latest: bool):
    from web.app import render   # local import: web.app includes this router
    return render(request, "radar_digest.html", **_digest_context(request, digest, latest))


def home(request: Request):
    """The libraries Radar follows and what breaks in each; the digest has its own page."""
    from web.app import render
    data = request.app.state.radar_data
    latest = data.latest()
    d = normalise(latest) if latest else None
    top = next((c for impact in IMPACTS for c in (d["clusters"] if d else []) if c["impact"] == impact), None)
    return render(request, "radar_home.html", board=radar_board.board(data.upgrade(), request.app.state.radar_registry),
                  behind=radar_board.BEHIND, d=d, top=top)


@router.get("/library/{ecosystem}/{name:path}", response_class=HTMLResponse)
def library_page(ecosystem: str, name: str, request: Request, start: str = Query("", alias="from", max_length=64),
                 end: str = Query("", alias="to", max_length=64), q: str = Query("", max_length=200)):
    from web.app import render
    key = f"{ecosystem}:{name}"
    lib = radar_board.library(key, request.app.state.radar_data.upgrade()["packages"].get(key), request.app.state.radar_registry)
    if lib is None:
        raise HTTPException(404)
    return render(request, "radar_library.html", lib=lib, c=radar_board.compare(lib, start, end, q))


@router.get("/digest", response_class=HTMLResponse)
def digest_latest(request: Request):
    from web.app import render
    latest = request.app.state.radar_data.latest()
    return _digest_response(request, latest, True) if latest else render(request, "radar_digest_none.html")


@router.get("/digests/{date}", response_class=HTMLResponse)
def digest_page(date: str, request: Request):
    digest = request.app.state.radar_data.digest(date)
    if digest is None:
        raise HTTPException(404)
    return _digest_response(request, digest, False)


@router.get("/archive", response_class=HTMLResponse)
def archive_page(request: Request):
    from web.app import render
    rows = [e for e in request.app.state.radar_data.index()["digests"]
            if isinstance(e, dict) and DATE.fullmatch(str(e.get("date", "")))]
    return render(request, "radar_archive.html", weeks=radar_board.calendar(rows), days=len(rows),
                  breaking_days=sum(1 for e in rows if e.get("breaking")), recent=_recent_breaking(request))


@router.get("/c/{date}/{cluster_id}", response_class=HTMLResponse)
def cluster_page(date: str, cluster_id: str, request: Request):
    from web.app import render
    digest = request.app.state.radar_data.digest(date)
    if digest is None or not CLUSTER.fullmatch(cluster_id):
        raise HTTPException(404)
    d = normalise(digest)
    found = next((c for c in d["clusters"] if c["id"] == cluster_id), None)
    if found is None:
        raise HTTPException(404)
    cited_ids = set(found["synthesis"]["citations"]) if found["synthesis"] else set()
    libs = {lib["key"] for lib in radar_board.libraries(request.app.state.radar_data.upgrade(), request.app.state.radar_registry)}
    changed = [{**b, "changes": distinct(b.get("details") or [{"symbol": s, "detail": ""} for s in b.get("symbols") or []]),
                "tracked": b.get("package") in libs} for b in found["facts"]["api_breaking"] if isinstance(b, dict)]
    return render(request, "radar_cluster.html", d=d, c=found, changed=changed,
                  cited=[i for i in found["items"] if i.get("id") in cited_ids],
                  others=[i for i in found["items"] if i.get("id") not in cited_ids],
                  errata=_corrections(request, date).get(cluster_id, []),
                  updates=_updates(request, date).get(cluster_id, []),
                  reported=request.query_params.get("reported") == "1")


RSS_DIGESTS = 14
RSS_ITEMS = 50
_XML_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _x(text) -> str:
    return escape(_XML_ILLEGAL.sub("", str(text)))


def _feed_base(request: Request) -> str:
    settings = request.app.state.settings
    return f"{settings.public_scheme}://{settings.hosts['radar']}{settings.public_port}"


def feed_entries(request: Request) -> list[tuple[dict, dict]]:
    """(digest, cluster) pairs the feed carries: every update from recent digests, newest first, at most RSS_ITEMS."""
    data = request.app.state.radar_data
    entries = []
    for row in data.index()["digests"][:RSS_DIGESTS]:
        digest = data.digest(row["date"]) if isinstance(row, dict) and isinstance(row.get("date"), str) else None
        if digest is None:
            continue
        d = normalise(digest)
        entries += [(d, c) for c in d["clusters"]]
    return entries[:RSS_ITEMS]


def feed_xml(request: Request) -> str:
    base = _feed_base(request)
    entries = feed_entries(request)
    items = []
    for d, c in entries:
        link = f"{base}/c/{d['date']}/{c['id']}"
        text = c["synthesis"]["what_changed"] if c["synthesis"] else "Unsynthesized: facts and sources are on the page."
        stamp = format_datetime(datetime.fromtimestamp(d["generated_at"], timezone.utc))
        items.append(f"<item><title>{_x('[' + c['impact'] + '] ' + c['title'])}</title><link>{_x(link)}</link>"
                     f"<guid isPermaLink=\"true\">{_x(link)}</guid><pubDate>{stamp}</pubDate>"
                     f"<description>{_x(text)}</description></item>")
    built = format_datetime(datetime.fromtimestamp(entries[0][0]["generated_at"], timezone.utc)) if entries \
        else format_datetime(datetime.now(timezone.utc))
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?><rss version=\"2.0\"><channel>"
            f"<title>Radar</title><link>{_x(base)}/</link><description>What changed in AI engineering</description>"
            f"<lastBuildDate>{built}</lastBuildDate>{''.join(items)}</channel></rss>")


@router.get("/feed.xml")
def feed(request: Request):
    return Response(feed_xml(request), media_type="application/rss+xml")


@router.get("/feed")
def feed_page():
    """The feed's page became the Subscribe box on Sources; the old address keeps working."""
    return RedirectResponse("/sources#subscribe", status_code=301)


@router.get("/upgrade.json")
def upgrade_json(request: Request):
    return JSONResponse(request.app.state.radar_data.upgrade(), headers={"Cache-Control": "public, max-age=300"})


MCP_TOOLS = (("packages", "the packages Radar tracks and the latest version of each"),
             ("api_changes", "breaking changes and deprecations since your version"),
             ("migration_notes", "before and after code examples"),
             ("advisories", "known security advisories and the versions that fix them"))


SOURCE_KINDS = (("collector", "Release notes, news and papers"), ("api", "Library code, compared release by release"),
                ("advisory", "Security records"))
# The four parts of radar.signal and the checks of radar.validate in plain words; tests keep the names in step.
RANKING = {"tier": ("Official source", "Full points if one source is official, else 40% of them"),
           "code": ("Proof in the code", "Full points if the library code shows a break, 12 if there is a release"),
           "corroboration": ("More sources", "Up to three more sources say the same"),
           "velocity": ("Fast growth", "New GitHub stars in 7 days, full points at 1,000")}
CHECKS = ("Every claim names a source that exists.", "Versions must appear in the release data.",
          "\"Breaking\" needs proof from the code or a quote from the release notes.",
          "Code examples must be valid and use names that exist in the new version.",
          "A name Radar does not know goes to a person first.")


def _mcp_url(request: Request) -> str:
    """The address of Radar's MCP server, or "" when it is not switched on (the /mcp route reads the same variable)."""
    return f"{_feed_base(request)}/mcp" if os.environ.get("MCP_ENABLED") == "1" else ""


@router.get("/sources", response_class=HTMLResponse)
def sources_page(request: Request):
    from web.app import render
    s = request.app.state.radar_data.sources()
    health = [h for h in s.get("sources", []) if isinstance(h, dict)]
    groups = [(label, [h for h in health if h.get("kind") == kind]) for kind, label in SOURCE_KINDS]
    groups.append(("Other", [h for h in health if h.get("kind") not in {kind for kind, _ in SOURCE_KINDS}]))
    return render(request, "radar_sources.html", s=s, health=health, groups=[g for g in groups if g[1]],
                  working=sum(1 for h in health if h.get("ok")), ranking=RANKING, checks=CHECKS,
                  method=s.get("methodology") if isinstance(s.get("methodology"), dict) else {},
                  feed_url=f"{_feed_base(request)}/feed.xml", days=RSS_DIGESTS,
                  mcp_url=_mcp_url(request), mcp_tools=MCP_TOOLS)


MAX_REPORT_CHARS = 1000
MAX_OPEN_REPORTS = 200


def radar_db(request: Request):
    conn = connect(request.app.state.settings.db_path)
    try:
        radar_store.ensure_schema(conn)
        yield conn
    finally:
        conn.close()


@router.post("/api/report")
def report(request: Request, date: str = Form(...), cluster: str = Form(...), message: str = Form(...),
           conn=Depends(radar_db)):
    settings = request.app.state.settings
    ip = client_ip(request, settings.trust_proxy)
    enforce(request.app.state.report_limiter, ip)
    if request.headers.get("origin") and not same_origin(request):
        raise HTTPException(403, "cross-origin request refused")
    digest = request.app.state.radar_data.digest(date)
    if digest is None or not CLUSTER.fullmatch(cluster) or cluster not in {c["id"] for c in normalise(digest)["clusters"]}:
        raise HTTPException(404)
    if len(message.strip()) > MAX_REPORT_CHARS:
        raise HTTPException(400, f"message must be at most {MAX_REPORT_CHARS} characters")
    text = radar_store.clean_text(message.strip(), MAX_REPORT_CHARS)
    if not text:
        raise HTTPException(400, "message must not be empty")
    ref = f"{date}/{cluster}#{hashlib.sha1(' '.join(text.lower().split()).encode('utf-8')).hexdigest()[:10]}"
    open_reports = conn.execute("SELECT count(*) FROM review_queue WHERE kind='radar-error' AND state='open'").fetchone()[0]
    if open_reports >= MAX_OPEN_REPORTS and review.entry_for(conn, "radar-error", ref) is None:
        raise HTTPException(429, "the report queue is full; try again later")
    review.add(conn, "radar", "radar-error", ref,
               {"date": date, "cluster": cluster, "message": text,
                "reporter": hashlib.sha256(ip.encode("utf-8")).hexdigest()[:12]}, now=time.time())
    return RedirectResponse(f"/c/{date}/{cluster}?reported=1", status_code=303)


WEEK = re.compile(r"\d{4}-W\d{2}")


def normalise_week(doc) -> dict | None:
    """Fill every field the template reads, so a sparse week file degrades to a sparse page."""
    if not isinstance(doc, dict) or not isinstance(doc.get("stats"), dict):
        return None
    stats = {"entities": [], "clusters": [], "totals": {}, **doc["stats"]}
    stats["entities"] = [e for e in stats["entities"] if isinstance(e, dict)] if isinstance(stats["entities"], list) else []
    stats["clusters"] = [c for c in stats["clusters"] if isinstance(c, dict)] if isinstance(stats["clusters"], list) else []
    stats["totals"] = stats["totals"] if isinstance(stats["totals"], dict) else {}
    commentary = doc.get("commentary") if isinstance(doc.get("commentary"), dict) else None
    if commentary is not None:
        commentary = {"summary": "", "rising": [], "falling": [], "patterns": [], **commentary}
        for key in ("rising", "falling", "patterns"):
            commentary[key] = [m for m in commentary[key] if isinstance(m, dict)] if isinstance(commentary[key], list) else []
    return {**doc, "week": str(doc.get("week")), "stats": stats, "commentary": commentary}


class TrendsData(RadarData):
    PLANET, DATASET = "radar", "trends"

    def index(self) -> list[dict]:
        data = self._json("index.json", {})
        weeks = data.get("weeks") if isinstance(data, dict) else None
        return [w for w in weeks or [] if isinstance(w, dict) and WEEK.fullmatch(str(w.get("week", "")))]

    def week(self, week: str) -> dict | None:
        if not WEEK.fullmatch(week):
            return None
        return normalise_week(self._json(f"weeks/{week}.json", None))


def _week_name(week: str) -> str:
    """'2026-W52' -> 'the week of 21 December'."""
    try:
        return "the week of " + radar_board.long_date(date.fromisocalendar(int(week[:4]), int(week[-2:]), 1).isoformat())
    except ValueError:
        return week


def _trends_page(request: Request, doc: dict | None):
    from web.app import render
    rows = [{"name": str(e.get("name") or ""), **{k: e.get(k) if isinstance(e.get(k), int) else 0 for k in ("this", "last", "breaking")}}
            for e in (doc["stats"]["entities"] if doc else [])]
    return render(request, "radar_trends.html", w=doc, rows=rows, top=max([r["this"] for r in rows] + [1]),
                  title=_week_name(doc["week"]) if doc else "", totals=doc["stats"]["totals"] if doc else {},
                  weeks=[(w["week"], _week_name(w["week"])) for w in request.app.state.trends_data.index()
                         if not doc or w["week"] != doc["week"]])


@router.get("/trends", response_class=HTMLResponse)
def trends_latest(request: Request):
    data = request.app.state.trends_data
    weeks = data.index()
    return _trends_page(request, data.week(weeks[0]["week"]) if weeks else None)


@router.get("/trends/{week}", response_class=HTMLResponse)
def trends_week(week: str, request: Request):
    doc = request.app.state.trends_data.week(week)
    if doc is None:
        raise HTTPException(404)
    return _trends_page(request, doc)
