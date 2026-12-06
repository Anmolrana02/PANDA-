# Feature spec: 09 - building the portal solo (P1 + P2, corrected for today's code)

Save as `docs/specs/09-portal-solo.md`.
Owner: Anmol (the teammate is not building the portal). Status: draft v1
(2026-12-05 20:20). Checked against main @ c5be823 (specs 04-07 and 08 A-C
merged).

## What this spec is

The portal is built **exactly as `P1-portal-api.md` and `P2-portal-web.md`
describe, including Expert Review** [Anmol: full P1 + P2, core + Expert
Review]. Those two specs were written in the morning, before specs 05-08
existed in code. This file lists the order to build them in and every place
where they no longer match the code. **Where this file and P1/P2 disagree,
this file wins.** When you start a part, give Claude Code P1 or P2 plus this
file.

## Build order (one branch + PR each)

| # | Part | Needs |
|---|---|---|
| 1 | P1 Part A - setup, tables, migrations | - |
| 2 | P2 Part A - Next.js setup, forwarding route, API client, labels | 1 |
| 3 | P1 Part B - providers, create audit, send cases (real case opener client) | 1 |
| 4 | P2 Part B - home and new audit | 2, 3 |
| 5 | P1 Part C - a case's fields | 3 |
| 6 | P1 Part D - take batch, decisions, history, retry | 5 |
| 7 | P2 Part C - review workspace | 4, 6 |
| 8 | P1 Part E - Finish Batch and Expert Review | 6 |
| 9 | P2 Part D - finish batch and Expert Review screen | 7, 8 |
| 10 | 07 Part D (api, web) - their images, compose profile `app` complete | 8, 9 |
| 11 | 07 Part E (deploy) - first real Azure deploy of all three apps, smoke.py | 10 |

After #9 the whole flow works locally; that is the screenshot for the
poster. #10-#11 put it in Docker and on Azure.

## Settings and keys

No new paid accounts or API keys.

