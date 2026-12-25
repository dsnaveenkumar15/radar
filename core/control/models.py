"""The models an owner may choose in the console, with their list prices (USD per million tokens in and out, OpenRouter,
2026-12-25). Each one supports what the agents ask for: tools, structured replies and a fixed temperature. A choice puts
the model first; the .env models stay behind it as backups, so a model that fails does not end a visitor's run."""
AS_OF = "2026-12-25"
MAIN = {"deepseek/deepseek-v4.1-flash": ("DeepSeek V4.1 Flash", 0.13, 0.59),
        "z-ai/glm-5.3-flash": ("GLM 5.3 Flash", 0.075, 0.25),
        "qwen/qwen3.8-flash": ("Qwen 3.8 Flash", 0.15, 0.47),
        "z-ai/glm-5.3": ("GLM 5.3", 0.45, 2.0),
        "google/gemini-3.8-flash": ("Gemini 3.8 Flash", 0.825, 4.125)}
SMALL = {"meta-llama/llama-3.1-8b-instruct": ("Llama 3.1 8B", 0.02, 0.04),
         "mistralai/ministral-3b-2512": ("Ministral 3B", 0.10, 0.10),
         "openai/gpt-oss-20b": ("GPT-OSS 20B", 0.03, 0.13)}
TESTED = """CREATE TABLE IF NOT EXISTS control_models(model TEXT PRIMARY KEY, label TEXT NOT NULL, usd_in REAL, usd_out REAL,
  ok INTEGER NOT NULL, at REAL NOT NULL)"""
FIELDS = {"fast_model": "fast_models", "strong_model": "strong_models", "small_model": "small_models"}      # setting -> config list


def tested(conn) -> dict:
    """Models from OpenRouter's whole list that passed the owner's test: id -> (label, price in, price out)."""
    conn.execute(TESTED)
    return {r["model"]: (r["label"], r["usd_in"], r["usd_out"]) for r in conn.execute("SELECT * FROM control_models WHERE ok=1 ORDER BY at")}


def remember(conn, model: str, label: str, usd_in: float, usd_out: float, ok: bool, now: float) -> None:
    conn.execute(TESTED)
    conn.execute("INSERT OR REPLACE INTO control_models(model, label, usd_in, usd_out, ok, at) VALUES (?,?,?,?,?,?)",
                 (model, label, usd_in, usd_out, int(ok), now))


def allowed(field: str, env_models: list[str], extra=()) -> list[str]:
    """What a setting accepts: the .env models first, then the list above, then the models the owner tested (`extra`)."""
    return list(dict.fromkeys([*env_models, *(SMALL if field == "small_model" else MAIN), *extra]))


def choice(key: str, field: str, title: str, env_models: list[str], chosen: str | None, note: str = "", extra: dict | None = None) -> dict:
    """One setting as the console shows it."""
    options, extra = [], extra or {}
    for m in allowed(field, env_models, extra):
        label, tokens_in, tokens_out = {**extra, **MAIN, **SMALL}.get(m, (m, None, None))
        options.append({"id": m, "label": label, "usd_in": tokens_in, "usd_out": tokens_out, "in_env": m in env_models})
    default = env_models[0] if env_models else None
    return {"key": key, "label": title, "value": chosen or default, "default": default, "overridden": chosen is not None,
            "backups": [m for m in env_models if m != (chosen or default)], "options": options, "prices_as_of": AS_OF, "note": note}


def apply(cfg, field: str, model: str) -> None:
    """Put the chosen model first in the config. The .env models stay as backups, except where a result must name the one
    model it tested (`cfg.no_backup`). A free model listed for public input steps aside: the owner's choice wins."""
    name = FIELDS[field]
    env = getattr(cfg, name, None)
    if env is None:
        return
    setattr(cfg, name, [model] if name in getattr(cfg, "no_backup", ()) else [model, *(m for m in env if m != model)])
    if field == "fast_model" and getattr(cfg, "public_models", None):
        cfg.public_models = []
