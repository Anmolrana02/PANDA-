<!-- Project overview, architecture, evaluation numbers and demo steps. -->

# PANDA

Audits a health insurer's provider directory: one case per provider NPI,
evidence from approved sources, deterministic scoring, human review.
See `docs/spec.md` and `docs/architecture.md`.

## How it works

One case per provider runs seven steps in a LangGraph graph:

plan evidence -> collect -> validate -> score -> route -> write ledger -> outreach

- Only the evidence adapters (`agent_plane/evs/`) call the internet: CAQH (a
  local file), the NPPES registry, and optionally provider websites and web
  search, where Gemini reads values out of page text.
- Validation, scoring and routing are plain deterministic code. Which source may
  be used and what it weighs come from the trust rules, never from the code.
- Uncertain findings go to a reviewer. PANDA never changes the directory.

## How good is it?

<!-- eval:start -->
Not measured yet: the hand check of the first providers is in progress.
<!-- eval:end -->

## How the evaluation works

- A fixed list of providers (10 now, 20 later) is checked by hand: for 13 fields
  each, is the directory's value right today? The person does not see the
  agent's answers. Guide: `docs/eval-labelling-guide.md`.
- The agent runs the same providers. CONFIRMED means "the directory is right",
  DISCREPANCY or FATAL_FLAW "it is wrong", CANNOT_BE_VERIFIED "no answer".
- Published numbers: how often it answers and is right then (with a 95% range),
  how many wrong values it catches, how often its flags and fixes are right, and
  how many cases it closed automatically despite a wrong value (must be 0).
- To grow to 20: `pick_providers --count 20`, `label_sheet`, fill the new rows,
  `run_eval --count 20`. Earlier answers are kept, and "first 10" stays comparable.

```
uv run --env-file .env python -m agent_plane.eval.run_eval --sources caqh,nppes
uv run python -m agent_plane.eval.export --latest   # docs/eval-results.md and the block above
```

## Demo

Five providers through the case opener and dispatcher on your machine. It needs
the eval set (`data_plane/eval/eval_set.csv`), `CASE_OPENER_API_KEY` (at least 16
characters) in `.env`, and the report table (see "Run one case").

```
docker compose up -d postgres
# first terminal: name the sources, or .env may switch on web sources, which cost credits
PANDA_ENABLED_SOURCES=caqh,nppes uv run --env-file .env python -m agent_plane.case_opener
# second terminal
uv run --env-file .env python -m agent_plane.eval.demo_run --count 5
```

In PowerShell set the sources first: `$env:PANDA_ENABLED_SOURCES='caqh,nppes'`.

It prints each case's state, route, score, coverage and number of staged actions.
Most cases ending HITL_PENDING (a reviewer must look) is expected: the CAQH data
is old. The cases and their reports stay in your local database.

## Local setup

```
uv sync                     # Python dependencies
cp .env.example .env        # then fill in the values
docker compose up -d        # local Postgres 16 (portal + checkpoints)
uv run pytest               # all tests
```

### Run one case (specs 02d-2 to 05)

```
docker compose exec -T postgres psql -U panda -d panda < data_plane/stores/sql/validation_reports.sql
# set CHECKPOINT_BACKEND, CHECKPOINT_POSTGRES_URL, DATABASE_URL, PANDA_REPRESENTATION,
# PANDA_ENABLED_SOURCES (e.g. caqh,nppes); optional: PANDA_EVIDENCE_CONCURRENCY,
# NPPES_API_URL, PANDA_CACHE_DIR (see .env.example)
uv run python -m agent_plane.graph.run_case_graph --npi <NPI> [--case-id <id>] [--case-type COVERAGE]
```

The same `--case-id` again continues a crashed case, or returns a finished
one as saved. The case asks CAQH (the local `caqh_.csv`) and the
public NPPES registry for evidence (spec 03-evidence); a source that fails comes
back as UNAVAILABLE evidence and the case goes on. Gold is compared with the
evidence (spec 04), every finding with a winning source is scored, and the case
gets a route (spec 05). The output shows the status, route, case score and
coverage, and only the last four digits of the NPI. Re-run the table file above
after pulling spec 05: it adds the route, score, coverage and staged-action
columns.

Routes (spec 05 D8, first match wins):

