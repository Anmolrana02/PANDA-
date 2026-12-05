# Plan - spec 05 Part A: state and store changes (day 5, 2026-12-05)

## Context

Phase 5 makes the last four steps real: SCORE, ROUTE, WRITE_LEDGER, OUTREACH.
Part A adds the places their results go:
- two frozen models and two fields on `CaseState`, with two new state rules;
- four nullable columns on `validation_reports`;
- store methods to save and read the case outcome and the staged actions.

No step uses them yet; Part D wires them.

Branch `feat/05a-state-store` from main (spec 04 is merged, PR #23). The new
spec `docs/specs/05-scoring.md` goes into this PR.

## What changes

**`agent_plane/graph/state.py`** (so `CHECKPOINT_ALLOWED_TYPES` picks the new
classes up automatically):
- `ScoreBand` StrEnum: HIGH, MEDIUM, LOW.
- `CaseScore(score: float 0-1 | None, coverage: float 0-1, band: ScoreBand | None)`.
  `band` must be None exactly when `score` is None.
- `StagedActionKind` StrEnum: REVIEW, VERIFY, OUTREACH, ESCALATE.
- `StagedAction(finding_key, field, location_key, kind, reason: ReasonCode)`.
- `CaseState.case_score: CaseScore | None = None`.
- `CaseState.staged_actions: tuple[StagedAction, ...] = ()`. It is replaced, not
  added to, so it gets no `operator.add`.
- Rule 7g: `case_score` only at SCORING, ROUTING, CLOSED, HITL_PENDING or
  CANCELLED.
- Rule 7h: `staged_actions` only at CLOSED or HITL_PENDING.

**`data_plane/stores/sql/validation_reports.sql`:**
- `ALTER TABLE validation_reports ADD COLUMN IF NOT EXISTS` for `route text`,
  `case_score double precision`, `coverage double precision` and
  `staged_actions jsonb`.
- All are nullable and safe to run twice.
- A comment tells the teammate that P1 rule A5 means a new migration re-runs
  this file.

**`data_plane/stores/report_store.py`:**
- `CaseOutcome(route: NonEmptyStr, case_score: float 0-1 | None, coverage: float 0-1)`,
  frozen.
- `save(report, outcome)`:
  - the outcome columns are written in the same insert;
  - the same report and outcome again → ALREADY_SAVED;
  - a different report or outcome under the same id → `ReportConflictError`
    (02d-1 rule B5 extended).
- `save_staged_actions(case_id, actions)` overwrites the column.
- `get_outcome(case_id) -> CaseOutcome | None` and
  `get_staged_actions(case_id) -> tuple[dict, ...]`.

## Gaps in the spec, filled with defaults (change any of them)

1. **`outcome` is optional in Part A:** `save(report, outcome=None)` leaves the
   new columns empty. Today's WRITE_LEDGER (the skeleton's) and the
   `ReportSaver` Protocol keep calling `save(report)` until Part D replaces
   them, so nothing breaks in between. Part D always passes an outcome.
2. **Staged actions are plain dicts at the store:** `save_staged_actions` takes
   `Sequence[Mapping[str, Any]]` (the caller passes `action.model_dump(mode="json")`),
   and `get_staged_actions` returns dicts, as the spec says. This keeps
   `data_plane` from importing `agent_plane`.
3. **Staged actions need a saved report:** `save_staged_actions` for a case with
   no saved report raises `LookupError` and writes nothing (OUTREACH runs after
   WRITE_LEDGER).
4. **`get_outcome` reads only full rows:** it returns None when there is no row,
   or when the row has no `route` (an old row, or one saved without an
   outcome).
5. **Rule 7g allows CANCELLED,** so a case cancelled after scoring keeps its score
   and stays readable.
6. **Rule 7h uses the two finished states** (CLOSED, HITL_PENDING), the same set
   as rule 7e. A cancelled case has nothing staged.

## Step 1 - failing tests (then stop)

- `agent_plane/tests/test_state.py`:
  - 7g refused at VALIDATING, allowed at SCORING and CANCELLED;
  - 7h refused at ROUTING, allowed at HITL_PENDING;
  - `CaseScore` refuses a band without a score, a score without a band, and
    numbers outside 0-1;
  - `StagedAction` refuses an unknown kind;
  - the allow-list contains the four new classes;
  - a strict checkpoint round trip keeps `CaseScore` and `StagedAction`.
- `data_plane/tests/test_report_store.py`:
  - `CaseOutcome` checks (no Postgres needed);
  - `postgres`:
    - save with an outcome; the same report and outcome again is ALREADY_SAVED;
    - a different outcome → `ReportConflictError`, with nothing changed;
    - `get_outcome`;
    - `save_staged_actions` twice: the second list replaces the first;
    - staged actions for an unknown case → `LookupError`;
    - the SQL file run twice;
    - an old row saved without an outcome: `get` works, `get_outcome` is
      None, `get_staged_actions` is `()`.
  - Existing tests stay as they are.

## Step 2 - code (then stop)

The models, rules, SQL and store methods above. Small queries as module
constants, like the existing ones.

## Step 3 - verify and close out (then stop)

- pytest (Postgres), ruff, ruff format, mypy.
- Tick Part A in the spec (with the defaults) and in plan.md (Phase 5 lines
  become Parts A-D), session log, CLAUDE.md phase line, memory.
- Stop for "commit, push".
