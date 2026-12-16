# Radar test data

Sample inputs for the two Upgrade check options. Open https://radar.naveenlabs.tech/upgrade.

Results below are what the live site showed on 2026-12-16. Radar's data grows with every new release, so the counts will drift. The shape stays the same.

## 1. Quick check (a file, read in your browser, no model, free)

Choose a file (or paste its text) and press "Check my stack".

| File | What to expect |
|---|---|
| `old-python/requirements.txt` | 8 dependencies read. anthropic 1.12.1 → 2.21.0 shows about 100 breaking changes. crewai, openai, llama-index-core, mcp each get a changes list. langchain and langgraph are shown with their versions. `requests` is listed as not tracked. |
| `old-node/package.json` | 4 dependencies read. @anthropic-ai/sdk 0.132.1 → 1.21.0 shows 6 breaking changes (HUMAN_PROMPT, AI_PROMPT, completions removed). @modelcontextprotocol/sdk 1.29.0 → 1.32.2 shows 6 security advisories, several high. `express` is listed as not tracked. |
| `up-to-date/requirements.txt` | 5 dependencies read. Each says "at the latest version Radar knows". Two old langchain advisories (GHSA-3hjh-jh2h-vrg6, GHSA-655w-fm8m-m478) are still listed as "unknown, check manually": their fix is recorded as a git commit id, not a version number, so Radar cannot compare against it and says so instead of guessing. |
| `not-tracked/requirements.txt` | 3 dependencies read. Each says "Radar does not track this package, so nothing is known about it. That is not the same as safe." This proves Radar never calls an unknown package safe. |
| `lockfile/uv.lock` | 4 dependencies read, same anthropic result as the requirements file. Shows lock files work. |

Two one-line checks worth pasting in the box:

- `openai==1.11.1` gives a note that Radar's API data starts at 3.10.0, so changes before that are not covered.
- `{"dependencies":{"openai":"^4.79.2"}}` (as package.json) gives "Only a minimum version is given; the report assumes 4.79.2" and says the data starts at 7.14.0.

Those two show the honest limits: Radar says what it does not cover.

## 2. Scan my repo (a public GitHub repo, small model, costs a few cents)

Limits: $0.05 per run, 3 runs a day per visitor. Paste a repo URL on the "Scan my repo" tab.

These public repos were checked on 2026-12-16 for their dependency files only. I did not run a scan on them, so the outcome is not recorded here.

| Repo | Why it is a good test | What it contains |
|---|---|---|
| https://github.com/openai/openai-quickstart-python | Tiny (one dependency file), very old pin. Best first test. | `openai==1.11.1` |
| https://github.com/openai/openai-quickstart-node | Tiny, old range. | `openai ^4.79.2` |
| https://github.com/modelcontextprotocol/quickstart-resources | Small, nearly current. Shows what a mostly up-to-date repo looks like. | anthropic >=2.14.0, mcp >=2.3.0, @anthropic-ai/sdk ^1.17.0 (python and TypeScript examples) |
| https://github.com/langchain-ai/langgraph-example | Old (2024) and unpinned, so it tests how Radar handles a file with no versions. | langgraph, langchain_anthropic, langchain_community, langchain_openai, no versions |

Skip big repos such as anthropics/anthropic-quickstarts (over 1,000 files, 34 dependency files). The scan reads at most 8 candidates and may say the repo is too large.

Your own demo apps are in `demos/upgrade-agent/` of the Radar repo (chat-backend pins `openai==3.15.0`, rag-service pins `langchain==0.3.30` and `mcp==1.30.0`). A scan takes a whole repo, so a sub-folder cannot be scanned alone. To use them, copy one folder into its own public repo.
