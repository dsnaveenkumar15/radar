"""The suggested patch must apply to the real files and leave valid Python behind."""
import ast
import subprocess

from radar.agent.report import build_patch

APP = ("import mcp\n\n\nasync def run(session, tool):\n    async with session:\n        if tool:\n"
       "            caps = session.get_server_capabilities()\n            req = mcp.CallToolRequest(name=tool)\n"
       "            return await session.send_request(req, mcp.CallToolResult)\n")


def edit(cid, start, end, replacement, path="app.py"):
    return {"candidate_id": cid, "path": path, "start_line": start, "end_line": end, "replacement": replacement}


def applied(tmp_path, files, patch):
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8", newline="\n")
    subprocess.run(["git", "init", "-q", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "apply", "-"], input=patch.encode(), cwd=tmp_path, check=True)
    return {name: (tmp_path / name).read_text(encoding="utf-8") for name in files}


def test_a_replacement_without_indentation_gets_the_indentation_of_the_line_it_replaces(tmp_path):
    changes, patch = build_patch({"app.py": APP}, [edit("c1", 8, 8, "req = mcp.types.CallToolRequest(name=tool)")])
    after = applied(tmp_path, {"app.py": APP}, patch)["app.py"]
    assert "            req = mcp.types.CallToolRequest(name=tool)\n" in after
    ast.parse(after)
    assert changes[0]["candidate_id"] == "c1" and "+            req = mcp.types" in changes[0]["diff"]


def test_a_block_keeps_its_inner_indentation_and_right_input_is_left_alone(tmp_path):
    block = "if tool.ok:\n    req = make(tool)\nelse:\n    req = None"
    _, patch = build_patch({"app.py": APP}, [edit("c1", 8, 8, block)])
    after = applied(tmp_path, {"app.py": APP}, patch)["app.py"]
    assert "            if tool.ok:\n                req = make(tool)\n            else:\n" in after
    ast.parse(after)
    good = "            req = mcp.types.CallToolRequest(name=tool)"
    assert "+" + good + "\n" in build_patch({"app.py": APP}, [edit("c1", 8, 8, good)])[1]


def test_a_block_whose_first_line_alone_lost_its_indentation_is_repaired(tmp_path):
    text = "if tool.ok:\n                req = make(tool)"
    _, patch = build_patch({"app.py": APP}, [edit("c1", 8, 8, text)])
    ast.parse(applied(tmp_path, {"app.py": APP}, patch)["app.py"])


def test_several_changes_in_one_file_make_one_patch_that_applies(tmp_path):
    edits = [edit("c1", 8, 8, "req = mcp.types.CallToolRequest(name=tool)"),
             edit("c2", 9, 9, "return await session.send_request(req, mcp.types.CallToolResult)"),
             edit("c3", 7, 7, "started = await session.initialize()\ncaps = started.capabilities")]
    changes, patch = build_patch({"app.py": APP}, edits)
    after = applied(tmp_path, {"app.py": APP}, patch)["app.py"]
    assert [c["candidate_id"] for c in changes] == ["c1", "c2", "c3"] and patch.count("--- a/app.py") == 1
    assert "mcp.types.CallToolResult" in after and "            caps = started.capabilities\n" in after
    ast.parse(after)


def test_an_edit_that_overlaps_an_earlier_one_or_lies_outside_the_file_is_left_out():
    changes, patch = build_patch({"app.py": APP}, [edit("c1", 8, 9, "return 1"), edit("c2", 9, 9, "return 2"), edit("c3", 90, 91, "x")])
    assert [c["candidate_id"] for c in changes] == ["c1"] and "return 2" not in patch


def test_a_file_without_a_last_newline_still_gives_a_patch_that_applies(tmp_path):
    text = "x = 1\ny = old()"
    _, patch = build_patch({"a.py": text}, [edit("c1", 2, 2, "y = new()", "a.py")])
    assert "y = new()" in applied(tmp_path, {"a.py": text}, patch)["a.py"]
