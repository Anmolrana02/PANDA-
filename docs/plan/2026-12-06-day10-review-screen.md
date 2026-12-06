# Plan: spec 09 step 7 - P2 Part C (review workspace `/review/[batchId]`)

Spec: `docs/specs/P2-portal-web.md` Part C, plus spec 09 P2-2 (case header) and P2-3 (staged kind
badge). API: P1 Parts C and D (steps 5-6, merged as #46 and #47). Branch: `feat/p2c-review-screen`
from main @ 62ef037. Web only: no API change, no new npm package.

## What gets built

Same pattern as step 4: client components, an optional `api` prop (default the real client),
tests pass `test-utils/fakeApi.ts`, `next/navigation` mocked.

1. **`app/review/[batchId]/page.tsx`**: wraps the workspace in `<Suspense>` (it calls `useParams`;
   Cache Components needs that, step 4 note).
2. **`components/review-batch/BatchCaseWorkspace.tsx`**: the page.
   - **Top bar:** audit name, "Batch N", state label, assignee (or "Not assigned"),
     "D of T providers done", "Take batch" only when OPEN (`takeBatch` answers the batch view).
     Finish batch waits for Part D.
   - **Left:** the batch's providers in API order: name (NPI alone when the name is null), type,
     NPI, "Done" when `fully_actioned`. Each is a `<button>`; the first is selected on load.
   - **Selection number (C3):** each provider pick bumps a counter. Every answer (fields, poll,
     retry, save) carries the number it started with and is dropped when it no longer matches.
   - **Waiting states (C1):** `pending` shows the `pending_step` words and asks again every 5 s
     (`pollMs` prop, default 5000, so tests can use a short one); `failed` shows the reason and a
     Retry button (`retryCase`, its answer replaces the fields); `not_in_directory` shows "This
     provider is not in the directory"; `ready` shows the case header, table and panel. Polling
     stops on another pick or leaving the page (timer cleared).
   - **Case header (P2-2):** route label, case score (whole percent / "Not scored"), coverage,
     "N findings need a decision" ("1 finding needs a decision").
   - **Saving (C2):** the workspace does the call. On success it puts the answer's finding in place
     of the old one and takes the answer's progress; nothing changes before the answer.
   - **Read only (C5):** an OPEN batch shows "Take this batch to start reviewing" and disables the
     form. A 409 BATCH_NOT_TAKEN / BATCH_READ_ONLY / INVALID_STATE to a save makes the page read
     only and shows the API's message until reload. Other errors go to the form (C6).
3. **`AuditCaseReviewTable.tsx`** (middle): findings in API order (W4), a heading row when the
   group changes: "Provider details", then "Location N - <display address>" (location key when the
   address is missing). Row: field label, outcome, review state, confidence, staged kind badge
   (P2-3) when the finding needs a decision. The field cell holds a real `<button>` (keyboard,
   C7); clicking anywhere on the row selects it; the selected row has `aria-selected`.
4. **`CaseDetailEvidencePanel.tsx`** (right), for the selected finding:
   - representation and location; current directory value and recommended value ("None" when
     null); outcome, reason code, confidence; rule-origin badge; staged kind;
   - sources table: source, value, last updated, retrieved, link (`target="_blank"`,
     `rel="noopener noreferrer"`), matches directory Yes / No / -;
   - the pipeline rationale (plain text, never HTML);
   - decision form: four `<button>`s, each enabled only when in `allowed_decisions` and `editable`
     and the page is not read only; a labelled value box for Modify (Save disabled while blank);
     a labelled feedback box, at most 2000 characters; Save disabled while a save runs;
   - history (`getHistory`), oldest first as the API gives it; reloaded after a save;
   - Previous / Next buttons over the table order.
   - The parent gives the panel `key={caseId + finding_key}`, so unsaved text is dropped on any
     switch of finding or provider (C4).

## Tests first (Vitest + Testing Library, API faked)

| # | Test |
|---|---|
| C1 | findings in API order (degree, license_number, PL-0001 rows, reported-only rows) → same order; headings "Provider details", "Location 1 - ...", "Location 2 - ..." |
| C2 | allowed_decisions MODIFY, OUTREACH, ESCALATE → "Accept recommendation" disabled, others enabled |
| C3 | Modify chosen, value box blank → Save disabled; text typed → enabled |
| C4 | `editable` false → all four buttons disabled |
| C5 | pending, then ready on the 2nd poll → findings shown; no third call |
| C6 | failed → reason and Retry shown; one call only |
| C7 | slow save for provider A; pick B; A's answer arrives → B's findings and progress unchanged |
| C8 | save answers 409 BATCH_READ_ONLY → message shown, buttons disabled |
| C9 | rule_origin TEAM_RULE → badge "Rule from PANDA team" |
| C10 | provider name null → the NPI shown in the left list |
| C11 | a source with a URL → link has target _blank and rel noopener noreferrer |
| C12 | header shows "Needs review", "70%", "85%", "5 findings need a decision" |
| C13 | case_score null → "Not scored" |
| extra | successful save: body `{finding_key, decision, decided_value, feedback}`; row's review state and the progress come from the answer |
| extra | OPEN batch → "Take this batch to start reviewing", form disabled; Take batch → assignee shown, form enabled |
| extra | Retry calls `retryCase`; a pending answer starts polling |
| extra | not_in_directory → its message; no polling, no Retry |
| extra | Next / Previous follow the table order; switching clears the unsaved value (C4) |
| extra | history shows earlier decisions in API order |
| extra | a 503 on save shows "The service is not reachable, try again" near the form |

## Decisions (mine)

1. The first provider and its first finding are selected on load (selection is a screen matter,
   not a rule).
2. A save answer that arrives after another provider is picked is dropped whole, progress
   included; the batch is fetched again on each provider pick, so the progress and Done marks
   catch up.
3. After a save the form is cleared and the history reloaded.
4. Not built here: home batch chips as links (P2 B1). The audit list answer has no batch ids;
   the audit page already links each batch. Left for later, noted in spec 09.
5. The `fully_actioned` gap (step 6 note) is an API matter; the screen shows what the API says.
   Step 8's finish (P1 Part E) is the place to fix it.

## Close-out

`npm run check` and `npm run build` in `portal_plane/web`; Python suite, ruff, mypy unchanged but
run. Tick plan.md step 7, session log line, spec 09 progress notes. Then stop until "commit, push".

## Added while checking (2026-12-06)

6. A batch refresh started on a provider pick is dropped if a save or take set the batch after
   it started (`batchVersion`); otherwise "1 of 2" could fall back to "0 of 2".
7. A failed load of a provider's fields shows "Try again", since picking the same provider again
   does nothing. Two tests added for these, shown failing first.
