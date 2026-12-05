# Feature spec: P2 - review screen (portal_plane/web)

Save as `docs/specs/P2-portal-web.md`.
Owner: teammate. Phase in plan.md: Portal track. Status: draft v1 (2026-12-05).
One spec for the screen, **one branch and PR per part**: A → B → C → D.
Each part needs the matching API part of `P1-portal-api.md` merged first:

| Web part | Needs API part |
|---|---|
| A - setup | A |
| B - home and new audit | B |
| C - review workspace | C and D |
| D - finish batch and expert review | E |

Tags mean the same as in P1: **[guide x.y]**, **[repo]**, **[Anmol]**, **[default]**.

## Goal

A reviewer opens the app in a browser, creates an audit, takes a batch, goes
through each provider's findings with the evidence beside them, saves a
decision for each, finishes the batch, and settles escalated findings in
Expert Review. The screen shows the work. It never decides anything itself.
All rules live in the API. **[guide 2.1: the portal does not own validation, confidence or persistence]**

## Fixed decisions

W1. Next.js with the App Router, TypeScript, Tailwind. **[Anmol] [architecture.md]**
W2. The browser only calls `/api/v1/*` on the Next.js server. A catch-all
    route forwards it to FastAPI. The browser never calls FastAPI directly. **[guide 7.1]**
W3. No login. **[Anmol]**
W4. The API's order of findings is the screen's order. The screen never
    sorts or regroups by itself. **[guide 5.4]**
W5. The screen enables only the decisions in `allowed_decisions`, and edits
    only findings marked `editable`. The API checks again anyway. **[guide 6.4, 10.1]**

---

## Part A - setup, forwarding route, API client

A1. Create the app inside `portal_plane/web` with
    `npx create-next-app@latest` (TypeScript, ESLint, Tailwind, App Router,
    `src/` folder: no, import alias `@/*`). Commit the generated files.
A2. Add Prettier, Vitest and Testing Library. `package.json` scripts:
    - `check` = lint + typecheck (`tsc --noEmit`) + format check + unit tests **[guide 12.2]**
    - `build` = production build
A3. **Forwarding route** `app/api/v1/[...path]/route.ts`:
    - handles GET and POST; forwards path, query string and JSON body to
      `PANDA_API_URL` + `/api/v1/...` (a server-only setting, e.g.
      `http://localhost:8000`; added to `.env.example` as
      `PANDA_API_URL=http://localhost:8000`);
    - passes back the API's status code and JSON body unchanged;
    - FastAPI not reachable → 503 `{"code": "API_UNAVAILABLE", "message": "..."}`;
    - never logs bodies.
A4. **`lib/api.ts`**: one typed function per API route in P1, plus
    TypeScript types matching the API answers (`ReviewFinding`,
    `CaseFields`, `Batch`, `Audit`, ...). On an error answer it throws
    `ApiError` with `status`, `code`, `message` and the body (so
    `missing` from BATCH_INCOMPLETE reaches the screen).
A5. **`lib/labels.ts`**: the words shown to people, in one place:

| Value | Shown as | From |
|---|---|---|
| CONFIRMED | No change recommended | guide 3.4 |
| DISCREPANCY | Change recommended | guide 3.4 |
| CANNOT_BE_VERIFIED | Cannot be verified | guide 3.4 |
| FATAL_FLAW | Fatal flaw | guide 3.4 |
| ACCEPT / MODIFY / OUTREACH / ESCALATE | Accept recommendation / Modify value / Flag for outreach / Escalate | guide 6.3 |
| NEEDS_REVIEW / COMPLETED / FLAGGED_FOR_OUTREACH / ESCALATED / NO_ACTION_NEEDED | Needs review / Completed / Flagged for outreach / Escalated / No action needed | guide 6.2 |
| CLIENT_RULE / TEAM_RULE / PENDING_MENTOR | Rule from client / Rule from PANDA team / No rule yet | plan.md portal track |
| field names | `accepting_new_patients` → "Accepting new patients" (underscores to spaces, first letter capital) **[default]** | |
| confidence | `0.835` → "84%"; unscored → "Not scored" **[default: whole percent]** | guide 5.4 |

A6. CI: a second job in `.github/workflows/ci.yml` runs `npm ci`,
    `npm run check` and `npm run build` in `portal_plane/web`.

### Acceptance tests (Vitest)

