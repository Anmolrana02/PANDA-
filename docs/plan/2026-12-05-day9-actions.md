# Plan: spec 09 step 6 - P1 Part D (take a batch, save decisions, history, retry)

Spec: `docs/specs/P1-portal-api.md` Part D, with the spec 09 corrections. 09 wins.
Branch: `feat/p1d-actions`, from main once step 5 (#46) is merged; until then stacked on
`feat/p1c-case-fields`.

`field_outcome.py` (D3) and the D1-D4 tests already exist from step 5. This part adds the endpoints.

## What gets built

1. **`POST /api/v1/batches/{id}/take`** (D1): OPEN → ASSIGNED, assignee = `PANDA_REVIEWER`, with
   the batch row locked. Any other state → 409 INVALID_STATE. Answer: the batch view (`Batch` in
   `lib/api.ts`), 200.
2. **`POST /api/v1/cases/{id}/actions`** (D2): `services/action_service.py`, one transaction with
   the batch row locked (`SELECT ... FOR UPDATE`). Steps 1-9 in spec order:
   - OPEN → 409 BATCH_NOT_TAKEN. CLOSED or REVIEWER_DECIDED → 409 BATCH_READ_ONLY.
   - Report reloaded from `report_store` → else 409 REPORT_NOT_READY.
   - `FindingKey.from_str`: bad text → 422 INVALID_INPUT; not in the report → 404.
   - EXPERT_REVIEW and the key outside the captured set → 409 BATCH_READ_ONLY.
   - `field_outcome`: not allowed → 422 DECISION_NOT_ALLOWED. The message never holds the value.
   - Append one `audit_actions` row. Stage REVIEW, or EXPERT in EXPERT_REVIEW. The row copies the
     baseline (gold), recommendation, status and score from the report row.
   - ASSIGNED → IN_PROGRESS through `require_transition`.
   - Recompute `fully_actioned`.
   - Answer 201 `{finding, progress}` (`SavedAction`): the finding as Part C builds it, plus the
     batch progress.
   - Body model: `NewActionBody` (extra fields forbidden).
3. **`GET /api/v1/cases/{id}/history?finding_key=`** (D4): every action for that key, oldest first
   (`HistoryItem`).
   - Unknown case → 404.
   - Bad key text → 422.
   - A well-formed key with no actions → `[]`.
4. **`POST /api/v1/cases/{id}/retry`** (D6): only when the Part C state is `failed`, otherwise 409
   NOT_RETRYABLE. It calls `send_case(..., retry=True)` with the next attempt number. Answer: the
   case's fields after the attempt (`CaseFields`), 200.
5. **Docs:**
   - README routes.
   - plan.md tick and session line.
   - Spec 09 progress notes, plus a P1-13 line for decision 1.
   - CLAUDE.md phase line.
   - Memory.

## Decisions (mine; change any before I start)

1. **Retrying a case that was sent but failed later.** These are cases that ran out of attempts,
   finished without a report, or are unknown to the case opener. `send_case(retry=True)` today only
   claims NOT_SENT or SEND_FAILED, so retry could never fix them. It will also claim SENT. Only the
   retry endpoint passes `retry=True`, and it checks the state is `failed` first.
   - If the new send fails, the old `agent_case_id` stays (D6: "linked only if the send works"). The
     case shows failed with the send error.
   - If it works, the new agent case replaces it.
   - No existing test covers `retry=True`.
2. **Retry races.** A second retry at the same moment finds the case SENDING, is not claimed, and
   gets 409 NOT_RETRYABLE.
3. **`fully_actioned`.** True when every staged key has a latest action of any kind, ESCALATE
   included (D2 step 8 as written). Part E checks finality. It is recomputed only when a decision is
   saved, so a case with no staged findings stays `false` in the batch progress. Part E's finish
   (E9) does not use the flag, so nothing breaks. I'll flag it in the progress notes for step 7.
4. **Feedback** is trimmed; blank becomes null.
5. **`decided_value` sent with ACCEPT, OUTREACH or ESCALATE** is ignored (D3).

## Tests first (`portal_plane/tests/test_actions.py`, `postgres`)

| # | Test |
|---|---|
| D5 | OPEN batch → save → 409 BATCH_NOT_TAKEN |
| D6 | taken batch, ready case, OUTREACH on phone/PL-0001 → 201; one action row (stage REVIEW, baseline, recommendation, status, score copied); batch IN_PROGRESS |
| D7 | same key saved twice → history has 2, oldest first; fields show the latest |
| D8 | key not in the report → 404 NOT_FOUND |
| D9 | decisions on all 4 staged keys → after the 4th, `fully_actioned` true and progress 1/2 (false after 3) |
| D10 | take an OPEN batch → ASSIGNED, assignee set; take it again (or a CLOSED batch) → 409 INVALID_STATE |
| D11 | SEND_FAILED case → retry → attempt 2, request id ends `-a2`, SENT, new agent case linked |
| D12 | ready case → retry → 409 NOT_RETRYABLE |
| extra | case EXHAUSTED → retry → new agent case linked (decision 1); retry that fails to send → old link kept, failed with the send error |
| extra | bad key text → 422 INVALID_INPUT; no report yet → 409 REPORT_NOT_READY; MODIFY "   " → 422 DECISION_NOT_ALLOWED (value not echoed) |
| extra | ACCEPT on a DISCREPANCY with a value sent → the recommendation is saved |
| extra | CLOSED batch → save → 409 BATCH_READ_ONLY |
| extra | EXPERT_REVIEW batch (made in the test): key outside the set → 409 BATCH_READ_ONLY; key inside → stage EXPERT; ESCALATE → 422 |
| extra | unknown case → 404 for actions, history and retry |

## Done when

pytest (Postgres included), ruff, ruff format and mypy pass. Then stop for "commit and push".
