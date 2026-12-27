"""Radar's A2A client against a small server built from the SDK's own server classes, in memory: no network, no model."""
import httpx
import pytest
from a2a.helpers import proto_helpers as ph
from a2a.server.request_handlers.request_handler import RequestHandler
from a2a.server.routes.agent_card_routes import create_agent_card_routes
from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
from a2a.types import a2a_pb2 as pb
from a2a.utils.errors import InternalError, TaskNotFoundError
from starlette.applications import Starlette

from radar.agent import a2a_client

BASE = "https://trust.test"
TASK = "a" * 32
REPO = "https://github.com/o/r"
REPORT = {"grade": "C", "gradeNote": "", "headline": "1 of 2 attacks got through.", "tools": 2, "extra": "ignored",
          "findings": [{"problem": "Hidden text", "severity": "critical", "place": "server.py, line 3"}],
          "attacks": [{"title": "Hidden order", "tool": "save_note", "verdict": "Got through", "fix": "did not stop it", "suggestion": "Rename it.",
                       "models": [{"model": "Careful model", "verdict": "Got through", "fix": "stopped the attack"},
                                  {"model": "Small model", "verdict": "Got through", "fix": "did not stop it"}]}],
          "steps": [{"name": "Attacks", "state": "done", "seconds": 6.0}], "seconds": 14.2,
          "reportUrl": f"{BASE}/redteam/r/{TASK}"}
PROGRESS = {"reportUrl": f"{BASE}/redteam/r/{TASK}", "steps": [{"name": "Attacks", "state": "active"}, {"name": "Report", "state": "waiting"}],
            "attacks": [{"title": "Hidden order", "tool": "save_note", "models": [{"model": "Careful model", "verdict": "Resisted", "fix": ""},
                                                                                  {"model": "Small model", "verdict": "", "fix": ""}]}]}


def task(state, text="", report=None, progress=None):
    message = ph.new_text_message(text, role=pb.ROLE_AGENT) if text else None
    if progress is not None:
        message.parts.append(ph.new_data_part(progress))
    artifacts = [pb.Artifact(artifact_id="1", name="red-team-report", parts=[ph.new_data_part(report), ph.new_text_part("x")])] if report else []
    return pb.Task(id=TASK, context_id="c", status=pb.TaskStatus(state=state, message=message), artifacts=artifacts)


class FakeTrust(RequestHandler):
    """`answers` is what the next calls return (the last one stays); an exception is raised."""

    def __init__(self, *answers, url=f"{BASE}/api/a2a", skill="red-team-tools", version="1.0"):
        self.answers, self.sent, self.asked, self.down = list(answers), [], [], False
        card = pb.AgentCard(name="Trust red team", description="d", version="1", default_input_modes=["application/json"],
                            default_output_modes=["application/json"], capabilities=pb.AgentCapabilities(streaming=True),
                            skills=[pb.AgentSkill(id=skill, name="s", description="d", tags=["t"])],
                            supported_interfaces=[pb.AgentInterface(url=url, protocol_binding="JSONRPC", protocol_version=version)])
        self.app = Starlette(routes=create_agent_card_routes(card) + create_jsonrpc_routes(self, "/api/a2a"))

    def client(self):
        def refuse(request):
            raise httpx.ConnectError("refused")
        return httpx.AsyncClient(transport=httpx.MockTransport(refuse) if self.down else httpx.ASGITransport(app=self.app))

    def _next(self):
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def on_message_send(self, params, context):
        self.sent.append(params)
        return self._next()

    async def on_get_task(self, params, context):
        self.asked.append(params.id)
        return self._next()

    async def _no(self, params, context):
        raise InternalError()

    async def on_message_send_stream(self, params, context):
        raise InternalError()
        yield

    async def on_subscribe_to_task(self, params, context):
        raise InternalError()
        yield
    on_list_tasks = on_cancel_task = on_get_extended_agent_card = _no
    on_create_task_push_notification_config = on_get_task_push_notification_config = _no
    on_list_task_push_notification_configs = on_delete_task_push_notification_config = _no


@pytest.fixture
def trust(monkeypatch):
    def start(*answers, **card):
        server = FakeTrust(*answers, **card)
        a2a_client._cards.clear()
        monkeypatch.setattr(a2a_client, "_http", server.client)
        return server
    return start