| Route | When | Final status |
|---|---|---|
| `fatal` | a FATAL_FLAW finding (npi_type disagrees) | HITL_PENDING |
| `expert` | a finding whose action is EXPERT | HITL_PENDING |
| `provider_outreach` | a finding that needs the provider asked | HITL_PENDING |
| `auto_confirm` | band high (>= 0.80), coverage >= 0.80, no discrepancy | CLOSED |
| `needs_review` | band high or medium (>= 0.65) | HITL_PENDING |
| `escalate` | low band, or nothing could be scored | HITL_PENDING |

CLOSED means the case needs nobody. HITL_PENDING means a reviewer must look:
the row's `staged_actions` lists one task per finding that isn't CONFIRMED
(ESCALATE, OUTREACH, REVIEW or VERIFY). PANDA never changes the directory.
With CAQH and NPPES only, most real cases land in `needs_review` (spec 05 D8).

### Case opener and dispatcher (spec 07 Parts B-C)

The HTTP API the portal uses to open a case and ask how it is going. Set
`CASE_OPENER_API_KEY` (a secret you make up, at least 16 characters; the portal
needs the same value), `CHECKPOINT_BACKEND` and `CHECKPOINT_POSTGRES_URL`.

```
docker compose up -d postgres
uv run --env-file .env python -m agent_plane.case_opener     # http://127.0.0.1:8100
```

| Call | Answer |
|---|---|
| `POST /api/v1/cases` `{request_id, npi, gold_version?}` | 201 new case, 200 the same request again |
| `GET /api/v1/cases/{agent_case_id}` | agent state, dispatch state, attempts |
| `GET /health` | `{"status": "ok", "dispatcher": "running"}` (or `off`, `not configured: ...`); 503 if Postgres is down |

The two `/api` calls need the header `X-Panda-Key`. The message shapes are in
`common/case_opener_contract.py`. The dispatcher inside it
runs the opened cases, so it also needs the settings of the `run_case` command
(`PANDA_REPRESENTATION`, `PANDA_ENABLED_SOURCES`, `DATABASE_URL`, source keys);
if one is missing, `/health` names it and cases stay PENDING. A failed case is
tried up to 3 times. Set `PANDA_DISPATCHER_ENABLED=false` to run it separately
with `uv run --env-file .env python -m agent_plane.case_opener.dispatcher`.
Evidence sources are called in the same process for now (decision 006): "only
EVS talks to the internet" is true in the code, not yet enforced by the
network. It listens on this machine only unless `--host` says otherwise.

### Portal API (spec 09, P1)

The API behind the review screen, on port 8000. It needs `DATABASE_URL`,
`PANDA_REPRESENTATION`, `PANDA_DEMO_REVIEWER` (there is no login: every
decision is saved under that name), `CASE_OPENER_URL` and the same
`CASE_OPENER_API_KEY` the case opener uses. Gold is read from `PANDA_SEED_DIR`.
First create the tables, then start it (with the case opener running):

```
docker compose up -d postgres
uv run --env-file .env alembic -c portal_plane/api/alembic.ini upgrade head
uv run --env-file .env python -m portal_plane.api            # http://127.0.0.1:8000
```

| Call | Answer |
|---|---|
| `GET /api/v1/health` | `{"status": "ok"}`, or 503 when Postgres is down |
| `GET /api/v1/providers?q=&limit=` | Gold providers by NPI prefix or part of the name |
| `POST /api/v1/audits` `{name, npis}` | 201: the audit, batches of 20, cases; the cases are then sent to the case opener |
| `GET /api/v1/audits`, `GET /api/v1/audits/{id}` | audits newest first; one audit with its batches and cases |
| `GET /api/v1/batches/{id}` | a batch, its providers in order and how many are fully actioned |
| `GET /api/v1/cases/{id}/fields` | how the case is going (pending step, failure) and, once its report exists, every finding with its evidence and allowed decisions |
| `POST /api/v1/batches/{id}/take` | take an open batch (it becomes ASSIGNED to the demo reviewer) |
| `POST /api/v1/cases/{id}/actions` | save one decision on a finding (appended, never changed) |
| `GET /api/v1/cases/{id}/history?finding_key=` | every decision on one finding, oldest first |
| `POST /api/v1/cases/{id}/retry` | send a failed case again |
| `POST /api/v1/batches/{id}/finish` | finish the batch: 409 `BATCH_INCOMPLETE` lists what is missing; escalated findings go to Expert Review, otherwise the batch closes; a second finish closes an Expert Review batch |

