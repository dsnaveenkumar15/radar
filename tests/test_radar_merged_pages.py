"""Radar's menu has five entries; the pages behind the old tabs are reached from them."""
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


def test_the_menu_has_five_entries():
    assert [(href, label) for href, label, _ in nav("/")["main"]] == [
        ("/", "Libraries"), ("/upgrade", "Check my code"), ("/digest", "Updates"), ("/ask", "Ask"), ("/sources", "Sources")]


@pytest.mark.parametrize("path, entry", [
    ("/", "Libraries"), ("/library/pypi/mcp", "Libraries"), ("/digest", "Updates"), ("/archive", "Updates"), ("/trends", "Updates"),
    ("/trends/2026-W39", "Updates"), ("/digests/2026-10-02", "Updates"), ("/c/2026-10-02/c1", "Updates"),
    ("/upgrade", "Check my code"), ("/agent/runs/0123456789abcdef", "Check my code"),
    ("/ask", "Ask"), ("/sources", "Sources"),
])
def test_exactly_one_menu_entry_is_current(path, entry):
    assert [label for _, label, here in nav(path)["main"] if here] == [entry]


def test_a_path_that_only_starts_like_an_entry_is_not_current():
    assert [label for _, label, here in nav("/askew")["main"] if here] == []


def test_only_the_digest_has_a_switch():
    sub = nav("/archive")["sub"]
    assert sub["label"] == "Updates views"
    assert sub["links"] == [("/digest", "Latest", False), ("/archive", "Past updates", True), ("/trends", "Trends", False)]
    assert [here for _, _, here in nav("/digest")["sub"]["links"]] == [True, False, False]
    assert [here for _, _, here in nav("/trends/2026-W39")["sub"]["links"]] == [False, False, True]
    assert all(nav(path)["sub"] is None for path in ("/", "/upgrade", "/ask", "/sources", "/library/pypi/mcp"))


def test_a_single_digest_or_cluster_is_under_past_digests():
    for path in ("/digests/2026-10-02", "/c/2026-10-02/c1"):
        assert [here for _, _, here in nav(path)["sub"]["links"]] == [False, True, False]


def test_pages_render_the_menu_with_the_right_entry_current(published):
    c = client(published)
    for path, entry in [("/", "Libraries"), ("/digest", "Updates"), ("/archive", "Updates"), ("/trends", "Updates"), ("/upgrade", "Check my code"),
                        ("/ask", "Ask"), ("/sources", "Sources")]:
        links = main_links(c.get(path).text)
        assert [label for _, label, _ in links] == ["Libraries", "Check my code", "Updates", "Ask", "Sources"], path
        assert [label for _, label, here in links if here] == [entry], path


def test_digest_pages_carry_the_latest_past_trends_switch(published):
    c = client(published)
    for path, here in [("/digest", "Latest"), ("/archive", "Past updates"), ("/trends", "Trends")]:
        links = switch_links(c.get(path).text)
        assert [label for _, label, _ in links] == ["Latest", "Past updates", "Trends"], path
        assert [label for _, label, current in links if current] == [here], path


def test_the_digest_page_works_before_the_first_digest(settings):  # noqa: F811
    r = client(settings).get("/digest")
    assert r.status_code == 200 and "No updates" in r.text


def test_old_agent_address_goes_to_the_repo_half_of_check_my_code(published):
    r = client(published).get("/agent", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/upgrade#repo"


@pytest.mark.parametrize("address", ["/upgrade", "/upgrade?mode=deep", "/upgrade?mode=nope"])
def test_file_and_repo_are_on_one_page_and_old_links_still_open_it(published, address):
    html = client(published).get(address).text
    assert 'id="upgrade-form"' in html and 'id="agent-form"' in html and 'id="repo"' in html and switch_links(html) == []
    assert 'src="/static/radar-upgrade.js' in html and 'src="/static/radar-agent.js' in html
    assert html.index("radar-distinct.js") < html.index("radar-upgrade.js")                       # the script needs it first


def test_the_agent_run_page_keeps_working_under_check_my_code(published):
    from core.db import connect
    from radar.agent import runs
    c = client(published)
    conn = connect(published.db_path)
    runs.ensure_schema(conn)
    rid = runs.create_run(conn, {"repo_url": "https://github.com/o/r"}, "repo", "x", 1.0)
    html = c.get(f"/agent/runs/{rid}").text
    assert [label for _, label, here in main_links(html) if here] == ["Check my code"]


def test_old_feed_address_goes_to_the_subscribe_box_on_sources(published):
    r = client(published).get("/feed", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/sources#subscribe"
    assert client(published).get("/feed.xml").status_code == 200


def test_sources_has_the_subscribe_box_even_without_source_data(published):
    html = client(published).get("/sources").text
    assert 'id="subscribe"' in html and 'id="feed-url"' in html and "radar.localhost/feed.xml" in html
    assert 'data-copy="feed-url"' in html and 'src="/static/radar-feed.js' in html
    assert 'href="/feed.xml"' in html and "last 14 daily updates" in html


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