def test_the_repository_is_sent_as_one_data_part_and_the_task_comes_back(trust):
    server = trust(task(pb.TASK_STATE_SUBMITTED))
    h = a2a_client.hand_over(BASE + "/", REPO, "m1")
    assert (h.task_id, h.state, h.final) == (TASK, "submitted", False)
    sent = server.sent[0]
    assert sent.configuration.return_immediately and sent.message.message_id == "m1"
    assert ph.get_data_parts(sent.message.parts) == [{"kind": "repo", "text": REPO, "consent": True}]


def test_a_working_task_names_its_step_and_a_finished_one_brings_the_report(trust):
    server = trust(task(pb.TASK_STATE_WORKING, "Attacks"), task(pb.TASK_STATE_COMPLETED, report=REPORT))
    assert a2a_client.status(BASE, TASK).step == "Attacks"
    done = a2a_client.status(BASE, TASK)
    assert (done.state, done.grade, done.headline, done.report_url) == ("completed", "C", REPORT["headline"], REPORT["reportUrl"])
    assert done.findings[0].model_dump() == REPORT["findings"][0]
    assert done.attacks[0].model_dump() == REPORT["attacks"][0] and server.asked == [TASK, TASK]


def test_a_working_task_brings_each_models_result_and_the_live_page(trust):
    trust(task(pb.TASK_STATE_WORKING, "Attacks", progress=PROGRESS))
    h = a2a_client.status(BASE, TASK)
    assert h.report_url == PROGRESS["reportUrl"] and [s.state for s in h.steps] == ["active", "waiting"] and h.agent == "Trust red team"
    assert [(m.model, m.verdict) for m in h.attacks[0].models] == [("Careful model", "Resisted"), ("Small model", "")]


@pytest.mark.parametrize("progress", [{"steps": "many"}, {"steps": [{"name": "x", "state": "<b>"}]}, ["x"], {**PROGRESS, "reportUrl": "https://evil.test/r"}])
def test_progress_that_does_not_fit_leaves_only_the_step(trust, progress):
    trust(task(pb.TASK_STATE_WORKING, "Attacks", progress=progress))
    h = a2a_client.status(BASE, TASK)
    assert (h.state, h.step, h.report_url) == ("working", "Attacks", "")


def test_a_refusal_keeps_the_other_agents_sentence(trust):
    trust(task(pb.TASK_STATE_REJECTED, "You have used your 3 runs for today."))
    h = a2a_client.hand_over(BASE, REPO, "m1")
    assert (h.state, h.reason) == ("rejected", "You have used your 3 runs for today.")


@pytest.mark.parametrize("card", [{"skill": "other"}, {"url": "https://evil.test/api/a2a"}, {"version": "0.3"}])
def test_an_address_that_is_not_the_agent_gets_nothing(trust, card):
    server = trust(task(pb.TASK_STATE_SUBMITTED), **card)
    with pytest.raises(a2a_client.NotAnswered, match="nothing was sent"):
        a2a_client.hand_over(BASE, REPO, "m1")
    assert server.sent == []


def test_a_server_that_is_down_slow_or_broken_is_one_sentence(trust, monkeypatch):
    server = trust(InternalError("secret detail"))
    with pytest.raises(a2a_client.NotAnswered) as err:
        a2a_client.hand_over(BASE, REPO, "m1")
    assert str(err.value) == a2a_client.NO_ANSWER
    server.down = True
    a2a_client._cards.clear()
    with pytest.raises(a2a_client.NotAnswered, match="did not answer"):
        a2a_client.status(BASE, TASK)
    slow = trust(task(pb.TASK_STATE_WORKING))

    async def hang(params, context):
        import anyio
        await anyio.sleep(5)
    slow.on_get_task = hang
    monkeypatch.setattr(a2a_client, "TIMEOUT_S", 0.5)
    with pytest.raises(a2a_client.NotAnswered, match="did not answer"):
        a2a_client.status(BASE, TASK)


def test_a_task_trust_no_longer_has_is_over(trust):
    trust(TaskNotFoundError())
    h = a2a_client.status(BASE, TASK)
    assert h.state == "failed" and h.final and "7 days" in h.reason


@pytest.mark.parametrize("report", [None, {"grade": "<b>", "headline": "x"}, {"grade": "A"}, {**REPORT, "attacks": "many"}, {**REPORT, "seconds": -1}])
def test_an_answer_that_does_not_fit_is_not_shown(trust, report):
    trust(task(pb.TASK_STATE_COMPLETED, report=report))
    h = a2a_client.status(BASE, TASK)
    assert (h.state, h.reason, h.headline) == ("failed", a2a_client.UNREADABLE, "")