Every error is `{"code": ..., "message": ...}`; NPIs in errors show the last four digits only. The migration also creates
`validation_reports` if it is missing, and is safe on a database the agent
already uses. On Mac or in a container, `uv run uvicorn portal_plane.api.main:app`
works too.

### Review screen (spec 09, P2)

The Next.js app in `portal_plane/web` (Node.js 22). Its server forwards every
`/api/v1` call to the portal API at `PANDA_API_URL` (default
`http://localhost:8000`; set it in `portal_plane/web/.env.local`), so the browser
never talks to FastAPI directly. Start the portal API first, then:

```
cd portal_plane/web
npm install
npm run dev          # http://localhost:3000
npm run check        # lint, types, format, tests
```

Pages: `/` (audits), `/audits/new`, `/audits/{id}` (its batches), and
`/review/{batchId}`, the review workspace: take the batch, pick a provider, pick a
finding, read its evidence and save a decision. A provider whose case is still
running shows how far it got and refreshes every 5 seconds.

### Running everything in Docker (spec 07 Part D, spec 09 step 10)

```
docker compose --profile app up -d --build   # databases, agent :8100, portal API :8000, review screen :3000
docker compose logs -f api                   # or agent, web
docker compose --profile app down            # stop it (data stays in the volumes)
```

Open http://localhost:3000. Stop any locally started case opener, API or `npm run dev`
first: they use the same ports. All three listen on this machine only.

`docker compose up -d` still starts only the databases. The agent reads `.env`;
inside compose the database addresses, seed folder and cache folder are set for
it. The client CSVs are mounted read-only from `data_plane/seed` and are never
part of the image. With your usual `.env`, pending cases call the real sources.

The API runs its migrations when it starts and reads Gold from the same read-only
mount; the review screen reaches it at `http://api:8000` inside compose. Every push to
`main` publishes `ghcr.io/anmolrana02/panda-agent`, `panda-api` and `panda-web`
(first time only: make the two new packages public on GitHub, as for the agent).

### Deploying to Azure (spec 07 Part E)

Step by step: `docs/azure-deploy-checklist.md`.

Only the agent is deployed for now; the portal API and review screen follow
their code. Once:

1. Install the Azure CLI and run `az login`.
2. Copy `infra/azure/azure.env.example` to `infra/azure/azure.env` and fill it
   in. Never commit it.
3. Make the `panda-agent` package public (GitHub, package settings, visibility).
4. Check you are allowed to put the client's provider data in your Azure
   subscription: the deploy uploads `gold_.csv`, `caqh_.csv` and `trust.csv`.

Then, from a commit that is on `main` and whose `images` run has finished:

```
powershell -ExecutionPolicy Bypass -File infra\azure\deploy.ps1   # Windows
bash infra/azure/deploy.sh                                        # macOS
```

The agent has no public address. To see it run, set `AZ_AGENT_MIN_REPLICAS=1`,
deploy, read the log with the command the script prints, then set it back to 0.

**Take it down** (deletes everything, including the database):
`infra\azure\down.ps1` or `bash infra/azure/down.sh`.

**Cost:** the B1MS Postgres server is in the Azure for Students free list for 12
months; Container Apps has a monthly free amount; storage costs cents and the
logs are capped at 0.1 GB a day. A 20 USD budget emails you at 50, 80 and 100%.
It only warns: it does not stop anything.

### Evaluation: checking providers by hand (spec 08 Part A)

A fixed list of providers is checked by a person, without seeing the agent's
answers; later the agent is scored against it. How to make the sheet and fill it
in: `data_plane/eval/README.md`. The sheet holds real NPIs and stays on your
machine.

### Web sources (spec 06, decision 005)

Add `provider_website` and/or `google_search` to `PANDA_ENABLED_SOURCES` and set
`FIRECRAWL_API_KEY`, `GEMINI_API_KEY` and `GEMINI_MODEL` (a model your key can
use, e.g. `gemini-3.8-flash`). A missing key is refused before the case starts.
To read the settings from `.env`:

```
uv run --env-file .env python -m agent_plane.graph.run_case_graph --npi <NPI>
```

