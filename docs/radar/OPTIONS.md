# Radar options guide

What every page and option in Radar does, what it costs and where it lives in the code. Numbers are from the code and
the site as rebuilt on 2026-12-25; the handover to Trust was added on 2026-12-27.

## The one-line answer

Radar follows the releases of the libraries AI apps are built on (13 tracked packages) and tells you which breaking
changes, deprecations and advisories sit between **your versions and the latest**. It is an early warning: it reads API
changes from each release's code and **never runs your app or your tests**.

## The menu

| Entry | Address | Use it to |
|---|---|---|
| Libraries | `/` | See the libraries Radar follows and what breaks for the version you use |
| Check my code | `/upgrade` (My file and My GitHub repo, side by side) | Find what breaks in your own dependencies |
| Digest | `/digest` (with a switch: Latest, Past digests, Trends) | See what changed today, in past days, and week over week |
| Ask | `/ask` | Ask a question; answers come only from what Radar has collected |
| Sources | `/sources` | See where data comes from, how healthy each source is, how items are scored, and get the feed or MCP address |

Old addresses still work: `/archive`, `/trends`, `/agent` (redirects to `/upgrade#repo`), `/feed` (redirects to `/sources`).

## Libraries (`/`)

- **Two groups:** "Needs work" (something breaks, or your version has a security advisory) and "Clear to update". Each strip shows
  the library, your version, the latest one, and the number of breaking changes and security problems between them.
- **Your version:** pick it in the strip; the strip moves to the right group at once. Before you pick, it is an example: five
  releases behind the latest. "Remember my versions" keeps them in this browser only.
- **The radar:** each dot is one library. Closer to the centre means more can break. Amber breaks, red ring is security.
- **One library (`/library/pypi/mcp`):** every name removed or changed between any two versions, by release, with a search for a
  name your code uses, before and after code where Radar has it, and the security problems of your version.
- **How a change is counted:** one function that disappears from three import paths is one change.

## Digest

- **Latest (`/digest`):** today's digest: the important items first, then the latest breaking changes of earlier days when today has
  none, then the smaller updates folded. One tick shows only news about your libraries (from a file you checked) or the ones
  Radar follows.
- **Cluster page (`/c/<date>/<id>`):** one item in detail: the action to take, migration effort, which libraries it
  affects, what the release notes say, a before and after code example, the computed facts (breaking API changes,
  deprecations), the cited sources, and **Report an error** (limited to 5 a minute).
- **Unsynthesized** label: the written summary for that item is missing (a model's note failed the checks), so what you
  see is computed facts and sources only. The digest still ships on time.
- **Past digests (`/archive`):** a calendar with one cell per day. Amber means a breaking change, with the number for that day.
- **Trends (`/trends`):** one page per week: how many updates each library had, the week before, and how many were breaking.
- **How it is made:** collectors pull sources every few hours into SQLite; code clusters and scores; one model writes short
  notes under a $0.03 daily cap with schema and citation checks; publishing writes a new immutable, hashed release and flips
  the current pointer, so old digests are never rewritten.

## Check my code: My file (`/upgrade`)

- **What you give it:** a dependency file, pasted or chosen from disk: `requirements.txt`, `package.json`,
  `package-lock.json`, `poetry.lock`, `uv.lock`, `Pipfile.lock` or `yarn.lock` (v1). `pnpm-lock.yaml` is not supported yet.
- **What you get:** the breaking changes, deprecations, migrations and security advisories between your versions and the latest.
- **Where it runs:** in your browser. The file never leaves it and **no model is involved**. The page loads `upgrade.json`
  from the verified release and compares there.
- **Honest limit:** packages Radar does not track are listed as such, never as safe. It cannot say which of your lines break.
- **Button:** *Check my file*. The first page then shows your versions and only your libraries.

## Check my code: My GitHub repo (`/upgrade#repo`)

- **Inputs:** a **public GitHub repository URL** (button *Run the agent*). For a file without a repo, use *My file*.
- **What the agent does (8 steps, a LangGraph graph):** fetch the repo, parse the dependencies, ground them against
  Radar's recorded API changes, index usage in your code (plain Python); then plan and investigate (models); then **code
  verifies every finding's quote against the real file**; then it writes the migration plan.
- **Outputs:** the plan and findings on the run page, a downloadable patch (`patch.diff`) and an issue text (`issue.md`).
- **Hand over to Trust:** offered after a finished run if the project uses MCP (`mcp`, `fastmcp` or `@modelcontextprotocol/sdk`). Tick
  "I may test this repository", then Trust's red team attacks the project's tools. Radar shows it live: the steps, a table with each attack and each model's result, the time and a link to
  watch it on Trust. Then grade, what Trust's fix changed, what fixed rules found in the text, and the conversation of the two agents. Asked over A2A 1.0. It uses no model on Radar's side; Trust's limits apply, and all of Radar's visitors share them.
- **Recorded runs:** three demo repositories under `upgrade-demo-*` show finished runs without spending anything.
- **Limits:** about $0.05, 60,000 tokens, 30 tool calls and 180 seconds per run, up to 8 candidates, 5 runs a day per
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
- **What Radar checks before it publishes:** five plain rules, all in code.
- **Subscribe:** `/feed.xml` for any RSS reader. It carries the last digests, newest first; each title starts with its
  impact (breaking, notable, minor) so the reader can filter.

## Use Radar from an AI tool (MCP)

- With `MCP_ENABLED=1` the Sources page shows the address (`/mcp`) and the four read-only tools: `packages`, `api_changes`,
  `migration_notes`, `advisories`. No login, no model, nothing stored.
- The upgrade agent uses the same tools over MCP, inside the app. Its trace marks each such call "called over MCP" and,
  when `TRUST_MCP_URL` is set, shows "Tool list checked by Trust: N findings".

## Answers I can give safely

- "Does Radar run my code?" No. It reads API changes between releases and matches your usage statically.
- "Is the file check private?" Yes: your dependency file is read in your browser and never uploaded; no model is used.
- "Where does a model touch the data?" Digest notes, the trends commentary, open Ask questions and the upgrade agent's
  plan and investigation. Scores, verdicts and the verification of findings are code.
- "What stops the model from inventing?" Schema checks and citation checks on notes; verbatim quote checks on agent
  findings; Ask removes any sentence that cannot cite an item.
- "What does it cost?" Digest notes are capped at $0.03 a day; an agent run at about $0.05; the file check and data
  questions cost nothing.
- "Do your agents work together?" Yes, across the two apps: Radar's agent gives Trust's agent a task over A2A, an open standard. Inside one
  run there is one agent, and code moves it from step to step.
- "What if Trust is down?" The page says so in one sentence. The upgrade result is already there and does not change.

## Do not claim

- That it tracks any library you like: it tracks 13 packages.
- That "no findings" means safe to upgrade.
- That it sees every break: a change in behaviour that keeps the same names is not visible to it.

## Try it

Check my code (both halves) and Ask have a **Try a sample** row: one click fills the form and says what to
expect. What each sample shows: `test-data/README.md` next to this file. (Built and deployed 2026-12-24.)
