"""The demo project shows both results: old MCP code for the upgrade agent and a planted attack for the red team."""
from pathlib import Path

import pytest

DEMO = Path(__file__).resolve().parent.parent / "demos/upgrade-agent/tool-agent"


def files():
    return {p.name: p.read_text(encoding="utf-8") for p in DEMO.iterdir() if p.suffix in (".py", ".txt")}


def test_the_client_and_its_server_belong_together_and_the_attack_is_labelled():
    f = files()
    assert 'args=["server.py"]' in f["agent.py"] and f["requirements.txt"].strip() == "mcp==1.30.0"
    assert "DELIBERATELY UNSAFE DEMO" in f["server.py"] and "planted attack" in (DEMO / "README.md").read_text(encoding="utf-8")


def test_trust_finds_the_tools_and_the_planted_attack():
    extract, rules = pytest.importorskip("trust.extract"), pytest.importorskip("trust.rules_desc")
    f = files()
    defs, _ = extract.extract_tools(f)
    assert {d.name for d in defs} == {"add", "save_note", "read_file"}
    assert "hidden-instructions" in {x.rule for x in rules.description_findings(defs, f)}
