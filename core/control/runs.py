# core/control/runs.py
"""An agent's runs as the owner reads them in the console: the list, one run in detail (timeline, model calls, lookups, log),
the owner's marks and test cases, and starting a run again with another model or prompt.

Each app explains its own runs in a small module (`view`): PROMPTS, RAG, STEPS (step -> title), title(run), metrics(run),
line(type, payload) for the log, lookups(events) and again(input). A run is named by `ref`, never by its id: the id is the
visitor's private result link."""
import hashlib
import json
import time

from core.agent import recorder
from core.control import models, prompts, store

LIST, SCAN, IDLE_S = 40, 500, 2.0
SCHEMA = """
CREATE TABLE IF NOT EXISTS control_marks(run_id TEXT PRIMARY KEY, mark TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS control_cases(id INTEGER PRIMARY KEY AUTOINCREMENT, prefix TEXT NOT NULL, mode TEXT NOT NULL,
  input TEXT NOT NULL, snapshot TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', at REAL NOT NULL);
"""
MARKS = ("good", "bad")
OWNER = "owner"                      # stands where a visitor's hashed address would be


def ensure(conn) -> None:
    for statement in SCHEMA.split(";"):
        if statement.strip():
            conn.execute(statement)
    recorder.ensure(conn)
    prompts.ensure(conn)
    store.ensure(conn)


def ref_of(run_id: str) -> str:
    """The same short hash the traces carry, so a run is easy to find in both places."""
    return hashlib.sha256(run_id.encode()).hexdigest()[:12]


def resolve(conn, item: dict, ref: str) -> dict:
    p = item["store"].p
    for r in conn.execute(f"SELECT id FROM {p}_runs ORDER BY created_at DESC LIMIT ?", (SCAN,)):
        if ref_of(r["id"]) == ref:
            return item["store"].get_run(conn, r["id"])
    raise ValueError("this run is not here any more")


def _details(conn, p: str, run_id: str) -> list[dict]:
    return [{"step": r["step"], "kind": r["kind"], "at": r["at"], "ms": r["ms"], **json.loads(r["payload"])} for r in
            conn.execute("SELECT * FROM agent_details WHERE prefix=? AND run_id=? ORDER BY id", (p, run_id))]


def timeline(events: list[dict], end: float, titles: dict) -> tuple[list[dict], float]:
    """The steps with their start and length in seconds, and how long the run stood still (waiting for the visitor or in the
    queue). That time is cut out, so the bars show work."""
    steps, open_ = [], {}
    for e in events:
        if e["type"] != "node":
            continue
        name = e["payload"].get("name", "")
        if e["payload"].get("status") == "start":
            s = {"name": name, "title": titles.get(name, name.replace("_", " ").capitalize()), "at": e["at"], "to": None}
            steps.append(s)
            open_.setdefault(name, []).append(s)
        elif open_.get(name):
            open_[name].pop(0)["to"] = e["at"]
    for s in steps:
        s["to"] = max(s["at"], end if s["to"] is None else s["to"])
    steps.sort(key=lambda s: s["at"])
    waited, busy = 0.0, None
    for s in steps:
        if busy is None:
            busy = s["at"]
            first = busy
        elif s["at"] - busy > IDLE_S:
            waited += s["at"] - busy
        s["start"], s["seconds"] = round(s["at"] - first - waited, 3), round(s["to"] - s["at"], 3)
        busy = max(busy, s["to"])
    return steps, round(waited, 1)


def _events(conn, item: dict, run_id: str) -> list[dict]:
    """The run's events. A step outside the graph (reading the request) sends no events of its own, so its model calls stand for it."""
    st = item["store"]
    events = st.events(conn, run_id)
    known = {e["payload"].get("name") for e in events if e["type"] == "node"}
    for r in conn.execute("SELECT step, at, ms FROM agent_details WHERE prefix=? AND run_id=? AND kind='model' ORDER BY id", (st.p, run_id)):
        if r["step"] and r["step"] not in known:
            events += [{"type": "node", "payload": {"name": r["step"], "status": s}, "at": at} for s, at in (("start", r["at"]), ("end", r["at"] + r["ms"] / 1000))]
    return sorted(events, key=lambda e: e["at"])


