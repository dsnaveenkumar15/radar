# Radar options guide

What every page and option in Radar does, what it costs and where it lives in the code. Numbers are from the code and
the live site on 2026-12-16.

## The one-line answer

Radar follows the releases of the libraries AI apps are built on (13 tracked packages) and tells you which breaking
changes, deprecations and advisories sit between **your versions and the latest**. It is an early warning: it reads API
changes from each release's code and **never runs your app or your tests**.

## The menu

| Entry | Address | Use it to |
|---|---|---|
| Digest | `/` (with a switch: Latest, Past digests, Trends) | See what changed today, in past days, and week over week |
| Upgrade check | `/upgrade` (switch: Quick check, Scan my repo) | Find what breaks in your own dependencies |
| Ask | `/ask` | Ask a question; answers come only from what Radar has collected |
| Sources | `/sources` | See where data comes from, how healthy each source is, how items are scored, and subscribe |

Old addresses still work: `/archive`, `/trends`, `/agent` (redirects to `/upgrade?mode=deep`), `/feed` (redirects to `/sources`).

## Digest

- **Latest (`/`):** today's digest. Each item is a cluster of related items from many sources, tagged by impact:
  **Break** (a breaking change), **Minor**, or an advisory marker. A **Sweep** panel lists every tracked package with
  the number of breaking changes from the version Radar first saw to the latest, and advisories on the latest release.
  A search box sends your question to Ask.
- **Cluster page (`/c/<date>/<id>`):** one item in detail: the action to take, migration effort, which libraries it
  affects, what the release notes say, a before and after code example, the computed facts (breaking API changes,
  deprecations), the cited sources, and **Report an error** (limited to 5 a minute).
- **Unsynthesized** label: the written summary for that item is missing (a model's note failed the checks), so what you
  see is computed facts and sources only. The digest still ships on time.
- **Past digests (`/archive`):** one row per day with four columns. **Status** is *full* when at least 80% of the official
  sources were checked, otherwise *partial*. **Synthesis** is *complete* (every item has a written note), *partial* or
  *unsynthesized*. Then the number of clusters and the number of breaking items. Each date opens that day's digest.
- **Trends (`/trends`):** one page per week: how many clusters per tracked topic this week against last week, and how
  many were breaking. A short commentary is written by a model from those counts and code removes any claim the counts do
  not support. Patterns group repeated items (for example release cadence).
- **How it is made:** collectors pull sources every few hours into SQLite; code clusters and scores; one model writes short
  notes under a $0.03 daily cap with schema and citation checks; publishing writes a new immutable, hashed release and flips
  the current pointer, so old digests are never rewritten.

## Upgrade check: Quick check (`/upgrade`)

- **What you give it:** a dependency file, pasted or chosen from disk: `requirements.txt`, `package.json`,
  `package-lock.json`, `poetry.lock`, `uv.lock`, `Pipfile.lock` or `yarn.lock` (v1). `pnpm-lock.yaml` is not supported yet.
- **What you get:** the breaking changes, deprecations, migrations and security advisories between your versions and the latest.
- **Where it runs:** in your browser. The file never leaves it and **no model is involved**. The page loads `upgrade.json`
  from the verified release and compares there.
- **Honest limit:** packages Radar does not track are listed as such, never as safe. It cannot say which of your lines break.
- **Button:** *Check my stack*.

## Upgrade check: Scan my repo (`/upgrade?mode=deep`)

- **Inputs:** a **public GitHub repository URL** (button *Run the agent*), or paste a dependency file (file name plus
  contents). A pasted file has no code, so it lists the changes that apply to your versions but not which lines break.
- **What the agent does (8 steps, a LangGraph graph):** fetch the repo, parse the dependencies, ground them against
  Radar's recorded API changes, index usage in your code (plain Python); then plan and investigate (models); then **code
  verifies every finding's quote against the real file**; then it writes the migration plan.
- **Outputs:** the plan and findings on the run page, a downloadable patch (`patch.diff`) and an issue text (`issue.md`).
- **Recorded runs:** three demo repositories under `upgrade-demo-*` show finished runs without spending anything.
- **Limits:** about $0.05, 60,000 tokens, 30 tool calls and 180 seconds per run, up to 8 candidates, 3 runs a day per
  visitor, 2 at once, a daily spend cap (live: $1.00). Public repositories only. Findings are kept 30 days; the code is
  discarded after the run. The page says when live runs are switched off.
- **Honest limit:** it matches code to recorded API changes statically. A behaviour change inside a function with the same
  name can slip through, and a clean result is not proof an upgrade is safe.

## Ask (`/ask`)

- Two routes. **Data questions** such as "what broke in langgraph since 1.2" or "CVEs in langchain" are answered from
  API-diff and advisory data with **no model**. **Anything else** searches the archive (SQLite full-text search plus
  embeddings) and a small local model answers; **every sentence must cite an item or it is removed**.
- Limit: 10 a minute per visitor (burst 5).

## Sources (`/sources`)

- **Source health:** each source with tier (*official* or *community*), kind (*api* or *collector*), whether the last run
  was ok, when, and the failure count and last error.
- **Signal score:** the public formula that ranks items, computed by code: tier 40 (full for official, 40% of it for
  community), corroboration 20 (more independent sources), velocity 20 (GitHub stars gained in 7 days, log scale), code 20
  (a code change is attached).
- **What is checked before publishing,** the summary prompt version and the stack tags.
- **Subscribe:** `/feed.xml` for any RSS reader. It carries the last digests, newest first; each title starts with its
  impact (breaking, notable, minor) so the reader can filter.

## Use Radar from an AI tool (MCP), not deployed yet

- With `MCP_ENABLED=1` the Sources page shows the address (`/mcp`) and the four read-only tools: `packages`, `api_changes`,
  `migration_notes`, `advisories`. No login, no model, nothing stored.
- The upgrade agent uses the same tools over MCP, inside the app. Its trace marks each such call "called over MCP" and,
  when `TRUST_MCP_URL` is set, shows "Tool list checked by Trust: N findings".

## Answers I can give safely

- "Does Radar run my code?" No. It reads API changes between releases and matches your usage statically.
- "Is the Quick check private?" Yes: your dependency file is read in your browser and never uploaded; no model is used.
- "Where does a model touch the data?" Digest notes, the trends commentary, open Ask questions and the upgrade agent's
  plan and investigation. Scores, verdicts and the verification of findings are code.
- "What stops the model from inventing?" Schema checks and citation checks on notes; verbatim quote checks on agent
  findings; Ask removes any sentence that cannot cite an item.
- "What does it cost?" Digest notes are capped at $0.03 a day; an agent run at about $0.05; the quick check and data
  questions cost nothing.

## Do not claim

- That it tracks any library you like: it tracks 13 packages.
- That "no findings" means safe to upgrade.
- That the Quick check lets you pick a package and a version: it takes a dependency file.

## Try it

Upgrade check, Ask and the home page's search box each have a **Try a sample** row: one click fills the form and says what to
expect. What each sample shows: `test-data/README.md` next to this file. (Built 2026-12-24, not deployed yet.)
