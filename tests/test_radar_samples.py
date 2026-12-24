# tests/test_radar_samples.py
"""The one-click samples: they fill the right fields, and what they promise is true wherever code decides the result."""
import html as html_lib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from radar.agent import inputs
from radar.ask import route
from radar.config import load_entities, load_sources
from tests.webutil import make_settings
from web import radar_samples
from web.app import create_app

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
TRACKED = {s.package for s in load_sources() if s.package}
BUTTON = re.compile(r"<button type=\"button\" aria-pressed=\"false\" data-fill='([^']*)' data-expect=\"([^\"]*)\">([^<]+)</button>")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def client(tmp_path):
    return TestClient(create_app(make_settings(tmp_path)), base_url="http://radar.localhost")


@pytest.mark.parametrize("path,samples", [("/upgrade", radar_samples.QUICK), ("/upgrade?mode=deep", radar_samples.DEEP), ("/ask", radar_samples.ASK)])
def test_each_page_offers_its_samples_and_every_field_they_fill_exists(tmp_path, path, samples):
    page = client(tmp_path).get(path).text
    shown = BUTTON.findall(page)
    assert [(json.loads(f), html_lib.unescape(e), label) for f, e, label in shown] == [(s["fill"], s["expect"], s["label"]) for s in samples]
    assert 'class="samples-note" role="status"' in page and 'src="/static/radar-samples.js"' in page
    assert all(f'id="{field}"' in page for s in samples for field in s["fill"])


def test_the_up_to_date_sample_follows_radars_own_latest_versions():
    before = json.dumps(radar_samples.QUICK)
    filled = radar_samples.quick({"pypi:anthropic": {"latest_stable": "9.8.7"}, "pypi:openai": {"latest_stable": None}, "pypi:mcp": "bad"})
    deps = {s["label"]: s["fill"]["deps"] for s in filled}
    assert "anthropic==9.8.7\n" in deps["Up to date"] and "openai==3.71.0\n" in deps["Up to date"] and "mcp==2.3.0" in deps["Up to date"]
    assert [s for s in filled if s["label"] != "Up to date"] == [s for s in radar_samples.QUICK if s["label"] != "Up to date"]
    assert json.dumps(radar_samples.QUICK) == before


def test_the_home_search_box_offers_the_same_questions():
    template = (ROOT / "web/templates/radar_home.html").read_text(encoding="utf-8")
    assert 'id="home-q"' in template and "radar_samples.html" in template and "radar-samples.js" in template
    assert [s["fill"] for s in radar_samples.HOME] == [{"home-q": s["fill"]["ask-q"]} for s in radar_samples.ASK]


@needs_node
@pytest.mark.parametrize("sample,read,tracked", list(zip(radar_samples.QUICK, (8, 4, 5, 3, 4), (7, 3, 5, 0, 3))), ids=lambda v: v["label"] if isinstance(v, dict) else None)
def test_the_numbers_a_quick_sample_promises_are_what_the_page_reads(sample, read, tracked):
    script = f"const m = require('./web/static/radar-upgrade.js'); console.log(JSON.stringify(m.parseDeps({json.dumps(sample['fill']['deps'])})));"
    out = json.loads(subprocess.run([NODE, "-"], input=script, cwd=ROOT, capture_output=True, text=True, check=True).stdout)
    names = [f"{d['ecosystem']}:{d['name']}" for d in out["deps"]]
    assert (len(names), out["skipped"], len(TRACKED & set(names))) == (read, 0, tracked)
    said = [int(n) for n in re.findall(r"\b\d+\b", sample["expect"])]
    assert said == ([read, tracked] if 0 < tracked < read else [read])


def test_the_questions_take_the_route_they_promise():
    routes = [route(s["fill"]["ask-q"], load_sources(), load_entities()) for s in radar_samples.ASK]
    assert [r and r["intent"] for r in routes] == ["breaking", "advisories", None, None]
    golden = {json.loads(line)["question"]: json.loads(line)["id"] for line in (ROOT / "evals/ask/golden.jsonl").read_text(encoding="utf-8").splitlines()}
    recorded = (ROOT / "evals/ask/recorded/answers-deepseek-deepseek-v4.1-flash-full.jsonl").read_text(encoding="utf-8").splitlines()
    results = {r["id"]: r["result"] for r in map(json.loads, recorded)}
    assert [results[golden[s["fill"]["ask-q"]]] for s in radar_samples.ASK] == ["structured", "structured", "retrieval", "none"]


def test_every_repository_sample_is_an_address_the_agent_accepts():
    for s in radar_samples.DEEP:
        if s["fill"]["repo-url"]:
            assert inputs.parse_repo_url(s["fill"]["repo-url"]) and s["fill"]["paste-text"] == ""