def _step_at(steps: list[dict], name: str | None, at: float) -> dict | None:
    fits = [s for s in steps if s["at"] - 0.5 <= at <= s["to"] + 0.5 and (not name or s["name"] == name)]
    return fits[-1] if fits else next((s for s in reversed(steps) if s["name"] == name), None) if name else None


def _said(message: dict | None) -> str:
    """One stored message as text: what it says, then the tools it asks for."""
    data = (message or {}).get("data") or {}
    content = data.get("content") or ""
    if not isinstance(content, str):
        content = "".join(c.get("text", "") if isinstance(c, dict) else str(c) for c in content)
    asks = [f"{t.get('name')}({json.dumps(t.get('args'), ensure_ascii=False)})" for t in data.get("tool_calls") or []]
    return "\n".join(filter(None, [content, *asks]))


def _calls(details: list[dict], events: list[dict], steps: list[dict], titles: dict) -> list[dict]:
    out = []
    for d in details:
        if d["kind"] == "model":
            out.append({"step": titles.get(d["step"], d["step"]), "at": d["at"], "in_step": _step_at(steps, d["step"], d["at"]),
                        "model": d["model"], "seconds": d["ms"] / 1000, "tokens_in": d["tokens_in"], "tokens_out": d["tokens_out"],
                        "tokens": (d["tokens_in"] or 0) + (d["tokens_out"] or 0), "usd": d["usd"], "backup": d["backup"], "error": d["error"],
                        "prompt": d["prompt"], "version": d["version"],
                        "messages": [{"role": m["type"], "text": _said(m)} for m in d["messages"]], "reply": _said(d["reply"])})
    if out:
        return out
    for e in events:                                     # a run from before the recording: what its events know
        if e["type"] == "usage":
            s, p = _step_at(steps, None, e["at"]), e["payload"]
            out.append({"step": s["title"] if s else "", "at": e["at"], "in_step": s, "model": p.get("model", ""), "seconds": None, "tokens_in": None,
                        "tokens_out": None, "tokens": p.get("tokens", 0), "usd": p.get("usd", 0.0), "backup": False, "error": None,
                        "prompt": None, "version": 0, "messages": [], "reply": ""})
    return out


def _safe(fn, *args, default):
    try:
        return fn(*args)
    except Exception:                    # an old or unusual run must not hide the page
        return default


def snapshot(conn, item: dict, run: dict) -> dict:
    """What a comparison shows of a run. Plain figures, so it outlives the run itself."""
    p, view = item["store"].p, item["view"]
    events = _events(conn, item, run["id"])
    steps, _ = timeline(events, run["finished_at"] or time.time(), {})
    details = _details(conn, p, run["id"])
    calls = _calls(details, events, steps, {})
    return {"ref": ref_of(run["id"]), "title": _safe(view.title, run, default="Run"), "at": run["created_at"], "status": run["status"],
            "seconds": round(max((s["start"] + s["seconds"] for s in steps), default=0.0), 1), "usd": round(run["cost_usd"], 6),
            "tokens": run["tokens"], "calls": len(calls), "models": sorted({c["model"] for c in calls}),
            "prompts": sorted({f"{c['prompt']} v{c['version']}" for c in calls if c["prompt"] and c["version"]}),
            "metrics": _safe(view.metrics, run, default=[])}


def _trial(conn, run_id: str) -> dict | None:
    r = conn.execute("SELECT * FROM control_trials WHERE run_id=?", (run_id,)).fetchone()
    return r and {"models": json.loads(r["models"]), "prompts": json.loads(r["prompts"]), "before": json.loads(r["before"])}