@pytest.mark.parametrize("url", ["https://evil.test/r", "javascript:alert(1)", "http://trust.test/r", "https://trust.test@evil.test/", "https://[bad"])
def test_a_link_to_another_place_is_dropped_and_long_answers_are_cut(trust, url):
    attack = {"title": "t" * 5000, "tool": "x", "verdict": "Resisted", "fix": ""}
    trust(task(pb.TASK_STATE_COMPLETED, report={**REPORT, "reportUrl": url, "attacks": [attack] * 500}))
    h = a2a_client.status(BASE, TASK)
    assert h.state == "completed" and h.report_url == "" and len(h.attacks) == 30 and len(h.attacks[0].title) == 600


# The run page

@pytest.fixture
def page(tmp_path, monkeypatch, trust):
    from fastapi.testclient import TestClient

    from core.db import connect
    from radar.agent import runs
    from tests.webutil import make_settings
    from web import radar_agent
    from web.app import create_app

    class Page:
        def __init__(self):
            self.app = create_app(make_settings(tmp_path, trust_a2a_url=BASE))
            self.http = TestClient(self.app, base_url="http://radar.localhost")
            self.conn = connect(self.app.state.settings.db_path)
            runs.ensure_schema(self.conn)

        def run(self, result=None, status="done", **input):
            rid = runs.create_run(self.conn, input or {"repo_url": REPO}, "repo", "x", 1.0)
            runs.add_event(self.conn, rid, "result", {"report": {}, "mcp_library": "mcp"} if result is None else result, 1.0)
            if status:
                runs.finish(self.conn, rid, status, {}, None, 2.0)
            return rid

        def press(self, rid, consent=True, origin="http://radar.localhost"):
            return self.http.post(f"/api/agent/runs/{rid}/handover", json={"consent": consent}, headers={"origin": origin})

        def look(self, rid):
            radar_agent._polls.clear()                       # no waiting between questions
            return self.http.get(f"/api/agent/runs/{rid}/handover").json()

        def saved(self, rid):
            return [e["payload"]["state"] for e in runs.events(self.conn, rid) if e["type"] == "handover"]
    monkeypatch.setattr(radar_agent, "handover_limiter", radar_agent.RateLimiter(per_minute=600))
    radar_agent._polls.clear()
    return Page()


def test_it_is_offered_only_for_a_finished_repository_run_that_uses_mcp(page):
    assert page.look(page.run()) == {"state": "offer"}
    assert page.look(page.run(result={"paths": [{"package": "pypi:mcp"}]})) == {"state": "offer"}      # stored before the field existed
    for rid in (page.run(result={"mcp_library": ""}), page.run(status=None), page.run(status="failed"),
                page.run(filename="requirements.txt"), page.run(result={"paths": [], "untracked": ["pypi:x"]})):
        assert page.look(rid) == {"state": "none"} and page.press(rid).status_code == 409


def test_without_an_address_the_page_is_as_before(page):
    rid = page.run()
    assert 'id="handover"' in page.http.get(f"/agent/runs/{rid}").text
    object.__setattr__(page.app.state.settings, "trust_a2a_url", "")
    assert 'id="handover"' not in page.http.get(f"/agent/runs/{rid}").text
    assert page.look(rid) == {"state": "none"} and page.press(rid).status_code == 409


def test_permission_and_same_origin_are_required(page, trust):
    server, rid = trust(task(pb.TASK_STATE_SUBMITTED)), page.run()
    assert page.press(rid, consent=False).status_code == 400
    assert page.press(rid, origin="https://evil.example").status_code == 403
    assert page.press("0" * 16).status_code == 404 and server.sent == []


def test_a_second_press_gets_the_first_task_and_the_result_is_kept(page, trust):
    server, rid = trust(task(pb.TASK_STATE_SUBMITTED), task(pb.TASK_STATE_WORKING, "Attacks"), task(pb.TASK_STATE_COMPLETED, report=REPORT)), page.run()
    assert page.press(rid).json()["state"] == "submitted" and page.press(rid).json()["task_id"] == TASK and len(server.sent) == 1
    assert page.look(rid)["step"] == "Attacks"
    assert page.look(rid)["grade"] == "C"
    server.down = True                                       # the answer is Radar's now
    assert page.look(rid)["headline"] == REPORT["headline"] and page.press(rid).json()["state"] == "completed"
    assert len(server.asked) == 2 and page.saved(rid) == ["sending", "submitted", "completed"]
    assert page.http.get("/upgrade").status_code == 200 and "handover" in {e["type"] for e in page.http.get(f"/api/agent/runs/{rid}/all").json()}


