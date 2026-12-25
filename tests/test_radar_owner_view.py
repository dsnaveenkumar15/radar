"""How the console explains Radar's upgrade runs and the questions to its question box."""
import json
import sqlite3
import time

import pytest

pytest.importorskip("langgraph")

from core.agent.runs import RunStore  # noqa: E402
from core.control import prompts  # noqa: E402
from core.control import runs as control_runs  # noqa: E402
from core.db import connect  # noqa: E402
from core.llm import BackendError, FakeBackend  # noqa: E402
from radar import ask, ask_log, store  # noqa: E402
from radar.agent import owner  # noqa: E402
from radar.embed import pack  # noqa: E402
from tests.test_radar_ask_web import app, ask as post, db, radar, seed_item, settings  # noqa: E402,F401

ASK = {"prefix": "ask", "label": "Question box", "store": ask_log.STORE, "view": ask_log, "runner_attr": "", "factory_attr": "agent_factory", "roles": {}}
MINE = "You answer from the numbered news items only. One claim in each sentence, each with the id of its item."


class Embedder:
    def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]


@pytest.fixture
def asked(app, db):                                                                                  # noqa: F811
    near, far = seed_item(db, "Tiny agent framework released", 1), seed_item(db, "A phone review", 2)
    for i, vector in ((near, [0.9, 0.1]), (far, [0.6, 0.8])):
        db.execute("INSERT INTO radar_embeddings(item_id, model, dim, vector) VALUES (?,'m',2,?)", (i, pack(vector)))
    app.state.ask_embedder = Embedder()
    app.state.check_backend = FakeBackend([json.dumps({"sentences": [{"text": "A tiny agent framework shipped.", "cites": [f"i{near}"]}]})] * 3)
    return near


def first(db):                                                                                       # noqa: F811
    control_runs.ensure(db)
    run = db.execute("SELECT id FROM ask_runs ORDER BY created_at DESC").fetchone()
    return control_runs.detail(db, ASK, control_runs.ref_of(run["id"]))


def test_a_question_is_kept_with_every_document_and_its_distance(app, db, asked):                      # noqa: F811
    assert post(radar(app), "agent framework").json()["sentences"]
    run = first(db)
    meaning, words = run["lookups"]
    assert run["title"] == "agent framework" and [s["name"] for s in run["steps"]] == ["embed", "search", "keyword", "answer"]
    assert meaning["total"] == 2 and meaning["docs"][0]["kept"] and meaning["docs"][0]["distance"] < 0.05 < meaning["docs"][1]["distance"]
    assert dict(meaning["stats"])["Documents returned"] == 2 and words["kept"] == 1
    assert run["calls_list"][0]["prompt_title"] == "Answer a question" and "agent framework" in run["calls_list"][0]["messages"][1]["text"]
    assert not run["can_repeat"] and run["status"] == "done" and run["log"][-1]["text"].startswith("1 sentence(s)")


def test_the_owners_live_prompt_answers_the_question(app, db, asked):                                  # noqa: F811
    post(radar(app), "agent framework")
    version = prompts.save(db, "ask.answer", MINE, "", 1.0)
    prompts.record_try(db, "ask.answer", version, {"ok": True})
    prompts.make_live(db, "ask.answer", version, "", 1.0)
    post(radar(app), "agent framework")
    sent = app.state.check_backend.calls[-1].system
    assert MINE in sent and ask_log.SAFE in sent and first(db)["calls_list"][0]["version"] == version


def test_an_answer_never_waits_for_its_recording(app, db, asked, monkeypatch):                          # noqa: F811
    def broken(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(RunStore, "create_run", broken)
    monkeypatch.setattr(prompts, "live", broken)
    assert post(radar(app), "agent framework").json()["sentences"][0]["text"] == "A tiny agent framework shipped."


def test_a_failed_call_and_an_empty_archive_are_recorded_too(app, db, asked):                          # noqa: F811
    app.state.check_backend = FakeBackend([BackendError("down")])
    post(radar(app), "agent framework")
    assert first(db)["calls_list"][0]["error"] and first(db)["status"] == "no_answer"


def test_the_questions_go_after_seven_days(app, db, asked):                                            # noqa: F811
    post(radar(app), "agent framework")
    db.execute("UPDATE ask_runs SET created_at=1")
    control_runs.clean(db, [ASK], time.time())
    assert db.execute("SELECT (SELECT count(*) FROM ask_runs) + (SELECT count(*) FROM ask_events)").fetchone()[0] == 0


def test_the_agents_tool_calls_are_shown_by_source():
    tool = lambda name, result, via="local", **args: {"type": "tool", "payload": {"name": name, "args": args, "result": result, "via": via}}  # noqa: E731
    cards = {c["source"]: c for c in owner.lookups([tool("FindUsages", "app/main.py:3: x.old()", symbol="old"), tool("FindUsages", "no usages found", symbol="b"),
                                                    tool("radar_api_changes", '{"breaking": ["x"]}', "mcp", package="mcp")])}
    usages = cards["Find where it is used"]
    assert (usages["kept"], usages["total"]) == (1, 2) and usages["docs"][0]["title"] == "symbol old" and usages["docs"][0]["distance"] is None
    assert cards["Radar: recorded changes"]["ask"] == "Asked over MCP"


def test_the_locked_sentences_are_in_the_prompts():
    prompts.register([*owner.PROMPTS, *ask_log.PROMPTS])
    assert all(e.locked and e.locked not in e.editable for e in [*owner.PROMPTS, *ask_log.PROMPTS] if e.id != "agent.plan")
    assert prompts.find(ask.SYSTEM).id == "ask.answer"
