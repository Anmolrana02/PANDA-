# Feature spec: 05 - scoring, routing, ledger and outreach

Save as `docs/specs/05-scoring.md`.
Owner: Anmol (solo). Phase in plan.md: 5. Status: **draft v2 (2026-12-05 10:05)**,
re-checked against the real trust rules, CAQH data and repo (main @ 91eb506).
One spec per phase, **one PR per part**: A → B → C → D.
Start after spec 04 is merged (scoring reads the real findings).
Rule facts below were measured on the real `trust.csv` + committed
supplement on 2026-12-05.

## Changes in v2 (re-check, 2026-12-05)

1. **Recency floor 0.5** [Anmol]. Measured: every CAQH record is 239+ days
   old. With v1's rule (recency falls to 0), every CAQH-only finding scored
   0.45-0.64, so *every* real case was LOW → `escalate`. A record with no
   date already got 0.5, so an old date scored worse than no date. Now old
   dates get at least 0.5. Measured result: CAQH-only findings 0.53-0.74
   (average 0.69), so most cases become `needs_review`.
2. **Auto-confirm uses the guide's rule** [Anmol]. v1 also required every
   scored row's action to be AUTO_CLOSE. In the real trust rules npi_type,
   address, specialty, gender and accepting-patients never allow AUTO_CLOSE,
   and npi_type is in every case, so no case could ever be CLOSED. Now:
   high band + coverage ≥ 0.80 + no DISCREPANCY (fatal / expert / outreach
   are caught by earlier route lines). Row actions are unchanged: they still
   say what a reviewer may do with each finding.
3. D4 wording: `npi` is also tier_3_fatal in trust.csv, but it is the case's
   key, not an audited field, so only `npi_type` can turn fatal.
4. Checked, no change needed: fields with several trust names (provider_name,
   specialty, practice_address) never disagree on weights, trust score or
   claims support for the same source, so B2's `ValueError` never fires on
   the real rules.
5. `acl_engine.py` and `router.py` still carry the old "HAND-WRITTEN" header
   on main. Spec 04 decision 12 says Claude Code writes everything: remove
   the header in Part B / Part C if it is still there, or Claude Code may
   refuse to write those files.

## What Phase 5 delivers

The last four steps stop faking:
- SCORE gives every verified finding a confidence score from the trust rules
  (no LLM) and flags fatal findings;
- ROUTE picks the case's next action;
- WRITE_LEDGER saves the scored report plus the case result;
- OUTREACH stages the follow-up work for reviewers and sets the final state:
  CLOSED for a safe auto-confirm, otherwise HITL_PENDING.
After this, no step in the graph is fake.

## Decisions

Claude's defaults unless marked [Anmol]. Every number lives in
`confidence_policy.json` or in the trust rules, never in code.

- D1. **Which rows get a score:** CONFIRMED, DISCREPANCY and FATAL_FLAW rows
  (they have a winning source). CANNOT_BE_VERIFIED rows stay unscored: as
  the guide says, they count against coverage, not as zero.
- D2. **The five factors** of the winning source's evidence (their weights
  come from that rule's `acl_effective_weights`):
  - authority = the rule's `trust_score` (0.85 / 0.60 / 0.30);
  - recency = 1.0 if the source date is within the field's `freshness_days`;
    then falling in a straight line to the **floor (0.5)** at twice that
    age, and staying at the floor after that; 0.5 if the source gave no
    date. **[Anmol: floor 0.5]**
  - quality = 1.0 for STATED, 0.8 for TRANSFORMED;
  - reliability = the rule's `claims_support`: High 1.0, Medium 0.7,
    Low 0.4;
  - corroboration = the share of the other usable sources that agree with
    the winner; 0.5 when there is no other source.
