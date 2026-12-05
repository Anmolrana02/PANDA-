# Plan - spec 04 Part D: the validation step (day 5, 2026-12-05)

## Context

VALIDATE is still the skeleton's: every row is CANNOT_BE_VERIFIED with no
sources. Part D makes it real. For every case it:
- matches offices with Part C's `match_offices`;
- compares Gold with every source value with Part B's `compare`;
- picks a winner per row by trust rank;
- writes CONFIRMED / DISCREPANCY / CANNOT_BE_VERIFIED rows with sources and a
  recommended value (spec V1-V9).

Confidence stays unscored until spec 05. This is the last part of Phase 4.

Branch `feat/04d-validation-step`, stacked on `feat/04c-office-matching`. The PR
is opened after Part C merges.

## Shape

`agent_plane/graph/validation/validation_agent.py`:
- `build_report(state, gold, representation) -> ValidationReport` (pure);
- `make_validate_step(gold, representation) -> Step`.

Small helpers, one job each:
- `_ranked_sources(plan, field)`: (source, weight, rank) per source;
- `_usable(field, assertion)`;
- `_winner(...)`;
- `_provider_row`, `_location_row`, `_set_row`;
- `_summaries`, `_rationale`, `_entry_status`.

## Gaps in the spec, filled with defaults (change any of them)

1. **Rank number.** Rank comes from the plan's trust weights, as V2 says: 1 is
   the highest weight among this case's planned sources for the field, and ties
   keep plan task order.
   - The plan doesn't carry trust.csv's `source_rank`. So in D3, with only CAQH
     and NPPES planned, NPPES is "rank 2", not the spec's "rank 3".
   - The rationale shows this rank.
2. **"Means nothing" counts as no value (D1).**
   - A FOUND value whose JSON leaves are all empty, or an hours value that
     parses to no hours, is treated as not usable.
   - The same applies on the Gold side. For example, Gold weekend
     `0000;0000;0000;0000` counts as "no Gold value", and so does a provider-level
     JSON of `[null, null]`.
3. **Several offices from one source in one group (C5).** The winner is the
   first usable, comparable value in (rank, office) order. Within the winning
   source, a MISMATCH beats a MATCH, so a disagreement among one source's
   offices shows as a DISCREPANCY.
4. **Entry `sources`** list every assertion of the field from planned sources,
   whatever its status: NO_VALUE and UNAVAILABLE too, with their status detail.
   The reviewer sees why a source gave nothing. Order is by rank, then
   assertion order.
5. **Location rows** exist for every group in the OfficeMap, Gold groups and
   reported-only alike, in every location field (planned or not), so they
   always agree with the SET entry (rule 10).
   - A reported-only group with no usable value in a field → CANNOT_BE_VERIFIED
     NO_VALUE, MISSING_VALUE (or AMBIGUOUS_MATCH if some value was AMBIGUOUS).
6. **A source office that is ambiguous** (Part C, `group_id` None) adds its
   values to no row. Its Gold candidate groups are already AMBIGUOUS, which
   gives AMBIGUOUS_MATCH by V5.
7. **Fields not in `requested_fields`** (a targeted case) are treated like
   unplanned fields, with the rationale "not requested in this case".
8. **Rationales (D6)** are fixed sentences with no values:
   - a provider field gets one sentence per outcome, e.g.
     "CAQH (rank 1) matches the directory.";
   - a location field gets counts per status, e.g.
     "3 offices: 1 CONFIRMED, 2 CANNOT_BE_VERIFIED.";
   - PENDING_MENTOR fields keep the skeleton's sentence.
9. **Reuse instead of copying:**
   - skeleton's `_gold_value` becomes public `gold_value`, next to the
     `office_values` and `location_context` that Part C made public;
   - office_audit uses `common.finding_key.REPORTED_ONLY_PREFIX` instead of its
     own copy.
10. **Test data.** The spec says D1-D12 use gold_mini + caqh_mini. Those two
    share no office and hold few of the needed cases (no LICSW, no name
    conflict, no AMBIGUOUS languages). So:
    - D1 and D12 use gold_mini + caqh_mini + the real planner + a fake NPPES,
      as the spec says;
    - D2-D11 build a small Gold record and CaseState with a SearchPlan and
      bundles by hand (the same builders as Part C's tests). Each case is then
      exact and readable.

## Step 1 - failing tests (then stop)

`agent_plane/tests/test_validation.py`:
- D1-D13 as in the spec (D13 `seed` prints status x reason counts per field);
- extra tests for the defaults:
  - the rank order and tie;
  - "means nothing" on both sides;
  - one source's two offices disagreeing → DISCREPANCY;
  - NO_VALUE and UNAVAILABLE listed in sources with their detail;
  - a reported-only group's rows in a field nobody filled;
  - a field not requested;
  - rationales contain no Gold or evidence value;
  - NOT_COMPARABLE passed over when a lower rank compares (V2).
- `test_run_case.py`: D12 with gold_mini + caqh_mini through `run_case`.
  Existing tests stay as they are; they only check the 29 entries and saving.

## Step 2 - code (then stop)

- `validation_agent.py` as above.
- `run_case_graph.py`: `steps[VALIDATE] = make_validate_step(gold, representation)`.
- skeleton_steps: `gold_value` made public. `build_skeleton_report` stays for its
  own tests (V9).
- office_audit: shared prefix constant.

## Step 3 - verify and close out (then stop)

- pytest (Postgres, seed), ruff, ruff format, mypy.
- One real case through the command (CAQH + NPPES), with counts only.
- Spec Progress (defaults, D13 counts), plan.md (Phase 4 done), session log,
  CLAUDE.md phase line (Phase 5 next: write spec 05), memory.
- Stop for "commit, push".