- **Provider Website** reads the web addresses in Gold (at most 3). Most are
  organisation home pages that don't name the provider, so it often finds nothing.
- **Google Searches** is served by Firecrawl search, not by Google: one query
  from the name, degree, city and state, and its top 5 pages.
- A page is used only if it names the provider (a search result must also show
  the NPI or an office zip or city), and every value Gemini returns must be
  backed by the page text. Web offices only check Gold offices.
- Cost per provider: about 1 Firecrawl credit per website page, about 7 for a
  search, and one Gemini call per web source.
- Pages and search results are cached in `<PANDA_CACHE_DIR>/web/` for
  `PANDA_WEB_CACHE_DAYS` days (default 7; 0 = always fetch). A cache hit costs
  no Firecrawl credits. The cache holds real page text: it is gitignored.

### Knowledge graph (spec 06 Part E)

Saved reports are loaded into a local Neo4j after cases have run; the agent
graph never writes to it. Only keys, statuses and field names are copied (NPIs,
office ids and cleaned addresses), never values, names or phones.

Set in `.env`: `NEO4J_URI=bolt://localhost:7687`, `NEO4J_USER=neo4j` (the
container creates only this user), `NEO4J_PASSWORD` (8 characters or more).
Set the password before the first start: the volume keeps it. Without one the
container uses `panda-local-only`.

```
docker compose up -d neo4j      # browser: http://localhost:7474
uv run --env-file .env python -m data_plane.kg.loader --all       # or --case <id>
uv run --env-file .env python -m data_plane.kg.queries shared-addresses
uv run --env-file .env python -m data_plane.kg.queries reported-only
uv run --env-file .env python -m data_plane.kg.queries disagreements
```

- `shared-addresses`: addresses with 5 or more providers.
- `reported-only`: offices Gold doesn't have, and which sources reported them.
- `disagreements`: providers whose sources don't report the same offices.

Loading a case again changes nothing. Queries use each provider's newest case.
A remote `NEO4J_URI` (such as Neo4j Aura) would send NPIs and office addresses
to that service. Real-database test:
`NEO4J_TEST_URI=bolt://localhost:7687 uv run --env-file .env pytest -m neo4j`.

### Tracing (LangSmith, decision 003 and spec 02e)

- Off unless `LANGSMITH_TRACING=true`. Then `LANGSMITH_API_KEY` is required
  (the command refuses to start without it). `LANGSMITH_PROJECT` defaults
  to `panda`.
- Each case run makes one trace, `case-<case_id>`, with the 7 steps, their
  timing and our metadata (case id, the three pinned versions, code version,
  case type, the NPI's last four digits, representation).
- Never sent: step inputs and outputs (hidden in code), error messages (only
  the error type, e.g. `RuntimeError: message hidden`), secrets from the
  environment. Tests never send to LangSmith.
- A reviewer of a trace sees: the steps and their timing; the versions the case
  was pinned to; `evidence-sources`, per source how many results came back
  ("not found" included) and how many were unavailable; for web sources, page counts and each Gemini call with its
  token counts. Cost is not shown (LangSmith leaves that column empty), and no
  provider data is there.

### Postgres and checkpoints (decision 004)

- One `postgres:16` container serves both planes: portal tables in database
  `panda`, LangGraph checkpoints in `panda_checkpoints`.
- `infra/docker/postgres-init/01-checkpoints.sql` creates `panda_checkpoints`.
  Postgres runs it **only on the first start with an empty data volume**. If
  the volume already existed, create the database once by hand:

  ```
  docker compose exec postgres createdb -U panda panda_checkpoints
  ```

- Validation reports are saved in the table defined in
  `data_plane/stores/sql/validation_reports.sql` (database `panda`, setting
  `DATABASE_URL`). The teammate's first Alembic migration runs that file.
- `CHECKPOINT_BACKEND` must be set to `memory`, `postgres` or `cosmos`
  (cosmos is not set up yet). The checkpoint tables are created automatically
  when the checkpointer opens.
- The tests marked `postgres` run only when `PANDA_TEST_POSTGRES_URL` is
  set (CI sets it):

  ```
  PANDA_TEST_POSTGRES_URL=postgresql://panda:panda@localhost:5432/panda_checkpoints uv run pytest -m postgres
  ```
