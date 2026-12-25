"""Plug the console controls into an agent's run store: admission and budgets use the effective settings, and stop-all
or the weekly brake refuse new runs (runs already started finish)."""
from core.agent import recorder
from core.control import brake, models, prompts, store


def install(run_store, api_key) -> None:
    """`api_key` is a callable returning the OpenRouter key (read at check time, so tests and rotations need no restart)."""
    def control(conn, cfg, now):
        store.ensure(conn)
        reason = brake.pause_reason(conn, api_key(), now)
        out, rec = store.effective(conn, run_store.p, cfg), recorder.current()
        for field, model in (rec.models if rec and rec.prefix == run_store.p else {}).items():
            models.apply(out, field, model)              # a run the owner started again with another model
        return out, (brake.PAUSED_MESSAGES[reason] if reason else None)
    run_store.control = control


def register(app, prefix: str, label: str, run_store, config_attr: str, roles: dict[str, str] | None = None, view=None,
             runner_attr: str = "", factory_attr: str = "") -> None:
    """`roles` names the agent's model settings for the owner, e.g. {"fast_model": "Design model"}. `view` is the app's module
    that explains its runs to the owner (see core.control.runs)."""
    if not hasattr(app.state, "control_agents"):
        app.state.control_agents = []
    app.state.control_agents.append({"prefix": prefix, "label": label, "store": run_store, "config_attr": config_attr,
                                     "roles": roles or {"fast_model": "Main model", "strong_model": "Second model"},
                                     })
    if view is not None:
        show(app, prefix, label, run_store, config_attr, view, factory_attr, runner_attr, roles)


def show(app, prefix: str, label: str, run_store, config_attr: str, view, factory_attr: str = "", runner_attr: str = "", roles=None) -> None:
    """Let the console read these runs and prompts. Without `runner_attr` they are for reading only (a question box)."""
    if not hasattr(app.state, "control_views"):
        app.state.control_views = []
    app.state.control_views.append({"prefix": prefix, "label": label, "store": run_store, "config_attr": config_attr, "view": view,
                                    "factory_attr": factory_attr, "runner_attr": runner_attr, "roles": roles or {}})
    prompts.register(view.PROMPTS)
