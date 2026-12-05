# Plan - spec 05 Part C: routing and staging (day 5, 2026-12-05)

## Context

A scored case needs a route and, unless it is auto-confirmed, one follow-up
task per finding that isn't CONFIRMED. Part C builds both as pure functions:
- `agent_plane/graph/routing/router.py`;
- `agent_plane/graph/action/action_staging.py`.

ROUTE and OUTREACH use them in Part D.

Branch `feat/05c-routing` from main (Part B merged, PR #25).

## Shape

**`router.py`** (its "HAND-WRITTEN" header goes, C0):
- `Route` StrEnum, with the spec's six values (C1).
- `choose_route(report, case_score, policy) -> Route` (D8, first match wins):
  1. FATAL_FLAW → `fatal`;
  2. action EXPERT → `expert`;
  3. action PROVIDER_OUTREACH → `provider_outreach`;
  4. band HIGH, coverage ≥ `policy.auto_confirm_min_coverage` and no
     DISCREPANCY → `auto_confirm`;
  5. band HIGH or MEDIUM → `needs_review`;
  6. anything else → `escalate`.
- `terminal_status(route)`: AUTO_CONFIRM → CLOSED; any other route →
  HITL_PENDING.

**`action_staging.py`:**
- `stage_actions(report, route) -> tuple[StagedAction, ...]` (D9).
- Rows are taken in report order and zipped with `report.finding_keys()`.
- Each `StagedAction` gets:
  - `finding_key` = `key.to_str()`;
  - `field` = `key.field_name`;
  - `location_key` = `key.location_key`;
  - `reason` = the row's reason code.
- Returns `()` for AUTO_CONFIRM.

## Gaps in the spec, filled with defaults (change any of them)

1. **"Any row action EXPERT / PROVIDER_OUTREACH"** reads
   `row.confidence.action` on every row of every entry. Unscored rows say
   HITL, so they never trigger these routes.
2. **"No DISCREPANCY"** means no row has DISCREPANCY status. CANNOT_BE_VERIFIED
   rows don't block auto-confirm; the coverage rule limits them.
3. **The order of the D9 kinds** for a row:
   - FATAL_FLAW → ESCALATE, whatever its action;
   - DISCREPANCY with action PROVIDER_OUTREACH → OUTREACH;
   - other DISCREPANCY → REVIEW;
   - CANNOT_BE_VERIFIED → VERIFY;
   - CONFIRMED → nothing.

   The spec's lowercase words map to Part A's uppercase `StagedActionKind`.
4. **The ESCALATE route stages actions like any non-auto route.** Only
   AUTO_CONFIRM stages nothing.
5. **The old header lines go from both files.** `action_staging.py`'s
   one-line docstring is replaced with a real one.

## Step 1 - failing tests (then stop)

`agent_plane/tests/test_router.py` builds reports with the spec 04 test
builders, then sets row status and confidence directly:
- **One test per D8 line in priority order:**
  - fatal + outreach → fatal;
  - expert + outreach → expert;
  - outreach + high band → provider_outreach;
  - auto_confirm;
  - needs_review for HIGH with a discrepancy and for MEDIUM;
  - escalate for LOW and for no score.
- **auto_confirm refused** at coverage 0.79 and with one DISCREPANCY.
- **auto_confirm given** with band HIGH, coverage 0.85 and no discrepancy,
  even though the confirmed npi_type row's action is HITL.
- **`terminal_status`** for every route.
- **`stage_actions`:**
  - each row type gives its kind, in report order, with key, field,
    location key and reason;
  - a location row's key carries its office;
  - CONFIRMED rows give nothing;
  - `()` for auto_confirm;
  - the result round-trips through `model_dump(mode="json")` into
    `StagedAction`, as the store needs.

## Step 2 - code (then stop)

`router.py` and `action_staging.py`, as above.

## Step 3 - verify and close out (then stop)

- pytest (Postgres, seed), ruff, ruff format, mypy.
- Spec Progress, plan.md, session log, CLAUDE.md, memory.
- Stop for "commit, push".
