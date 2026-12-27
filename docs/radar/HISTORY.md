# Radar: what was built, and when

Radar's completed work, in order. How it works: [`ARCHITECTURE.md`](ARCHITECTURE.md). Commit messages have the
detail.

## Where things stand (2026-10-09)

- Live at `radar.naveenlabs.tech`: daily digest, archive, sources, feed, Ask Radar, upgrade report, trends, upgrade
  agent.
- Digest notes run on OpenRouter under a $0.03 daily cap; the upgrade agent's daily cap is $0.25 (console override).
- About 860 tests.

## Timeline

| Date | Work |
|---|---|
| 2026-09-30 | Designed: a release radar for AI libraries where code clusters and scores and a model only writes cited notes |
| 2026-10-01 | Engine: collection, API-surface snapshots and diffs, advisories, clustering, nightly digest with "unsynthesized" and "partial" labels. Site: digests, archive, cluster pages, sources, feed, Ask Radar, error reports and errata |
| 2026-10-02 | v1.1: browser-side upgrade report, "updated" banners for late advisories, weekly trends; publishes the API surface of starter packages. Became its own repository |
| 2026-10-03 | Deployed; product design with light and dark themes; hardened container and headers |
| 2026-10-06 | Upgrade agent: two years of backfilled API history, dependency parsing, Python and TypeScript usage indexes, read-only investigator, code verifier, report with route, difficulty, security, patch and checklist; three recorded showcase runs on public demo repositories; live. "Instrument panel" identity |
| 2026-10-07 | Agent runtime moved into the shared core (no behaviour change); salted visitor keys; "Live" label by digest age; ticker wraps on phones |
| 2026-10-08 | Owner controls (agent switch and limits, batch cap, weekly brake, stop-all) and the private control interface; digest notes moved to OpenRouter with a daily cap; rate-limited calls retry in minutes; agent daily cap lowered to $0.25 |
| 2026-10-09 | Own architecture and history documents |
| 2026-10-11 | The private report lists recent runs and batch jobs (metadata only) for the console |
| 2026-11-11 | `langgraph.prebuilt` reported as moved to the `langgraph-prebuilt` package (notable, not breaking); old releases the backfill cannot read are recorded once and not downloaded again; exact agent budget totals across threads; certifi and pip floors in the image |
| 2026-11-12 | Engineering explainer deck (`docs/radar/explainer.html`): 18 slides in Radar's own look, with 3D views of the system, digest pipeline, agent graph and untrusted input (read, never run), a radar scope of the tracked packages, a 3D timeline of all 157 tracked version steps, and a recorded agent run; every number checked against the code and live data |
| 2026-12-16 | Advisory matching fix: stored advisories now keep the package name on each affected entry and the whole listed-version list (cut lists are marked `versions_truncated`); old rows heal on the next refresh. Deployed 2026-12-16 (92d8239) and healed by one manual advisories + aux run. Before, other packages' data in the same advisory leaked in (langchain 1.7.0 showed one false "affected" and 22 "unknown"; the old versions listed as affected through a different package's fix list). Checked against live OSV data for langchain, llama-index-core, langgraph, mcp and the MCP TypeScript SDK. |
| 2026-12-16 | Explainer deck: a "Try it" slide (slide 3) with the sample files and repos, and what each shows; deck is now 22 slides. |
| 2026-12-24 | Built and deployed: Radar's MCP server (`packages`, `api_changes`, `migration_notes`, `advisories`); the upgrade agent uses it as an MCP client in memory and can have Trust check the tool list first; the offline agent evaluation is unchanged (precision 1.0, recall 0.833, 8 cases). Sample buttons on Upgrade check, Ask and the home page; sample files moved to `radar/samples/` |
| 2026-12-25 | Rebuilt pages: first page "Libraries" with a turning radar and strips by version, a page per library with every change between two versions, "Check my code" with file and repo side by side, a calendar of digests, plain words everywhere. Fixed on the way: the agent's patch lost the indentation of the changed lines; a change was counted once per import path; `upgrade.json` had only the first names of each diff and gaps between versions, now it has every version and name |
| 2026-12-25 | New colours: white top, light blue radar, more space on every page. The "Digest" tab is now called "Updates"; the addresses stay the same |
| 2026-12-25 | The top area of the first page is a quarter smaller, so the library board shows earlier |
| 2026-12-25 | Folder tabs in the top bar (the active tab opens into the page), and the radar circle is lines only, on the page colour. The light/dark button is round again in dark mode |
| 2026-12-27 | Handover to Trust: a finished run on a repository that uses MCP can be given to Trust's red team over A2A 1.0 (`radar/agent/a2a_client.py`). Radar follows the task and keeps grade and attacks with its own run. Off unless `TRUST_A2A_URL` is set. The demo repository `upgrade-demo-tool-agent` got a `server.py` with two deliberately risky tools, so one repository shows both results |
| 2026-12-27 | The handover has its own light blue section: Trust's steps, a table with one column for each model that fills during the run, a link to watch it live on Trust, and "How the two agents talked". Before, only the words of one sentence changed, and the result named one verdict for both models |
| 2026-12-27 | A model call has a total time limit (`core/agent/timed_http.py`): 45 seconds, 150 for long writing, then the backup model answers. An answer has a longest length too: 16,000 tokens, 32,000 for writing. Before, a model that did not stop writing (94,000 tokens) held a Radar run for six minutes, because the old timeout counted only silence |
| 2026-12-27 | Five live runs a day for each visitor instead of three. The limits in dollars for a run and a day are unchanged |
| 2026-12-27 | Reading a repository no longer stands still for 30 seconds: one of GitHub's four file addresses does not answer from our server, and Radar now goes to the next address after 3 seconds (`core/github.py`) |
| 2026-12-27 | The model that plans and writes the fix is asked to think less (`strong_effort="low"`, as in Trust and Blueprints). Before, the plan step took between 2 and 111 seconds for the same small repository. The model that investigates each line is unchanged |

## Open items

- Verified provider changelog feeds still to be added to `radar/sources.toml`.
