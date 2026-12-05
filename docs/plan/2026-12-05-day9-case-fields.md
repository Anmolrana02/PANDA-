# Plan: spec 09 step 5 - P1 Part C (a case's fields, review findings, batch view)

Specs: `docs/specs/P1-portal-api.md` Part C, corrected by `docs/specs/09-portal-solo.md`
(P1-7 progress fields, P1-8 staged kinds, P1-10 `staged_count`). 09 wins.
Branch: `feat/p1c-case-fields` from main once step 4 (with its CI fix) is merged.

## Spec gap: needs a decision before coding

P1 C2 row 6 says "dispatch PENDING **or DISPATCHING** → pending / waiting_for_worker", and row 7
(agent CREATED to ROUTING → worker_on_it) comes after it. But the case opener keeps a case
**DISPATCHING for the whole graph run** (`agent_plane/case_opener/dispatcher.py`: DISPATCHING until
it records DONE, a retry or EXHAUSTED). Read literally, a running case always shows "Waiting for a
worker", and "The agent is working on it" (E2E-3) never appears.

**Proposed fix (my recommendation):** row 6 becomes "dispatch PENDING, **or DISPATCHING while the agent
state is still CREATED**". Every other row stays. A worker that has started (PLANNED to ROUTING) then
reads as worker_on_it.

**Other option:** keep the table as written (the screen says "Waiting for a worker" until the run ends).

If you pick the fix, spec 09 gets a P1-12 line saying so, as for the other corrections.

## What gets built

1. **`services/field_outcome.py`** (P1 D3, pure), brought forward from Part D because C3's
   `allowed_decisions` needs it:
   - `allowed_decisions(row, stage)`: ACCEPT for CONFIRMED, or for DISCREPANCY with a recommended
     value; MODIFY and OUTREACH always; ESCALATE in stage REVIEW only.
   - `decided_value(decision, row, given)`: ACCEPT gives the gold value (CONFIRMED) or the
     recommendation (DISCREPANCY); MODIFY gives the given value trimmed, refused when blank;
     OUTREACH and ESCALATE give null.
   - `is_final(decision)`.

   Part D uses these unchanged and only adds the endpoint.
2. **`services/review_findings.py`** (C3-C5, pure, no I/O):
   `build_review_findings(report, staged_actions, latest_actions, expert_keys, batch_state)`.
   - One `ReviewFinding` per row, with every item in C3's table.
   - `rule_origin` comes from the entry's computed `rule_origin`.
   - `sources` are the entry's sources whose `source_id` is in the row's `evidence_sources`.
   - `staged_kind` is in REVIEW/VERIFY/OUTREACH/ESCALATE (09 P1-8).
   - `review_state` follows C4. `editable` follows D5: ASSIGNED or IN_PROGRESS, or EXPERT_REVIEW
     with the key in the set.
   - **Order (C5):**
     1. Provider rows in field-catalog order.
     2. Then one group per location, in the order of the practice_locations rows: inside a group,
        practice_locations, then practice_address, then location_name, then the rest in catalog order.
     3. A location key with no practice_locations row goes last, in report order (decision 2).
   - `location_number` is 1, 2, ... per group.
3. **`services/validation_report_service.py`**: reads the report, outcome and staged actions for an
   agent case through `report_store` (F3), plus the latest action per key and the Expert Review keys
   from the portal tables.
4. **`services/case_state.py`** (C2): `case_state(case, gold_has_npi, has_report, progress, now, grace)`,
   a pure function implementing the table (with the fix above, if chosen).
   - Row 10: the case opener unreachable (reason "case opener unavailable") → 503 STORE_UNAVAILABLE.
   - An agent case the case opener doesn't know (NOT_FOUND) → failed, "the case opener has no record
     of this case" (decision 3).
   - `finished_at` missing on a CLOSED/HITL_PENDING case counts as just finished (results arriving).
   - A read never opens or retries anything (the opener is only asked `get_progress`).