| Setting | Where | Value |
|---|---|---|
| `CASE_OPENER_URL` | portal API | `http://localhost:8100` locally (the case opener's port, spec 07 B5) |
| `CASE_OPENER_API_KEY` | portal API **and** agent | the **same** value you already put in `.env` for spec 07 |
| `PANDA_DEMO_REVIEWER` | portal API | e.g. `anmol` |
| `PANDA_API_URL` | Next.js | `http://localhost:8000` |
| `DATABASE_URL`, `PANDA_REPRESENTATION` | portal API | already in `.env` |

Tools: Node.js 22 LTS on Windows (for P2). `npm` is enough; no other installs.

---

## Corrections to P1 (portal API)

P1-1. **Owner and prerequisites.** Owner Anmol. Everything P1's "Before you
      start" table waits for is merged: 02d-1, spec 05 Part A
      (`get_outcome`, `get_staged_actions`) and spec 07 (case opener). So
      Part B builds the **real** `HttpCaseOpener` straight away, inside Part
      B, not as a later last task. `FakeCaseOpener` stays for tests.
P1-2. **Dependencies (A1).** `fastapi`, `uvicorn` and `httpx` are already in
      `pyproject.toml`. Add only `sqlalchemy[asyncio]` and `alembic`
      (approved with this spec).
P1-3. **Settings (A2).** Add `CASE_OPENER_API_KEY` (SecretStr, required from
      Part B on, at least 16 characters, never shown in repr/logs/errors).
      `CASE_OPENER_URL` keeps its name.
P1-4. **Migration 0001 (A5).** `validation_reports.sql` already contains spec
      05's four extra columns (route, case_score, coverage, staged_actions),
      so 0001 running the file creates the full table. The "add a migration
      when the file changes" rule still holds for later changes. If your
      local `panda` database already has the table (from the agent runs),
      0001 is still safe: the file only creates or adds what is missing.
P1-5. **State moves (F6).** The helper in `common/states.py` is
      `require_transition` (also `can_transition`, `is_final`). There is no
      `check_transition`.
P1-6. **The case opener client (B3), real names** from
      `common/case_opener_contract.py` (spec 07 Part A, already merged):
      - open: `POST {CASE_OPENER_URL}/api/v1/cases`, body
        `OpenCaseRequest(request_id, npi, gold_version)`, header
        `X-Panda-Key`; 201 or 200 → `OpenCaseResponse.agent_case_id`;
      - progress: `GET {CASE_OPENER_URL}/api/v1/cases/{agent_case_id}` →
        `CaseProgress(agent_case_id, agent_state, dispatch_state, attempts,
        failure_reason, finished_at)`;
      - errors (`CaseOpenerError.code`) → `send_error` words:
        | Answer | send_error |
        |---|---|
        | 404 NOT_IN_DIRECTORY | "not in directory" |
        | 409 GOLD_VERSION_CHANGED | "gold version changed" |
        | 503 TRY_AGAIN, timeout, connection refused | "case opener unavailable" |
        | 401 UNAUTHORIZED | "case opener key wrong" (a setup mistake: fix `.env`) |
        | 409 REQUEST_ID_REUSED | "request id reused" (a bug in the portal; should never happen) |
      - timeout 10 seconds per call; no retries inside the client (the
        reviewer's Retry button and P1 D6 do that).
      Extra test for B: an `httpx.MockTransport` case opener answering each
      code above gives the right `send_error`, and every call carries the
      header.
P1-7. **Progress table (C2).** Read `agent_state`, `dispatch_state`,
      `failure_reason`, `finished_at` from `CaseProgress`. Row 5's
      "agent CANCELLED" never happens today (spec 07 D8), keep the row
      anyway; EXHAUSTED is the real failure signal.
P1-8. **Staged action kinds (C3, C4).** Stored kinds are upper case:
      `REVIEW`, `VERIFY`, `OUTREACH`, `ESCALATE` (spec 05 `StagedActionKind`).
      `staged_kind` in the API answer uses these words; each stored item
      also has `finding_key`, `field`, `location_key`, `reason`.
P1-9. **Starting the API on Windows (A6).** Add `portal_plane/api/__main__.py`:
      `python -m portal_plane.api` runs uvicorn on port 8000 inside
      `common/aio.py: run_async`, because psycopg (used by SQLAlchemy here)
      refuses Windows' default event loop (same as spec 07 D10). The plain
      `uvicorn portal_plane.api.main:app` command stays for Mac and
      containers.
P1-10. **Case header (C1).** Besides `route`, `case_score`, `coverage`, the
      fields answer adds `staged_count` (number of findings that need a
      decision) so the screen can show "5 findings need a decision".
P1-11. **Docker and Azure** are no longer out of scope: they are build steps
      #10 and #11 above (spec 07 Parts D and E). P1 stays unchanged
      otherwise.
P1-12. **Progress table row 6 (C2)** [Anmol, 2026-12-05, step 5]. The case opener keeps a case
      DISPATCHING for the whole graph run, so row 6 now reads "dispatch PENDING, or
      DISPATCHING while the agent state is still CREATED → pending / waiting_for_worker".
      Otherwise row 7 (worker_on_it, "The agent is working on it", E2E-3) would never show.
      Test C8 uses DISPATCHING + VALIDATING.
P1-13. **Retry of a case that was sent (D6)** [Anmol, 2026-12-05, step 6]. A case can fail after it
      was sent: dispatch EXHAUSTED, finished without a report, or unknown to the case opener. Retry
      therefore also claims a SENT case, and only after the Part C state says `failed`. A retry whose
      send fails keeps the old agent case link and shows the send error. A retry racing another one
      finds the case SENDING and gets 409 NOT_RETRYABLE.

## Corrections to P2 (review screen)

P2-1. **Owner** Anmol. Node.js 22 LTS. Part A's `create-next-app` runs inside
      `portal_plane/web` (the placeholder files listed in architecture.md are
      replaced by the generated app).
P2-2. **Route and score on screen (new, Part C).** Above the findings table,
      a case header: route label, case score (whole percent, or "Not
      scored"), coverage (whole percent) and "N findings need a decision".
      Add to `lib/labels.ts`:
      | Value | Shown as |
      |---|---|
      | auto_confirm | Auto-confirmed |
      | needs_review | Needs review |
      | provider_outreach | Provider outreach |
      | escalate | Escalated: low confidence |
      | fatal | Fatal flaw |
      | expert | Expert review needed |
      | REVIEW / VERIFY / OUTREACH / ESCALATE (staged kind) | Review change / Verify value / Contact provider / Escalate |
      New tests: C12 the header shows "Needs review", "70%", "85%" and
      "5 findings need a decision" for a mocked answer; C13 an unscored case
      shows "Not scored".
P2-3. **Staged kind badge** in each table row that needs a decision, using
      the labels above (P1-8 upper-case words).
P2-4. **Docker** is no longer out of scope: `next.config` sets
      `output: "standalone"` (needed by spec 07 D3's `web.Dockerfile`). Put
      it in Part A so the image works when step #10 comes.
P2-5. **CI (A6)** stays: a second job in `ci.yml` with Node 22 running
      `npm ci`, `npm run check`, `npm run build` in `portal_plane/web`.

## Step #10 - images and local stack (finishes spec 07 Part D)

S10-1. `api.Dockerfile` and `web.Dockerfile` as spec 07 D2/D3 describe.
S10-2. `docker-compose.yml` profile `app` gains `api` (8000, waits for
       Postgres healthy) and `web` (3000, `PANDA_API_URL=http://api:8000`);
       `api` gets `CASE_OPENER_URL=http://agent:8100`.
S10-3. `images.yml` builds all three images.
S10-4. Manual check for the PR (the end-to-end test below).

## Step #11 - first Azure deploy (finishes spec 07 Part E)

S11-1. `main.bicep` gets the `api` and `web` container apps as spec 07 E1
       describes (they were left out while the portal code didn't exist).
S11-2. Fill `infra/azure/azure.env` (allowed region from Azure Policy,
       budget email, Postgres password, keys), push to main, wait for the
       images workflow, run `deploy.ps1`.
S11-3. `smoke.py --web-url <printed address>` passes; take the "running on
       Azure" screenshot for the README. Run `down.ps1` when not demoing.

## End-to-end acceptance (after #9 locally, again after #10 in Docker)

| # | Do | See |
|---|---|---|
| E2E-1 | Start Postgres, the case opener (`python -m agent_plane.case_opener`), the API (`python -m portal_plane.api`) and `npm run dev`; open http://localhost:3000 | home page, no audits |
| E2E-2 | New audit with 2 providers from your eval list (`eval-01`, `eval-02`) | audit page with one OPEN batch |
| E2E-3 | Open the batch | both providers "The agent is working on it", then their findings, without reloading |
| E2E-4 | Take the batch; Accept one finding, Modify one, Escalate one | each saves; progress moves; history shows the decisions |
| E2E-5 | Finish batch before deciding everything | the missing findings are listed, clicking one selects it |
| E2E-6 | Decide the rest; Finish | EXPERT_REVIEW banner with the escalated finding |
| E2E-7 | Modify the escalated finding; Finish | "This batch is closed" |
| E2E-8 | Look at the `audit_actions` table | one row per decision, nothing overwritten |

Screenshots of E2E-3, E2E-4 and E2E-6 are the portal pictures for the
poster.

## Checked facts (2026-12-05, main @ c5be823)

1. `portal_plane/` has only one-line placeholder files; `portal_plane/web`
   doesn't exist yet.
2. `common/case_opener_contract.py` has `OpenCaseRequest`,
   `OpenCaseResponse`, `CaseProgress`, `CaseOpenerErrorCode` (7 codes) and
   `CaseOpenerError`; the case opener serves `/api/v1/cases` and checks
   `X-Panda-Key`.
3. `ReportStore` has `save`, `get`, `list_case_ids`, `get_outcome`,
   `save_staged_actions`, `get_staged_actions`; staged kinds are upper case.
4. `common/states.py` exports `require_transition`, `can_transition`,
   `is_final`, `allowed_moves`; `FindingKey` has `to_str` / `from_str`.
5. `load_gold`, `seed_dir_from_env` (load_seed.py) and `gold_fingerprint`,
   `get_gold_record` (directory_store.py) exist.
6. `common/tests/fixtures/sample_report.json` has 4 entries: degree (1 row),
   practice_locations (2), phone (2), license_number (1) = 6 findings, as
   P1's tests expect.

## Out of scope

Same as P1/P2 (login, AI rationale, exports, other screens), except Docker
and Azure, which are now steps #10-#11.

## Open

- P1's 8 and P2's 4 open defaults still apply.
- Not decided here: whether the teammate takes any part later. If they do,
  give them P1/P2 plus this file and a part number from the build order.
## Progress

- Step 1 (P1 Part A) done in code, 2026-12-05 (plan: `docs/plan/2026-12-05-day9-portal-setup.md`).
  Notes for later steps:
  - The report store opens on first use (`db.LazyReportStore`), so the API starts and
    `/health` answers 503 while Postgres is down.
  - Settings are read in the lifespan, not at import; `create_app(settings)` in tests.
  - Migrations use a sync engine. `db.upgrade_head(url)` runs them (tests, later Docker).
    The migration file is `versions/r0001_initial.py` (revision id `0001`).
  - Migration 0001 reads `data_plane/stores/sql/validation_reports.sql` at run time:
    step 10's `api.Dockerfile` must copy that file (and `common/`, `data_plane/stores/`).
  - API tests run the app with `run_async` + `httpx.ASGITransport` and enter the lifespan
    by hand (Starlette's TestClient uses Windows' Proactor loop, which psycopg refuses).
  - `CASE_OPENER_URL` and `CASE_OPENER_API_KEY` join `PortalSettings` in Part B.
- Step 2 (P2 Part A) done in code, 2026-12-05 (plan: `docs/plan/2026-12-05-day9-web-setup.md`).
  Notes for later steps:
  - create-next-app gave **Next.js 16.5** (React 19.3) with Cache Components on. Route params
    are a Promise, and route handlers must not export `dynamic`. Read
    `portal_plane/web/node_modules/next/dist/docs/` before writing pages.
  - `@types/node` is `^22` (the generator's `^20` clashed with Vitest 5).
  - The forwarding logic is in `lib/forward.ts` (a route file may not export helpers).
    `PANDA_API_URL` defaults to `http://localhost:8000`, and the timeout is 30 s.
  - The root `.gitignore` ignores every `lib/` folder; `!portal_plane/web/lib/` re-includes ours.
  - `lib/api.ts` types for P1 Parts B-E follow P1's text. Check them against the real
    answers when each API part is built.
  - `app/layout.tsx` still loads Geist through `next/font/google` (downloaded at build time).
    If step 10's image build runs offline, switch to a local font.
- Step 3 (P1 Part B) done in code, 2026-12-05 (plan: `docs/plan/2026-12-05-day9-audits.md`).
  Notes for later steps:
  - Case opener answers 09's table doesn't name give "case opener error". The case opener's own
    unexpected errors come back as TRY_AGAIN with HTTP 500, so they read as "case opener unavailable".
  - NOT_IN_DIRECTORY answers carry `unknown` (last-four list) for the screen (P2 B2).
  - `send_case(..., retry=True)` also takes a SEND_FAILED case; Part D's retry uses it.
  - A case stuck in SENDING (process killed mid-call) stays there; nothing retries it yet.
  - Answer shapes live in `portal_plane/api/schemas.py`; `lib/api.ts` already matches Part B's.
  - Hand check: the case opener has no setting for the supplement path, so a made-up-data run
    needs a small script that swaps in `rules_supplement.csv` (as its tests do).
- Step 4 (P2 Part B) done in code, 2026-12-05 (plan: `docs/plan/2026-12-05-day9-audit-screens.md`).
  Notes for later steps:
  - Screens are client components with an optional `api` prop; tests pass
    `test-utils/fakeApi.ts`, which fails loudly on any call it wasn't given.
  - A component that calls `useParams` on a dynamic route must sit inside `<Suspense>` (Cache
    Components); `/review/[batchId]` in step 7 needs the same.
  - `errorMessage()` in `lib/api.ts` turns any 503 into "The service is not reachable, try again".
  - Home batch chips are plain text; step 7 makes them links to `/review/[batchId]` (P2 B1).
- Step 5 (P1 Part C) done in code, 2026-12-05 (plan: `docs/plan/2026-12-05-day9-case-fields.md`).
  Notes for later steps:
  - P1-12 above (row 6) was decided during this step.
  - `services/field_outcome.py` (P1 D3) is already built and tested (D1-D4); Part D adds only the
    endpoint that uses it.
  - The table lives in `services/case_state.py`. An agent case unknown to the case opener → failed,
    "the case opener has no record of this case". Unreachable, wrong key or other opener errors → 503.
  - `validation_report_service.latest_actions` (latest per key) and `expert_keys` are ready for
    Parts D and E.
  - Gold name helpers moved to `services/gold_view.py` (providers and the batch view use them).
  - Main's web CI was red after #45: it merged before the typecheck fix landed. The fix
    (`next typegen` first) is on this branch.
- Step 6 (P1 Part D) done in code, 2026-12-05 (plan: `docs/plan/2026-12-05-day9-actions.md`).
  Notes for later steps:
  - P1-13 above (retry of a sent case) was decided during this step.
  - `services/action_service.py` has `_locked_batch` (`FOR UPDATE`), `batch_progress` and
    `parse_key`. Part E's finish can reuse them.
  - `fully_actioned` counts any latest action, ESCALATE included, as D2 step 8 says. It is only
    recomputed when a decision is saved, so a case with no staged findings stays false and the batch
    progress undercounts it. Step 7 (review screen) should show this correctly, or Part E's finish
    could set the flag.
  - Saving answers 201 `{finding, progress}`. Taking answers the batch view. Retry answers the case's
    fields after the attempt.
- Step 7 (P2 Part C) done in code, 2026-12-06 (plan: `docs/plan/2026-12-06-day10-review-screen.md`).
  Notes for later steps:
  - `BatchCaseWorkspace` owns every API call. A `selection` counter drops late answers (C3); a
    `batchVersion` counter stops an older batch refresh overwriting progress from a newer save or take.
  - The batch is fetched again on each provider pick, so progress and Done marks catch up.
  - `CaseDetailEvidencePanel` is keyed by case + finding (C4) and reports back through
    `onSave -> SaveResult`. A read-only 409 shows its message once, at page level.
  - A failed load of a provider shows "Try again" (picking the same provider again does nothing).
  - Polling interval is the `pollMs` prop (default 5000), so tests use a short one.
  - Not built: home batch chips as links (P2 B1). `AuditListItem` has no batch ids; the audit page
    links each batch. Needs an API field if wanted.
  - `fully_actioned` gap (step 6 note) is unchanged: the screen shows what the API says. Fix it in
    step 8's finish, or when the fields are read.
  - Step 9 (Part D) adds Finish batch to the top bar section (`aria-label="Batch"`) and the
    expert / closed banners; the read-only logic is in `readOnly` there.
  - Checked by hand in the browser by Anmol on 2026-12-06 (full local stack). Setup lesson: `.env`
    needs `PANDA_DEMO_REVIEWER` and `CASE_OPENER_API_KEY` (16+ characters), or both servers stop at start.
  - Anmol wants a styling pass later (colours, font); proposed as its own spec between steps 9 and 10.
- Step 8 (P1 Part E) done in code, 2026-12-06 (plan: `docs/plan/2026-12-06-day10-finish.md`).
  Notes for later steps:
  - `services/finish_service.py`; `action_service.locked_batch` is now public (was `_locked_batch`).
  - Answer: `{batch, expert_review_keys}`; the list is always there (empty unless EXPERT_REVIEW).
    `lib/api.ts` `FinishedBatch` now has it as required.
  - `missing` items: `{case_id, report_missing, keys}`, cases in batch order, keys in staged order
    (second finish: captured order). Message: "some findings still need a decision".
  - Every key whose latest action is ESCALATE is captured, staged or not.
  - On a 409 nothing is written. `fully_actioned` is set for every case on a successful first finish,
    so the step 6 gap closes there; before a finish the progress still undercounts cases with nothing
    to decide.
  - A second finish racing a first sees EXPERT_REVIEW and gets 409 BATCH_INCOMPLETE (or
    INVALID_STATE after CLOSED); test E10 checks one 200 and one 409.
- Step 9 (P2 Part D) done in code, 2026-12-06 (plan: `docs/plan/2026-12-06-day10-finish-screen.md`).
  Notes for later steps:
  - Finish asks inline ("Finish this batch?" / "Yes, finish" / "Cancel"), not with a browser dialog.
  - The missing list buttons select the provider and its first missing finding; expert links select
    the provider and the captured finding.
  - The batch view has no captured keys, so an Expert Review batch opened later shows "Expert review:
    settle the escalated findings" without the list. Adding `expert_review_keys` to the batch view
    (P1 C6) would fix that; it is an API change, not done.
  - REVIEWER_DECIDED and CLOSED are read only on the screen; Escalate is not shown in Expert Review.
  - After #9 the whole flow works locally (E2E-1..8 above): not yet run by hand end to end.
- Step 10 done in code, 2026-12-06 (plan: `docs/plan/2026-12-06-day10-images.md`).
  Notes for step 11:
  - Images: `ghcr.io/anmolrana02/panda-{agent,api,web}` (short hash and `latest`); make `panda-api`
    and `panda-web` public after their first push, as for the agent.
  - The api container needs `DATABASE_URL`, `CASE_OPENER_URL` (the agent's address),
    `CASE_OPENER_API_KEY`, `PANDA_DEMO_REVIEWER`, `PANDA_REPRESENTATION`, and Gold at `/data/seed`.
    The web container needs only `PANDA_API_URL`.
  - Checked: all four containers healthy in a throwaway compose project on other ports; web → api →
    Postgres answers, provider search reads the mounted Gold. Creating an audit in Docker (E2E in
    Docker) is still Anmol's browser check.
  - The web image is about 330 MB; Geist still comes from `next/font/google` at build time.
