# web/radar_agent.py
"""Upgrade agent pages and API. Runs execute on background threads (radar.agent.runs.Runner); the browser follows a
run over a same-origin server-sent-events stream that reads the event log, so a reload resumes where it left off."""
import json
import re
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel, Field

from core.agent.stream import follow, response as stream_response
from core.db import connect, tx
from radar.agent import deps, inputs, runs
from web import radar_samples
from web.radar_site import radar_only
from web.ratelimit import RateLimiter
from web.security import client_ip, same_origin

router = APIRouter(dependencies=[Depends(radar_only)])
RUN_ID = re.compile(r"[0-9a-f]{16}")
STREAM_SECONDS = 180
SENDING_SECONDS, POLL_SECONDS, REPORT_DAYS = 45, 1.4, 7       # Trust deletes a report after 7 days, so the link ends then
MAX_TALK = 40
handover_limiter = RateLimiter(per_minute=10, burst=5)
_polls: dict[str, tuple[float, dict, int]] = {}              # run id -> (asked at, last answer, failures in a row)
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
    response = render(request, "radar_agent_run.html", run=run, live=live, steps=STEPS, handover=_can_ask_trust(request, run), seconds=None if live else seconds(run),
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


class HandOver(BaseModel):
    consent: bool


def _can_ask_trust(request: Request, run: dict) -> bool:
    return bool(request.app.state.settings.trust_a2a_url and run["input"].get("repo_url"))


def _uses_mcp(log: list[dict]) -> bool:
    done = next((e["payload"] for e in reversed(log) if e["type"] == "result"), {})
    if "mcp_library" in done:
        return bool(done["mcp_library"])
    paths = {str(p.get("package")) for p in done.get("paths") or [] if isinstance(p, dict)}      # a run from before the field existed
    return bool(deps.mcp_library(paths | {str(name) for name in done.get("untracked") or []}))


def _last_handover(log: list[dict]) -> dict | None:
    return next((e for e in reversed(log) if e["type"] == "handover"), None)


def _shown(event: dict, now: float) -> dict:
    """A saved handover as the page gets it. "sending" is a call in flight; when it is old, that call died."""
    p = {k: v for k, v in event["payload"].items() if k != "message_id"}
    if p["state"] in ("submitted", "working"):
        p["elapsed"] = round(now - event["at"], 1)
    if p["state"] == "sending":
        waiting = now - event["at"] < SENDING_SECONDS
        p.update({"state": "submitted"} if waiting else {"state": "failed", "reason": "The handover did not finish. Try again."})
    if p.get("report_url") and now - event["at"] > REPORT_DAYS * 86400:
        p["report_url"] = ""
    return p


def _talk(before: list[dict], at: float, call: str, asked: str, h: dict) -> list[dict]:
    """The conversation so far plus this question; the same question with the same answer is one line with a count."""
    answered = {"submitted": "Task accepted. Waiting to start.", "working": f"Working. Step: {h['step'] or 'starting'}.",
                "completed": "Done. The report came with " + (f"grade {h['grade']}." if h["grade"] else "no grade."),
                "rejected": f"Refused: {h['reason']}", "failed": f"Failed: {h['reason']}"}[h["state"]]
    line = {"at": round(max(at, 0), 1), "call": call, "asked": asked, "answered": answered, "times": 1}
    if before and (before[-1]["call"], before[-1]["answered"]) == (call, answered):
        return before[:-1] + [{**before[-1], "times": before[-1]["times"] + 1}]
    return (before + [line])[:MAX_TALK]


@router.post("/api/agent/runs/{run_id}/handover")
def hand_over(run_id: str, request: Request, body: HandOver, conn=Depends(_db)):
    """Give the run's repository to Trust's red team over A2A. One run has one task: a second press gets the first one."""
    if not same_origin(request):
        raise HTTPException(403, "cross-site request refused")
    run = _run_or_404(conn, run_id)
    if not body.consent:
        raise HTTPException(400, "Tick the box to confirm you may test this repository.")
    if run["status"] != "done" or not _can_ask_trust(request, run) or not _uses_mcp(runs.events(conn, run_id)):
        raise HTTPException(409, "This run cannot be handed over to Trust.")
    if handover_limiter.check(client_ip(request, request.app.state.settings.trust_proxy)) > 0:
        raise HTTPException(429, "Too many tries. Wait a minute, then try again.")
    from radar.agent import a2a_client                       # the SDK loads only when it is used
    now = time.time()
    with tx(conn):                                           # look and reserve under one write lock: two tabs cannot both send
        last = _last_handover(runs.events(conn, run_id))
        if last and _shown(last, now)["state"] in ("submitted", "working", "completed"):
            return _shown(last, now)
        # Trust never answered the last message: the same id again, so Trust can see it is the same request.
        unsent = last and last["payload"].get("message_id")
        message_id = unsent or secrets.token_hex(16)
        runs.add_event(conn, run_id, "handover", {"state": "sending", "message_id": message_id}, now)
    try:
        result = a2a_client.hand_over(request.app.state.settings.trust_a2a_url, run["input"]["repo_url"], message_id).model_dump()
        card = {"at": 0.0, "call": "Agent card", "asked": "Who are you, and what can you do?", "times": 1,
                "answered": f"{result['agent']}. Skill: {a2a_client.SKILL}. Speaks A2A 1.0."}
        result["talk"] = _talk([card], time.time() - now, "SendMessage", "Test the tools of this repository. The visitor confirmed the permission.", result)
    except a2a_client.NotAnswered as exc:
        result = {"state": "failed", "reason": str(exc), "message_id": message_id}
    now = time.time()
    runs.add_event(conn, run_id, "handover", result, now)
    _polls.pop(run_id, None)
    return _shown({"payload": result, "at": now}, now)


@router.get("/api/agent/runs/{run_id}/handover")
def handover(run_id: str, request: Request, conn=Depends(_db)):
    """Where the handover stands: none (not offered), offer, or the task. Trust is asked only while the task is open."""
    run, now = _run_or_404(conn, run_id), time.time()
    log = runs.events(conn, run_id)
    last = _last_handover(log)
    if last is None:
        offered = run["status"] == "done" and _can_ask_trust(request, run) and _uses_mcp(log)
        return {"state": "offer" if offered else "none"}
    shown, task_id, base = _shown(last, now), last["payload"].get("task_id"), request.app.state.settings.trust_a2a_url
    if shown["state"] not in ("submitted", "working") or not task_id or not base:
        return shown
    asked, answer, failures = _polls.get(run_id, (0.0, shown, 0))
    if time.monotonic() - asked < POLL_SECONDS:              # several tabs: one question to Trust
        return answer
    from radar.agent import a2a_client
    try:
        result = a2a_client.status(base, task_id)
        fresh = result.model_dump()
        elapsed = now - last["at"]
        answer = {**fresh, "talk": _talk(answer.get("talk") or [], elapsed, "GetTask", "How is the task going?", fresh)}
        answer, failures = answer if result.final else {**answer, "elapsed": round(elapsed, 1)}, 0
    except a2a_client.NotAnswered:
        failures += 1
        answer = {**answer, "reason": "Trust does not answer right now. The task is not lost; this page keeps asking." if failures > 2 else ""}
        result = None
    if result is not None and result.final:                  # kept here, so Trust is never asked again
        with tx(conn):
            if _last_handover(runs.events(conn, run_id))["payload"].get("state") in ("submitted", "working"):
                runs.add_event(conn, run_id, "handover", answer, now)
        _polls.pop(run_id, None)
        return answer
    if len(_polls) > 1000:
        _polls.clear()
    _polls[run_id] = (time.monotonic(), answer, failures)
    return answer
