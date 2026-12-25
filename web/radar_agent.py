# web/radar_agent.py
"""Upgrade agent pages and API. Runs execute on background threads (radar.agent.runs.Runner); the browser follows a
run over a same-origin server-sent-events stream that reads the event log, so a reload resumes where it left off."""
import json
import re
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel, Field

from core.agent.stream import follow, response as stream_response
from core.db import connect
from radar.agent import inputs, runs
from web import radar_samples
from web.radar_site import radar_only
from web.security import client_ip, same_origin

router = APIRouter(dependencies=[Depends(radar_only)])
RUN_ID = re.compile(r"[0-9a-f]{16}")
STREAM_SECONDS = 180
STEPS = (("fetch_inputs", "Read the repo"), ("parse_deps", "Find libraries"), ("ground", "Match changes"), ("index_code", "Search the code"),
         ("plan", "Plan"), ("investigate", "Investigate"), ("verify", "Verify"), ("report", "Write the fix"))


class StartRun(BaseModel):
    repo_url: str | None = Field(default=None, max_length=300)
    filename: str | None = Field(default=None, max_length=120)
    text: str | None = Field(default=None, max_length=inputs.MAX_PASTE)


def _db(request: Request):
    conn = connect(request.app.state.settings.db_path)
    try:
        runs.ensure_schema(conn)
        yield conn
    finally:
        conn.close()


def _ip_hash(request: Request, conn) -> str:
    return runs.STORE.visitor_hash(conn, client_ip(request, request.app.state.settings.trust_proxy))


@router.get("/agent")
def agent_page():
    """The agent's page is now the right half of Check my code; the old address keeps working."""
    return RedirectResponse("/upgrade#repo", status_code=301)


def _outcome(conn, run: dict) -> dict:
    """One line about a finished run: which library, from which version to which, and how many lines would break."""
    done = next((e["payload"] for e in reversed(runs.events(conn, run["id"])) if e["type"] == "result"), {})
    path = next((p for p in done.get("paths") or [] if isinstance(p, dict)), {})
    source = json.loads(run["input"])
    return {"id": run["id"], "name": str(source.get("repo_url") or source.get("filename") or run["id"]).replace("https://github.com/", ""),
            "library": str(path.get("package") or "").partition(":")[2], "used": path.get("used"), "latest": path.get("latest"),
            "lines": len(done["verified"]) if "verified" in done else None, "cost": run["cost_usd"] or 0, "at": run["created_at"],
            "seconds": seconds(run)}


def seconds(run: dict) -> int | None:
    return round(run["finished_at"] - run["created_at"]) if run.get("finished_at") and run.get("created_at") else None


@router.get("/upgrade", response_class=HTMLResponse)
def upgrade_page(request: Request):
    """Both ways to check your own code on one page: a file (read in the browser) and a repo (read by the agent)."""
    from web.app import render
    conn = connect(request.app.state.settings.db_path)
    try:
        runs.ensure_schema(conn)
        cfg = runs.STORE.effective_config(conn, request.app.state.agent_config)
        available = cfg.enabled and runs.is_enabled(conn) and runs.day_spend(conn, time.time()) < cfg.daily_usd
        recorded = [_outcome(conn, {**s, "finished_at": (runs.get_run(conn, s["id"]) or {}).get("finished_at")}) for s in runs.showcases(conn)]
    finally:
        conn.close()
    return render(request, "radar_upgrade.html", recorded=recorded, available=available, cfg=cfg, keep_days=runs.KEEP_DAYS,
                  files=radar_samples.quick(request.app.state.radar_data.upgrade()["packages"]), repos=radar_samples.REPOS)


@router.post("/api/agent/runs")
def start_run(request: Request, body: StartRun, conn=Depends(_db)):
    if not same_origin(request):
        raise HTTPException(403, "cross-site request refused")
    now = time.time()
    try:
        if body.repo_url:
            url = body.repo_url.strip()
            inputs.parse_repo_url(url)
            payload, mode = {"repo_url": url}, "repo"
        elif body.filename and body.text:
            inputs.from_paste(body.filename, body.text)
            payload, mode = {"filename": body.filename, "text": body.text}, "paste"
        else:
            raise inputs.InputError("Enter a GitHub repository URL or paste a dependency file.")
        runs.expire(conn, now)                     # the 30-day retention holds without waiting for a restart
        rid = runs.create_checked(conn, request.app.state.agent_config, payload, mode, _ip_hash(request, conn), now)
    except inputs.InputError as exc:
        raise HTTPException(400, str(exc))
    except runs.LimitError as exc:
        raise HTTPException(exc.status, str(exc))
    request.app.state.agent_runner.start(rid)
    return {"id": rid}


def _run_or_404(conn, run_id: str) -> dict:
    run = runs.get_run(conn, run_id) if RUN_ID.fullmatch(run_id) else None
    if run is None:
        raise HTTPException(404)
    return run


async def event_generator(db_path: str, run_id: str, last: int):
    """Follow a run (shared implementation in core.agent.stream)."""
    async for chunk in follow(db_path, runs.STORE, run_id, last, STREAM_SECONDS):
        yield chunk


@router.get("/api/agent/runs/{run_id}/events")
async def stream(run_id: str, request: Request, after: int = 0):
    db_path = request.app.state.settings.db_path
    conn = connect(db_path)
    try:
        runs.ensure_schema(conn)
        _run_or_404(conn, run_id)
    finally:
        conn.close()
    header = request.headers.get("last-event-id", "")
    last = max(after, int(header)) if header.isdigit() else after
    return stream_response(event_generator(db_path, run_id, last))


@router.get("/api/agent/runs/{run_id}/all")
def all_events(run_id: str, conn=Depends(_db)):
    _run_or_404(conn, run_id)
    return runs.events(conn, run_id)


@router.get("/agent/runs/{run_id}", response_class=HTMLResponse)
def run_page(run_id: str, request: Request, conn=Depends(_db)):
    from web.app import render
    run = _run_or_404(conn, run_id)
    live = run["status"] in ("queued", "running")
    response = render(request, "radar_agent_run.html", run=run, live=live, steps=STEPS, seconds=None if live else seconds(run),
                      name=str(run["input"].get("repo_url") or run["input"].get("filename") or "pasted file").replace("https://github.com/", ""))
    response.headers["X-Robots-Tag"] = "noindex"
    return response


@router.get("/agent/runs/{run_id}/patch.diff", response_class=PlainTextResponse)
def patch(run_id: str, conn=Depends(_db)):
    run = _run_or_404(conn, run_id)
    return PlainTextResponse(((run.get("result") or {}).get("report") or {}).get("patch") or "",
                             headers={"Content-Disposition": f'attachment; filename="upgrade-{run_id}.diff"'})


@router.get("/agent/runs/{run_id}/issue.md", response_class=PlainTextResponse)
def issue(run_id: str, conn=Depends(_db)):
    run = _run_or_404(conn, run_id)
    return PlainTextResponse(((run.get("result") or {}).get("report") or {}).get("issue_markdown") or "",
                             headers={"Content-Disposition": f'attachment; filename="upgrade-{run_id}.md"'})
