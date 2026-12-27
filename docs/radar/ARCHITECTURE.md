# Radar: architecture

Every page and option, with limits and safe answers: [OPTIONS.md](OPTIONS.md).

How Radar (`radar.naveenlabs.tech`) is built, secured and run. This document covers Radar only. What was built and
when: [`HISTORY.md`](HISTORY.md). A visual walkthrough for presenting: [`explainer.html`](explainer.html) (open it in a
browser; the 3D views need an internet connection for three.js).

Last reviewed: 2026-12-27.

## 1. What Radar does

| Feature | Where | How |
|---|---|---|
| Libraries | `/`, `/library/<pypi or npm>/<name>` | The libraries Radar follows, sorted by what breaks for the version you pick, and every change between two versions; `web/radar_board.py` reads `upgrade.json`, no model |
| Daily digest | `/digest`, `/digests/<date>`, `/archive`, `/c/<date>/<cluster>` | Releases, API changes and advisories of tracked AI libraries, clustered and ranked by code; a model writes short notes |
| Sources | `/sources` | Source health, the public signal formula, what is validated |
| Feed | `/feed.xml`; Subscribe box on `/sources` (`/feed` redirects there) | Every cluster of the last 14 digests for feed readers |
| Ask Radar | `/ask` | "What broke in X" and "CVEs in X" answered from data with no model; other questions search the archive and a local model answers, every sentence cited |
| Check my code: my file | `/upgrade` | A pasted dependency file is read in the browser and compared with Radar's API changes; nothing is sent |
| Trends | `/trends` | Weekly counts per entity plus one validated model note |
| Check my code: my GitHub repo (the upgrade agent) | `/upgrade#repo` (`/agent` redirects there) | Finds code in a public repository that breaks when the tracked libraries are upgraded (section 4) |
| Hand over to Trust | on a finished run page | For a repository that uses MCP: Trust's red team attacks its tools, asked over A2A (section 4). Built 2026-12-27 |

The rule that runs through all of it: **models explain, code decides.** Impact, signal and every number come from
code; a model sentence is kept only when it cites real items.

## 2. Containers and data

```mermaid
flowchart LR
    visitor(["Visitor"]) --> proxy["reverse proxy<br/>TLS, Host: radar."]
    proxy --> web["radar-web<br/>FastAPI + Jinja, read-only image"]
    web --> rel[("published release<br/>digests, api_changes.json,<br/>upgrade.json, surface.json")]
    web -- "agent runs, reports,<br/>admin decisions, settings" --> db[("SQLite (WAL)<br/>radar volume")]
    batch["radar-batch<br/>job worker"] --> db
    batch -- "atomic publish" --> rel
    batch -- "releases, advisories" --> src["package registries,<br/>GitHub, advisory feeds"]
    batch -- "digest notes,<br/>daily $ cap" --> or["OpenRouter"]
    web -- "agent models" --> or
    web -- "/ask answers +<br/>embeddings" --> ollama["Ollama on the<br/>Docker network"]
    batch -- heartbeat --> kuma["uptime monitor<br/>KUMA_PUSH_URL"]
```

- **web** serves published data, answers `/ask` and `/api/report`, and runs the upgrade agent on background threads.
- **batch** runs the durable job worker (leases, cached stages, backoff, dead-letter).
- Radar's published data volume can be mounted read-only by other apps; Radar itself reads nobody else's data.
- `/ask` needs an Ollama server reachable on the Docker network (`OLLAMA_URL`); without it, data answers still work
  and model answers say the model is unavailable.

## 3. The digest pipeline (batch)

```mermaid
flowchart LR
    collect["radar.collect<br/>every 3 h"] --> store[("releases,<br/>versions")]
    surface["radar.apisurface<br/>every 6 h"] --> diff[("API snapshots<br/>and diffs")]
    adv["radar.advisories<br/>every 6 h"] --> advs[("advisories")]
    backfill["radar.apibackfill<br/>daily, 40 downloads"] --> diff
    store & diff & advs --> digest["radar.digest<br/>nightly"]
    digest --> cluster["cluster + score<br/>(code)"] --> notes["model notes<br/>(schema + citation checked)"]
    notes --> pub["immutable release<br/>CURRENT flips"]
    aux["radar.aux every 6 h"] --> pub2["packages.json, upgrade.json,<br/>supersessions.json"]
    trends["radar.trends weekly"] --> pub3["trends"]
    errata["radar.errata"] --> pub4["errata.json"]
```

