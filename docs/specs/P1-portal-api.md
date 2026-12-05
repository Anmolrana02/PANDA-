# Feature spec: P1 - portal API (portal_plane/api)

Save as `docs/specs/P1-portal-api.md`.
Owner: teammate. Phase in plan.md: Portal track. Status: draft v1 (2026-12-05).
One spec for the API, **one branch and PR per part**: A → B → C → D → E.
The screen is in spec `P2-portal-web.md`.

## Before you start (what must already be merged)

| Needed | Why | Parts |
|---|---|---|
| spec 02d-1 (merged) | `validation_reports` table, `report_store.get`, `directory_store.get_gold_record`, `gold_fingerprint` | all |
| spec 05 Part A | `report_store.get_outcome` (route, score, coverage) and `get_staged_actions` (which findings need a reviewer) | C, D, E |
| spec 07 (case opener) | starting a case and asking how it is going | B (real client), C |

Anmol builds Phase 7 before this work starts. Until then, Part B is built
against the fake case opener described below, and the real client is the last
task of Part B.

## Goal

A reviewer can create an audit from a list of NPIs, have the cases sent to the
agent, open a batch, see every finding of every case with its evidence, save a
decision for each one, finish the batch, and settle escalated findings in
Expert Review. Every decision is stored and never overwritten.

## Where each rule comes from

- **[guide x.y]** = taken from `PANDA_Complete_Agentic_and_UI_Implementation_Guide.docx`.
- **[repo]** = taken from code or specs already in the repo.
- **[Anmol]** = decided by Anmol on 2026-12-05: these three parts only, no
  login (one demo reviewer), SQLAlchemy + Alembic, cases start through the
  Phase 7 case opener.
- **[default]** = Claude's choice where nothing above says. Every one is
  listed under "Open" at the end. Change any of them before building.

---

## Fixed decisions

F1. **No login.** One reviewer, named by the setting `PANDA_DEMO_REVIEWER`.
    Every action is saved under that name. **[Anmol]**
F2. **Stores.** Portal tables live in Postgres database `panda` (the same
    database as `validation_reports`). Alembic owns the schema. **[guide 8] [repo 02d-1]**
F3. **Reports are read with `report_store`**, never with hand-written SQL on
    `validation_reports`. Gold is read with `directory_store`. **[repo, architecture.md: "nothing else talks to a DB"]**
F4. **Four records, never mixed.** The API never changes a report. A decision
    is a new row in `audit_actions`. **[guide 1.2, 8.1]**
F5. **A batch holds at most 20 cases.** **[guide 1.3]**
F6. **Batch states and moves** come from `common/states.py`
    (`PortalBatchState`, `PORTAL_BATCH_MOVES`). Every state change goes through
    `check_transition` (or the repo's equivalent helper). **[repo]**
F7. **FindingKey** from `common/finding_key.py` is the id of a finding.
    In the database and in URLs it is stored as `FindingKey.to_str()`. **[repo] [guide 5.4]**
F8. **The latest action per FindingKey is the current decision.** Older ones
    stay as history. **[guide 8.1]**
F9. **Findings that need a decision** are the case's staged actions (spec 05
    D9: one per row that is not CONFIRMED; none for an auto-confirmed case).
    The reviewer *may* also act on any other finding. **[guide 3.6, 6.6] [repo 05]**
F10. **Error answers** use stable codes (table in Part A). **[guide 7.3]**

---

## Part A - setup, tables, migrations

### A1. Dependencies

Add with `uv add`: `fastapi`, `uvicorn[standard]`, `sqlalchemy[asyncio]`,
`alembic`. Nothing else. (`httpx` is already there and is used for API tests.)

### A2. Settings (`portal_plane/api/settings.py`)

`PortalSettings`, a frozen Pydantic model, `PortalSettings.from_env(environ=os.environ)`:

