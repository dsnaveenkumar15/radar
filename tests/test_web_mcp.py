import pytest

pytest.importorskip("mcp")

from fastapi.testclient import TestClient  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402

from tests.webutil import make_settings  # noqa: E402
from web import mcp as web_mcp  # noqa: E402
from web.app import create_app  # noqa: E402

HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json", "mcp-protocol-version": "2025-06-18"}
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}


def fake(name):
    server = MCPServer(name)

    @server.tool()
    def ping() -> str:
        return name
    return server


@pytest.fixture
def client(tmp_path, monkeypatch):
    settings = make_settings(tmp_path, mcp_enabled=True)
    planets = settings.enabled_planets[:2]
    monkeypatch.setattr(web_mcp, "_servers", lambda app, s: {p: fake(p) for p in planets})
    app = create_app(settings)
    app.state.mcp_servers = lambda: {p: fake(p) for p in planets}
    with TestClient(app, base_url=f"http://{planets[0]}.localhost") as c:
        c.planets = planets
        yield c


def test_each_host_answers_with_its_own_server(client):
    for planet in client.planets:
        r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "ping", "arguments": {}}},
                        headers={**HEADERS, "host": f"{planet}.localhost"}, follow_redirects=False)
        assert r.status_code == 200, r.text
        assert r.json()["result"]["content"][0]["text"] == planet


def test_a_foreign_origin_a_large_body_an_unknown_host_and_get_are_refused(client):
    assert client.post("/mcp", json=LIST, headers={**HEADERS, "origin": "https://evil.example"}).status_code == 403
    assert client.post("/mcp", content=b" " * (web_mcp.MAX_BODY + 1), headers=HEADERS).status_code == 413
    assert client.post("/mcp", json=LIST, headers={**HEADERS, "host": "evil.example"}).status_code == 404
    assert client.get("/mcp", headers=HEADERS).status_code == 405


def test_a_flood_gets_429_with_a_wait(client):
    replies = [client.post("/mcp", json=LIST, headers=HEADERS) for _ in range(25)]
    assert replies[0].status_code == 200 and replies[-1].status_code == 429
    assert int(replies[-1].headers["retry-after"]) >= 1


def test_the_same_app_can_start_twice(client):
    with TestClient(client.app, base_url=f"http://{client.planets[0]}.localhost") as again:
        assert again.post("/mcp", json=LIST, headers=HEADERS).status_code == 200


def test_off_by_default(tmp_path):
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings), base_url=f"http://{settings.enabled_planets[0]}.localhost") as c:
        assert c.post("/mcp", json=LIST, headers=HEADERS).status_code == 404