| # | Given | When | Then |
|---|---|---|---|
| A1 | API answers 409 `{code: "BATCH_NOT_TAKEN"}` | an api.ts call | ApiError with status 409, code BATCH_NOT_TAKEN |
| A2 | forwarding route, fake upstream returns 201 + JSON | POST /api/v1/audits | same status and body |
| A3 | forwarding route, upstream unreachable | GET | 503 API_UNAVAILABLE |
| A4 | query `?q=123&limit=5` | GET /api/v1/providers | upstream receives the same query |
| A5 | labels | each value in the table | the text above |
| A6 | 0.835 / null | confidence label | "84%" / "Not scored" |

---

## Part B - home and new audit

B1. **Home `/`**: audits, newest first (name, created time, number of cases,
    each batch with its state). A "New audit" button. Clicking a batch opens
    `/review/[batchId]`. **[guide 6.7 Home, cut down]**
B2. **New audit `/audits/new`** **[guide 6.7 Queue Audit, cut down]**:
    - a search box (NPI digits or name) calling `GET /providers`, results
      in a table (name, NPI, type, number of locations), each with "Add";
    - the cart: added providers, each with "Remove"; at most 100 (the API
      limit); the same NPI cannot be added twice;
    - an audit name box; "Create audit" is disabled until name and cart are
      filled;
    - on 422 the API's message is shown (for NOT_IN_DIRECTORY, the last-four
      digits it lists); on success go to `/audits/[auditId]`.
B3. **Audit `/audits/[auditId]`**: its batches in order: position, state,
    number of cases, "Open" (goes to the review page).

### Acceptance tests (Vitest + Testing Library, API mocked)

| # | Given | When | Then |
|---|---|---|---|
| B1 | search returns 2 providers | add one twice | cart holds it once |
| B2 | empty name or empty cart | look at the button | "Create audit" disabled |
| B3 | create answers 422 NOT_IN_DIRECTORY | submit | the message is shown, cart kept |
| B4 | create answers 201 | submit | navigates to the audit page |
| B5 | 2 audits | open home | listed newest first with batch states |

---

## Part C - review workspace `/review/[batchId]`

Layout (guide 6.2), components named as in architecture.md:

- `BatchCaseWorkspace.tsx`: the whole page.
- **Top bar (level 1):** audit name, batch number, state, assignee, progress
  ("7 of 20 providers done"), "Take batch" (only when OPEN), "Finish batch"
  (Part D).
- **Left (level 2):** providers in batch order: name (or the NPI alone when
  the name is null), type, NPI, a done mark when `fully_actioned`.
- **Middle (level 3), `AuditCaseReviewTable.tsx`:** the selected provider's
  findings in API order, with a heading row per group: "Provider details",
  then "Location 1 - <display address>", "Location 2 - ...". Each row: field
  label, outcome label, review state label, confidence label. Clicking a row
  selects it.