| Setting | Field | Rule |
|---|---|---|
| `DATABASE_URL` | database_url: SecretStr | required; never shown in repr, logs or errors |
| `PANDA_REPRESENTATION` | representation: str | required (same setting as 02d-2) |
| `PANDA_DEMO_REVIEWER` | reviewer: str | required, not blank |
| `PANDA_REPORT_GRACE_SECONDS` | report_grace_seconds: int | optional, default 300 **[guide 13.3: five-minute grace]** |
| `CASE_OPENER_URL` | case_opener_url: str | required from Part B on (name may change to whatever spec 07 uses) |

A missing or empty required setting raises `PortalConfigError` (a
`ValueError`) naming the setting. Add the new names to `.env.example`
(`PANDA_DEMO_REVIEWER=demo-reviewer`).

`DATABASE_URL` is written for psycopg (`postgresql://...`). SQLAlchemy needs
`postgresql+psycopg://...` for psycopg 3, so `settings.sqlalchemy_url()`
swaps the scheme. Tested.

### A3. Database (`portal_plane/api/db.py`)

- One async engine (`create_async_engine`) and an `async_sessionmaker`,
  made in the app's startup and closed at shutdown (FastAPI lifespan).
- A FastAPI dependency `get_session()` gives one session per request.
- One `ReportStore` per app, opened with `open_report_store` in the lifespan,
  given to services through a dependency.

### A4. Tables (`portal_plane/api/models.py`, SQLAlchemy 2.0 typed models)

Ids are text: a prefix plus a UUID4 hex (`aud-`, `bat-`, `pcase-`, `act-`). **[default]**

**audits**

| Column | Type | Rule |
|---|---|---|
| audit_id | text PK | |
| name | text not null | not blank, at most 200 characters |
| gold_version | text not null | `gold_fingerprint` at creation **[guide 4 step 1]** |
| representation | text not null | from settings |
| created_by | text not null | the demo reviewer |
| created_at | timestamptz not null | |

**audit_batches**

| Column | Type | Rule |
|---|---|---|
| batch_id | text PK | |
| audit_id | text FK → audits | |
| position | int not null | 1, 2, 3... unique per audit |
| state | text not null | a `PortalBatchState` value, starts OPEN |
| assignee | text null | set on take |
| reviewer_decided_at | timestamptz null | set on the first successful finish |
| closed_at | timestamptz null | |

**audit_cases** (one provider NPI in one audit)

| Column | Type | Rule |
|---|---|---|
| case_id | text PK | the portal case id |
| audit_id | text FK | |
| batch_id | text FK | |
| position | int not null | order inside the batch |
| npi | char(10) not null | unique per audit (one NPI once per audit) |
| send_state | text not null | NOT_SENT / SENDING / SENT / SEND_FAILED **[guide 4 step 2]** |
| send_attempts | int not null default 0 | |
| send_error | text null | short reason, never provider data |
| agent_case_id | text null, unique | set only when a send succeeds **[guide 9.2]** |
| fully_actioned | bool not null default false | cached, recomputed on every action and finish **[guide 8.1]** |

**audit_actions** (append only: no UPDATE or DELETE anywhere in the code)

| Column | Type | Rule |
|---|---|---|
| action_id | text PK | |
| case_id | text FK | |
| agent_case_id | text not null | which report it was decided on **[guide 8.2]** |
| finding_key | text not null | `FindingKey.to_str()` |
| field_name, representation, location_key | text not null | the three parts, for easy SQL |
| stage | text not null | REVIEW or EXPERT |
| decision | text not null | ACCEPT / MODIFY / OUTREACH / ESCALATE |
| decided_value | text null | see Part D |
| baseline_value, recommended_value | text null | copied from the report row |
| validation_status | text not null | copied from the report row |
| confidence_score | double precision null | copied; null when unscored **[guide 5.4: never substitute]** |
| feedback | text null | optional reviewer note, at most 2000 characters |
| reviewer | text not null | |
| created_at | timestamptz not null | |

Index on `(case_id, finding_key, created_at)`.

**expert_review_findings**

| Column | Type | Rule |
|---|---|---|
| batch_id | text FK | |
| case_id | text FK | |
| finding_key | text | |
| captured_at | timestamptz not null | |

Primary key `(batch_id, case_id, finding_key)`. **[guide 6.6, 8.1]**

