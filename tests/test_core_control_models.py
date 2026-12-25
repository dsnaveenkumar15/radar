"""A model chosen in the console: what an agent's config and the batch backend make of it."""
from core.agent.config import AgentConfig
from core.control import models, store
from core.control.batch import model_name
from core.control.spend import CappedBackend
from core.db import connect


def test_a_choice_goes_first_with_the_env_models_as_backup_and_the_original_untouched(tmp_path):
    conn = connect(str(tmp_path / "c.db"))
    store.ensure(conn)
    cfg = AgentConfig(fast_models=["a", "b"], strong_models=["c"], public_models=["free"])
    store.set(conn, "agent.fast_model", "b", "", 1.0, {"agent"}, ["a", "b"])
    eff = store.effective(conn, "agent", cfg)
    assert eff.fast_models == ["b", "a"] and eff.strong_models == ["c"] and eff.public_models == []
    assert cfg.fast_models == ["a", "b"] and cfg.public_models == ["free"]


def test_a_setting_for_a_list_the_agent_does_not_have_is_ignored():
    cfg = AgentConfig(fast_models=["a"])
    models.apply(cfg, "small_model", "x")
    assert not hasattr(cfg, "small_models") and cfg.fast_models == ["a"]


def test_the_batch_backend_uses_the_chosen_model_from_the_next_call_on(tmp_path):
    conn, asked = connect(str(tmp_path / "c.db")), []

    class Inner:
        name, model, last_usage = "openrouter", "env/model", {"usd": 0.0, "tokens": 0}

        def __call__(self, prompt, schema):
            asked.append(self.model)
            return "{}"
    backend = CappedBackend(conn, Inner(), "", 1.0)
    backend("p", {})
    store.set(conn, "batch.model", "new/model", "", 1.0, set(), ["new/model"])
    backend("p", {})
    assert model_name(backend) == "new/model"                       # what a result records
    store.clear(conn, "batch.model", "", 2.0)
    backend("p", {})
    assert asked == ["env/model", "new/model", "env/model"] and model_name(backend) == "env/model"
