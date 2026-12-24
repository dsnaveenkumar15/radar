# tests/test_radar_agent_mcp.py
"""The upgrade agent as an MCP client, and the check of its tool list by a (fake) Trust server over real HTTP."""
import asyncio
import threading
import time
from types import SimpleNamespace

import pytest
import uvicorn
from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel

from radar.agent import mcp_client
from radar.agent.graph import run_graph
from radar.mcp_server import TOOL_NAMES, build_server
from tests.agent_fakes import ScriptedModel, ai
from tests.test_radar_agent_graph import API, UP, call, ctx

SERVER = build_server(SimpleNamespace(api_changes=lambda: API, upgrade=lambda: UP))
PLAN = [ai(tool_calls=[call("SubmitPlan", {"order": [{"id": "c1", "reason": "r"}]})])]
DISMISS = ai(tool_calls=[call("SubmitVerdict", {"verdict": "dismissed", "explanation": "unused", "evidence": []}, "v")])


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(mcp_client, "_checked", {})


class Reply(BaseModel):
    tools_checked: int
    findings: list[dict]


@pytest.fixture
def trust():
    """A fake Trust: `trust.findings` and `trust.skip` shape its next answer, `trust.seen` holds the lists it got."""
    state = SimpleNamespace(findings=[], skip=0, seen=[])
    server = MCPServer("trust", log_level=None)

    @server.tool()
    def check_tools(tools: list[dict]) -> Reply:
        """Check a tool list."""
        state.seen.append(tools)
        return Reply(tools_checked=len(tools) - state.skip, findings=state.findings)

    app = server.streamable_http_app(stateless_http=True, json_response=True)
    web = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=web.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not web.started and time.monotonic() < deadline:
        time.sleep(0.02)
    state.url = f"http://127.0.0.1:{web.servers[0].sockets[0].getsockname()[1]}/mcp"
    yield state
    web.should_exit = True
    thread.join(10)


def finding(severity):
    return {"tool": "api_changes", "rule": "r1", "severity": severity, "quote": "q"}


def connect(url="", server=SERVER):
    said = []
    return mcp_client.connect(server, url, said.append), " ".join(said)


def test_the_model_gets_radars_own_tool_names_and_schemas_with_a_prefix():
    tools, said = connect()
    assert tools.names == {"radar_api_changes", "radar_migration_notes"} and "MCP server" in said and "Trust" not in said
    schema = next(s for s in tools.schemas if s["function"]["name"] == "radar_api_changes")
    assert schema["type"] == "function" and schema["function"]["parameters"]["required"] == ["package", "from_version"]


def test_the_schemas_are_accepted_by_the_model_library():
    from langchain_core.utils.function_calling import convert_to_openai_tool
    for schema in connect()[0].schemas:
        assert convert_to_openai_tool(schema)["function"]["name"].startswith("radar_")


def test_a_call_returns_the_recorded_change_and_errors_come_back_as_text():
    tools, _ = connect()
    assert "x.old" in tools.call("radar_api_changes", {"package": "pypi:x", "from_version": "1.0.0", "symbol": "x.old"})
    assert tools.call("radar_api_changes", {"package": "nope", "from_version": "1"}).startswith("error: ")
    assert tools.call("radar_migration_notes", {}).startswith("error: ")


def test_a_slow_server_costs_one_turn_not_the_run(monkeypatch):
    slow = MCPServer("slow", log_level=None)

    @slow.tool()
    async def api_changes() -> str:
        """Slow."""
        await asyncio.sleep(30)

    tools, _ = connect(server=slow)
    monkeypatch.setattr(mcp_client, "TIMEOUT_S", 0.2)
    started = time.monotonic()
    assert "did not answer" in tools.call("radar_api_changes", {}) and time.monotonic() - started < 5


def test_a_server_that_cannot_list_its_tools_leaves_the_agent_without_them(monkeypatch):
    monkeypatch.setattr(mcp_client, "TIMEOUT_S", 0)
    tools, said = connect()
    assert tools.schemas == [] and "did not answer" in said


def test_trust_gets_the_whole_list_once_per_process(trust):
    for _ in range(2):
        tools, said = connect(trust.url)
        assert tools.schemas and "Tool list checked by Trust: 0 findings." in said
    assert len(trust.seen) == 1 and [t["name"] for t in trust.seen[0]] == list(TOOL_NAMES)
    assert set(trust.seen[0][0]) == {"name", "description", "inputSchema"}


def test_a_minor_finding_is_shown_and_a_critical_one_turns_the_tools_off(trust):
    trust.findings = [finding("medium")]
    tools, said = connect(trust.url)
    assert tools.schemas and "Tool list checked by Trust: 1 finding." in said
    mcp_client._checked.clear()
    trust.findings = [finding("low"), finding("critical")]
    for _ in range(2):                                    # and they stay off for this process
        tools, said = connect(trust.url)
        assert tools.schemas == [] and tools.names == set() and "2 findings" in said and "MCP tools are off" in said
    assert len(trust.seen) == 2


@pytest.mark.parametrize("break_it", [lambda t: setattr(t, "url", "http://127.0.0.1:9/mcp"), lambda t: setattr(t, "skip", 1),
                                      lambda t: setattr(t, "findings", [{"tool": "x"}])])
def test_without_a_proper_answer_the_run_continues_and_says_so(trust, break_it):
    break_it(trust)
    tools, said = connect(trust.url)
    assert tools.schemas and "was not checked" in said and "findings" not in said and mcp_client._checked == {}


def run(first, trust_url=""):
    events = []
    fast = ScriptedModel([first, DISMISS])
    c = ctx({}, events)
    c.trust_mcp_url = trust_url
    models = {"f": fast, "s": ScriptedModel(list(PLAN))}
    c.gateway.factory = lambda name: models[name]
    state = run_graph(c, "mcp")
    assert state["findings"][0]["verdict"] == "dismissed"
    return events, fast


def test_a_run_shows_the_check_and_marks_the_call_made_over_mcp(trust):
    lookup = ai(tool_calls=[call("radar_api_changes", {"package": "pypi:x", "from_version": "1.0.0"}, "a"),
                            call("ReadLines", {"path": "app/main.py", "start": 1, "end": 2}, "b")])
    events, fast = run(lookup, trust.url)
    texts = [p["text"] for t, p in events if t == "info"]
    assert "MCP server" in texts[0] and texts[1] == "Tool list checked by Trust: 0 findings."
    over_mcp, local = [p for t, p in events if t == "tool"]
    assert over_mcp["via"] == "mcp" and "x.old" in over_mcp["result"] and "via" not in local
    assert "Package pypi:x, version in use 1.0.0" in fast.calls[0][1].content      # what the model needs to make the call


def test_with_a_critical_finding_the_run_still_finishes_with_the_local_tools(trust):
    trust.findings = [finding("critical")]
    events, fast = run(ai(tool_calls=[call("radar_api_changes", {"package": "pypi:x", "from_version": "1.0.0"})]), trust.url)
    assert [t.__name__ for t in fast.tools] == ["ReadLines", "FindUsages", "SubmitVerdict"]
    assert "unknown tool" in next(p["result"] for t, p in events if t == "tool")
