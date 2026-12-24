# tests/test_radar_mcp_server.py
import asyncio
from types import SimpleNamespace

import pytest
from mcp import Client

from radar.mcp_server import MAX_ADVISORIES, MAX_CHANGES, TOOL_NAMES, build_server


def step(old, new, breaking=(), deprecations=()):
    row = lambda s: {"symbol": s, "change": "removed", "detail": "removed from the public API"}  # noqa: E731
    return {"from": old, "to": new, "breaking": [row(s) for s in breaking], "deprecations": [row(s) for s in deprecations]}


API = {"packages": {
    "pypi:x": {"versions": ["1.0.0", "2.0.0", "3.0.0"], "latest": "3.0.0", "latest_symbols": [],
               "steps": [step("1.0.0", "2.0.0", ["x.Old"], ["x.soon"]), step("2.0.0", "3.0.0", ["x.Gone"])]},
    "npm:x": {"versions": [], "latest": None, "steps": []},
    "pypi:big": {"versions": ["1.0.0", "2.0.0"], "latest": "2.0.0", "latest_symbols": [],
                 "steps": [step("1.0.0", "2.0.0", [f"big.f{n}" for n in range(MAX_CHANGES + 7)])]}}}
ADVISORIES = [{"id": f"GHSA-{n}", "severity": "critical" if n == 24 else "low", "summary": "s", "affected_versions": ["1.0.0"],
               "undetermined_versions": [], "fixed_in": ["2.0.0"]} for n in range(25)]
UP = {"packages": {
    "pypi:big": {"versions": ["1.0.0"], "latest_stable": "2.0.0", "advisories": ADVISORIES, "advisories_omitted": 3, "migrations": [
        {"title": "Move to f2", "from": "1.0.0", "to": "2.0.0", "language": "python", "before": "a" * 9000, "after": None}] * 7},
    "pypi:only-advisories": {"versions": [], "latest_stable": "9.0", "advisories": [], "migrations": []}}}
SERVER = build_server(SimpleNamespace(api_changes=lambda: API, upgrade=lambda: UP))


def ask(use):
    async def go():
        async with Client(SERVER) as client:
            return await use(client)
    return asyncio.run(go())


def call(name, **args):
    return ask(lambda c: c.call_tool(name, args))


def data(name, **args):
    reply = call(name, **args)
    assert not reply.is_error, reply.content
    return reply.structured_content


def error(name, **args):
    reply = call(name, **args)
    assert reply.is_error
    return reply.content[0].text


def test_lists_four_described_read_only_tools_that_return_structured_results():
    tools = ask(lambda c: c.list_tools()).tools
    assert tuple(t.name for t in tools) == TOOL_NAMES
    assert all(t.description and t.output_schema and t.annotations.read_only_hint for t in tools)


def test_packages_joins_both_published_files():
    assert data("packages") == {"left_out": 0, "packages": [
        {"package": "npm:x", "latest": None, "versions": 0}, {"package": "pypi:big", "latest": "2.0.0", "versions": 2},
        {"package": "pypi:only-advisories", "latest": "9.0", "versions": 0}, {"package": "pypi:x", "latest": "3.0.0", "versions": 3}]}


def test_api_changes_covers_the_steps_after_the_given_version_and_filters_by_symbol():
    out = data("api_changes", package="pypi:x", from_version="1.0.0")
    assert [(c["symbol"], c["kind"]) for c in out["changes"]] == [("x.Old", "breaking"), ("x.Gone", "breaking"), ("x.soon", "deprecation")]
    assert out["status"] == "outdated" and out["latest"] == "3.0.0" and out["left_out"] == 0
    assert [c["symbol"] for c in data("api_changes", package="pypi:x", from_version="2.0.0")["changes"]] == ["x.Gone"]
    assert [c["symbol"] for c in data("api_changes", package="pypi:x", from_version="1.0.0", symbol="old")["changes"]] == ["x.Old"]
    assert data("api_changes", package="pypi:x", from_version="3.0.0")["status"] == "current"
    assert data("api_changes", package="pypi:only-advisories", from_version="1.0")["status"] == "no_data"


def test_long_results_are_cut_and_say_how_much_was_left_out():
    out = data("api_changes", package="big", from_version="1.0.0")          # a bare name is enough when it is unique
    assert out["package"] == "pypi:big" and len(out["changes"]) == MAX_CHANGES and out["left_out"] == 7
    notes = data("migration_notes", package="pypi:big")
    assert len(notes["notes"]) == 5 and notes["left_out"] == 2 and len(notes["notes"][0]["before"]) == 4000 and notes["notes"][0]["after"] == ""
    adv = data("advisories", package="pypi:big")
    assert len(adv["advisories"]) == MAX_ADVISORIES and adv["left_out"] == 5 + 3          # 5 cut here, 3 cut when published
    assert adv["advisories"][0]["severity"] == "critical"


def test_bad_input_is_a_readable_error_never_an_empty_answer():
    assert "does not track 'flask'" in error("advisories", package="flask")
    assert "npm:x, pypi:x" in error("api_changes", package="x", from_version="1.0.0")
    assert "not comparable" in error("api_changes", package="pypi:x", from_version="banana")
    for args in ({"package": "x" * 121, "from_version": "1"}, {"package": "pypi:x", "from_version": "1 ; ls"}, {"package": "", "from_version": "1"},
                 {"package": "pypi:x", "from_version": "1", "symbol": "s" * 201}, {"package": "pypi:x"}):
        error("api_changes", **args)


def test_an_empty_release_is_answered_not_crashed():
    empty = build_server(SimpleNamespace(api_changes=lambda: {"generated_at": 0, "packages": {}}, upgrade=lambda: {"generated_at": 0, "packages": {}}))

    async def go():
        async with Client(empty) as client:
            return (await client.call_tool("packages", {})).structured_content
    assert asyncio.run(go()) == {"packages": [], "left_out": 0}


def test_trusts_own_rules_find_nothing_critical_in_radars_tool_list():
    check = pytest.importorskip("web.trust_check")                       # absent in Radar's own repository
    tools = [check.ManifestTool(name=t.name, description=t.description, inputSchema=t.input_schema)
             for t in ask(lambda c: c.list_tools()).tools]
    assert check.manifest_findings(tools)[1] == []