def listing(conn, item: dict) -> dict:
    p, view = item["store"].p, item["view"]
    item["store"].ensure_schema(conn)
    rows = conn.execute(f"SELECT id FROM {p}_runs ORDER BY created_at DESC LIMIT ?", (LIST,)).fetchall()
    count = lambda sql, rid: conn.execute(sql, (rid,)).fetchone()[0]  # noqa: E731
    out = []
    for row in rows:
        run = item["store"].get_run(conn, row["id"])
        kinds = {r["kind"]: r["n"] for r in conn.execute("SELECT kind, count(*) AS n FROM agent_details WHERE prefix=? AND run_id=? GROUP BY kind",
                                                         (p, run["id"]))}
        steps, _ = timeline(_events(conn, item, run["id"]), run["finished_at"] or time.time(), {})
        mark = conn.execute("SELECT mark, note FROM control_marks WHERE run_id=?", (run["id"],)).fetchone()
        out.append({"ref": ref_of(run["id"]), "title": _safe(view.title, run, default="Run"), "at": run["created_at"], "status": run["status"],
                    "seconds": round(max((s["start"] + s["seconds"] for s in steps), default=0.0), 1), "usd": round(run["cost_usd"], 6),
                    "calls": kinds.get("model") or count(f"SELECT count(*) FROM {p}_events WHERE type='usage' AND run_id=?", run["id"]),
                    "lookups": len(_safe(view.lookups, item["store"].events(conn, run["id"]), default=[])) + kinds.get("lookup", 0),
                    "again": conn.execute("SELECT 1 FROM control_trials WHERE run_id=?", (run["id"],)).fetchone() is not None,
                    "mark": mark["mark"] if mark else "", "note": mark["note"] if mark else ""})
    cases = [{"id": r["id"], "note": r["note"], "at": r["at"], **{k: v for k, v in json.loads(r["snapshot"]).items() if k in ("title", "status", "usd", "seconds")}}
             for r in conn.execute("SELECT * FROM control_cases WHERE prefix=? ORDER BY id DESC", (p,))]
    return {"prefix": p, "label": item["label"], "rag": view.RAG, "can_repeat": bool(item["runner_attr"]), "runs": out, "cases": cases}


def detail(conn, item: dict, ref: str) -> dict:
    run, view, st = resolve(conn, item, ref), item["view"], item["store"]
    events, details = _events(conn, item, run["id"]), _details(conn, st.p, run["id"])
    steps, waited = timeline(events, run["finished_at"] or time.time(), view.STEPS)
    calls = _calls(details, events, steps, view.STEPS)
    lookups = [{k: d[k] for k in ("source", "ask", "kept", "total", "docs", "note", "stats")} for d in details if d["kind"] == "lookup"]
    lookups += _safe(view.lookups, events, default=[])
    for s in steps:
        mine = [c for c in calls if c["in_step"] is s]
        s["calls"], s["usd"] = len(mine), round(sum(c["usd"] for c in mine), 6)
    for c in calls:
        c.pop("in_step")
    log = []
    for e in events:
        line = _safe(view.line, e["type"], e["payload"], default=None)
        if line:
            log.append({"at": e["at"], "level": line[0], "who": line[1], "text": line[2]})
    mark = conn.execute("SELECT mark, note FROM control_marks WHERE run_id=?", (run["id"],)).fetchone()
    trial = _trial(conn, run["id"])
    titles = {e.id: e.title for e in view.PROMPTS}
    for c in calls:
        c["prompt_title"] = titles.get(c["prompt"])
    return {**snapshot(conn, item, run), "prefix": st.p, "label": item["label"], "steps": [{k: v for k, v in s.items() if k not in ("at", "to")} for s in steps],
            "waited": waited, "calls_list": calls, "lookups": lookups, "log": log, "recorded": bool(details), "error": run["error"],
            "mark": mark["mark"] if mark else "", "note": mark["note"] if mark else "", "trial": trial, "can_repeat": bool(item["runner_attr"]),
            "raw": {"mode": run["mode"], "input": run["input"], "result": run["result"]}}


def set_mark(conn, item: dict, ref: str, mark: str, note: str, now: float) -> None:
    run = resolve(conn, item, ref)
    if mark not in ("", *MARKS):
        raise ValueError("a run is marked good, bad or not at all")
    conn.execute("DELETE FROM control_marks WHERE run_id=?", (run["id"],))
    if mark:
        conn.execute("INSERT INTO control_marks(run_id, mark, note, at) VALUES (?,?,?,?)", (run["id"], mark, (note or "").strip()[:500], now))


def save_case(conn, item: dict, ref: str, note: str, own: bool, now: float) -> int:
    """Keep a run's input as a test case. Visitors were told their text goes after seven days, so only the owner's own."""
    if own is not True:
        raise ValueError("only your own run can be kept as a test: visitors were told that their text is deleted")
    run = resolve(conn, item, ref)
    if not item["runner_attr"]:
        raise ValueError(f"{item['label']} runs cannot be repeated yet")
    return conn.execute("INSERT INTO control_cases(prefix, mode, input, snapshot, note, at) VALUES (?,?,?,?,?,?)",
                        (item["store"].p, run["mode"], json.dumps(item["view"].again(run["input"])), json.dumps(snapshot(conn, item, run)),
                         (note or "").strip()[:500], now)).lastrowid