- **Digest notes:** one paid model on OpenRouter (`BATCH_MODEL`, data collection denied) under a daily dollar cap
  (`BATCH_DAILY_USD`, default $0.03). If the cap closes or the model is unavailable past the deadline, the digest is
  published with the computed facts and notes marked "unsynthesized"; if fewer than 80% of official sources answered
  it is marked "partial". Published digests are never rewritten; corrections are errata.
- **API coverage:** `radar.apibackfill` snapshots about two years of minor releases per tracked package, and
  `api_changes.json` holds every version step uncapped, so the upgrade report and agent can chain changes across
  versions.
- **Sources:** `radar/sources.toml` (packages, feeds, starter packages); entity names in `radar/entities.toml`;
  unknown entities a model names wait in `/admin` to be aliased.
- **Publishing:** files plus a SHA-256 manifest, then `CURRENT` flips; web verifies before serving; 10 releases kept.

## 4. The upgrade agent (`/agent`)

```mermaid
flowchart LR
    input["repo URL or<br/>pasted dependency file"] --> fetch["fetch_inputs"] --> parse["parse_deps<br/>requirements, pyproject,<br/>package.json, locks"]
    parse --> ground["ground<br/>Radar's API changes"] --> index["index_code<br/>Python + TS usage"]
    index --> plan["plan (model)"] --> inv["investigate loop (model)<br/>read-only tools"]
    inv --> verify["verify (code)<br/>quote must be on the cited line"]
    verify --> report["report (model)<br/>route, difficulty, security,<br/>patch, checklist"]
```

- LangGraph graph; everything except plan, investigate and the report text is plain Python.
- **Models:** `AGENT_FAST_MODELS` and `AGENT_STRONG_MODELS` on OpenRouter (DeepSeek, GLM; data collection denied);
  `AGENT_PUBLIC_MODELS` may list a free model used only for public-repository runs, never for pasted files.
- **Limits** (defaults in `.env`, changeable from the owner's console): $0.05 and about 3 minutes per run (plus 45 s
  kept for the report), 8 candidates, 30 tool calls; runs per visitor per day; runs at once and a queue; a daily cap
  (`AGENT_DAILY_USD`, default $1.00; currently overridden to $0.25).
- **Repository content is untrusted:** fenced in prompts; tools only read the fetched snapshot; nothing from a
  repository is ever executed.
- **Tools over MCP** (built and deployed 2026-12-24): the investigator's file tools (`ReadLines`, `FindUsages`) stay local,
  so a visitor's code never leaves the process. Radar's own data comes from its MCP server through the SDK's in-memory
  client: `radar_api_changes` and `radar_migration_notes`, with names and schemas read from `tools/list`. A call has 5 seconds;
  an error comes back as text and costs one turn. Same limits as before.
- **Tool list check:** with `TRUST_MCP_URL` set, Trust's `check_tools` checks the list (only the list is sent) before the first
  run, and the answer is kept for the process by the list's SHA-256. A critical finding turns the MCP tools off and the agent
  works from the change text it already has. If Trust does not answer, the run continues and the trace says so; a list from
  someone else would have to fail closed.
- **Shared agent runtime** (`core/agent/`): gateway with budgets, backup model and real cost; run store and runner;
  server-sent events that survive a reload; recorded runs replay at no cost (`showcase=1`). A restart marks runs in
  flight as failed. Visitor keys are salted hashes.

### Handover to Trust over A2A (built 2026-12-27)

Radar knows what an upgrade breaks. Trust knows what can be attacked. When a finished repository run found an MCP library (`mcp`,
`fastmcp` or `@modelcontextprotocol/sdk`), the run page offers to hand the repository to Trust's red team. The visitor ticks "I may
test this repository" and presses "Hand over to Trust". Radar's server is the A2A 1.0 client (`radar/agent/a2a_client.py`, official SDK
`a2a-sdk` 1.4.1).

```mermaid
sequenceDiagram
    participant V as Visitor's page
    participant R as Radar web
    participant T as Trust red team
    V->>R: hand over, with consent
    R->>T: read the agent card, check skill and host
    R->>T: SendMessage (repository address), return at once
    T-->>R: task id, submitted
    R->>R: save the task id with the run
    loop until the task has ended
        V->>R: how far is it?
        R->>T: GetTask
        T-->>R: working, with the step, each model's results so far and the live page
    end
    T-->>R: completed, with the report
    R->>R: check the form, save the result
    R-->>V: grade, attacks, link to the full report
```

