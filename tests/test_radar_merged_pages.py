"""Radar's menu has four entries; the pages behind the old tabs are reached from them."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_radar_site import client, cluster, digest, publish_digests, settings  # noqa: F401
from web.radar_nav import nav


def main_links(html: str) -> list[tuple[str, str, bool]]:
    block = re.search(r'<nav class="subnav" aria-label="Radar">(.*?)</nav>', html, re.S).group(1)
    return [(m.group(1), m.group(3), "aria-current" in m.group(2))
            for m in re.finditer(r'<a href="([^"]+)"([^>]*)>([^<]+)</a>', block)]


def switch_links(html: str) -> list[tuple[str, str, bool]]:
    found = re.search(r'<nav class="switch" aria-label="([^"]+)">(.*?)</nav>', html, re.S)
    if not found:
        return []
    return [(m.group(1), m.group(3), "aria-current" in m.group(2))
            for m in re.finditer(r'<a href="([^"]+)"([^>]*)>([^<]+)</a>', found.group(2))]

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def published(settings):
    publish_digests(settings.data_root, digest("2026-10-02", [cluster("c1", "breaking")]))
    return settings


def test_the_menu_has_four_entries():
    assert [(href, label) for href, label, _ in nav("/", None)["main"]] == [
        ("/", "Digest"), ("/upgrade", "Upgrade check"), ("/ask", "Ask"), ("/sources", "Sources")]


@pytest.mark.parametrize("path, entry", [
    ("/", "Digest"), ("/archive", "Digest"), ("/trends", "Digest"), ("/trends/2026-W39", "Digest"),
    ("/digests/2026-10-02", "Digest"), ("/c/2026-10-02/c1", "Digest"),
    ("/upgrade", "Upgrade check"), ("/agent/runs/0123456789abcdef", "Upgrade check"),
    ("/ask", "Ask"), ("/sources", "Sources"),
])
def test_exactly_one_menu_entry_is_current(path, entry):
    current = [label for _, label, here in nav(path, None)["main"] if here]
    assert current == [entry]


def test_a_path_that_only_starts_like_an_entry_is_not_current():
    assert [label for _, label, here in nav("/askew", None)["main"] if here] == []


def test_the_digest_area_has_a_latest_past_trends_switch():
    sub = nav("/archive", None)["sub"]
    assert sub["label"] == "Digest views"
    assert [(href, label, here) for href, label, here in sub["links"]] == [
        ("/", "Latest", False), ("/archive", "Past digests", True), ("/trends", "Trends", False)]
    assert [here for _, _, here in nav("/", None)["sub"]["links"]] == [True, False, False]
    assert [here for _, _, here in nav("/trends/2026-W39", None)["sub"]["links"]] == [False, False, True]


def test_a_single_digest_or_cluster_is_under_past_digests():
    assert [here for _, _, here in nav("/digests/2026-10-02", None)["sub"]["links"]] == [False, True, False]
    assert [here for _, _, here in nav("/c/2026-10-02/c1", None)["sub"]["links"]] == [False, True, False]


def test_the_upgrade_check_switches_between_quick_and_deep():
    quick, deep = nav("/upgrade", "quick")["sub"], nav("/upgrade", "deep")["sub"]
    assert quick["label"] == "Upgrade check mode"
    assert quick["links"] == [("/upgrade", "Quick check", True), ("/upgrade?mode=deep", "Scan my repo", False)]
    assert deep["links"] == [("/upgrade", "Quick check", False), ("/upgrade?mode=deep", "Scan my repo", True)]


def test_ask_and_sources_have_no_switch():
    assert nav("/ask", None)["sub"] is None and nav("/sources", None)["sub"] is None


def test_pages_render_the_four_entry_menu_with_the_right_one_current(published):
    c = client(published)
    for path, entry in [("/", "Digest"), ("/archive", "Digest"), ("/trends", "Digest"), ("/upgrade", "Upgrade check"),
                        ("/ask", "Ask"), ("/sources", "Sources")]:
        html = c.get(path).text
        links = main_links(html)
        assert [label for _, label, _ in links] == ["Digest", "Upgrade check", "Ask", "Sources"], path
        assert [label for _, label, here in links if here] == [entry], path
        for old in ("Archive<", "Trends<", ">Agent<", ">RSS<", "Check dependencies"):
            assert old not in re.search(r'<nav class="subnav".*?</nav>', html, re.S).group(0), (path, old)


def test_digest_pages_carry_the_latest_past_trends_switch(published):
    c = client(published)
    for path, here in [("/", "Latest"), ("/archive", "Past digests"), ("/trends", "Trends")]:
        links = switch_links(c.get(path).text)
        assert [label for _, label, _ in links] == ["Latest", "Past digests", "Trends"], path
        assert [label for _, label, current in links if current] == [here], path


def test_old_agent_address_goes_to_the_deep_mode_of_the_upgrade_check(published):
    r = client(published).get("/agent", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/upgrade?mode=deep"


def test_the_quick_mode_has_the_paste_form_and_no_agent_form(published):
    html = client(published).get("/upgrade").text
    assert 'id="upgrade-form"' in html and 'id="agent-form"' not in html
    assert 'src="/static/radar-upgrade.js' in html and "radar-agent.js" not in html
    assert [(l, c) for _, l, c in switch_links(html)] == [("Quick check", True), ("Scan my repo", False)]


def test_the_deep_mode_has_the_agent_form_and_recorded_runs(published):
    html = client(published).get("/upgrade?mode=deep").text
    assert 'id="agent-form"' in html and 'id="upgrade-form"' not in html
    assert "radar-agent.js" in html and "radar-upgrade.js" not in html
    assert [(l, c) for _, l, c in switch_links(html)] == [("Quick check", False), ("Scan my repo", True)]


@pytest.mark.parametrize("mode", ["", "nope", "DEEP", "deep%00", "quick"])
def test_an_unknown_mode_shows_the_quick_check(published, mode):
    html = client(published).get(f"/upgrade?mode={mode}").text
    assert 'id="upgrade-form"' in html and 'id="agent-form"' not in html


def test_the_agent_run_page_keeps_working_under_the_upgrade_check_entry(published):
    from core.db import connect
    from radar.agent import runs
    c = client(published)
    conn = connect(published.db_path)
    runs.ensure_schema(conn)
    rid = runs.create_run(conn, {"repo_url": "https://github.com/o/r"}, "repo", "x", 1.0)
    html = c.get(f"/agent/runs/{rid}").text
    assert [label for _, label, here in main_links(html) if here] == ["Upgrade check"]


def test_old_feed_address_goes_to_the_subscribe_box_on_sources(published):
    r = client(published).get("/feed", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/sources#subscribe"
    assert client(published).get("/feed.xml").status_code == 200


def test_sources_has_the_subscribe_box_even_without_source_data(published):
    html = client(published).get("/sources").text
    assert 'id="subscribe"' in html and 'id="feed-url"' in html and "radar.localhost/feed.xml" in html
    assert 'data-copy="feed-url"' in html and 'src="/static/radar-feed.js' in html
    assert 'href="/feed.xml"' in html and "last 14 digests" in html


def test_the_home_page_has_a_search_box_that_opens_ask(published):
    html = client(published).get("/").text
    form = re.search(r'<form[^>]*action="/ask"[^>]*>(.*?)</form>', html, re.S)
    assert form and 'method="get"' in form.group(0) and 'name="q"' in form.group(1) and "maxlength=\"300\"" in form.group(1)


def test_ask_fills_the_question_from_the_search_box_and_escapes_it(published):
    c = client(published)
    html = c.get("/ask?q=what broke in mcp").text
    assert 'value="what broke in mcp"' in html
    evil = c.get("/ask", params={"q": '"><script>alert(1)</script>'}).text
    assert "<script>alert(1)</script>" not in evil and "&lt;script&gt;" in evil


def test_ask_cuts_a_long_question_from_the_address(published):
    html = client(published).get("/ask", params={"q": "x" * 5000}).text
    assert 'value="' + "x" * 300 + '"' in html and "x" * 301 not in html


def test_the_sources_page_title_is_just_the_title(published):
    html = client(published).get("/sources").text
    assert re.search(r"<title>Sources · Radar</title>", html)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_plan_chip_does_not_repeat_the_candidate_id():
    script = ("const m = require('./web/static/radar-agent.js');"
              "console.log(JSON.stringify(["
              "m.planLabel('c1', 'C1 · removal breaks the import'),"
              "m.planLabel('c1', 'c1: removal breaks the import'),"
              "m.planLabel('c1', 'C1 - removal breaks the import'),"
              "m.planLabel('c1', 'removal breaks the import'),"
              "m.planLabel('c1', 'c10 · other candidate'),"
              "m.planLabel('c1', 'c1'),"
              "m.planLabel('c1', ''),"
              "m.planLabel('c1', undefined)]))")
    out = subprocess.run([shutil.which("node"), "-e", script], cwd=ROOT, capture_output=True, encoding="utf-8", check=True).stdout
    assert json.loads(out) == ["c1 · removal breaks the import", "c1 · removal breaks the import",
                               "c1 · removal breaks the import", "c1 · removal breaks the import",
                               "c1 · c10 · other candidate", "c1", "c1", "c1"]
