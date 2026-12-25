import json
import shutil
import subprocess
from pathlib import Path

import pytest

from radar.distinct import change_count, distinct

ROOT = Path(__file__).resolve().parent.parent
GONE = "removed from the public API"
MCP = [{"symbol": f"{path}.__init__", "detail": f"parameter '{p}' (position {n}) is now '{q}'"}
       for path in ("mcp.Client", "mcp.client.Client", "mcp.client.client.Client")
       for n, p, q in ((14, "input_required_max_rounds", "elicitation_capabilities"), (15, "extensions", "input_required_max_rounds"),
                       (16, "cache", "validate_tool_results"))]
MOVED = [{"symbol": "anthropic.types.BetaError", "detail": "likely renamed to anthropic.types.PlainError"},
         {"symbol": "anthropic.types.beta_error.BetaError", "detail": GONE}]
CASES = [MCP, MOVED, MOVED[::-1],
         [{"symbol": "a.x.Config", "detail": GONE}, {"symbol": "a.y.Config", "detail": GONE}],        # two classes, same name
         [{"symbol": "a.b.run", "detail": GONE}, {"symbol": "a.run", "detail": GONE}, {"symbol": "a.run", "detail": "**kwargs is no longer accepted"}],
         [{"symbol": "AI_PROMPT", "detail": GONE}, {"symbol": "Anthropic.completions", "detail": GONE}], [{}], []]


def test_a_change_seen_through_three_import_paths_is_one_change():
    rows = distinct(MCP)
    assert len(rows) == 3 and all(r["paths"] == 3 and r["name"] == "Client()" and r["symbol"] == "mcp.Client.__init__" for r in rows)


def test_renamed_on_one_path_and_removed_on_another_is_one_rename():
    for changes in (MOVED, MOVED[::-1]):
        assert distinct(changes) == [{"name": "BetaError", "symbol": "anthropic.types.BetaError", "detail": "probably renamed to PlainError", "paths": 2}]


def test_equal_names_in_unrelated_modules_stay_apart():
    assert len(distinct(CASES[3])) == 2 and len(distinct(CASES[4])) == 2


def test_the_count_uses_the_published_number_and_falls_back_to_the_listed_names():
    assert change_count({"counts": {"breaking": 9, "changes": 3}, "breaking": []}) == 3
    assert change_count({"counts": {"breaking": 9}, "breaking": MCP}) == 3
    assert change_count({"counts": {"breaking": 20}, "breaking": MCP}) == 3 + 11          # 11 names are not in the file
    assert change_count({"counts": {"breaking": 4}}) == 4
    assert change_count({"counts": {"breaking": "x"}}) == 0 and change_count({}) == 0


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_browser_groups_exactly_as_the_server_does():
    diffs = [{"counts": {"breaking": 20}, "breaking": MCP}, {"counts": {"breaking": 9, "changes": 3}}, {}]
    script = (f"const m = require('./web/static/radar-distinct.js'); console.log(JSON.stringify([{json.dumps(CASES)}.map(m.distinct),"
              f" {json.dumps(diffs)}.map(m.changeCount)]));")
    out = subprocess.run([shutil.which("node"), "-e", script], cwd=ROOT, capture_output=True, encoding="utf-8", check=True).stdout
    assert json.loads(out) == [[distinct(c) for c in CASES], [change_count(d) for d in diffs]]