- **What the page shows:** Trust's six steps with their times, a table with one row for each attack and one column for each model, and a link to
  watch the run live on Trust. Each cell fills when that model is done, and a second row shows the same attack after Trust's suggested change.
  At the end the grade stands above the same table. "How the two agents talked" lists every question and answer with its time. The page asks
  every 1.5 seconds; Radar asks Trust at most every 1.4 seconds, also with several tabs open.
- **Why A2A here and MCP above:** `check_tools` is a tool, one call with one answer. The red team is an agent: minutes of work, its own
  limits, and it may refuse. That needs a task with a status.
- **Why Radar asks again and is not called back:** a webhook needs a public address, proof that the call is real and a retry. For one task of
  a few minutes a small question every few seconds is simpler and cannot get lost.
- **One task for each run:** the task id is saved as a run event under one write lock, so a second press, also from another tab, shows the
  same task. The message has an id of its own, and Trust answers a repeated message with the same task. The final result is saved too, and
  then Trust is not asked again.
- **What is sent:** the public repository address and the consent. No finding, no file, nothing about the visitor.
- **The answer is not trusted:** it must fit a schema, it is shown as text only, and a report link to any other host is dropped.
- **If Trust is down, slow, off or at its limit:** every call has a time limit, and the page says so in one sentence. Radar's own result
  does not change.
- **How long it stays:** Trust deletes its run after 7 days. Radar keeps grade and attacks as long as its own run, 30 days.
- **Cost:** no model call on Radar's side. Trust pays for its run inside its own limits. All of Radar's visitors count as one caller there.
- **Off switch:** `TRUST_A2A_URL` empty (the default). Then nothing is offered.

### Radar's MCP server (built and deployed 2026-12-24)

`radar/mcp_server.py`: `build_server(data)` gives four read-only tools over the published release. No model, no storage, no
login. Inputs are pattern-checked and length-limited; long results are cut and carry a `left_out` count. The web app serves it
at `/mcp` when `MCP_ENABLED=1`, and `/sources` then shows the address.

| Tool | Returns | At most |
|---|---|---|
| `packages()` | Tracked packages and their latest version | 200 |
| `api_changes(package, from_version, symbol="")` | Breaking changes, then deprecations, up to the latest tracked version | 50 |
| `migration_notes(package)` | Published before and after examples | 5 |
| `advisories(package)` | Advisories, worst first, with affected and fixed versions | 20 |

## 5. Owner controls