### A5. Migrations

- Alembic lives in `portal_plane/api/migrations/`, config in
  `portal_plane/api/alembic.ini`. Command:
  `uv run alembic -c portal_plane/api/alembic.ini upgrade head`.
- Migration 0001 runs `data_plane/stores/sql/validation_reports.sql` (the
  shared file, spec 02d-1 decision 4), then creates the five tables above.
- Rule: whenever `validation_reports.sql` changes (spec 05 Part A adds four
  columns), add a migration that runs the file again. The file is safe to
  run twice.

### A6. App (`portal_plane/api/main.py`)

- `create_app(settings=None, case_opener=None) -> FastAPI`. Tests pass a fake
  case opener; `None` means "build the real one from settings" (Part B).
- All routes under `/api/v1`. `GET /api/v1/health` returns `{"status": "ok"}`
  and checks the database with `SELECT 1` (503 if it fails).
- Run: `uv run uvicorn portal_plane.api.main:app --reload`.

### A7. Errors

Every error answer is JSON `{"code": "...", "message": "..."}`. Messages never
hold secrets, full NPIs, or report contents. **[guide 7.3, 10.2]**

| HTTP | code | When |
|---|---|---|
| 404 | NOT_FOUND | audit, batch, case or finding unknown |
| 409 | BATCH_NOT_TAKEN | an action on a batch that is OPEN |
| 409 | BATCH_READ_ONLY | an action on a batch that is CLOSED, or a finding not in the Expert Review set |
| 409 | BATCH_INCOMPLETE | finish refused; body adds `missing` (see Part E) |
| 409 | INVALID_STATE | a move `common/states.py` refuses |
| 409 | REPORT_NOT_READY | an action on a case with no report |
| 409 | NOT_RETRYABLE | retry on a case that has not failed |
| 422 | INVALID_INPUT | bad body; FastAPI's own 422 is turned into this shape |
| 422 | DECISION_NOT_ALLOWED | the decision is not allowed for this finding (Part D) |
| 422 | NOT_IN_DIRECTORY | audit creation with NPIs not in Gold |
| 503 | STORE_UNAVAILABLE | Postgres or the case opener cannot be reached |

### Acceptance tests (portal_plane/tests/test_setup.py)

