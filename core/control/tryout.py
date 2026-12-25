# core/control/tryout.py
"""Small paid checks the owner starts from the console: send a recorded model call again with a new prompt text, and test
whether a model can do what the agents need. Each is one or two calls; at most TRIES a day."""
import json
import re
import time
from datetime import datetime, timezone

from core.agent.gateway import chat_factory, cost_of
from core.control import models, prompts

TRIES = 60
MODEL_ID = re.compile(r"[a-z0-9~._-]{1,40}/[a-zA-Z0-9._:-]{1,80}")
SCHEMA = "CREATE TABLE IF NOT EXISTS control_tries(at REAL NOT NULL, what TEXT NOT NULL, usd REAL NOT NULL)"


def _guard(conn, now: float) -> None:
    conn.execute(SCHEMA)
    d = datetime.fromtimestamp(now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    if conn.execute("SELECT count(*) FROM control_tries WHERE at>=?", (d,)).fetchone()[0] >= TRIES:
        raise ValueError(f"{TRIES} tries are used up for today")


def factory(app, item: dict, cfg):
    return getattr(app.state, item["factory_attr"], None) or chat_factory(cfg)


def _json(text: str):
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1]) if 0 <= start < end else None


def _fits(text: str, asked: bool, tools: bool, suffix: str) -> str:
    """'' when the reply has the form the agent needs, else why not."""
    if tools:
        return "" if asked or text.strip() else "the reply was empty"
    if "JSON" not in suffix:
        return "" if text.strip() else "the reply was empty"
    try:
        data = _json(text)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return "the reply was not one JSON object"
    try:
        schema, _ = json.JSONDecoder().raw_decode(suffix[suffix.index("{"):])
    except ValueError:
        return ""
    missing = [k for k in schema.get("required", []) if k not in data]
    return f"the reply misses {', '.join(missing)}" if missing else ""


def _text(msg) -> str:
    from core.control.runs import _said
    from langchain_core.messages import message_to_dict
    return _said(message_to_dict(msg))


def _send(make, prices, name: str, messages: list, tools: list) -> dict:
    t = time.time()
    try:
        model = make(name)
        msg = (model.bind_tools(tools) if tools else model).invoke(messages)
    except Exception as exc:                             # only the type: provider text may carry request details
        return {"error": type(exc).__name__, "seconds": round(time.time() - t, 1), "usd": 0.0, "tokens": 0, "reply": "", "asked": False}
    usd, tokens = cost_of(prices, name, msg)
    return {"error": None, "seconds": round(time.time() - t, 1), "usd": round(usd, 6), "tokens": tokens, "reply": _text(msg),
            "asked": bool(getattr(msg, "tool_calls", None))}


def try_prompt(conn, make, prices, prompt: str, text: str, note: str, now: float, hosted: str = "") -> dict:
    """The last recorded call that used this prompt, sent again with the new text. Returns both replies. `hosted` is the
    OpenRouter model to use when the recorded call was answered by the server's own small model."""
    from langchain_core.messages import SystemMessage, messages_from_dict
    e = prompts.entry(prompt)
    prompts.check(text)
    row = conn.execute("SELECT payload, ms FROM agent_details WHERE kind='model' AND json_extract(payload, '$.prompt')=? AND "
                       "json_extract(payload, '$.error') IS NULL ORDER BY id DESC LIMIT 1", (prompt,)).fetchone()
    if row is None:
        raise ValueError("there is no recorded call with this prompt in the last seven days: let the agent run once, then try again")
    _guard(conn, now)
    version = prompts.save(conn, prompt, text, note, now)
    if version == 0:
        raise ValueError("this is the text from the code, so there is nothing to try")
    call = json.loads(row["payload"])
    from core.control.runs import _said
    messages, suffix = messages_from_dict(call["messages"]), call["messages"][0]["data"]["content"][call["prompt_chars"]:]
    model = call["model"] if MODEL_ID.fullmatch(call["model"]) else hosted
    if not model:
        raise ValueError("the last call was answered by the server's own model, so it cannot be sent again here")
    new = _send(make, prices, model, [SystemMessage(e.compose(text) + suffix), *messages[1:]], call["tools"])
    why = f"the call failed ({new['error']})" if new["error"] else _fits(new["reply"], new["asked"], bool(call["tools"]), suffix)
    result = {"ok": not why, "why": why, "at": now, "model": model, "asked": _said(call["messages"][-1])[:6000], "new": new,
              "old": {"version": call["version"], "seconds": round(row["ms"] / 1000, 1), "usd": call["usd"],
                      "tokens": (call["tokens_in"] or 0) + (call["tokens_out"] or 0), "reply": _said(call["reply"])}}
    prompts.record_try(conn, prompt, version, result)
    conn.execute("INSERT INTO control_tries(at, what, usd) VALUES (?,?,?)", (now, prompt, new["usd"]))
    return {"version": version, **result}


ADD = {"type": "function", "function": {"name": "Add", "description": "Add two whole numbers.", "parameters": {
    "type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}, "required": ["a", "b"]}}}


def check_model(conn, make, prices, model: str, label: str, usd_in: float, usd_out: float, now: float) -> dict:
    """Two tiny calls with the agents' own settings (fixed temperature, providers that keep no data): one JSON reply, one
    tool call. A model that passes joins the lists in the console."""
    from langchain_core.messages import HumanMessage, SystemMessage
    if not MODEL_ID.fullmatch(model or ""):
        raise ValueError("a model name looks like maker/model-name")
    _guard(conn, now)
    first = _send(make, prices, model, [SystemMessage('Reply with one JSON object only, no prose, like {"answer": 0}.'), HumanMessage("What is 2 + 3?")], [])
    try:
        good = not first["error"] and str((_json(first["reply"]) or {}).get("answer")) == "5"
    except (ValueError, AttributeError):
        good = False
    why = f"it did not answer ({first['error']})" if first["error"] else "" if good else "it did not reply with the JSON that was asked for"
    second = {"usd": 0.0, "seconds": 0.0}
    if not why:
        second = _send(make, prices, model, [SystemMessage("Use the tool for every sum."), HumanMessage("Add 2 and 3.")], [ADD])
        why = f"it cannot use tools ({second['error']})" if second["error"] else "" if second["asked"] else "it did not use the tool it was given"
    usd = round(first["usd"] + second["usd"], 6)
    conn.execute("INSERT INTO control_tries(at, what, usd) VALUES (?,?,?)", (now, model, usd))
    out = {"model": model, "ok": not why, "why": why, "seconds": round(first["seconds"] + second["seconds"], 1), "usd": usd}
    models.remember(conn, model, (label or model)[:80], usd_in, usd_out, out["ok"], now)
    return out