def test_the_pasted_sample_calls_no_model():
    from radar.agent.graph import run_graph
    from tests.test_radar_agent_graph import ctx
    fill, events = radar_samples.DEEP[-1]["fill"], []
    api = {"packages": {"pypi:anthropic": {"versions": ["1.12.1", "2.0.0"], "latest": "2.0.0", "latest_symbols": [], "steps": [
        {"from": "1.12.1", "to": "2.0.0", "breaking": [{"symbol": "anthropic.old", "change": "removed", "detail": "removed"}], "deprecations": []}]}}}
    c = ctx({}, events)                                   # no scripted model: a model call would fail the run
    c.api_changes, c.load_input = api, lambda: inputs.from_paste(fill["paste-name"], fill["paste-text"])
    run_graph(c, "paste")
    assert c.gateway.failures == 0 and "plan" not in [p["name"] for t, p in events if t == "node"]
    assert any("anthropic: 1.12.1 -> 2.0.0" in p["text"] and "1 changes" in p["text"] for t, p in events if t == "info")


HARNESS = """
const cls = () => ({ listeners: {}, addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }, dispatchEvent(e) { (this.listeners[e.type] || []).forEach(f => f(e)); } });
const details = { open: false, contains: (n) => n === fields["paste-text"] };
const go = { textContent: " Run ", disabled: %(disabled)s };
const form = { ...cls(), querySelector: () => go };
const fields = {}; for (const id of ["repo-url", "paste-text"]) fields[id] = { ...cls(), value: "typed", form, closest: () => id === "repo-url" ? null : details };
const out = { cleared: false, replaceChildren() { this.cleared = true; } };
const button = (fill, expect) => ({ ...cls(), dataset: { fill: JSON.stringify(fill), expect }, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } });
const a = button({ "repo-url": "https://github.com/o/r", "paste-text": "" }, "Repo."), b = button({ "repo-url": "", "paste-text": "x==1" }, "Paste.");
const note = { textContent: "" };
const box = { dataset: { clears: "out" }, querySelector: () => note, querySelectorAll: () => [a, b] };
global.document = { querySelectorAll: () => [box], getElementById: (id) => id === "out" ? out : fields[id] ?? null };
global.Event = class { constructor(type) { this.type = type; } };
let sent = 0; form.addEventListener("submit", () => { sent++; });
require("./web/static/radar-samples.js");
const click = (x) => x.dispatchEvent({ type: "click" }), state = () => [fields["repo-url"].value, fields["paste-text"].value, details.open, note.textContent, a.attrs["aria-pressed"], b.attrs["aria-pressed"]];
const seen = []; click(b); seen.push(state()); click(a); seen.push(state()); form.dispatchEvent({ type: "input" }); seen.push(state());
console.log(JSON.stringify({ seen, sent, cleared: out.cleared }));
"""


def click_through(disabled):
    code = HARNESS % {"disabled": json.dumps(disabled)}
    return json.loads(subprocess.run([NODE, "-"], input=code, cwd=ROOT, capture_output=True, text=True, check=True).stdout)


@needs_node
def test_a_click_fills_every_field_says_what_to_expect_and_never_submits():
    out = click_through(False)
    assert out["seen"] == [["", "x==1", True, 'Paste. Now press "Run".', "false", "true"],
                           ["https://github.com/o/r", "", False, 'Repo. Now press "Run".', "true", "false"],
                           ["https://github.com/o/r", "", False, "", "false", "false"]]          # edited by hand: no stale promise
    assert out["sent"] == 0 and out["cleared"]


@needs_node
def test_a_sample_does_not_point_at_a_switched_off_button():
    assert click_through(True)["seen"][0][3] == "Paste. Live runs are paused now."


def test_recorded_runs_say_what_they_are(tmp_path):
    from core.db import connect
    from radar.agent import runs
    c = client(tmp_path)
    conn = connect(c.app.state.settings.db_path)
    runs.ensure_schema(conn)
    rid = runs.create_run(conn, {"repo_url": "https://github.com/o/r"}, "repo", "x", 1_790_000_000.0, showcase=True)
    runs.add_usage(conn, rid, 0.0045, 100)
    runs.finish(conn, rid, "done", {}, None, 1_790_000_100.0)
    page = c.get("/upgrade?mode=deep").text
    assert f'href="/agent/runs/{rid}">Play the run on o/r</a>' in page and "recorded 2026-09-21 · cost $0.0045" in page


def test_the_mcp_note_shows_the_address_and_the_real_tool_names_only_when_switched_on(tmp_path, monkeypatch):
    from radar.mcp_server import TOOL_NAMES
    monkeypatch.delenv("MCP_ENABLED", raising=False)
    assert 'id="mcp"' not in client(tmp_path).get("/sources").text
    monkeypatch.setenv("MCP_ENABLED", "1")
    page = client(tmp_path).get("/sources").text
    section = page[page.index('id="mcp"'):]
    assert 'value="http://radar.localhost/mcp"' in section and 'data-copy="mcp-url"' in section
    assert tuple(re.findall(r'<li><span class="mono">(\w+)</span>', section)) == TOOL_NAMES
