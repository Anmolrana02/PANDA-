# Plan: spec 09 step 4 - P2 Part B (home, new audit, audit page)

Spec: `docs/specs/P2-portal-web.md` Part B (09 has no Part B corrections). API: P1 Part B
(step 3, `feat/p1b-audits`). Branch: `feat/p2b-audit-screens` from main once step 3 is merged.

## What gets built

All three screens are **client components** that call the API through `lib/api.ts`. That goes to
the relative `/api/v1`, which the forwarding route sends on. Each takes an optional `api` prop
(default the real client), so tests pass a fake. No new npm packages: Testing Library's
`fireEvent` is enough.

1. **Home `/`** (B1): `app/page.tsx` renders `components/audits/AuditList.tsx`.
   - Audits are listed **in the API's order** (newest first; the screen never re-sorts, W4): name,
     created time, number of cases, and each batch as a chip with its state.
   - A "New audit" link goes to `/audits/new`. Clicking an audit opens `/audits/[auditId]`, which
     lists its batches.
   - The list shows "Loading audits", "No audits yet" or the API's error message (a 503 shows
     "The service is not reachable, try again", as P2 C6 says).
2. **New audit `/audits/new`** (B2): `components/audits/NewAuditForm.tsx`.
   - **Search:** a form with a box (NPI digits or name) and a Search button, calling
     `searchProviders(q)`. The results table shows name, NPI, type, number of locations and "Add".
   - **Cart:**
     - each provider has a "Remove";
     - the same NPI is never added twice (its "Add" turns into "Added", disabled);
     - at most 100: at 100, "Add" is disabled and a line says the limit is reached.
   - **Name and create:** an audit name box. "Create audit" is disabled until the name (trimmed)
     and the cart are both filled, and while a create is running.
   - **On error:** the API's message is shown. NOT_IN_DIRECTORY shows its message, which already
     lists the last four digits. The cart and name are kept.
   - **On 201:** go to `/audits/{audit_id}` with `useRouter().push`.
3. **Audit `/audits/[auditId]`** (B3): `components/audits/AuditDetail.tsx`.
   - It reads the id with `useParams`, so the page wraps it in `<Suspense>`. Next 16 with Cache
     Components needs that on a dynamic route, or the build fails.
   - Shows the audit name and its batches in order: "Batch N", state, number of cases, and an
     "Open" link to `/review/{batchId}` (that page comes in step 7).
   - An unknown audit shows the API's "not found" message.
4. **`lib/labels.ts`**: batch state words (decision 1), plus `dateTimeLabel` for created times.
5. **Test setup**: `vitest.setup.ts` loads `@testing-library/jest-dom/vitest` and cleans up after
   each test. Component tests choose jsdom per file. `next/navigation` is mocked in tests.
6. **Docs**: plan.md step 4 ticked and a session line; spec 09 progress notes.

## Tests first (Vitest + Testing Library, API faked)

| # | Test |
|---|---|
| B1 | search answers 2 providers; Add the same one twice → the cart holds it once (its button reads "Added") |
| B2 | empty name, or empty cart → "Create audit" disabled; both filled → enabled; a name of spaces → disabled |
| B3 | create answers 422 NOT_IN_DIRECTORY → its message is shown; cart and name are kept |
| B4 | create answers 201 → router.push("/audits/aud-1"); the body sent is `{name, npis}` in cart order |
| B5 | 2 audits from the API (newest first) → listed in that order, each with its batch states |
| extra | Remove takes a provider out of the cart |
| extra | the cart stops at 100 (Add disabled, limit line shown) |
| extra | search failing with 503 → "The service is not reachable, try again" |
| extra | no audits → "No audits yet"; the "New audit" link points to `/audits/new` |
| extra | audit page: batches in order with state label, case count and an Open link to `/review/{id}`; unknown audit → the not-found message |
| extra | labels: each batch state; `dateTimeLabel` gives a readable time |

## Decisions (mine; change any before I start)

1. **Batch state words**: OPEN "Open", ASSIGNED "Assigned", IN_PROGRESS "In progress",
   REVIEWER_DECIDED "Reviewer decided", EXPERT_REVIEW "Expert review", CLOSED "Closed". P2 names
   none.
2. **Search runs on submit** (Enter or the Search button), not on every keystroke. Fewer Gold reads,
   and no late-answer races.
3. **Created time** uses the browser's local date and time (`toLocaleString` with
   date and short time).
4. **Clicking an audit on home opens its audit page**, and the batch chips there are plain text.
   P2 B1 says "clicking a batch opens /review/[batchId]", but that page doesn't exist until step 7.
   Step 7 turns the chips into links.

## Done when

`npm run check` and `npm run build` pass. Then by hand: Postgres, the case opener script (made-up
data, as in step 3) and the API running, with `npm run dev`. Create an audit in the browser, land on
its page, and see it on home. Then stop for "commit and push".