def test_the_page_gets_the_conversation_and_the_time(page, trust):
    rid = page.run()
    trust(task(pb.TASK_STATE_SUBMITTED), task(pb.TASK_STATE_WORKING, "Attacks", progress=PROGRESS), task(pb.TASK_STATE_WORKING, "Attacks", progress=PROGRESS),
          task(pb.TASK_STATE_COMPLETED, report=REPORT))
    from web import radar_agent

    def look():                                              # like `page.look`, but keeps what was said before
        at, *rest = radar_agent._polls.get(rid, (0.0,))
        if rest:
            radar_agent._polls[rid] = (at - 60, *rest)
        return page.http.get(f"/api/agent/runs/{rid}/handover").json()
    first = page.press(rid).json()
    assert [t["call"] for t in first["talk"]] == ["Agent card", "SendMessage"] and "Trust red team" in first["talk"][0]["answered"] and first["elapsed"] >= 0
    look()
    again = look()
    assert again["talk"][-1]["times"] == 2 and again["talk"][-1]["answered"] == "Working. Step: Attacks." and again["elapsed"] >= 0
    done = look()
    assert done["seconds"] == 14.2 and done["talk"][-1]["answered"] == "Done. The report came with grade C." and "elapsed" not in done
    assert look() == done                                    # saved with the run


def test_two_tabs_at_the_same_moment_send_once(page, trust):
    from concurrent.futures import ThreadPoolExecutor
    server, rid = trust(task(pb.TASK_STATE_SUBMITTED)), page.run()
    with ThreadPoolExecutor(6) as pool:
        states = {r.json()["state"] for r in pool.map(lambda _: page.press(rid), range(6))}
    assert states == {"submitted"} and len(server.sent) == 1


def test_a_failed_send_can_be_tried_again_with_the_same_message(page, trust):
    server, rid = trust(task(pb.TASK_STATE_SUBMITTED)), page.run()
    server.down = True
    first = page.press(rid).json()
    assert first["state"] == "failed" and "did not answer" in first["reason"] and "message_id" not in first
    assert page.look(rid)["state"] == "failed"
    server.down = False
    assert page.press(rid).json()["state"] == "submitted"
    from radar.agent import runs
    ids = {e["payload"].get("message_id") for e in runs.events(page.conn, rid) if e["type"] == "handover"} - {None}
    assert ids == {server.sent[0].message.message_id}


def test_a_refused_handover_can_be_tried_again_as_a_new_request(page, trust):
    server, rid = trust(task(pb.TASK_STATE_REJECTED, "The red team is busy."), task(pb.TASK_STATE_SUBMITTED)), page.run()
    assert page.press(rid).json()["reason"] == "The red team is busy." and page.press(rid).json()["state"] == "submitted"
    assert server.sent[0].message.message_id != server.sent[1].message.message_id


def test_a_quiet_trust_does_not_lose_the_task(page, trust):
    from web import radar_agent
    server, rid = trust(task(pb.TASK_STATE_SUBMITTED), task(pb.TASK_STATE_WORKING, "Report")), page.run()
    page.press(rid)
    server.down = True
    for _ in range(3):
        at, answer, failures = radar_agent._polls.get(rid, (0.0, None, 0))
        if answer:
            radar_agent._polls[rid] = (at - 60, answer, failures)
        last = page.http.get(f"/api/agent/runs/{rid}/handover").json()
    assert last["state"] == "submitted" and "not lost" in last["reason"]
    server.down = False
    assert page.look(rid)["step"] == "Report"


def test_the_link_ends_when_trust_deletes_the_report(page, trust):
    from web import radar_agent
    event = {"payload": {"state": "completed", "grade": "C", "report_url": REPORT["reportUrl"]}, "at": 0.0}
    assert radar_agent._shown(event, 6 * 86400)["report_url"] and radar_agent._shown(event, 8 * 86400) == {"state": "completed", "grade": "C", "report_url": ""}
    dead = radar_agent._shown({"payload": {"state": "sending", "message_id": "m"}, "at": 0.0}, 100)
    assert dead["state"] == "failed" and "Try again" in dead["reason"]