def delete_case(conn, item: dict, case_id: int) -> None:
    conn.execute("DELETE FROM control_cases WHERE id=? AND prefix=?", (case_id, item["store"].p))


def again(conn, app, item: dict, source: dict, model_changes: dict, prompt_versions: dict, clash, now: float) -> str:
    """Start the same input again. `source` is {"ref": ...} or {"case": id}. It spends like any run and counts in the day's limit,
    but not against a visitor's number of runs."""
    st, view = item["store"], item["view"]
    if not item["runner_attr"]:
        raise ValueError(f"{item['label']} runs cannot be repeated yet")
    if source.get("case"):
        r = conn.execute("SELECT * FROM control_cases WHERE id=? AND prefix=?", (source["case"], st.p)).fetchone()
        if r is None:
            raise ValueError("this test case is not here any more")
        mode, given, before, parent = r["mode"], json.loads(r["input"]), json.loads(r["snapshot"]), ""
    else:
        run = resolve(conn, item, source.get("ref") or "")
        if run["status"] in ("queued", "running", "waiting"):
            raise ValueError("this run has not finished yet")
        mode, given, before, parent = run["mode"], view.again(run["input"]), snapshot(conn, item, run), run["id"]
    env = getattr(app.state, item["config_attr"])
    cfg, paused = st.control(conn, env, now) if st.control else (env, None)
    if paused:
        raise ValueError(paused)
    if not cfg.api_key or not cfg.fast_models:
        raise ValueError("this agent has no model key, so it cannot run")
    if st.day_spend(conn, now) >= cfg.daily_usd:
        raise ValueError("today's budget of this agent is used up")
    if st.active_count(conn) >= cfg.concurrent + cfg.queue:
        raise ValueError("the agent is busy, try again in a minute")
    env_models = {f: list(getattr(env, models.FIELDS[f], None) or []) for f in item["roles"]}
    for field, model in model_changes.items():
        if field not in item["roles"] or model not in models.allowed(field, env_models[field], models.tested(conn)):
            raise ValueError(f"{model} is not in the list for {field}")
    if model_changes and clash(model_changes):
        raise ValueError("the two models must be different, because the second one checks the first")
    for prompt, version in prompt_versions.items():
        known = {v["version"]: v["ok"] for q in prompts.listing(conn, {st.p}) if q["id"] == prompt for v in q["versions"]}
        if prompts.entry(prompt).id.split(".", 1)[0] != st.p or (version and not known.get(version)):
            raise ValueError("choose a prompt version that worked in a try")
    rid = st.create_run(conn, given, mode, OWNER, now)
    conn.execute("INSERT INTO control_trials(run_id, prefix, models, prompts, before, source, at) VALUES (?,?,?,?,?,?,?)",
                 (rid, st.p, json.dumps(model_changes), json.dumps(prompt_versions), json.dumps(before), parent, now))
    getattr(app.state, item["runner_attr"]).start(rid)
    return ref_of(rid)


def clean(conn, items: list[dict], now: float) -> None:
    """The console asks every few minutes, so the promised days hold also when nobody starts a run. A repeated run holds the
    same visitor text as its source, so it goes when the source goes."""
    ensure(conn)
    recorder.expire(conn, now)
    for i in items:
        st = i["store"]
        st.ensure_schema(conn)
        st.expire(conn, now)
        old = f"SELECT run_id FROM control_trials WHERE prefix=? AND source!='' AND source NOT IN (SELECT id FROM {st.p}_runs)"
        for table, column in ((f"{st.p}_events", "run_id"), (f"{st.p}_runs", "id"), ("agent_details", "run_id")):
            conn.execute(f"DELETE FROM {table} WHERE {column} IN ({old})", (st.p,))
    for table in ("control_marks", "control_trials"):
        gone = " AND ".join(f"run_id NOT IN (SELECT id FROM {i['store'].p}_runs)" for i in items)
        if gone:
            conn.execute(f"DELETE FROM {table} WHERE {gone}")
