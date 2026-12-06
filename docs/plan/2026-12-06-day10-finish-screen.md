# Plan: spec 09 step 9 - P2 Part D (finish batch and Expert Review screen)

Spec: `docs/specs/P2-portal-web.md` Part D (09 has no Part D corrections). API: P1 Part E (step 8).
Branch: `feat/p2d-finish-screen`, stacked on `feat/p1e-finish`. Web only.

## What gets built (in `BatchCaseWorkspace` and the panel)

1. **Finish batch (D1):** a button in the top bar when the batch is ASSIGNED, IN_PROGRESS or
   EXPERT_REVIEW. It asks once, inline: "Finish this batch?" with "Yes, finish" and "Cancel"
   (a real `<button>` pair, not `window.confirm`, so it is testable and keyboard friendly).
2. **Missing list (D2):** a 409 BATCH_INCOMPLETE shows "Not finished. Still to do:" and one button per
   missing case: provider name (or NPI) and "no report yet" or "N findings without a decision".
   Clicking one selects that provider (and its first missing finding when known).
3. **Expert review (D3):** after a finish that answers EXPERT_REVIEW, a banner
   "Expert review: N findings to settle" with one button per captured key (provider + field label),
   which selects that provider and finding. Only those findings are editable (the API's `editable`).
   In Expert Review the Escalate button is not shown.
4. **Closed (D4):** a banner "This batch is closed"; Finish hidden; the form is read only.
   REVIEWER_DECIDED is also read only.
5. **After any finish (D5):** the batch comes from the answer and the selected provider's fields are
   loaded again from the API.
6. Other finish errors (INVALID_STATE, 503) show near the button.

## Tests first (`components/review-batch/BatchFinish.test.tsx`)

| # | Test |
|---|---|
| D1 | finish answers 409 with 2 missing cases → both listed ("no report yet", "2 findings without a decision"); clicking one selects that provider |
| D2 | finish answers EXPERT_REVIEW with 2 keys → banner "Expert review: 2 findings to settle" with 2 links; a non-editable finding's buttons are disabled; Escalate not shown |
| D3 | batch CLOSED → "This batch is closed", Finish hidden, form disabled |
| D4 | batch OPEN → Finish hidden, Take shown |
| extra | Finish asks "Finish this batch?"; Cancel calls nothing; Yes calls `finishBatch` once |
| extra | a finish that closes the batch shows the closed banner and loads the selected case again |
| extra | an expert link for the other provider selects that provider and the finding |
| extra | a 409 INVALID_STATE on finish shows its message |
| extra | a missing NPI shows when the provider has no name |

## Decisions (mine)

1. Inline confirmation instead of a browser dialog.
2. The batch view has no captured keys, so after a page reload an Expert Review batch shows the
   banner without the list ("Expert review: settle the escalated findings"); the editable findings
   are still the only ones open. Adding the keys to the batch view is an API change for later.
3. The missing list stays until the next finish attempt (it is what the last finish said).
4. Field labels in the banner come from the finding key (a JSON list; its first part is the field).
