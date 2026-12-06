# Feature spec: 07 - case opener, dispatcher, Docker images and Azure deploy

Save as `docs/specs/07-infra.md`.
Owner: Anmol (solo). Phase in plan.md: 7. Status: draft v1 (2026-12-05 10:40).
Checked against the repo (main @ 819e703, spec 04 Parts A-C merged) and the
teammate's spec P1 (what the portal needs from this phase: N1-N5).
One spec per phase, **one PR per part**: A → B → C → D → E. **Part F is for
later** (Service Bus), not today.
Parts A-C can start now (they don't need specs 05/06). Part D needs P1/P2's
first parts for the portal images; build the agent image first.

## What Phase 7 delivers

- The portal can **open a case** for an NPI over HTTP and **ask how it is
  going**, exactly as P1 expects (N1-N5).
- A **dispatcher** hands opened cases to the agent graph under a lease,
  retries them a bounded number of times, and records why one failed.
- **Docker images** for the agent, the portal API and the review screen, and
  one `docker compose` command that runs the whole system locally.
- An **Azure deploy** (Container Apps + Postgres) from one script, with a
  spending alert.
- Later (Part F): Service Bus between the graph and the evidence sources.

## Decisions

Claude's defaults unless marked [Anmol]. Change any before building.

- D1. **Service Bus: cut today, built later** [Anmol]. Today the graph calls
  the source adapters in the same process (as now). Part C puts a small
  "transport" seam in front of the adapters so Part F can swap in Service
  Bus without touching the graph. Recorded in decision 006. Honest note for
  the README: until Part F, "only EVS talks to the internet" is true in the
  code (only adapters make web calls) but not enforced by the network.
- D2. **One agent container, two jobs.** The case opener (FastAPI) and the
  dispatcher (a background loop) run in the same process by default
  (`PANDA_DISPATCHER_ENABLED=true`); the dispatcher can also run alone
  (`python -m agent_plane.case_opener.dispatcher`). One container app in
  Azure instead of two.
- D3. **Where agent cases are recorded:** a table `agent_cases` in the
  agent's own database (`panda_checkpoints`, same server as the portal's
  `panda`), behind a `CaseRegistry` interface so Cosmos DB can replace it
  later (same idea as decision 004). Not in the portal's database: the
  portal only talks to the case opener over HTTP (guide 2.1).
