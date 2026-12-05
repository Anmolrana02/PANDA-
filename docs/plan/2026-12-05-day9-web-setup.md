# Plan: spec 09 step 2 - P2 Part A (Next.js setup, forwarding route, API client, labels)

Specs: `docs/specs/P2-portal-web.md` Part A, corrected by `docs/specs/09-portal-solo.md`
(P2-1, P2-2 labels, P2-4 standalone output, P2-5 CI). Where they disagree, 09 wins.
Branch: `feat/p2a-web-setup`, stacked on `feat/p1a-portal-setup` (step 1's PR is not merged yet;
rebase onto main once it is).

**Needs first:** Node.js 22 LTS on this machine (not installed yet).

## What gets built

1. **Generated app** (A1, 09 P2-1), run from the repo root:
   `npx create-next-app@latest portal_plane/web --ts --eslint --tailwind --app --no-src-dir --import-alias "@/*" --use-npm`
   The generated files are committed as they come. `portal_plane/web` doesn't exist yet, so nothing is replaced.
2. **`next.config.ts`**: `output: "standalone"` (09 P2-4, for step 10's `web.Dockerfile`).
3. **Dev tools** (A2): Prettier, Vitest, `@testing-library/react`, `@testing-library/jest-dom`, `jsdom`,
   `@vitejs/plugin-react`. Scripts:
   - `check` = `next lint`/eslint + `tsc --noEmit` + `prettier --check .` + `vitest run`
   - `build` = `next build`
   - `test` = `vitest run`, plus `format` = `prettier --write .`

   These are npm dev packages for the web app only, named by P2 A2 and approved with it.
4. **Forwarding route** `app/api/v1/[...path]/route.ts` (A3):
   - GET and POST are forwarded to `PANDA_API_URL + /api/v1/<path>?<query>`, with the JSON body for POST.
   - The API's status code and body come back unchanged, with its content type.
   - When FastAPI can't be reached (or answers nothing within 30 s): 503
     `{"code": "API_UNAVAILABLE", "message": "The portal API is not reachable"}`.
   - Bodies are never logged. `dynamic = "force-dynamic"`, so nothing is cached.
   - The upstream fetch is injectable for tests (`forward(request, path, { apiUrl, fetch })`); the
     route exports call it with the real settings.
5. **`lib/api.ts`** (A4): one typed function per P1 route (A-E):
   `health`, `searchProviders`, `listAudits`, `getAudit`, `createAudit`, `getBatch`, `takeBatch`,
   `finishBatch`, `getCaseFields`, `saveAction`, `getHistory`, `retryCase`.
   - Types follow P1 C1/C3/C6/D2/E4 plus 09 P1-8/P1-10: `staged_count`, and `staged_kind` in
     REVIEW/VERIFY/OUTREACH/ESCALATE.
   - Calls go to the relative `/api/v1` (the forwarding route); base and `fetch` are injectable for tests.
   - An error answer throws `ApiError(status, code, message, body)`. A non-JSON or unreachable answer
     becomes `ApiError` 503 `API_UNAVAILABLE`.
6. **`lib/labels.ts`** (A5 + 09 P2-2):
   - outcome, decision, review state, rule origin, route and staged kind words;
   - `fieldLabel` (underscores to spaces, first letter capital);
   - `confidenceLabel`/`percentLabel` (whole percent, "Not scored" for null).
7. **Settings and docs:**
   - root `.env.example` gets `PANDA_API_URL=http://localhost:8000`;
   - `portal_plane/web/.env.example` gets the same line (Next.js reads `.env.local` in its own folder);
   - README "Review screen" section: `cd portal_plane/web && npm install && npm run dev`;
   - plan.md: step 2 ticked, plus a session-log line.
8. **`.gitignore` fix:** the root file ignores every `lib/` folder (a Python template line), which would
   silently drop `portal_plane/web/lib/`. Add `!portal_plane/web/lib/`.
9. **CI** (A6, 09 P2-5): a `web` job in `ci.yml`: Node 22 with npm cache, working directory
   `portal_plane/web`, running `npm ci`, `npm run check` and `npm run build`.
10. **Python tools stay clean:** if `mypy .` or ruff walk into `portal_plane/web/node_modules`, add
    `portal_plane/web` to their excludes in `pyproject.toml`.

## Tests first (Vitest): `lib/api.test.ts`, `lib/labels.test.ts`, `app/api/v1/[...path]/route.test.ts`

| # | Test |
|---|---|
| A1 | the API answers 409 `{code: "BATCH_NOT_TAKEN"}` → api.ts throws ApiError, status 409, code BATCH_NOT_TAKEN; `missing` in a BATCH_INCOMPLETE body stays on `error.body` |
| A2 | fake upstream answers 201 + JSON to POST /api/v1/audits → same status and body; upstream got the same JSON body |
| A3 | upstream unreachable (fetch throws) → 503 API_UNAVAILABLE |
| A4 | GET /api/v1/providers?q=123&limit=5 → upstream URL has the same path and query |
| A5 | every value in P2 A5's table → its text |
| A6 | 0.835 → "84%", null → "Not scored" |
| C12/C13 labels (09 P2-2) | route words (auto_confirm ... expert) and staged kinds (REVIEW ... ESCALATE) → their text. The header component tests C12/C13 come in Part C. |
| extra | upstream 404 with `{code, message}` → passed back unchanged (errors are not rewritten) |

## Decisions (mine; change any before I start)

1. **`PANDA_API_URL` falls back to `http://localhost:8000`** when unset, so `npm run dev` works with no
   setup. Docker and Azure always set it (step 10).
2. **Forwarding timeout is 30 s**, then 503 API_UNAVAILABLE.
3. **Stacked on step 1's branch** instead of waiting for its merge.
4. **Generated files are kept as they come**, apart from `next.config.ts`, `package.json` scripts and the
   home page. The home page is cut to a one-line placeholder ("PANDA review"); Part B builds the real one.

## Done when

`npm run check` and `npm run build` pass in `portal_plane/web`. The Python suite, ruff and mypy
still pass. A by-hand check: `npm run dev` + `python -m portal_plane.api`, then
http://localhost:3000/api/v1/health shows `{"status":"ok"}`. Then stop for "commit, push and open the PR".