Tests marked `postgres` use `PANDA_TEST_POSTGRES_URL` (the repo's setting).
Each runs `alembic upgrade head` on a fresh schema first.

| # | Given | When | Then |
|---|---|---|---|
| A1 | env without `PANDA_DEMO_REVIEWER` (and with it blank) | from_env | PortalConfigError naming it |
| A2 | DATABASE_URL with password "S3cretPW" | repr / str of settings | password not shown |
| A3 | `postgresql://u:p@h/db` | sqlalchemy_url() | `postgresql+psycopg://u:p@h/db` |
| A4 `postgres` | empty database | upgrade head, twice | all six tables exist; second run changes nothing |
| A5 `postgres` | migrated database | `report_store.save` of the sample report | works (the shared table is the one the migration made) |
| A6 `postgres` | app | GET /api/v1/health | 200 `{"status": "ok"}` |
| A7 | app with an unreachable database | GET /api/v1/health | 503 STORE_UNAVAILABLE |
| A8 | app | POST with a wrong body on any route | 422 in the `{code, message}` shape |
| A9 | the whole `portal_plane/api` folder | search for `.update(` / `.delete(` on `audit_actions` | none (a small test that reads the source) |

---

## Part B - providers, create audit, send cases

### B1. Provider search (`GET /api/v1/providers?q=&limit=`)

- Reads Gold with `load_gold` on every call (no cache: CLAUDE.md, spec 02d-1).
- `q` all digits → NPIs that start with `q`. Otherwise a case-insensitive
  match inside "first middle last" name. Empty `q` → the first `limit`
  providers in file order.
- `limit` default 25, at most 100.
- Each item: `npi`, `name` (first, middle, last joined; "null" text values
  left out), `npi_type`, `location_count`.

### B2. Create audit (`POST /api/v1/audits`)

Body: `{"name": str, "npis": [str, ...]}`.

1. Checks: name not blank; 1 to 100 NPIs **[default: 100]**; each 10 digits;
   no NPI twice. Otherwise 422 INVALID_INPUT.
2. Every NPI must be in Gold, else 422 NOT_IN_DIRECTORY with the unknown
   ones listed by **last four digits only**. Nothing is saved. **[guide 3.1: reject a provider that is not auditable]**
3. In one transaction: the audit (gold_version = `gold_fingerprint` of the
   Gold file, representation from settings), batches of 20 in the given NPI
   order, cases with `send_state = NOT_SENT`.
4. Returns 201 with the audit, its batches and their cases.
5. After the answer is sent, a FastAPI background task calls
   `send_pending_cases(audit_id)`. **[default: send every case at once; the guide's "send the next batch when one is taken" is left out]**

`GET /api/v1/audits` lists audits (newest first) with batch count, case count
and batch states. `GET /api/v1/audits/{audit_id}` returns one audit with its
batches.

### B3. The case opener client (`portal_plane/api/services/case_opener_client.py`)

A `Protocol` with two async methods, plus `FakeCaseOpener` for tests:

- `open_case(request_id, npi, gold_version) -> agent_case_id`
- `get_progress(agent_case_id) -> CaseProgress` (agent state, dispatch state,
  failure reason, finished time)

`request_id` is `"<portal case id>-a<attempt>"`. The same request id must
always give the same agent case (no duplicates). A new attempt gives a new
agent case.

**What the portal needs from Phase 7.** Spec 07 decides the exact names. If
they differ from these, update this section, not the code's meaning.

| # | Need | From |
|---|---|---|
| N1 | Open a case from request id + NPI + optional Gold version pin; get back the agent case id | guide 3.1 |
| N2 | The same request id twice → the same agent case id, nothing new started | guide 9.3 |
| N3 | Distinct errors for: NPI not in Gold, Gold version different from the pin, and "try again" (busy / not reachable) | guide 3.1, 9.2 |
| N4 | Progress by agent case id: `AgentCaseState`, `DispatchState`, a short failure reason (no provider data), the time the case finished | guide 6.1 |
| N5 | The request and progress models live in `common/` so both sides import them | spec.md 9 |

`FakeCaseOpener` keeps cases in a dict, lets a test set any progress, and can
be told to fail the next call with any of the N3 errors.

The real HTTP client (`HttpCaseOpener`) follows spec 07's API and is the
**last task of Part B**, after spec 07 is merged.

### B4. Sending (`audit_service.send_pending_cases`, `send_case`)

For each case in NOT_SENT (or SEND_FAILED when called by retry), in batch and
case order:

1. `send_state = SENDING`, `send_attempts += 1`, commit.
2. Call `open_case("<case_id>-a<attempts>", npi, audit.gold_version)`.
3. Success → `SENT`, `agent_case_id` set, `send_error` cleared.
4. Error → `SEND_FAILED`, `send_error` = a short reason by error kind
   ("not in directory", "gold version changed", "case opener unavailable").
5. One failed case never stops the others. **[spec.md 12: one failure never fails the whole case; same idea]**

### Acceptance tests (portal_plane/tests/test_audits.py)

Use the made-up `data_plane/tests/fixtures/gold_mini/` (spec 02d-1) as the seed
folder. Never the real CSVs, except tests marked `seed`.

| # | Given | When | Then |
|---|---|---|---|
| B1 | gold_mini | search `q` = first 3 digits of a provider's NPI | that provider is in the list |
| B2 | gold_mini | search by part of a last name, different case | found |
| B3 `postgres` | 2 known NPIs | create audit | 201; 1 batch OPEN; 2 cases NOT_SENT; gold_version = gold_fingerprint |
| B4 `postgres` | 45 NPIs (fake Gold with 45 providers) | create audit | 3 batches with 20, 20, 5 cases in the given order |
| B5 `postgres` | one unknown NPI among known ones | create audit | 422 NOT_IN_DIRECTORY; only last four digits shown; nothing saved |
| B6 `postgres` | the same NPI twice / 101 NPIs / blank name | create audit | 422 INVALID_INPUT, nothing saved |
| B7 `postgres` | a new audit, fake opener | send_pending_cases | every case SENT with an agent case id; request ids end in "-a1" |
| B8 `postgres` | fake opener fails the 2nd case with "try again" | send_pending_cases | case 1 and 3 SENT, case 2 SEND_FAILED with "case opener unavailable" |
| B9 `postgres` | a SENT case | send_pending_cases again | not sent again; still one agent case in the fake |
| B10 `postgres` | fake opener answers "gold version changed" | send | SEND_FAILED, reason "gold version changed" |

---

## Part C - a case's fields (`GET /api/v1/cases/{case_id}/fields`)

### C1. Answer shape

```json
{
  "case_id": "pcase-...",
  "npi": "1000000004",
  "state": "ready | pending | failed | not_in_directory",
  "pending_step": "start_being_tried | waiting_for_worker | worker_on_it | results_arriving | null",
  "failure_reason": "text or null",
  "route": "needs_review or null",
  "case_score": 0.71,
  "coverage": 0.8,
  "findings": [ ... ]
}
```

`route`, `case_score`, `coverage` come from `report_store.get_outcome`
(spec 05); null when there is no outcome. `findings` is empty unless
`state` is `ready`.

### C2. Working out the state (guide 6.1 table)

First match wins:

| # | Situation | state / pending_step |
|---|---|---|
| 1 | NPI no longer in Gold | not_in_directory (final) |
| 2 | a report exists for `agent_case_id` | ready |
| 3 | send_state NOT_SENT or SENDING | pending / start_being_tried |
| 4 | send_state SEND_FAILED | failed, reason = send_error |
| 5 | dispatch EXHAUSTED, or agent CANCELLED | failed, reason from the case opener |
| 6 | dispatch PENDING or DISPATCHING | pending / waiting_for_worker |
| 7 | agent state CREATED to ROUTING | pending / worker_on_it |
| 8 | agent CLOSED or HITL_PENDING, finished less than `report_grace_seconds` ago | pending / results_arriving |
| 9 | agent CLOSED or HITL_PENDING, later than that | failed, "finished without a report" |
| 10 | case opener unreachable | 503 STORE_UNAVAILABLE |

A read never starts or retries anything. **[guide 2.2]**

### C3. Building the findings (`services/review_findings.py`)

A pure function, no I/O:
`build_review_findings(report, staged_actions, latest_actions, expert_keys, batch_state) -> list[ReviewFinding]`.

One `ReviewFinding` per validation row of the report (so per FindingKey):

| Item | From |
|---|---|
| finding_key | `FindingKey.to_str()` (from `report.finding_keys()`) |
| field, representation, location_key | the key |
| scope | "provider" or "location" |
| location | `location_context` of the row (display address, location name, practice location id), or null |
| location_number | 1, 2, 3... in the order of the practice_locations (SET) rows; null for provider rows |
| outcome, reason_code | row `validation_status`, `reason_code` |
| gold_value, evidence_value, recommended_value | row |
| confidence | row `confidence`: scored, score, action (never another row's score) **[guide 5.4]** |
| sources | the entry's `sources` whose `source_id` is in the row's `evidence_sources` |
| rationale | the entry's `rationale` (written by the pipeline, not an LLM) |
| rule_origin | the entry's `rule_origin` (CLIENT_RULE / TEAM_RULE / PENDING_MENTOR) **[plan.md portal track]** |
| needs_decision | true if the key is in the staged actions (F9) |
| staged_kind | the staged action's kind (review / verify / outreach / escalate), or null |
| latest_action | decision, decided value, feedback, reviewer, time; or null |
| review_state | see C4 |
| allowed_decisions | from `field_outcome.allowed_decisions` (Part D) |
| editable | see Part D rule D5 |

### C4. Review state of a finding (guide 6.2, level 3)

| Latest action | needs_decision | review_state |
|---|---|---|
| none | true | NEEDS_REVIEW |
| none | false | NO_ACTION_NEEDED **[default name]** |
| ACCEPT or MODIFY | any | COMPLETED |
| OUTREACH | any | FLAGGED_FOR_OUTREACH |
| ESCALATE | any | ESCALATED |

### C5. Order (guide 5.4)

1. Provider findings first, in `common/field_catalog.py` order **[default: the guide says "first" but no order inside]**.
2. Then one group per location, in the order of the practice_locations (SET)
   rows. Inside a group: the practice_locations row, then practice_address,
   then location_name, then the other location fields in catalog order.
3. One representation per report today. If a report ever holds more, keep
   the order the report gives them.

### C6. Batch view (`GET /api/v1/batches/{batch_id}`)

Batch (state, assignee, position, audit name), and its cases in order. Each
case: case id, npi, provider name and npi_type from Gold (if the lookup fails,
name is null; the screen shows the NPI only **[guide 6.2 level 2]**),
`fully_actioned`, send_state. Plus `progress`: cases fully actioned / cases.

### Acceptance tests (portal_plane/tests/test_case_fields.py, test_review_findings.py)

Reports are made from `common/tests/fixtures/sample_report.json` (4 entries,
6 findings: degree, practice_locations x2, phone x2, license_number) and saved
with `report_store.save`, with the case id set to the fake agent case id.

| # | Given | When | Then |
|---|---|---|---|
| C1 | sample report, no actions, staged actions for the 4 non-CONFIRMED rows | build_review_findings | 6 findings; degree first; license_number with the provider findings; then location PL-0001 (practice_locations, phone), then the reported-only location |
| C2 | same | build | the 2 CONFIRMED rows are NO_ACTION_NEEDED; the other 4 NEEDS_REVIEW |
| C3 | an unscored row | build | confidence.scored false, score null |
| C4 | two actions on one key (MODIFY, then OUTREACH) | build | latest_action is OUTREACH; review_state FLAGGED_FOR_OUTREACH |
| C5 | license_number entry | build | rule_origin PENDING_MENTOR |
| C6 `postgres` | case NOT_SENT | GET fields | pending / start_being_tried, findings [] |
| C7 `postgres` | SENT, fake progress dispatch PENDING | GET fields | pending / waiting_for_worker |
| C8 `postgres` | SENT, agent VALIDATING | GET fields | pending / worker_on_it |
| C9 `postgres` | agent HITL_PENDING 60 s ago, no report | GET fields | pending / results_arriving |
| C10 `postgres` | agent HITL_PENDING 400 s ago, no report | GET fields | failed, "finished without a report" |
| C11 `postgres` | dispatch EXHAUSTED / SEND_FAILED | GET fields | failed with the reason |
| C12 `postgres` | report saved | GET fields | ready, 6 findings, route/score/coverage from the outcome |
| C13 `postgres` | any state | GET fields twice | the fake opener got no open_case call (reads never start work) |
| C14 `postgres` | a batch with 2 cases, one NPI missing from Gold | GET batch | that case's name is null; the other has its name |

---

## Part D - take a batch, save decisions, history, retry

### D1. Take (`POST /api/v1/batches/{batch_id}/take`)

OPEN → ASSIGNED, assignee = demo reviewer. Any other state: 409 INVALID_STATE.

### D2. Save a decision (`POST /api/v1/cases/{case_id}/actions`)

Body: `{"finding_key": str, "decision": "ACCEPT|MODIFY|OUTREACH|ESCALATE", "decided_value": str|null, "feedback": str|null}`.

Steps (guide 6.4), in one transaction, with the batch row locked
(`SELECT ... FOR UPDATE`):

1. Batch OPEN → 409 BATCH_NOT_TAKEN. CLOSED → 409 BATCH_READ_ONLY.
2. Reload the report from `report_store` (never trust the browser's copy).
   No report → 409 REPORT_NOT_READY.
3. Parse the key with `FindingKey.from_str`; bad text → 422 INVALID_INPUT;
   not one of `report.finding_keys()` → 404 NOT_FOUND.
4. EXPERT_REVIEW batch and the key not in its Expert Review set → 409 BATCH_READ_ONLY.
5. Check the decision with `field_outcome` (D3). Not allowed → 422 DECISION_NOT_ALLOWED.
6. Append one `audit_actions` row (stage REVIEW, or EXPERT when the batch is
   in EXPERT_REVIEW), copying baseline, recommendation, status and score
   from the report row.
7. Batch ASSIGNED → IN_PROGRESS on its first action.
8. Recompute the case's `fully_actioned` (every key that needs a decision has
   a latest action).
9. Return the updated finding (as in Part C) and the batch progress.

### D3. Which decisions are allowed (`services/field_outcome.py`, pure)

`allowed_decisions(row, stage) -> frozenset[Decision]` and
`decided_value(decision, row, given) -> str | None`. **[guide 6.3]**

| Decision | Allowed when | decided_value saved |
|---|---|---|
| ACCEPT | outcome CONFIRMED, or DISCREPANCY with a recommended value **[default: not for CANNOT_BE_VERIFIED or FATAL_FLAW]** | CONFIRMED → gold_value; DISCREPANCY → recommended_value. A value sent by the browser is ignored |
| MODIFY | always | the given value, trimmed; blank or missing → refused |
| OUTREACH | always | null |
| ESCALATE | stage REVIEW only (not in Expert Review) **[default]** | null |

Final decisions: ACCEPT, MODIFY, OUTREACH. ESCALATE is not final. **[guide 6.3]**

### D4. History (`GET /api/v1/cases/{case_id}/history?finding_key=`)

Every action for that key, oldest first. **[guide 6.2]**

### D5. Editable

A finding is editable when the batch is ASSIGNED or IN_PROGRESS, or when it is
EXPERT_REVIEW and the key is in the Expert Review set. Otherwise not.

### D6. Retry (`POST /api/v1/cases/{case_id}/retry`)

Only when the case's state (Part C) is `failed`; otherwise 409 NOT_RETRYABLE.
It calls `send_case` (B4) with the next attempt number, so a new agent case
is made and linked only if the send works. **[guide 9.2]**

### Acceptance tests (portal_plane/tests/test_actions.py, test_field_outcome.py)

| # | Given | When | Then |
|---|---|---|---|
| D1 | DISCREPANCY row with recommended "555-0199" | ACCEPT | allowed; decided_value "555-0199" |
| D2 | CANNOT_BE_VERIFIED row | allowed_decisions | MODIFY, OUTREACH, ESCALATE (no ACCEPT) |
| D3 | MODIFY with "   " | save | 422 DECISION_NOT_ALLOWED |
| D4 | stage EXPERT | allowed_decisions | no ESCALATE |
| D5 `postgres` | OPEN batch | save | 409 BATCH_NOT_TAKEN |
| D6 `postgres` | taken batch, ready case | save OUTREACH on phone/PL-0001 | 201; one action row; batch IN_PROGRESS |
| D7 `postgres` | same key saved twice | history | 2 actions, oldest first; fields show the latest |
| D8 `postgres` | key not in the report | save | 404 NOT_FOUND |
| D9 `postgres` | decisions on all 4 keys that need one | after the 4th | case fully_actioned true |
| D10 `postgres` | OPEN batch / CLOSED batch | take | first works (ASSIGNED, assignee set); second 409 |
| D11 `postgres` | case failed (SEND_FAILED) | retry | send attempt 2, request id ends "-a2"; SENT on success |
| D12 `postgres` | case ready | retry | 409 NOT_RETRYABLE |

---

## Part E - Finish Batch and Expert Review (`POST /api/v1/batches/{batch_id}/finish`)

Runs with the batch row locked. **[guide 6.6]**

E1. **Batch ASSIGNED or IN_PROGRESS** (first finish):
    - every case must have a report, and every key that needs a decision
      must have a latest action. If not: 409 BATCH_INCOMPLETE with
      `missing`: one item per case: `{case_id, report_missing: bool, keys: [...]}`.
      Nothing changes.
    - Otherwise move (via `PORTAL_BATCH_MOVES`) to IN_PROGRESS if needed,
      then REVIEWER_DECIDED, stamp `reviewer_decided_at`, and save every key
      whose latest action is ESCALATE into `expert_review_findings`.
    - No escalated key → CLOSED (`closed_at` set). Some → EXPERT_REVIEW.
E2. **Batch EXPERT_REVIEW** (second finish): every captured key must have a
    latest action that is final and was made in stage EXPERT. If not: 409
    BATCH_INCOMPLETE listing them. Otherwise → CLOSED.
E3. **Batch OPEN, REVIEWER_DECIDED or CLOSED**: 409 INVALID_STATE.
E4. Answer: the batch with its new state and, for EXPERT_REVIEW, the captured keys.

### Acceptance tests (portal_plane/tests/test_finish.py)

| # | Given | When | Then |
|---|---|---|---|
| E1 `postgres` | one key without a decision | finish | 409 BATCH_INCOMPLETE naming that case and key; state unchanged |
| E2 `postgres` | a case with no report | finish | 409, report_missing true |
| E3 `postgres` | all decided, none ESCALATE | finish | CLOSED; reviewer_decided_at and closed_at set |
| E4 `postgres` | all decided, 2 ESCALATE | finish | EXPERT_REVIEW; 2 rows in expert_review_findings |
| E5 `postgres` | EXPERT_REVIEW | save on a key outside the set | 409 BATCH_READ_ONLY |
| E6 `postgres` | EXPERT_REVIEW, one captured key still ESCALATE | finish | 409 listing it |
| E7 `postgres` | EXPERT_REVIEW, both captured keys MODIFY in stage EXPERT | finish | CLOSED |
| E8 `postgres` | CLOSED | finish / save | 409 INVALID_STATE / 409 BATCH_READ_ONLY |
| E9 `postgres` | an auto-confirmed case (no staged actions) and nothing else | finish an ASSIGNED batch | CLOSED |
| E10 `postgres` | two finish calls at the same time on one batch | both run | one succeeds, the other gets 409; expert rows saved once |

---

## Files

- A: `pyproject.toml`, `uv.lock`, `.env.example`, `portal_plane/api/settings.py`,
  `db.py`, `models.py`, `main.py`, `errors.py`, `alembic.ini`, `migrations/`,
  `portal_plane/tests/conftest.py`, `test_setup.py`
- B: `portal_plane/api/endpoints/providers.py`, `endpoints/audits.py`,
  `services/audit_service.py`, `services/case_opener_client.py`,
  `portal_plane/tests/test_audits.py`
- C: `services/validation_report_service.py`, `services/review_findings.py`,
  `endpoints/cases.py`, `endpoints/batches.py`, tests
- D: `services/field_outcome.py`, `endpoints/cases.py`, `endpoints/batches.py`, tests
- E: `services/audit_service.py` (finish), `endpoints/batches.py`, tests
- `services/rationale_service.py` stays a placeholder (out of scope).
- Each part: tick its line in `docs/plan.md` (Portal track), session log line.
  Part A: README gets the migrate and run commands.

## Tasks (per part)

- [ ] Failing tests first, then the code
- [ ] ruff, ruff format, mypy (strict), pytest pass, `postgres` tests run locally
- [ ] One branch and PR per part; tick plan.md

## Out of scope

- Login and permissions (one demo reviewer) **[Anmol]**.
- AI rationale for reviewers (guide 6.5), reports, exports, trust-matrix screens,
  audit history search **[Anmol: not chosen]**.
- Docker images and Azure deploy **[Anmol: not chosen]**.
- The case opener itself (spec 07).

## Open (Claude's defaults: change before building if you disagree)

1. Ids are prefix + UUID4 text.
2. At most 100 NPIs per audit.
3. All cases are sent right after the audit is made (not batch by batch).
4. ACCEPT is not allowed on CANNOT_BE_VERIFIED or FATAL_FLAW rows.
5. ESCALATE is not allowed inside Expert Review.
6. Provider findings follow field-catalog order.
7. The state name NO_ACTION_NEEDED for findings with no staged action.
8. A batch with a case that never got a report cannot be finished; the
   reviewer must retry that case first.