- D3. **Deduction:** a field in sensitivity tier_3 or tier_3_fatal whose
  winner is not rank 1 loses 0.10 ("sensitive field without a strong primary
  source", from the guide's examples). Final score = ACL − deductions,
  clamped to 0-1. (Staleness is not deducted again: the guide says rules
  already covered by a factor don't deduct twice.)
- D4. **Fatal:** a DISCREPANCY on a tier_3_fatal field becomes FATAL_FLAW,
  keeping its reason code. Only `npi_type` can trigger it (`npi` is
  tier_3_fatal too, but it is the case key, not an audited field). Measured:
  Gold npi_type is never blank, and CAQH disagrees with Gold for 0 of 832
  providers (443 say "Both" → NOT_COMPARABLE), so fatal cases are rare on
  real data; tests use fixtures.
- D5. **Field-level settings when a field has several trust names** (e.g.
  provider_name's first name has a 90-day freshness limit, middle name 365):
  the strictest value is used (the smallest `freshness_days`, the highest
  tier, `human_review_required` if any name has it).
- D6. **Row action words** come from trust.csv (spec.md question 3
  proposal: trust.csv words per field, guide words per case):
  - FATAL_FLAW → EXPERT;
  - CONFIRMED with score ≥ 0.80, AUTO_CLOSE allowed and no human review
    required → AUTO_CLOSE;
  - DISCREPANCY with score ≥ 0.80, RECOMMEND_UPDATE allowed and no human
    review → RECOMMEND_UPDATE;
  - DISCREPANCY on a field with `human_review_required` and
    PROVIDER_OUTREACH allowed → PROVIDER_OUTREACH;
  - everything else → HITL.
  The chosen action must be in the field's `acl_allowed_actions`;
  otherwise HITL, which every rule allows.
- D7. **Case score** = the average of the scored rows' final scores (None
  when there are none). **Coverage** = scored rows ÷ all rows of planned
  fields (pending and unplanned fields don't count). Bands: high ≥ 0.80,
  medium ≥ 0.65, low below (the guide's numbers).
- D8. **Route** (guide words), first match wins:
  1. any FATAL_FLAW → `fatal`;
  2. any row action EXPERT → `expert`;
  3. any row action PROVIDER_OUTREACH → `provider_outreach`;
  4. band high, coverage ≥ 0.80 and no DISCREPANCY → `auto_confirm`
     **[Anmol: the guide's rule; row actions are not required to be
     AUTO_CLOSE]**;
  5. band high or medium → `needs_review`;
  6. otherwise (low band or no score) → `escalate`.
  `auto_confirm` → CLOSED; every other route → HITL_PENDING.
  Honest expectation: with year-old CAQH data and no other agreeing source,
  findings top out near 0.74, so real cases rarely auto-confirm until NPPES
  or web evidence agrees. That is the correct result for old data.
- D9. **Staged actions** (guide 3.6), one per row that isn't CONFIRMED, none
  for an auto-confirmed case:
  - FATAL_FLAW → `escalate`;
  - row action PROVIDER_OUTREACH → `outreach`;
  - other DISCREPANCY → `review`;
  - CANNOT_BE_VERIFIED → `verify`.
  (An auto-confirmed case can still have CANNOT_BE_VERIFIED rows, up to 20%
  by the coverage rule; per the guide, nothing is staged for it.)
- D10. **Where results are saved:** the same `validation_reports` row gets
  four new columns (route, case_score, coverage, staged_actions), so the
  portal reads one row per case (P1 already expects `get_outcome` and
  `get_staged_actions`). No email yet: sending email is on the cut list.

---

## Part A - state and store changes

A1. `agent_plane/graph/state.py` gets two frozen models and two `CaseState`
    fields. They go in `state.py` so `CHECKPOINT_ALLOWED_TYPES` covers them
    automatically.
    - `CaseScore`: `score` (float 0-1 or None), `coverage` (float 0-1) and
      `band` (StrEnum HIGH / MEDIUM / LOW, or None when score is None);
    - `StagedAction`: `finding_key` (text, `FindingKey.to_str()`), `field`,
      `location_key`, `kind` (StrEnum REVIEW / VERIFY / OUTREACH /
      ESCALATE) and `reason` (the row's reason code);
    - `CaseState.case_score: CaseScore | None = None` (set by SCORE);
    - `CaseState.staged_actions: tuple[StagedAction, ...] = ()` (set by
      OUTREACH, replaced, not added to).
    New state rules:
    - 7g: `case_score` may only be set from SCORING onwards;
    - 7h: `staged_actions` must be empty unless the status is final.
A2. `data_plane/stores/sql/validation_reports.sql` adds
    `ALTER TABLE validation_reports ADD COLUMN IF NOT EXISTS ...` for
    `route text`, `case_score double precision`, `coverage double precision`
    and `staged_actions jsonb`. All are nullable, so old rows stay valid,
    and running the file twice is safe. (Tell the teammate: P1 rule A5 says
    a new migration re-runs this file.)
A3. `report_store.ReportStore`:
    - `save(report, outcome)`: `outcome` is a new frozen model
      `CaseOutcome(route, case_score, coverage)`. The same report + outcome
      again → ALREADY_SAVED; a different one under the same id →
      `ReportConflictError` (spec 02d-1 rule B5 extended);
    - `save_staged_actions(case_id, actions)`: overwrites the column. Safe
      to repeat; the report itself never changes;
    - `get_outcome(case_id) -> CaseOutcome | None` and
      `get_staged_actions(case_id) -> tuple[dict, ...]`.
A4. Tests:
    - state rules 7g and 7h;
    - checkpoint round trip with `CaseScore` and `StagedAction` (strict
      allow-list);
    - `postgres` tests for the new store methods, the SQL file run twice,
      and an old row (new columns empty) still readable.

---

## Part B - the scoring engine (agent_plane/graph/scoring/acl_engine.py, confidence_policy.json)

### confidence_policy.json

```json
{
  "policy_version": "policy-v1",
  "bands": {"high": 0.80, "medium": 0.65},
  "auto_confirm_min_coverage": 0.80,
  "action_min_score": 0.80,
  "recency": {"no_date": 0.5, "floor": 0.5},
  "quality": {"STATED": 1.0, "TRANSFORMED": 0.8},
  "reliability": {"High": 1.0, "Medium": 0.7, "Low": 0.4},
  "corroboration_single_source": 0.5,
  "deductions": {"sensitive_without_primary": 0.10},
  "sensitive_tiers": ["tier_3", "tier_3_fatal"],
  "fatal_tiers": ["tier_3_fatal"]
}
```

Loaded into a frozen Pydantic model `ConfidencePolicy`, which refuses
missing or extra keys and numbers outside 0-1.

### Rules

B0. If `acl_engine.py` still has the "HAND-WRITTEN" header, remove it
    (spec 04 decision 12).
B1. `field_settings(field, rules) -> FieldSettings` (frozen): tier,
    freshness_days, allowed_actions, human_review_required, per D5, read
    from the active rules of the field's trust names (any source). A field
    with no active rule raises `ValueError`.
B2. `score_row(field, row, winner, others, rules, policy, validated_at) ->
    Confidence`:
    - `winner` is the winning source's assertion;
    - `others` are the other usable assertions for the row, each with its
      comparison outcome;
    - the weights and the authority/reliability inputs come from the
      winner's rule for that field. If the field's trust names disagree on
      the weights for that source, raise `ValueError`; never guess
      (checked: never happens on the real rules);
    - recency: age = `validated_at` date − the source's date, in days;
      `f` = freshness_days; age ≤ f → 1.0; age ≥ 2f → floor;
      in between → 1.0 − (1.0 − floor) × (age − f) / f; no date → no_date;
    - deductions follow D3;
    - it returns `Confidence(scored=True, score=round(final, 4),
      action=..., factors={5 factors}, penalties={applied deductions})`.
      `penalties` is `{}` when none applied.
B3. Corroboration "agrees" means: for a CONFIRMED row, the other source also
    matched Gold; for a DISCREPANCY row, the other source's value compares
    MATCH with the winner's value (same comparator, spec 04 Part B).
B4. `action_for(status, score, settings, policy)` follows D6.
B5. `score_report(report, state, rules, policy) -> (ValidationReport,
    CaseScore)`:
    - scores every row per D1, turns tier_3_fatal DISCREPANCY rows into
      FATAL_FLAW (D4) and recomputes each entry's status (worst row, spec 04
      decision 13);
    - unscored rows keep `Confidence(scored=False, score=None,
      action="HITL")`;
    - returns the new report (the contract recomputes totals and conflicts)
      and the `CaseScore` per D7.
    The winner and others for each row are found from `state.evidence_bundles`
    by `row.evidence_sources` (and, for location rows, by
    `evidence_location_refs`).
B6. Pure: no I/O apart from loading the policy file, the same output for the
    same inputs, no LLM.

### Acceptance tests (agent_plane/tests/test_scoring.py)

| # | Given | Then |
|---|---|---|
| B1 | weights {0.2, 0.2, 0.25, 0.2, 0.15}, factors authority 0.85, recency 1, quality 1, reliability 0.7, corroboration 0.5 | score = 0.2·0.85 + 0.2·1 + 0.25·1 + 0.2·0.7 + 0.15·0.5 = 0.835 |
| B2 | freshness 30; source date 20 / 45 / 60 / 400 days old / no date | recency 1.0 / 0.75 / 0.5 / 0.5 / 0.5 |
| B3 | tier_3 field, winner rank 2 | penalty sensitive_without_primary 0.10 applied |
| B4 | npi_type DISCREPANCY | row becomes FATAL_FLAW, action EXPERT |
| B5 | CONFIRMED, score 0.9, AUTO_CLOSE allowed, no human review | AUTO_CLOSE |
| B6 | accepting_new_patients DISCREPANCY (human_review_required true) | PROVIDER_OUTREACH |
| B7 | CANNOT_BE_VERIFIED row | unscored, action HITL |
| B8 | two sources agree with the winner, one disagrees | corroboration 2/3 |
| B9 | a report with 4 scored rows (0.9, 0.8, 0.7, 0.6) and 6 rows of planned fields | case score 0.75, coverage 0.6667, band MEDIUM |
| B10 | policy file with an extra key, a missing `recency.floor`, or a value 1.5 | refused |
| B11 | field_settings(provider_name) on the real rules (`seed`) | freshness 90 (strictest of 90 / 365), tier_1 |
| B12 `seed` | every real provider (CAQH real, NPPES faked unavailable) through spec 04, then score_report | every report valid; every scored row 0 ≤ score ≤ 1; print the case-band counts for the PR (expected: mostly MEDIUM; CAQH-only rows measured 0.53-0.74) |

---

## Part C - routing and staging (agent_plane/graph/routing/router.py, agent_plane/graph/action/action_staging.py)

C0. If `router.py` still has the "HAND-WRITTEN" header, remove it.
C1. `Route` StrEnum: AUTO_CONFIRM "auto_confirm", NEEDS_REVIEW
    "needs_review", ESCALATE "escalate", FATAL "fatal", PROVIDER_OUTREACH
    "provider_outreach", EXPERT "expert".
C2. `choose_route(report, case_score, policy) -> Route` follows D8. An
    unknown band or a missing score never gives `auto_confirm` (the guide's
    "unknown bands fall back to human review").
C3. `terminal_status(route) -> AgentCaseState`: AUTO_CONFIRM → CLOSED,
    everything else → HITL_PENDING.
C4. `stage_actions(report, route) -> tuple[StagedAction, ...]` follows D9:
    in report row order, with finding keys from `report.finding_keys()`.
    For AUTO_CONFIRM it returns `()`.
C5. Pure functions, no I/O.

Tests (`agent_plane/tests/test_router.py`): one test per D8 line, in
priority order (e.g. a fatal row and an outreach row together → `fatal`);
auto_confirm refused when coverage is 0.79 or any DISCREPANCY exists;
**auto_confirm given when band high, coverage 0.85, no discrepancy, even
though the confirmed npi_type row's action is HITL (npi_type doesn't allow
AUTO_CLOSE)**; `terminal_status` for every route; `stage_actions` kinds for
each row type, and `()` for auto_confirm.

---

## Part D - the four real steps and wiring

### Steps (replace the skeleton ones)

D-1. SCORE (`agent_plane/graph/scoring/score_step.py`,
     `make_score_step(trust_path, supplement_path, policy)`):
     - checks the rule versions against the case's pins
       (`RuleVersionMismatch`, reused from spec 03 Part A);
     - loads the rules and calls `score_report`;
     - returns `{"status": SCORING, "report": scored, "case_score": ...}`.
D-2. ROUTE (`make_route_step(policy)`): `choose_route`; returns
     `{"status": ROUTING, "route": route.value}`.
D-3. WRITE_LEDGER (`agent_plane/ledger/ledger_writer.py`,
     `make_ledger_step(store)`): `store.save(state.report,
     CaseOutcome(route, score, coverage))`; SAVED and ALREADY_SAVED are both
     fine; returns `{"report_saved": True}`.
D-4. OUTREACH (`agent_plane/graph/action/outreach.py`,
     `make_outreach_step(store)`):
     - `stage_actions(report, route)`;
     - `store.save_staged_actions(case_id, actions)`;
     - returns `{"status": terminal_status(route), "staged_actions":
       actions}`.
     The final state comes last, after both saves (guide: "a case must not
     appear finished while its report is still being written").

### Wiring

D-5. `run_case` builds all seven real steps:
     - plan (spec 03 A), collect (03 D), validate (04 D);
     - score, route, ledger, outreach (this part).
     `make_skeleton_steps` is no longer used by `run_case`; it stays for its
     own tests. `run_case` takes `policy` (loaded once by the command from
     `agent_plane/graph/scoring/confidence_policy.json`).
D-6. The command's summary line adds case score, coverage and route.
     02e's trace metadata adds `policy_version`.

### Acceptance tests (agent_plane/tests/test_graph_end_to_end.py)

| # | Given | Then |
|---|---|---|
| D1 | gold_mini + caqh_mini + fake NPPES, memory saver, fake store | final HITL_PENDING or CLOSED per the route; the store holds the scored report, the outcome, and the staged actions |
| D2 | a case built to auto-confirm: made-up fixture where CAQH equals Gold on every planned field, CAQH date inside every freshness limit, and fake NPPES agreeing on its fields (CAQH alone with a fresh date stays near 0.77; the agreeing second source lifts it above 0.80) | route auto_confirm, status CLOSED, staged actions () |
| D3 | a case with an npi_type mismatch | route fatal, an escalate action, HITL_PENDING |
| D4 | the store fails once in OUTREACH | the case stops at ROUTING with report_saved True; re-running finishes it; the report was saved once and the actions once |
| D5 | a finished case re-run | returned as saved; nothing runs (spec 02d-2) |
| D6 | trust file changed between start and SCORE | RuleVersionMismatch |
| D7 `postgres` | the command on gold_mini with real Postgres | exit 0; the `validation_reports` row has route, case_score, coverage, staged_actions |
| D8 `seed` | 20 real providers end to end (real CAQH, NPPES faked unavailable) | all finish; print route counts and the average case score for the README |

## Files

- A: `agent_plane/graph/state.py`, `data_plane/stores/sql/validation_reports.sql`,
  `data_plane/stores/report_store.py` (+ tests)
- B: `agent_plane/graph/scoring/acl_engine.py`, `agent_plane/graph/scoring/confidence_policy.json`,
  `agent_plane/tests/test_scoring.py`
- C: `agent_plane/graph/routing/router.py`, `agent_plane/graph/action/action_staging.py`,
  `agent_plane/tests/test_router.py`
- D: `agent_plane/graph/scoring/score_step.py`, `agent_plane/ledger/ledger_writer.py`,
  `agent_plane/graph/action/outreach.py`, `agent_plane/graph/run_case_graph.py`,
  `agent_plane/graph/tracing.py`, `agent_plane/tests/test_graph_end_to_end.py`
- `docs/spec.md` section 7 (fill in the scoring policy from this spec),
  `docs/plan.md` (tick Phase 5 lines, session log), `README.md` (the route
  words and what CLOSED / HITL_PENDING mean)

## Out of scope

- Email or notifications to reviewers (cut list; the staged actions in the
  table are what the portal shows).
- Expert Review workflow and batch completion (portal side).
- Website and Google evidence (spec 06), which changes scores only through
  more corroboration.
- A rationale written by an LLM for reviewers (portal side, guide 6.5).
- The guide's other example deductions (duplicated source family, ambiguous
  provider-location match): not added; ambiguous matches are already
  CANNOT_BE_VERIFIED (AMBIGUOUS_MATCH) and unscored.

## Open (change before building if you disagree)

- D1, D3, D5, D6, D7, D9, D10 are Claude's defaults. D2's floor and D8's
  auto-confirm rule were decided by Anmol on 2026-12-05.
- `policy_version` "policy-v1" is saved in traces (02e). It is not added to
  the report contract (that would be a contract change); say if you want it
  there.

## Progress

- [x] Part A (2026-12-05, branch `feat/05a-state-store`). Defaults Claude filled in
  (plan `docs/plan/2026-12-05-day5-state-store.md`):
  - `save(report, outcome=None)`: the outcome is optional until Part D, so today's
    WRITE_LEDGER keeps working; Part D always passes one;
  - staged actions are plain dicts at the store (data_plane never imports
    agent_plane); `save_staged_actions` for a case with no saved report raises
    `LookupError`;
  - `get_outcome` is None for a missing row or a row with no route;
  - rule 7g also allows CANCELLED; rule 7h uses CLOSED / HITL_PENDING (as rule 7e).
  Every save writes the new columns, so a database must run the updated
  `validation_reports.sql` before this code (local: README command; portal: the
  teammate's migration).
- [x] Part B (2026-12-05, branch `feat/05b-scoring`). Defaults Claude filled in
  (plan `docs/plan/2026-12-05-day5-scoring-engine.md`):
  1. rank = spec 04's rank (plan trust weight, 1 = best planned source);
     `ranked_sources`, `usable` and `worst_status` in validation_agent made
     public so scoring uses the same rules;
  2. winner = first usable assertion by rank from the row's sources whose value
     equals the row's evidence value (and, for an office row, from one of its
     offices); a scored row with no such assertion raises `ValueError`;
  3. allowed actions across trust names = the actions every rule allows;
  4. rule text read strictly (true/false, numbers, known tiers and labels,
     exactly the five weights); anything else raises naming the field;
  5. row score, case score and coverage rounded to 4 places;
  6. coverage is 0.0 when no rows of planned fields; no scored row → score and
     band None;
  7. unscored rows get `Confidence(scored=False, action="HITL")`;
  8. `practice_locations` (SET) has no comparator: every other source in the
     row's office group counts as agreeing (found by B12);
  9. `score_row` also takes `winner_rank` (for D3); `case_score_for(report,
     plan, policy)` is public.
  B12 on the real data (CAQH real, NPPES faked unavailable), 1,000 providers:
  832 MEDIUM, 168 no score (nothing scored: not in the CAQH file).
- [x] Part C (2026-12-05, branch `feat/05c-routing`). Defaults Claude filled in
  (plan `docs/plan/2026-12-05-day5-routing.md`):
  1. "any row action EXPERT / PROVIDER_OUTREACH" reads every row's
     `confidence.action` (unscored rows say HITL, so never trigger);
  2. "no DISCREPANCY" means no row with DISCREPANCY status; CANNOT_BE_VERIFIED
     rows don't block auto-confirm (the coverage line limits them);
  3. D9 kind order: FATAL_FLAW → ESCALATE (whatever its action), DISCREPANCY
     with PROVIDER_OUTREACH → OUTREACH, other DISCREPANCY → REVIEW,
     CANNOT_BE_VERIFIED → VERIFY; the spec's lowercase words are Part A's
     uppercase `StagedActionKind`;
  4. the `escalate` route stages like every non-auto route; only
     `auto_confirm` stages nothing;
  5. the old header lines are gone from both files.
- [x] Part D (2026-12-05, branch `feat/05d-steps`). Defaults Claude filled in
  (plan `docs/plan/2026-12-05-day5-steps-wiring.md`):
  1. D2/D3 use a made-up rules pair (`agent_plane/tests/fixtures/rules_scoring/`:
     degree from CAQH + NPPES, npi_type tier_3_fatal from NPPES + CAQH) and a
     copy of gold_mini with npi_type INDIVIDUAL (its made-up '1' is
     NOT_COMPARABLE); the test adapters echo Gold's values dated today;
  2. D6 calls the SCORE step directly (run_case refuses earlier with
     PinnedVersionChanged);
  3. D4: the fake store fails once in `save_staged_actions`;
  4. `make_route_step` lives in router.py; the store contract is the
     `CaseStore` Protocol in ledger_writer.py; `check_rule_versions` in the
     planner is public so SCORE uses the same check;
  5. `policy_version` is added to the trace metadata only when given
     (run_case always gives it);
  6. existing tests changed with Anmol's approval (spec D-5 changed the rule):
     5 fake stores gained `outcome` + `save_staged_actions`; test_c2 expects
     `escalate` (fake NO_VALUE evidence, nothing scored).
  D8 (20 real providers, real CAQH, NPPES faked unavailable): 10 needs_review,
  8 provider_outreach, 2 escalate; average case score 0.7008; none auto-confirm.
  Real trial (CAQH + live NPPES, NPI ...5699): HITL_PENDING, needs_review,
  score 0.7009, coverage 0.6531; 39 staged actions (14 REVIEW, 25 VERIFY)
  saved in `validation_reports`.
