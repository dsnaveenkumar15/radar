# tests/test_radar_home.py
"""The first page (the libraries Radar follows) and the page of one library."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.publish import publish
from radar.publishing import build_files
from tests.test_radar_site import EVIL, NOW, REGISTRY, cluster, digest
from tests.webutil import make_settings
from web import radar_board
from web.app import create_app

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


def diff(start, end, *names, count=None):
    names = [{"symbol": n, "detail": f"removed from the public API of {end}"} for n in names]
    return {"from": start, "to": end, "breaking": names, "deprecations": [], "counts": {"breaking": len(names), "changes": count or len(names)}}


def advisory(n, severity, *versions):
    return {"id": f"GHSA-{n}", "severity": severity, "summary": f"problem {n}", "affected_versions": list(versions)}


VERSIONS = [f"1.{n}.0" for n in range(9)]
UP = {"generated_at": NOW, "packages": {
    "pypi:mcp": {"versions": VERSIONS, "latest_stable": "1.8.0", "diffs": [
        diff("1.0.0", "1.1.0", "mcp.old"), diff("1.4.0", "1.5.0", "mcp.client.Foo", "mcp.Bar"), diff("1.7.0", "1.8.0", "mcp.Baz")],
        "advisories": [advisory(1, "low", "1.0.0", "1.3.0"), advisory(2, "high", "1.3.0")],
        "migrations": [{"from": "1.7.0", "to": "1.8.0", "before": "Baz()", "after": "Qux()"}]},
    "npm:@modelcontextprotocol/sdk": {"versions": ["2.0.0", "2.0.1"], "latest_stable": "2.0.1", "diffs": [diff("2.0.0", "2.0.1")],
                                      "advisories": [advisory(3, "medium", "2.0.0")]},
    "pypi:ollama": {"versions": ["0.6.0", "0.6.3"], "latest_stable": "0.6.3", "diffs": [diff("0.6.0", "0.6.3")], "advisories": []},
    "pypi:nodata": {"versions": [], "latest_stable": None, "diffs": [], "advisories": []}}}


def site(tmp_path, clusters=None, upgrade=UP, date="2026-10-02"):
    settings = make_settings(tmp_path)
    files = build_files({}, digest(date, clusters if clusters is not None else [cluster("c1", "breaking"), cluster("c2", "notable")]),
                        [], REGISTRY, NOW)
    if upgrade is not None:
        files["upgrade.json"] = json.dumps(upgrade).encode()
    publish(settings.data_root, "radar", "digests", files, {})
    return TestClient(create_app(settings), base_url="http://radar.localhost")


def strips(html, bay):
    part = html[html.index(f'id="bay-{bay}"'):]
    return re.findall(r'<article class="strip (\w+)" data-key="([^"]+)"', part[:part.index("</section>")])


def test_the_first_page_sorts_the_libraries_into_two_groups(tmp_path):
    html = site(tmp_path).get("/").text
    assert strips(html, "work") == [("break", "pypi:mcp"), ("alert", "npm:@modelcontextprotocol/sdk")]
    assert strips(html, "clear") == [("clear", "pypi:ollama")]
    assert 'id="scope"' in html and 'src="/static/radar-home.js' in html and 'href="/upgrade"' in html
    assert "3 breaking" in html and "2 security" in html and "Nothing breaks" in html        # mcp 1.3.0, five releases behind
    assert "nodata" not in html                                                               # never a claim without data


def test_the_first_page_names_the_digest_of_the_day(tmp_path):
    html = site(tmp_path).get("/").text
    assert "Updates for 2 October:" in html and 'href="/c/2026-10-02/c1"' in html and 'href="/digest"' in html


def test_without_library_data_the_first_page_explains_radar_and_claims_nothing(tmp_path):
    html = site(tmp_path, upgrade=None).get("/").text
    assert 'class="steps"' in html and "No library data yet" in html and 'id="board"' not in html and "radar-home.js" not in html


def test_the_first_page_survives_odd_published_data(tmp_path):
    for n, odd in enumerate(({"packages": {"pypi:x": 7, "odd": {}, "pypi:y": {"versions": ["1"], "latest_stable": "2"}}}, {"packages": []}, [])):
        assert site(tmp_path / str(n), upgrade=odd).get("/").status_code == 200


def test_numbers_are_worked_out_for_every_version():
    lib = radar_board.library("pypi:mcp", UP["packages"]["pypi:mcp"], REGISTRY)
    row = radar_board.strip(lib)
    assert row["versions"] == VERSIONS and row["changes"] == [4, 3, 3, 3, 3, 1, 1, 1, 0]
    assert row["advisories"] == [1, 0, 0, 2, 0, 0, 0, 0, 0] and row["worst"][3] == "problem 2"        # the worst one first
    assert [e["name"] for e in row["examples"]][0] == "Baz" and len(row["examples"]) == radar_board.EXAMPLES
    latest = radar_board.state(row, 8)
    assert latest["current"] and latest["kind"] == "clear" and latest["examples"] == []


def test_versions_before_the_first_comparison_are_not_offered():
    pkg = {"versions": ["0.1", "0.2", "1.0", "1.1"], "latest_stable": "1.1", "diffs": [diff("1.0", "1.1", "a.b")]}
    lib = radar_board.library("pypi:x", pkg, REGISTRY)
    assert radar_board.strip(lib)["versions"] == ["1.0", "1.1"]
    c = radar_board.compare(lib, "0.1", None)
    assert (c["from"], c["exact"], c["asked"], c["total"]) == ("1.0", False, "0.1", 1)                # and it says so


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_browser_says_the_same_as_the_server_for_every_version():
    rows = [radar_board.strip(lib) for lib in radar_board.libraries(UP, REGISTRY)]
    script = ("const m = require('./web/static/radar-home.js'), rows = " + json.dumps(rows) + ";"
              "console.log(JSON.stringify([rows.map(r => r.versions.map((v, i) => { const s = m.verdict(r, i); return [s.kind, s.text, s.security, s.examples.length]; })),"
              " [0, 1, 5, 400, 5000].map(n => { const p = m.spot(n, 90); return Math.round(p.left - 50); })]))")
    said, reach = json.loads(subprocess.run([NODE, "-"], input=script, cwd=ROOT, capture_output=True, text=True, check=True).stdout)
    for row, js in zip(rows, said):
        for i, (kind, text, security, examples) in enumerate(js):
            s = radar_board.state(row, i)
            assert (kind, examples) == (s["kind"], len(s["examples"]))
            assert text == (f"{s['changes']} breaking" if s["changes"] else "" if s["advisories"] else "Up to date" if s["current"] else "Nothing breaks")
            assert security == (f"{s['advisories']} security" if s["advisories"] else "")
    assert reach == sorted(reach, reverse=True) and reach[-1] > 0 and reach[0] < 50                    # more changes: closer to the centre


def test_the_library_page_lists_every_change_between_two_versions(tmp_path):
    c = site(tmp_path)
    html = c.get("/library/pypi/mcp", params={"from": "1.4.0", "to": "1.8.0"}).text
    assert "3 breaking changes from 1.4.0 to 1.8.0" in html and "Foo" in html and "Baz()" in html and "Qux()" in html
    assert html.index("1.8.0 <span>") < html.index("1.5.0 <span>") and "removed from the public API of 1.1.0" not in html
    found = c.get("/library/pypi/mcp", params={"from": "1.0.0", "q": "FOO"}).text
    assert '1 name with "FOO"' in found and "Baz()" not in found
    assert "problem 2" in c.get("/library/pypi/mcp?from=1.3.0").text and "Security problems" not in html


def test_the_library_page_reads_scoped_names_and_refuses_unknown_ones(tmp_path):
    c = site(tmp_path)
    assert c.get("/library/npm/@modelcontextprotocol/sdk").status_code == 200
    for path in ("/library/pypi/nope", "/library/pypi/nodata", "/library/gem/mcp", "/library/pypi/..%2F..%2Fetc"):
        assert c.get(path).status_code == 404
    assert TestClient(c.app, base_url="http://trust.localhost").get("/library/pypi/mcp").status_code == 404


def test_what_the_visitor_types_is_escaped_on_the_library_page(tmp_path):
    html = site(tmp_path).get("/library/pypi/mcp", params={"from": EVIL, "to": EVIL, "q": EVIL}).text
    assert EVIL not in html and "&lt;script&gt;" in html
    bad = {"packages": {"pypi:mcp": {**UP["packages"]["pypi:mcp"], "diffs": [diff("1.7.0", "1.8.0", EVIL)]}}}
    c = site(tmp_path / "bad", upgrade=bad)
    assert EVIL not in c.get("/").text and EVIL not in c.get("/library/pypi/mcp").text


def test_the_calendar_puts_each_digest_on_its_weekday():
    weeks = radar_board.calendar([{"date": "2026-10-02", "clusters": 4, "breaking": 1}, {"date": "2026-10-05"}, {"date": "odd"}])
    assert [w["label"] for w in weeks] == ["5 Oct", "28 Sep"]
    assert [bool(d) for d in weeks[1]["days"]] == [False] * 4 + [True, False, False] and weeks[1]["days"][4]["breaking"] == 1


def test_an_empty_digest_says_that_nothing_was_important(tmp_path):
    html = site(tmp_path, clusters=[]).get("/digest").text
    assert "Nothing important that day." in html and "Updates for 2 October" in html


def test_dated_digest_pages_show_the_same_layout(tmp_path):
    html = site(tmp_path).get("/digests/2026-10-02").text
    assert 'id="c1"' in html and "Updates for 2 October" in html and 'id="board"' not in html