- **Right, `CaseDetailEvidencePanel.tsx`:** for the selected finding:
  - representation and location;
  - current directory value, recommended value (or "None");
  - outcome, reason code, confidence;
  - rule-origin badge (A5 words) **[plan.md]**;
  - sources table: source, value, last updated, retrieved, link (opens in a
    new tab, `rel="noopener noreferrer"`), matches directory yes / no / -;
  - pipeline rationale (the report's text);
  - decision form: four buttons, each enabled only if in
    `allowed_decisions` and the finding is `editable`; a value box shown
    for "Modify value" (Save disabled while blank); an optional feedback box
    (at most 2000 characters);
  - history: earlier decisions, oldest first (`GET /history`);
  - "Previous" / "Next" buttons following the table order. **[guide 6.2]**

### Rules

C1. **Waiting states** (guide 6.1). When `state` is:
    - `pending`: show a message per `pending_step` ("Starting the case",
      "Waiting for a worker", "The agent is working on it", "Results are
      arriving") and ask again every 5 seconds **[default: 5 s]**;
    - `failed`: show `failure_reason` and a "Retry" button
      (`POST /retry`); no more polling;
    - `not_in_directory`: show "This provider is not in the directory"; no
      polling, no retry;
    - `ready`: show the findings; no polling.
    Polling stops when the reviewer picks another provider or leaves the page.
C2. **Saving** (guide 6.4): after a successful save, update that finding and
    the progress from the API's answer (do not change anything before the
    answer comes).
C3. **Late answers**: each provider selection gets a new number. An answer
    that arrives for an older number is thrown away, so a slow save or load
    for provider A never changes provider B's screen. **[guide 6.4]**
C4. **Unsaved text** in the Modify or feedback boxes is kept only while the
    same finding stays selected; switching findings or providers clears it. **[guide 6.4]**
C5. **Read only**: an OPEN batch shows "Take this batch to start reviewing"
    and the form is disabled. A 409 answer to a save (BATCH_NOT_TAKEN,
    BATCH_READ_ONLY, INVALID_STATE) switches the page to read only and shows
    the message until the page is reloaded. **[guide 6.2 level 1]**
C6. Errors from the API are shown as a message near the form; a 503 shows
    "The service is not reachable, try again".
C7. Keyboard and screen readers: every button is a real `<button>`, the
    table rows can be selected with the keyboard, labels are tied to the
    input boxes. **[guide 12.1: accessibility]**

### Acceptance tests (Vitest + Testing Library, API mocked)

| # | Given | When | Then |
|---|---|---|---|
| C1 | fields in API order (degree, license_number, PL-0001 rows, reported-only rows) | render the table | same order; headings "Provider details", "Location 1 - ...", "Location 2 - ..." |
| C2 | allowed_decisions = MODIFY, OUTREACH, ESCALATE | render the form | "Accept recommendation" disabled |
| C3 | Modify chosen, box blank | look at Save | disabled |
| C4 | `editable` false | render | all four buttons disabled |
| C5 | state pending, then ready on the 2nd poll | wait | findings shown; polling stopped |
| C6 | state failed | render | reason and Retry shown; no polling |
| C7 | save for provider A is slow; reviewer picks provider B; A's answer arrives | after it | B's screen unchanged |
| C8 | save answers 409 BATCH_READ_ONLY | save | page read only with the message |
| C9 | finding with rule_origin TEAM_RULE | open it | badge "Rule from PANDA team" |
| C10 | name null for a provider | render left list | the NPI shown instead |
| C11 | a source with a URL | render | link has target _blank and rel noopener noreferrer |

---

## Part D - finish batch and Expert Review

D1. "Finish batch" shows when the batch is ASSIGNED, IN_PROGRESS or
    EXPERT_REVIEW. It asks once for confirmation ("Finish this batch?").
D2. On 409 BATCH_INCOMPLETE, show what is missing per provider (provider
    name or NPI, "no report yet" or the number of findings without a
    decision), each one a link that selects that provider.
D3. After a finish that moves the batch to EXPERT_REVIEW: a banner "Expert
    review: N findings to settle"; only those findings are editable
    (the API's `editable`), shown first in a short list in the banner so
    the reviewer can jump to them; Escalate is hidden (not in
    `allowed_decisions`).
D4. CLOSED: a banner "This batch is closed"; everything read only.
D5. After any finish, reload the batch and the selected case from the API.

### Acceptance tests

| # | Given | When | Then |
|---|---|---|---|
| D1 | finish answers 409 with 2 missing cases | finish | both listed; clicking one selects that provider |
| D2 | finish answers EXPERT_REVIEW with 2 keys | finish | banner with 2 links; other findings read only |
| D3 | batch CLOSED | render | closed banner, Finish hidden, form disabled |
| D4 | batch OPEN | render | Finish hidden, Take shown |

---

## Files

- A: `portal_plane/web/` (generated app), `app/api/v1/[...path]/route.ts`,
  `lib/api.ts`, `lib/labels.ts`, Vitest config and tests, `.env.example`,
  `.github/workflows/ci.yml`
- B: `app/page.tsx`, `app/audits/new/page.tsx`, `app/audits/[auditId]/page.tsx`, tests
- C: `app/review/[batchId]/page.tsx`, `components/review-batch/BatchCaseWorkspace.tsx`,
  `AuditCaseReviewTable.tsx`, `CaseDetailEvidencePanel.tsx`, tests
- D: the same components, tests
- Each part: tick plan.md (Portal track), session log line. Part A: README
  gets `cd portal_plane/web && npm install && npm run dev`.

## Tasks (per part)

- [ ] Failing tests first, then the code
- [ ] `npm run check` and `npm run build` pass
- [ ] Checked by hand in the browser against the local API
- [ ] One branch and PR per part; tick plan.md

## Out of scope

- Login, other portal screens (reports, remediation, trust matrix, audit
  history), AI rationale **[Anmol: not chosen]**.
- Docker image for the web app and Azure deploy **[Anmol: not chosen]**.
- Ready-made component libraries (plain Tailwind only) **[Anmol]**.

## Open (Claude's defaults: change before building if you disagree)

1. Poll every 5 seconds while a case is pending.
2. Confidence shown as a whole percent.
3. Field labels made from the field name (no hand-written label list).
4. The home page shows all audits (no "my work" filter, since there is one reviewer).