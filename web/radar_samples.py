"""Ready test data for every Radar input: one click fills the field, the visitor still presses the button. `expect` says
only what is always true or what to look at, because Radar's data grows and a model decides some results. Dependency
files live in radar/samples/; docs/radar/test-data/README.md describes them."""
import re
from pathlib import Path

import radar

FILES = Path(radar.__file__).parent / "samples"
DEMO = "https://github.com/dsnaveenkumar15/upgrade-demo-"


def _file(path: str) -> str:
    return (FILES / path).read_text(encoding="utf-8")


def _quick(label: str, path: str, expect: str) -> dict:
    return {"label": label, "expect": expect, "fill": {"deps": _file(path), "deps-file": ""}}


def _repo(label: str, url: str, expect: str) -> dict:
    return {"label": label, "expect": expect, "fill": {"repo-url": url}}


def _ask(label: str, question: str, expect: str) -> dict:
    return {"label": label, "expect": expect, "fill": {"ask-q": question}}


QUICK = [
    _quick("Old Python app", "old-python/requirements.txt",
           "8 old Python versions, 7 of them in packages Radar tracks. Look for the long lists of breaking changes. "
           "requests is not tracked, and Radar says so."),
    _quick("Old Node app", "old-node/package.json",
           "4 old Node versions, 3 of them in packages Radar tracks. Look for removed functions and security advisories. "
           "express is not tracked, and Radar says so."),
    _quick("Up to date", "up-to-date/requirements.txt",
           "5 packages, each at the latest version Radar knows today. Look for \"Up to date\"."),
    _quick("Not tracked", "not-tracked/requirements.txt",
           "3 packages Radar does not track. For each one it says that nothing is known, and that this is not the same as safe."),
    _quick("Lock file", "lockfile/uv.lock",
           "A lock file with 4 packages, 3 of them tracked. It shows that lock files are read the same way as a "
           "requirements file."),
]


def quick(packages: dict) -> list[dict]:
    """QUICK with the up-to-date file's versions taken from Radar's data, so the sample stays true after new releases."""
    def pin(m):
        info = packages.get(f"pypi:{m[1]}")
        return f"{m[1]}=={(info.get('latest_stable') if isinstance(info, dict) else None) or m[2]}"
    return [{**s, "fill": {**s["fill"], "deps": re.sub(r"(?m)^([\w.-]+)==(\S+)", pin, s["fill"]["deps"])}}
            if s["label"] == "Up to date" else s for s in QUICK]


_AGAIN = " A new run can differ, because Radar's data grows and a model decides."
REPOS = [
    _repo("Demo: chat app", DEMO + "chat-backend",
          "A small demo app with one old package. In the recorded run the agent confirmed 1 breaking line." + _AGAIN),
    _repo("Demo: tool agent", DEMO + "tool-agent",
          "A small demo app with one old package. In our last run the agent confirmed 4 breaking lines. It uses MCP, so "
          "after the run you can hand it to Trust, which attacks its tools." + _AGAIN),
    _repo("Demo: note search", DEMO + "rag-service",
          "A small demo app with one old package. In the recorded run the agent confirmed 4 breaking lines." + _AGAIN),
]

ASK = [
    _ask("Breaking changes", "What broke in CrewAI since 1.15.40?",
         "Answered from Radar's own records with no model, so it is fast and free. Look for the version numbers in each line."),
    _ask("Security advisories", "Any CVEs for LangGraph?",
         "Answered from Radar's own records with no model. Each advisory links to its public record."),
    _ask("Search the archive", "Can I cap how much money an OpenAI agent session may spend?",
         "Radar searches its archive and a model writes the answer, which can take up to a minute. Look for a source link "
         "after every sentence."),
    _ask("Should refuse", "What is the price per million tokens of Amazon Nova Premier?",
         "In our last test Radar had nothing on this. Look for \"Not in the Radar archive.\" instead of a guess."),
]
