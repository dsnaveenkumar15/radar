"""The private control interface (spec §3.3). Reached only by the console over the internal network: a proxied request
or a wrong token gets a 404, as if the address did not exist."""
import hmac
import os
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from core.control import brake, models, report, runs, spend, store
from core.db import connect

router = APIRouter()
PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "x-real-ip")
SECRETS = ("OPENROUTER_API_KEY", "GITHUB_TOKEN", "KUMA_PUSH_URL", "CONTROL_TOKEN")
FIELDS = tuple(store.AGENT_FIELDS)


class Change(BaseModel):
    key: str
    value: bool | int | float | str | None = None
    note: str = ""


def _guard(request: Request) -> None:
    token = os.environ.get("CONTROL_TOKEN", "")
    given = request.headers.get("x-control-token", "")
    if not token or any(h in request.headers for h in PROXY_HEADERS) or not hmac.compare_digest(token.encode(), given.encode()):
        raise HTTPException(404)


def _agents(request: Request) -> list[dict]:
    return getattr(request.app.state, "control_agents", [])


def _models(cfg) -> dict:
    out = {"victim": list(getattr(cfg, "fast_models", []) or []), "analyst": list(getattr(cfg, "strong_models", []) or [])}
    if getattr(cfg, "small_models", None):
        out["small"] = list(cfg.small_models)
    return out


def _env_models(cfg, field: str) -> list[str]:
    return list(getattr(cfg, models.FIELDS[field], None) or [])


def _choices(conn, agent: dict, cfg) -> list[dict]:
    """The agent's model settings. A role with no .env model is not in use, so it is not offered."""
    chosen, extra = store.overrides(conn, agent["prefix"]), models.tested(conn)
    out = []
    for field, title in agent["roles"].items():
        env = _env_models(cfg, field)
        if not env:
            continue
        note = ""
        if field == "fast_model" and getattr(cfg, "public_models", None) and field not in chosen:
            note = f"For public input the free {cfg.public_models[0]} is asked first. A model chosen here replaces it."
        elif models.FIELDS[field] in getattr(cfg, "no_backup", ()):
            note = "No backup: a report names the model it attacked."
        out.append(models.choice(f"{agent['prefix']}.{field}", field, title, env, chosen.get(field), note, extra))
    return out


def _clash(conn, agent: dict, cfg, changes: dict) -> bool:
    """Would the change make one model do both jobs? The second model checks the first and is its backup."""
    env = {f: (_env_models(cfg, f) or [None])[0] for f in ("fast_model", "strong_model")}
    now = {f: store.overrides(conn, agent["prefix"]).get(f) or env[f] for f in env}
    now |= {f: v or env[f] for f, v in changes.items() if f in env}
    return bool(set(changes) & set(env)) and now["fast_model"] == now["strong_model"] and env["fast_model"] != env["strong_model"]


def _ask(request: Request, conn, now: float) -> dict | None:
    """Radar's question box, when it runs on OpenRouter: its model and its daily limit."""
    s = request.app.state.settings
    if not (getattr(s, "ask_model", "") and s.openrouter_key and "radar" in s.enabled_planets):
        return None
    cap = store.get(conn, "ask.daily_usd")
    return {"daily_usd": s.ask_daily_usd if cap is None else cap, "default_daily_usd": s.ask_daily_usd, "overridden": cap is not None,
            "model": models.choice("ask.model", "fast_model", "Model", [s.ask_model], store.get(conn, "ask.model"),
                                   "If it fails or the limit is reached, the local model answers.", models.tested(conn))}


def _effective(conn, agent: dict, cfg) -> dict:
    eff = store.effective(conn, agent["prefix"], cfg)
    out = {f: getattr(eff, f) for f in FIELDS}
    out["enabled"] = bool(eff.enabled) and agent["store"].is_enabled(conn)
    return out