Stored in Radar's own database (`core/control/`): `agent.enabled`, `agent.daily_usd`, `agent.run_usd`,
`agent.per_ip_day`, `agent.concurrent`, `agent.queue`; `batch.enabled`, `batch.daily_usd`; `global.brake_pct` (pause
paid work past this % of the OpenRouter key's weekly limit, default 90); `global.stop_all`. The value in effect is the
`.env` default unless overridden; every change is stored with a note. The owner's private console uses
`/internal/control` (404 through the proxy, without the token, or when `CONTROL_TOKEN` is unset).
Its report also lists the latest 20 agent runs and batch jobs as metadata only (when, mode, outcome, duration, cost,
job type, a short error); never the visitor's input, their hashed address, the job payload or the run id, which is the
private result link.

## 6. Security

| Threat | Control |
|---|---|
| Interception | TLS; HTTP to HTTPS; HSTS one year with subdomains |
| Script injection | Strict CSP, no inline code; auto-escaping templates |
| Clickjacking | `frame-ancestors 'none'`, `X-Frame-Options: DENY` |
| Flooding | Per-IP limits (`/api/ask` 10 a minute, `/api/report` 5 a minute, agent runs per day), capped bodies, concurrency gate |
| Runaway model spend | Per-run budget before every call; daily caps; weekly brake; stop-all; the key's own weekly limit |
| Admin takeover | `/admin` 404 without a 16+ character password; rate-limited, constant-time, same-origin |
| Prompt injection from release notes or repositories | Untrusted text fenced and labelled; schema-checked output; citation and quote checks in code |
| A wrong or hostile answer from the other agent | The agent card must name the skill and the configured host; schema check; text shown as text; links only to that host |
| Visitor privacy | The picked versions and the libraries from a checked file live in the browser only; `/upgrade` never uploads the file |
| Container breakout | Non-root, read-only web filesystem, no capabilities, `no-new-privileges`, CPU and memory limits |
| Leaked secrets | `.env` / `batch.env` on the server only (mode 600); GitHub token fine-grained, public read only |

## 7. Reliability

| Failure | What happens |
|---|---|
| web unhealthy | `/healthz` fails; external probe alerts; restart the container |
| Crash | `restart: unless-stopped`; leased jobs return; agent runs in flight marked failed |
| A source fails | Source health on `/sources` and `/admin`; the digest is labelled "partial" below 80% |
| Daily cap or model outage | Digest published with facts and "unsynthesized" notes |
| Rate limit (OpenRouter or GitHub) | Retry after the provider's reset; GitHub token raises the limit |
| Trust cannot take a handover | One sentence on the run page with the reason; the upgrade result stays |
| Weekly budget nearly used | Brake pauses new agent runs and digest notes with a message |
| Bad release | Hash check refuses it; point `CURRENT` back |
| Worker silent | Heartbeats stop; the uptime monitor marks the worker down after about 30 minutes |

Data: one SQLite database (WAL) in Radar's volume, backed up nightly by the server's backup job.

## 8. Operations

Written in ASD-STE100 style (Simplified Technical English): one instruction in each step, active voice, short
sentences. Do all the steps on the server, as root.

### Procedure 1: Deploy a new version

1. Go to the Radar folder:

   ```bash
   cd /opt/radar
   ```

2. Write down the current commit. You need it if you must go back (Procedure 2).

   ```bash
   git rev-parse --short HEAD
   ```

3. Get the new version:

   ```bash
   git pull
   ```

4. Build and start the app:

   ```bash
   docker compose up -d --build
   ```

5. Make sure that the web container is healthy. Do this command until it shows `healthy` (about 30 seconds).

   ```bash
   docker inspect -f '{{.State.Health.Status}}' radar-web-1
   ```

6. Make sure that the worker started without errors. The command must show `0`.

   ```bash
   docker logs --since 2m radar-batch-1 2>&1 | grep -c Traceback
   ```

   If the command shows more than `0`, read the log (`docker logs --since 2m radar-batch-1`). A missing package
   usually means that `requirements.txt` was not made again after a dependency change.

7. Make sure that the public site answers. The command must show `200`.

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' https://radar.naveenlabs.tech/healthz
   ```

8. Do this step only on the first deploy. Fill the API history. Do this command three times. Each time downloads more old versions.

   ```bash
   docker exec radar-batch-1 python -m radar.cli backfill
   ```

### Procedure 2: Go back to the previous version

Use this procedure if Procedure 1 fails at step 5, 6 or 7.

1. Go to the Radar folder (`cd /opt/radar`).
2. Get the commit that you wrote down in Procedure 1, step 2:

   ```bash
   git checkout <commit>
   ```

3. Do Procedure 1, steps 4 to 7 again.

### Procedure 3: Stop the upgrade agent immediately

Use this procedure if the agent costs too much or gives bad results. The agent stops when any one of its switches is
off. Runs that started before continue to their limits.

1. Open `https://radar.naveenlabs.tech/admin` and log in.
2. Push "Turn live runs off".
3. Open `https://radar.naveenlabs.tech/upgrade`. Make sure that it shows "Live runs are paused".

To keep the agent off after a restart, also set `AGENT_ENABLED=0` in `/opt/radar/.env`. Then do this command:

```bash
docker compose up -d --force-recreate web
```

CAUTION: If the owner's control console has an override that sets `agent.enabled` to on, the `.env` value has no
effect. The switch in `/admin` always works.

To stop all paid work in Radar (agent and batch), set "stop all" in the control console.

### Settings

`.env.example` lists every setting. Shared code comes from the `atlas` monorepo (`CORE_VERSION`; `scripts/sync_core.py --check`).

## 9. Quality gates

- About 860 tests in CI on every push.
- Diff evaluation (`python -m evals.radar_eval`); agent evaluation (`python -m evals.radar_agent_eval`: precision at
  least 0.9, recall at least 0.8 offline; `--live` with real models before a deploy).

## 10. Known limits

- Model-proposed patches are suggestions; check them against the listed API changes.