5. **`GET /api/v1/cases/{case_id}/fields`** (C1 + 09 P1-10): `case_id`, `npi`, `state`, `pending_step`,
   `failure_reason`, `route`, `case_score`, `coverage`, `staged_count` and `findings` (empty unless
   ready). Gold is read once per call (row 1). Unknown case → 404 NOT_FOUND.
6. **`GET /api/v1/batches/{batch_id}`** (C6):
   - The batch: id, audit id, audit name, position, state and assignee.
   - Its cases in order: case id, npi, Gold name and npi_type (null when the lookup fails),
     `fully_actioned` and `send_state`.
   - `progress {done, total}`.
   - An unknown batch → 404.
7. **`schemas.py`**: `ReviewFinding`, `CaseFieldsAnswer`, `BatchAnswer`, matching `lib/api.ts`
   (checked: the types there already have these names).
8. **Docs**: plan.md step 5 ticked and a session line; spec 09 progress notes (and P1-12 if chosen).

## Tests first

`test_review_findings.py` (pure, on `sample_report.json`), `test_field_outcome.py` (pure),
`test_case_fields.py` (API, `postgres`).

| # | Test |
|---|---|
| C1 | sample report, staged actions for the 4 non-CONFIRMED rows → 6 findings; degree, then license_number, then PL-0001 (practice_locations, phone), then the reported-only location (practice_locations, phone); location_number 1, 2 |
| C2 | the 2 CONFIRMED rows NO_ACTION_NEEDED, the other 4 NEEDS_REVIEW |
| C3 | an unscored row → confidence.scored false, score null |
| C4 | MODIFY then OUTREACH on one key → latest_action OUTREACH, FLAGGED_FOR_OUTREACH |
| C5 | license_number → rule_origin PENDING_MENTOR |
| C6 `postgres` | NOT_SENT → pending / start_being_tried, findings [] |
| C7 `postgres` | SENT, dispatch PENDING → pending / waiting_for_worker |
| C8 `postgres` | SENT, dispatch DISPATCHING, agent VALIDATING → pending / worker_on_it (the case the gap is about) |
| C9 `postgres` | HITL_PENDING 60 s ago, no report → pending / results_arriving |
| C10 `postgres` | HITL_PENDING 400 s ago, no report → failed, "finished without a report" |
| C11 `postgres` | dispatch EXHAUSTED (reason from the opener) / SEND_FAILED (send_error) → failed with that reason |
| C12 `postgres` | report saved with outcome needs_review / 0.71 / 0.8 and 4 staged actions → ready, 6 findings, route/score/coverage, staged_count 4 |
| C13 `postgres` | GET fields twice in each state → the fake got no open_case call |
| C14 `postgres` | batch with 2 cases, one NPI removed from Gold afterwards → that case's name null, the other named |
| extra | DISPATCHING + agent CREATED → waiting_for_worker |
| extra | sources are only the row's evidence sources; staged_kind upper case; editable false on an OPEN batch, true on ASSIGNED |
| extra `postgres` | NPI removed from Gold → not_in_directory; case opener unreachable → 503 STORE_UNAVAILABLE; unknown case / batch → 404 |
| D1-D4 (brought forward) | ACCEPT on DISCREPANCY "555-0199" → that value; CANNOT_BE_VERIFIED → MODIFY, OUTREACH, ESCALATE; MODIFY "   " refused; stage EXPERT → no ESCALATE |

## Decisions (mine; change any before I start)

1. `field_outcome` is built in this part (Part D needs it unchanged), with its four pure tests.
2. A location key with no practice_locations row goes after all others, in report order.
3. An agent case unknown to the case opener → failed, "the case opener has no record of this case".
   A wrong key or another opener error → 503 STORE_UNAVAILABLE (like unreachable).
4. `staged_count` = findings that need a decision (staged), decided or not. The progress of
   decisions comes from `review_state` and the batch view's `fully_actioned`.

## Done when

pytest (Postgres included), ruff, ruff format and mypy pass. Then stop for "commit and push".