@router.get("/internal/control")
def read(request: Request):
    _guard(request)
    now = time.time()
    conn = connect(request.app.state.settings.db_path)
    try:
        store.ensure(conn)
        runs.clean(conn, getattr(request.app.state, "control_views", []), now)
        agents = []
        for a in _agents(request):
            a["store"].ensure_schema(conn)
            cfg = getattr(request.app.state, a["config_attr"])
            agents.append({"prefix": a["prefix"], "label": a["label"], "env": {f: getattr(cfg, f) for f in FIELDS},
                           "overrides": store.overrides(conn, a["prefix"]), "effective": _effective(conn, a, cfg),
                           "models": _models(store.effective(conn, a["prefix"], cfg)), "choices": _choices(conn, a, cfg),
                           "days": report.agent_days(conn, a["store"], now), "runs": report.recent_runs(conn, a["store"])})
        key = os.environ.get("OPENROUTER_API_KEY", "")
        cap, batch_model = store.get(conn, "batch.daily_usd"), os.environ.get("BATCH_MODEL", "") or None
        env_batch_usd = float(os.environ.get("BATCH_DAILY_USD", "0.03"))
        return {"app": ",".join(sorted(request.app.state.settings.enabled_planets)), "now": now, "agents": agents,
                "batch": {"enabled": store.get(conn, "batch.enabled") is not False,
                          "daily_usd": env_batch_usd if cap is None else cap, "default_daily_usd": env_batch_usd,
                          "model": batch_model and (store.get(conn, "batch.model") or batch_model),
                          "choice": batch_model and models.choice("batch.model", "fast_model", "Model", [batch_model],
                                                                  store.get(conn, "batch.model"), extra=models.tested(conn)),
                          "days": spend.days(conn, now)},
                "ask": _ask(request, conn, now),
                "global": {"brake_pct": store.get(conn, "global.brake_pct") or brake.DEFAULT_PCT,
                           "stop_all": bool(store.get(conn, "global.stop_all")), "brake": brake.key_status(conn, key, now)},
                "worker": report.worker(conn, now), "jobs": report.recent_jobs(conn),
                "secrets": {s: "set" if os.environ.get(s) else "missing" for s in SECRETS},
                "github_token_expires": report.github_expiry(conn, os.environ.get("GITHUB_TOKEN", ""), now),
                "changes": store.changes(conn)}
    finally:
        conn.close()


@router.post("/internal/control")
def write(request: Request, change: Change):
    _guard(request)
    now = time.time()
    conn = connect(request.app.state.settings.db_path)
    try:
        store.ensure(conn)
        agents = {a["prefix"]: a for a in _agents(request)}
        prefix, _, field = change.key.partition(".")
        agent = agents.get(prefix)
        cfg = getattr(request.app.state, agent["config_attr"]) if agent else None
        try:
            if prefix == "ask" and _ask(request, conn, now) is None:
                raise ValueError("this app has no question box on OpenRouter")
            if agent and field in models.FIELDS and _clash(conn, agent, cfg, {field: change.value}):
                raise ValueError("the two models must be different, because the second one checks the first; change the other one first")
            if change.value is None:
                store.check_key(change.key, set(agents))
                store.clear(conn, change.key, change.note, now)
            else:
                env = {"batch": [os.environ.get("BATCH_MODEL", "")], "ask": [getattr(request.app.state.settings, "ask_model", "")]}
                env_models = _env_models(cfg, field) if agent and field in models.FIELDS else env.get(prefix, [])
                options = [m for m in models.allowed(field, env_models, models.tested(conn)) if m] if any(env_models) else ()
                store.set(conn, change.key, change.value, change.note, now, set(agents), options)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if agent and field == "enabled":                  # the agent's own on/off switch follows the console's
            agent["store"].ensure_schema(conn)
            agent["store"].set_enabled(conn, change.value is not False)
        value = store.get(conn, change.key)
        if value is None and agent:
            value = (_env_models(cfg, field) or [None])[0] if field in models.FIELDS else _effective(conn, agent, cfg)[field]
        return {"key": change.key, "effective": value}
    finally:
        conn.close()
