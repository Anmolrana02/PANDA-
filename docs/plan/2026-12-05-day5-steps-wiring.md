# Plan - spec 05 Part D: the four real steps and wiring (day 5, 2026-12-05)

## Context

SCORE, ROUTE, WRITE_LEDGER and OUTREACH are still the skeleton's: every case
ends `needs_review` with no score. Part D replaces them with real steps:
- SCORE uses Part B's engine;
- ROUTE and OUTREACH use Part C's router and staging;
- WRITE_LEDGER and OUTREACH save to Part A's store columns.

Part D wires all seven real steps into `run_case`. It is the last part of
Phase 5.

Branch `feat/05d-steps` from main (Part C merged, PR #26).

## New code

- **`agent_plane/graph/scoring/score_step.py`:**
  - `make_score_step(trust_path, supplement_path, policy)` (D-1);
  - it checks the pins with the planner's version check, loads the rules,
    and calls `score_report`;
  - it returns status SCORING, the scored report and `case_score`.
- **`make_route_step(policy)`** (D-2) goes in `router.py`, next to
  `choose_route`. It returns status ROUTING and `route.value`.
- **`agent_plane/ledger/ledger_writer.py`:**
  - a `CaseStore` Protocol: `save(report, outcome=None)` and
    `save_staged_actions(case_id, actions)`, which the real `ReportStore`
    already matches;
  - `make_ledger_step(store)` (D-3) saves the report with
    `CaseOutcome(route, score, coverage)`. SAVED and ALREADY_SAVED both give
    `report_saved` True.
- **`agent_plane/graph/action/outreach.py`:** `make_outreach_step(store)`
  (D-4):
  - it stages the actions and saves them with `model_dump(mode="json")`;
  - only then does it return the final status (`terminal_status`) and the
    actions.
- **`run_case_graph.py`** (D-5, D-6):
  - `run_case` builds the seven real steps itself and no longer uses
    `make_skeleton_steps`;
  - it takes `store: CaseStore` and `policy: ConfidencePolicy | None = None`
    (None loads the committed file, so existing callers keep working);
  - `main` loads the policy once;
  - the summary line adds case score and coverage (route is already there).
- **`tracing.py`:**
  - `case_run_config(..., policy_version=None)` adds `policy_version` to the
    metadata only when given;
  - `run_case` passes it;
  - the T12 exact-keys test stays as it is.
- **`eva_planner.py`:** `_check_versions` becomes public
  `check_rule_versions`, so SCORE uses the very same check.

## Existing tests that must change (approval needed)

Spec 05 D-5 changes the rule they test: `run_case` now runs the real ledger
and outreach steps.
1. **Fake stores in 5 files** (`test_run_case`, `test_collect`,
   `test_planner`, `test_tracing`, `test_validation`):
   - `save` takes `outcome: CaseOutcome | None = None`;
   - each fake gets `async def save_staged_actions(case_id, actions)`,
     which records the actions.

   No assertion changes in these files.
2. **`test_run_case.py::test_c2`:** `final.route == "needs_review"` becomes
   `"escalate"`. The fake adapters answer NO_VALUE, so nothing is scored, and
   by D8 a case with no score escalates. Every other assertion stays as it is,
   including HITL_PENDING.

Nothing else is changed or deleted.

## Gaps in the spec, filled with defaults (change any of them)

1. **D2 and D3 use a small made-up rules pair** in
   `agent_plane/tests/fixtures/rules_scoring/`:
   - `trust.csv`: degree from CAQH and NPPES;
   - `supplement.csv`: npi_type from NPPES and CAQH, tier_3_fatal.

   The test adapters answer every planned field with Gold's own value (D3:
   NPPES says npi_type 2), dated today. These are the full rule files the
   case pins, so no unplanned field spoils coverage.
   - Expected scores: degree about 0.91; npi_type about 0.85, but its action
     is HITL because the rule doesn't allow AUTO_CLOSE.
   - That gives band HIGH, coverage 1.0 and route auto_confirm. This is the
     spec's "npi_type HITL still auto-confirms" case.
2. **D6 calls the SCORE step directly** with a state whose pins differ from
   the files. `run_case` would refuse earlier with `PinnedVersionChanged`, so
   the step's own check can only be reached directly.
3. **D4: the fake store fails once in `save_staged_actions`.** It counts
   successful report saves and successful action saves.
4. **D1 uses `caqh_mini` with the real `CaqhAdapter`**, the fake NPPES, and
   the planner's test rules. It checks that the store holds what the final
   state holds (report, outcome, actions) and that the status matches the
   route.
5. **D8 (`seed`)** runs the first 20 Gold providers with the real rules,
   real CAQH and NPPES faked unavailable. It prints the route counts and the
   average case score.

## Step 1 - failing tests (then stop)

- `agent_plane/tests/test_graph_end_to_end.py`: D1-D8, plus:
  - each step returns the right status;
  - the summary line shows score, coverage and route;
  - the trace metadata has `policy_version` when `run_case` runs.
- The fixture pair `rules_scoring/`.
- The test changes listed above. They are shown separately so you can check
  them.

## Step 2 - code (then stop)

The new code listed above.

## Step 3 - verify and close out (then stop)

- pytest (Postgres, seed), ruff, ruff format, mypy.
- One real case through the command, with counts only.
- `docs/spec.md` section 7 (the scoring policy from this spec), the README
  (route words, and what CLOSED / HITL_PENDING mean).
- Spec Progress (D8 counts), plan.md (Phase 5 done), session log, CLAUDE.md
  phase line, memory.
- Stop for "commit, push".