- D4. **The agent state shown to the portal is read from the checkpoint**
  (the graph's own saved state), so it is never out of step with the graph.
  No checkpoint yet → CREATED. Checked: reading the last checkpoint's
  `status` straight from the saver works with langgraph 1.2.25.
- D5. **Versions are pinned when the case is opened** (Gold fingerprint,
  trust-matrix and supplement versions, stored in `agent_cases`). If they
  changed before the first run, the case is EXHAUSTED with reason
  "versions changed since the case was opened" (guide: dispatch is
  session-pinned). After the first run, run_case's own check applies.
- D6. **Retries:** at most 3 attempts (`PANDA_DISPATCH_MAX_ATTEMPTS`), waiting
  10 s then 60 s. Known permanent errors (NPI no longer in Gold, versions
  changed, rule version mismatch) go to EXHAUSTED at once. Anything else is
  retried, because the graph resumes from its last checkpoint. If the
  runtime can't start (a missing key or setting), the dispatcher claims
  nothing, cases stay PENDING and `/health` says why (guide 9.2:
  "configuration gaps keep work pending rather than canceling it").
- D7. **Failure reasons never hold provider data:** the error type plus a
  fixed sentence, never `str(error)` (02e found NPIs inside error messages).
- D8. **CANCELLED is not used** by this phase (the graph never sets it,
  02b). A dead case shows as dispatch EXHAUSTED, which P1 already treats as
  failed.
- D9. **Portal → case opener security:** the agent app is internal-only in
  Azure (no public address), and every call carries header `X-Panda-Key`
  equal to `CASE_OPENER_API_KEY`. **Tell the teammate:** P1's
  `HttpCaseOpener` must send this header and `PortalSettings` gains
  `CASE_OPENER_API_KEY`.
- D10. **Windows:** the case opener is started through its own `__main__`,
  which runs uvicorn inside `common/aio.py: run_async`, because psycopg
  refuses Windows' default event loop. **Tell the teammate:** the portal API
  uses psycopg too; if it is ever run on Windows, start it the same way.
- D11. **Images go to GitHub Container Registry** (free for this public
  repo), built by a GitHub Actions workflow, so Anmol needs no Docker push
  from Windows and Azure needs no paid registry.
- D12. **Azure shape:** Container Apps (consumption plan) for agent, api and
  web; Azure Database for PostgreSQL Flexible Server, Burstable B1MS (the
  student offer lists 750 free hours a month of this size for 12 months);
  an Azure Files share holding the client CSVs, mounted read-only (the CSVs
  are never in an image or in git); a budget alert. Neo4j stays local (the
  graph demo runs from the laptop). Everything is written in Bicep, so a
  deploy can be repeated safely.
- D13. **Region:** Azure for Students only allows deploying to a short list of
  regions, different per student (usually five, set by a Microsoft policy).
  The region is a deploy setting; see "Before you deploy".

## Settings and keys (`.env`)

| Setting | Part | Meaning |
|---|---|---|
| `CASE_OPENER_API_KEY` | B | shared secret between portal and case opener; you make it up (e.g. 32 random characters). **The teammate needs the same value.** |
| `PANDA_SEED_DIR` | B | folder with the client CSVs; empty = `data_plane/seed` (as today) |
| `PANDA_DISPATCHER_ENABLED` | C | `true` (default) / `false` |
| `PANDA_DISPATCH_CONCURRENCY` | C | cases run at once, default 2 |
| `PANDA_DISPATCH_MAX_ATTEMPTS` | C | default 3 |
| `PANDA_DISPATCH_LEASE_SECONDS` | C | default 120 |
| Azure values | E | in `infra/azure/azure.env` (gitignored; `azure.env.example` committed): `AZ_LOCATION`, `AZ_RESOURCE_GROUP`, `AZ_PREFIX`, `AZ_BUDGET_EMAIL`, `AZ_PG_ADMIN_PASSWORD`, plus the existing keys (Gemini, Firecrawl, LangSmith, case opener key) |

No new paid accounts. Azure for Students credit is used for Part E.

---

## Part A - shared contract and the case registry

A1. `common/case_opener_contract.py` (P1 N5: both sides import it):
    - `OpenCaseRequest`: `request_id` (1-100 characters, letters, digits,
      `.`, `_`, `-`), `npi` (`Npi`), `gold_version: str | None`;
    - `OpenCaseResponse`: `agent_case_id`, `created: bool`;
    - `CaseProgress`: `agent_case_id`, `agent_state: AgentCaseState`,
      `dispatch_state: DispatchState`, `attempts: int`,
      `failure_reason: str | None` (at most 200 characters),
      `finished_at: AwareDatetime | None`;
    - `CaseOpenerErrorCode` StrEnum: NOT_IN_DIRECTORY,
      GOLD_VERSION_CHANGED, REQUEST_ID_REUSED, TRY_AGAIN, NOT_FOUND,
      INVALID_INPUT, UNAUTHORIZED;
    - `CaseOpenerError` body: `{code, message}`.
    All frozen Pydantic models, like the other contracts.
A2. `data_plane/stores/sql/agent_cases.sql` (created on every open, like the
    checkpoint tables):
    `agent_cases(case_id text PK, request_id text UNIQUE NOT NULL,
    npi char(10) NOT NULL, gold_version text NOT NULL, trust_matrix_version
    text NOT NULL, supplement_version text NOT NULL, dispatch_state text NOT
    NULL DEFAULT 'PENDING', attempts int NOT NULL DEFAULT 0, lease_owner text,
    lease_until timestamptz, next_try_at timestamptz NOT NULL DEFAULT now(),
    failure_reason text, created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz)`, plus an index on
    `(dispatch_state, next_try_at)`.
A3. `data_plane/stores/case_registry.py`: `CaseRegistry` Protocol,
    `PostgresCaseRegistry` (psycopg pool on `CHECKPOINT_POSTGRES_URL`) and
    `MemoryCaseRegistry` (tests). Methods:
    - `create_or_get(row) -> (AgentCaseRow, created: bool)`:
      `INSERT ... ON CONFLICT (request_id) DO NOTHING`, then read;
    - `get(case_id) -> AgentCaseRow | None`;
    - `claim(owner, limit, lease_seconds) -> list[AgentCaseRow]`: picks rows
      that are PENDING with `next_try_at <= now()`, or DISPATCHING with an
      expired lease, oldest first, `FOR UPDATE SKIP LOCKED`; sets
      DISPATCHING, the lease, `attempts + 1`;
    - `renew(case_id, owner, lease_seconds) -> bool`;
    - `finish(case_id, owner, finished_at)` → DONE;
    - `retry_later(case_id, owner, next_try_at, reason)` → PENDING;
    - `exhaust(case_id, owner, reason)` → EXHAUSTED.
    Every state change is checked with `common/states.py`
    (`require_transition`), and every write after `claim` requires
    `lease_owner = owner` (a worker whose lease ran out can't overwrite the
    new owner's result).
A4. `agent_plane/graph/run_case_graph.py: read_case_status(saver, case_id)
    -> AgentCaseState | None`: the `status` of the case's last checkpoint
    (`saver.aget_tuple`), or None if there is none.
A5. Tests:
    - contract: request id with a space / 101 characters refused;
      failure_reason over 200 characters refused;
    - registry (memory and `postgres`): the same request id twice → one row,
      `created` False the second time; two workers claiming at once never
      get the same case (`postgres`, two connections); an expired lease can
      be claimed again and the old owner's `finish` is refused; moves outside
      `DISPATCH_MOVES` are refused; SQL file run twice;
    - `read_case_status`: None before a run; HITL_PENDING after a skeleton
      run with the memory saver.

---

## Part B - the case opener service and HTTP API (agent_plane/case_opener/service.py, app.py, __main__.py)

B1. `CaseOpenerService(registry, seed_dir, trust_path, supplement_path)`:
    - `open(req) -> OpenCaseResponse`:
      1. existing row with this request id → same NPI: return it
         (`created` False, nothing new, P1 N2); different NPI →
         REQUEST_ID_REUSED;
      2. NPI not in Gold (`get_gold_record` raises `ProviderNotInDirectory`)
         → NOT_IN_DIRECTORY;
      3. `req.gold_version` given and ≠ `gold_fingerprint` now →
         GOLD_VERSION_CHANGED;
      4. otherwise a new row: case id made the same way as the command does
         (`case-<hex>`), versions pinned (D5), PENDING; `created` True.
    - `progress(case_id) -> CaseProgress`: the registry row + D4's agent
      state (None → CREATED); unknown id → NOT_FOUND.
B2. HTTP (`create_app(settings, registry=None, saver=None, runtime=None)`;
    tests pass fakes):
    | Method and path | Answer |
    |---|---|
    | `POST /api/v1/cases` body `OpenCaseRequest` | 201 new / 200 existing, `OpenCaseResponse` |
    | `GET /api/v1/cases/{agent_case_id}` | 200 `CaseProgress` |
    | `GET /health` | 200 `{"status": "ok", "dispatcher": "running"/"off"/"not configured: <setting>"}`; 503 if Postgres is down |
    Errors as `CaseOpenerError` JSON: 401 UNAUTHORIZED (missing or wrong
    `X-Panda-Key`, compared in constant time; `/health` needs no key),
    404 NOT_IN_DIRECTORY / NOT_FOUND, 409 GOLD_VERSION_CHANGED /
    REQUEST_ID_REUSED, 422 INVALID_INPUT (FastAPI's own 422 turned into
    this shape), 503 TRY_AGAIN (Postgres unreachable). Messages never hold a
    full NPI (last four digits at most).
B3. `CaseOpenerSettings.from_env`: `CASE_OPENER_API_KEY` (SecretStr,
    required, at least 16 characters), `CHECKPOINT_POSTGRES_URL`,
    `PANDA_SEED_DIR`; a missing one → `CaseOpenerConfigError` naming it.
B4. `PANDA_SEED_DIR`: one helper `seed_dir_from_env()` in
    `data_plane/seed/load_seed.py` (empty → today's folder); trust path =
    seed dir / trust.csv. The run_case command and the case opener use it
    (the supplement stays in `data_plane/policy/`, which is in git).
B5. `python -m agent_plane.case_opener` starts uvicorn on port 8100 inside
    `run_async` (D10). Port 8100 so it doesn't clash with the portal API on
    8000.
B6. Tests (`agent_plane/tests/test_case_opener.py`, gold_mini, memory
    registry):
    - new case → 201, PENDING, versions pinned;
    - same request id again → 200, same id, still one row;
    - same request id, other NPI → 409 REQUEST_ID_REUSED;
    - unknown NPI → 404 NOT_IN_DIRECTORY, and the message shows only the
      last four digits;
    - wrong Gold pin → 409 GOLD_VERSION_CHANGED; no pin → accepted;
    - no key / wrong key → 401; `/health` without key → 200;
    - progress before any run → CREATED / PENDING;
    - `postgres`: registry down → 503 TRY_AGAIN.

---

## Part C - the dispatcher and the shared runtime (agent_plane/case_opener/dispatcher.py, agent_plane/graph/runtime.py)

C1. **Runtime** (`agent_plane/graph/runtime.py`): `open_runtime(environ)` is
    an async context manager giving a `Runtime` with
    `async run(request: CaseRequest) -> CaseState`. It opens what the run_case
    command opens today (checkpointer, report store, adapters, tracer,
    and from spec 05 the policy) once, and closes them at the end. The
    run_case command is changed to use it (its tests keep passing).
C2. **Transport seam** (for Part F): `agent_plane/evs/transport.py`,
    `EvidenceTransport` Protocol with
    `async fetch(request: EvidenceRequest) -> EvidenceBundle`, and
    `InProcessTransport(adapters)` that calls today's `retrieve`.
    `make_collect_step` takes a transport instead of the adapters map. No
    behaviour change: the existing collect tests pass unchanged apart from
    construction.
C3. **Dispatcher** `Dispatcher(registry, runtime, settings, owner)`; `owner`
    = host name + process id. Loop, every 2 seconds:
    - claim up to (concurrency − running) cases;
    - for each: if it has never run and its pinned versions differ from
      today's → `exhaust` (D5); else `runtime.run(CaseRequest(case_id, npi))`
      while a side task renews the lease every lease/3 seconds;
    - finished (CLOSED / HITL_PENDING) → `finish`;
    - `ProviderNotInDirectory`, `PinnedVersionChanged`, `RuleVersionMismatch`
      → `exhaust` with "<ErrorType>: cannot succeed on retry";
    - any other exception → attempts < max: `retry_later` (10 s after the
      1st attempt, 60 s after the 2nd) with "<ErrorType>: will retry";
      otherwise `exhaust` with "<ErrorType>: out of retries".
    Stopping: no new claims, running cases get 30 seconds, then their leases
    simply run out and another worker resumes them from the checkpoint.
C4. Started from the case opener's lifespan when enabled; `/health` reports
    its state. If `open_runtime` fails with a config error, the dispatcher
    stays off with "not configured: <setting>" and cases stay PENDING (D6).
C5. Tests (`agent_plane/tests/test_dispatcher.py`; memory registry, fake
    runtime unless marked):
    - a PENDING case runs once and becomes DONE with `finished_at`;
    - concurrency 2 with 5 cases → never more than 2 running at once;
    - fake runtime fails once with `TimeoutError` → PENDING, attempts 1,
      reason "TimeoutError: will retry"; next pass succeeds → DONE;
    - fails 3 times → EXHAUSTED "out of retries";
    - `ProviderNotInDirectory` → EXHAUSTED at once (attempts 1);
    - pinned versions changed before the first run → EXHAUSTED, runtime
      never called;
    - a lease that runs out mid-run is claimed by a second dispatcher; the
      first one's finish is refused;
    - no failure reason ever contains the NPI (checked on all cases above);
    - end to end (gold_mini, memory saver, fake store, fake NPPES): POST a
      case, run one dispatcher pass, GET progress → HITL_PENDING (or CLOSED)
      / DONE;
    - `postgres`: the same end to end with the Postgres registry and
      checkpointer.

---

## Part D - Docker images and the full local stack (infra/docker/, docker-compose.yml, .github/workflows/images.yml)

D1. `agent.Dockerfile`: `python:3.12-slim`, `uv` copied from its official
    image, `uv sync --frozen --no-dev`, a non-root user, `PANDA_SEED_DIR=/data/seed`,
    `EXPOSE 8100`, start `python -m agent_plane.case_opener`. A health check
    on `/health`.
D2. `api.Dockerfile` (portal API, teammate's code): same base; start command
    runs `alembic -c portal_plane/api/alembic.ini upgrade head` and then
    uvicorn on 8000 (one replica, so no migration race).
D3. `web.Dockerfile` (review screen): `node:22-alpine`, two stages, Next.js
    standalone output, port 3000, `PANDA_API_URL` read at run time. **Tell
    the teammate:** `next.config` needs `output: "standalone"`.
D4. `evs.Dockerfile` stays a placeholder until Part F (its first line says
    so).
D5. `docker-compose.yml` gains a profile `app` with `agent` (8100),
    `api` (8000), `web` (3000) next to the existing `postgres` (and `neo4j`
    from spec 06). The client CSVs are mounted read-only from
    `./data_plane/seed` to `/data/seed` (they stay out of the images). Env
    comes from `.env`, with the database hosts changed to `postgres`.
    `docker compose --profile app up -d --build` runs everything;
    `docker compose up -d` still starts only the databases.
D6. `.github/workflows/images.yml`: on push to main (and by hand), builds the
    three images and pushes them to `ghcr.io/anmolrana02/panda-<name>`
    tagged with the short commit hash and `latest`, using the workflow's
    own token (no secret to add). One-time step after the first run: make
    the three packages public on GitHub (package settings → change
    visibility) so Azure can pull them without a password.
D7. `.dockerignore`: `.git`, `.venv`, `.cache`, `node_modules`, `.env*`,
    `data_plane/seed/*.csv` (CSVs must never end up in an image).
D8. Tests: `ci.yml` builds the agent image (no push) on every PR; a small
    test reads `.dockerignore` and checks the CSV and `.env` lines are there.
    Manual check for the PR: `docker compose --profile app up`, open
    http://localhost:3000, create an audit for 2 NPIs, see them finish.

---

## Part E - Azure deploy (infra/azure/)

### Before you deploy (Anmol, once)

1. Find your allowed regions: Azure portal → Policy → Assignments → "Allowed
   resource deployment regions" → parameters. Pick one from that list for
   `AZ_LOCATION`.
2. Install the Azure CLI on Windows and run `az login`.
3. Copy `infra/azure/azure.env.example` to `azure.env` and fill it in.

### Rules

E1. `main.bicep` (resource group scope), names from `AZ_PREFIX`:
    - Log Analytics workspace with a daily cap of 0.1 GB (Container Apps
      logs; the cap keeps cost near zero);
    - Container Apps environment (consumption);
    - PostgreSQL Flexible Server 16, Burstable B1MS, 32 GB, no high
      availability, SSL required, firewall rule "allow Azure services";
      databases `panda` and `panda_checkpoints`;
    - storage account + file share `seed`, mounted read-only at `/data/seed`
      in agent and api;
    - container app `agent`: internal ingress on 8100, 0.5 vCPU / 1 GiB,
      replicas 0-1;
    - container app `api`: internal ingress on 8000, 0.25 vCPU / 0.5 GiB,
      replicas 0-1, `CASE_OPENER_URL` = the agent's internal address (Bicep
      output, not typed by hand);
    - container app `web`: **external** ingress on 3000, 0.25 vCPU / 0.5 GiB,
      replicas 0-1, `PANDA_API_URL` = the api's internal address;
    - every key as a Container Apps secret, never as plain env text;
    - a budget on the resource group: 20 USD a month, email to
      `AZ_BUDGET_EMAIL` at 50%, 80% and 100%.
    Total CPU 1 vCPU, under the student quota of 4.
E2. `deploy.ps1` (Windows) and `deploy.sh` (teammate's Mac) do the same
    steps:
    1. read `azure.env`;
    2. `az group create`;
    3. `az deployment group create` with `main.bicep`, image tag = current
       short commit hash (stops with a clear message if that image isn't on
       GHCR yet: "push to main and wait for the images workflow");
    4. upload the CSVs from `data_plane/seed/` to the `seed` share;
    5. restart the agent and api revisions;
    6. print the web address.
E3. `down.ps1` / `down.sh`: deletes the resource group after asking "type
    the group name to confirm" (plan.md risk: credit running out).
E4. Cost notes in README: Postgres B1MS is in the student free list for 12
    months; Container Apps has a monthly free amount; the main paid items
    are storage (cents) and Log Analytics (capped). Replicas scale to zero
    when nobody uses the app. The portal's progress polling keeps the agent
    awake while cases run; if a case is interrupted by a scale-down, its
    lease runs out and it resumes from the checkpoint next time.
E5. Tests: `ci.yml` runs `az bicep build --file infra/azure/main.bicep`
    (lint only). `infra/azure/smoke.py --web-url ...` (manual, after a
    deploy): web home page 200; the api health through the web's forwarding
    route; one audit for 1 NPI finishes within 5 minutes.

---

## Part F - Service Bus between the graph and the sources (LATER, not today) [Anmol]

Build after the demo works. Nothing in Parts A-E depends on it.

F1. `ServiceBusTransport` (implements C2's `EvidenceTransport`): sends each
    `EvidenceRequest` as JSON to queue `evidence-requests` with
    `session_id = case_id`, `correlation_id` = the request's id; waits for
    the reply on queue `evidence-replies` (sessions on, session = case id)
    with a timeout of `PANDA_EVIDENCE_TIMEOUT_SECONDS` (default 120). Timeout
    → an UNAVAILABLE bundle ("transport: timeout"), never a case failure.
F2. `agent_plane/evs/worker.py`: the EVS service. Reads `evidence-requests`,
    runs the adapter through `retrieve`, sends the bundle back. Duplicate
    messages are safe: the reply carries the correlation id and the graph
    ignores a second reply. Bad messages go to the dead-letter queue after 5
    tries.
F3. `data_plane/stores/service_bus.py`: thin wrapper over the
    `azure-servicebus` async client (new dependency, approved with Part F).
F4. Local: the Service Bus emulator container (it needs its own SQL
    container) in a compose profile `bus`; `evs` image from
    `evs.Dockerfile`; the agent gets `PANDA_EVIDENCE_TRANSPORT=servicebus`.
    Azure: a Service Bus namespace on the **Standard** tier (sessions need
    it; Basic doesn't have them), a fourth container app `evs`, and only
    `evs` keeps the source keys (Gemini, Firecrawl). That is when "only EVS
    talks to the internet" becomes true by configuration too.
F5. Tests: the transport against a fake bus (request out, reply in, timeout,
    duplicate reply ignored); the worker with a fake bus and fake adapters;
    `live` marker for the emulator.
F6. New settings then: `PANDA_EVIDENCE_TRANSPORT` (`inprocess` default /
    `servicebus`), `SERVICE_BUS_CONNECTION_STRING`,
    `PANDA_EVIDENCE_TIMEOUT_SECONDS`.

---

## Files

- A: `common/case_opener_contract.py`, `data_plane/stores/sql/agent_cases.sql`,
  `data_plane/stores/case_registry.py`, `agent_plane/graph/run_case_graph.py`
  (read_case_status), tests
- B: `agent_plane/case_opener/service.py`, `app.py`, `__main__.py`,
  `data_plane/seed/load_seed.py` (seed_dir_from_env), `.env.example`, tests
- C: `agent_plane/graph/runtime.py`, `agent_plane/evs/transport.py`,
  `agent_plane/graph/eva/evidence_agent.py`, `agent_plane/case_opener/dispatcher.py`,
  `run_case_graph.py` (uses the runtime), tests
- D: `infra/docker/*.Dockerfile`, `.dockerignore`, `docker-compose.yml`,
  `.github/workflows/images.yml`, `.github/workflows/ci.yml`
- E: `infra/azure/main.bicep`, `deploy.ps1`, `deploy.sh`, `down.ps1`,
  `down.sh`, `azure.env.example`, `smoke.py`, `.gitignore` (azure.env)
- `docs/decisions/006-no-service-bus-yet.md` (D1), `docs/architecture.md`
  (agent container = case opener + dispatcher + graph), `docs/plan.md`
  (Phase 7 lines; Service Bus line marked "Part F, later"), README (run
  locally with compose, deploy to Azure, cost)
## Progress

- Part A done (2026-12-05): `common/case_opener_contract.py`,
  `sql/agent_cases.sql`, `case_registry.py` (Postgres and memory),
  `run_case_graph.read_case_status`.
  - `finish`, `retry_later` and `exhaust` return False and change nothing when
    refused (wrong owner, or not DISPATCHING), like `renew`.
  - Taking over an expired lease stays DISPATCHING (no state move) and adds one
    attempt. A reason over 200 characters is refused by the registry too.
  - A checkpoint without a status yet reads as CREATED.
  - Postgres tests run in their own temporary schema.
- Part B done (2026-12-05): `case_opener/service.py`, `app.py`, `__main__.py`,
  `seed_dir_from_env`, `CaseRegistry.get_by_request`, `new_case_id`.
  `fastapi` and `uvicorn` added.
  - The request id is checked first: a repeated request gets its case back even
    if Gold changed since.
  - `create_app(settings, registry=..., saver=...)` takes both already open
    (`open_services`), so a down database is one error line, not a lifespan
    traceback. `runtime` arrives in Part C; `/health` says dispatcher "off".
  - Unexpected errors answer 500 with code TRY_AGAIN; only the type is logged.
  - FastAPI 0.165 has its own OpenTelemetry support: switched off in the app
    (nothing was configured to receive it).
  - Local server trial passed (201, then 200 for the same request, CREATED /
    PENDING, 401 without the key; no NPI or key in the log).
- Part A notes, for Part C:
  - For Part C: nothing in the registry caps attempts, so a case that crashes
    the process every time would be reclaimed for ever. The dispatcher must
    exhaust a claimed case whose attempts exceed the maximum.
- Part C done (2026-12-05): `graph/runtime.py`, `evs/transport.py`,
  `case_opener/dispatcher.py`; the run_case command uses the runtime.
  - Adapters are built new for every case, not once (C1 said once): the web
    adapters remember each case's page read, which would grow for ever and
    give a retried case its old failed read back.
  - A case claimed more than the maximum number of times is exhausted
    ("TooManyAttempts: out of retries") without running.
  - A refused lease renewal cancels that run.
  - A missing setting → `/health` "not configured: ..." until restarted; other
    start failures → "not running: <type>", tried again every 10 s.
  - `create_app(..., dispatcher=DispatcherHost)` replaces B2's `runtime`.
  - httpx's request log is turned down: its lines hold NPPES URLs with NPIs.
  - Local trial passed (CAQH only, tracing off: PENDING → DONE, HITL_PENDING;
    no NPI or key in the log; trial rows deleted).
- Part D done for the agent (2026-12-05): `agent.Dockerfile`, `.dockerignore`,
  compose service `agent` (profile `app`), `images.yml`, an `image` job in CI.
  - **Not built:** the api and web images, their compose services and D8's
    check at localhost:3000. The portal API is still placeholders and there is
    no web app. `api.Dockerfile` and `web.Dockerfile` stay placeholders.
  - `.dockerignore` also leaves out the test folders and `docs/`.
  - Compose publishes the agent on 127.0.0.1 only and gives it 45 s to stop.
  - `images.yml` pushes from `main` only, also when run by hand.
  - The `/health` check says the program answers, not that the dispatcher
    runs: that is in the response body.
  - Local trial passed in the container (CAQH only, tracing off: DONE,
    healthy; no NPI or key in the log; trial rows deleted).
- Part E files written (2026-12-05), **not yet deployed**: `main.bicep`,
  `main.bicepparam`, `deploy.ps1`/`.sh`, `down.ps1`/`.sh`, `azure.env.example`,
  an `azure` job in CI.
  - Agent only: no api or web container apps, no web address, no `smoke.py`.
  - New: a start-up container runs `validation_reports.sql`; on an empty
    database nothing else creates that table yet.
  - New settings: `AZ_BUDGET_AMOUNT`, `AZ_BUDGET_START` (a budget's start date
    can't change later), `AZ_AGENT_MIN_REPLICAS`.
  - Only `gold_.csv`, `caqh_.csv` and `trust.csv` are uploaded.
  - Checked: the Bicep builds; both scripts run in order against fake `az` and
    `docker`. A real deploy has not been tried.

## Out of scope

- Cosmos DB (decision 004; `CaseRegistry` and the checkpointer are both
  switchable later).
- Login (P1: one demo reviewer).
- Neo4j in Azure (local only).
- Sending the next batch only when one is taken (P1 sends every case at
  once).

## Open (Claude's defaults: change before building if you disagree)

- D2-D13 above. D1 was decided by Anmol (cut today, Part F later).
- `CASE_OPENER_URL` keeps P1's name; the teammate's `HttpCaseOpener` needs
  the paths in B2 and the `X-Panda-Key` header (tell them).
- Part D done for the api and web (2026-12-06, spec 09 step 10; plan
  `docs/plan/2026-12-06-day10-images.md`): `api.Dockerfile` (migrations, then
  `python -m portal_plane.api --host 0.0.0.0`), `web.Dockerfile` (two node:22-alpine stages,
  standalone server), compose services `api` and `web`, `images.yml` as a matrix of three, CI job
  `app-images`. The api image holds `data_plane/policy/trust_supplement.csv` (ours, committed), no
  seed or eval CSV.
