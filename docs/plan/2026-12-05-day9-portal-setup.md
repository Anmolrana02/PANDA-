# Plan: spec 09 step 1 - P1 Part A (portal API setup, tables, migrations)

Specs: `docs/specs/P1-portal-api.md` Part A, corrected by `docs/specs/09-portal-solo.md`
(P1-2, P1-4, P1-5, P1-9). Where they disagree, 09 wins.
Branch: `feat/p1a-portal-setup` from main @ 773c99f. This branch also commits
`09-portal-solo.md`, `P1-portal-api.md`, `P2-portal-web.md` and the pending fix to
`docs/eval-labelling-guide.md`.

## What gets built

1. **Dependencies** (09 P1-2): `uv add "sqlalchemy[asyncio]" alembic`. Nothing else.
2. **`portal_plane/api/settings.py`**: `PortalSettings` (frozen) with `from_env(environ)`:
   `database_url: SecretStr`, `representation`, `reviewer` (required, not blank),
   `report_grace_seconds` (optional, default 300, whole number >= 0).
   A missing or blank setting raises `PortalConfigError(ValueError)`, which names the setting
   and never the value. `sqlalchemy_url()` turns `postgresql://` (or `postgres://`) into
   `postgresql+psycopg://` and leaves an existing `+psycopg` URL alone.
   `CASE_OPENER_URL` and `CASE_OPENER_API_KEY` come in Part B, when they become required.
3. **`portal_plane/api/db.py`**: the async engine plus `async_sessionmaker`, built in the
   lifespan (`connect_timeout` 5 s, `pool_pre_ping`). `get_session()` is a dependency that gives
   one session per request. A `ReportStore` dependency opens the store with `open_report_store`
   **on first use** and closes it at shutdown (see decision 1).
4. **`portal_plane/api/models.py`**: SQLAlchemy 2.0 typed models for the five tables, exactly as
   P1 A4 describes them. Ids come from `new_id(prefix)` (`aud-`, `bat-`, `pcase-`, `act-` + UUID4 hex).
   Constraints: unique `(audit_id, position)` on batches, unique `(audit_id, npi)` and
   `(batch_id, position)` on cases, unique `agent_case_id`, index
   `(case_id, finding_key, created_at)` on actions, PK `(batch_id, case_id, finding_key)` on
   expert rows. Every `timestamptz` column is timezone-aware.
5. **Migrations**: `portal_plane/api/alembic.ini` and `portal_plane/api/migrations/` (`env.py`,
   `versions/`). Migrations use a **sync** psycopg engine, so they need no event loop and work on
   Windows. The URL comes from `config.attributes["database_url"]` (tests) or from the env
   `DATABASE_URL` (the command line). Revision `0001`: runs `validation_reports.sql` through
   `exec_driver_sql` (P1-4: the file already has spec 05's columns), then writes out
   `create_table` for the five tables.
   Command: `uv run --env-file .env alembic -c portal_plane/api/alembic.ini upgrade head`.
6. **`portal_plane/api/errors.py`**: `ApiError(status, code, message, extra)` plus handlers.
   ApiError gives `{code, message, ...extra}` (Part E's `missing` uses extra). FastAPI's
   validation 422 becomes `INVALID_INPUT`. Its message lists only field locations and error kinds,
   never the submitted values, which could hold NPIs. An unknown route's 404 becomes `NOT_FOUND`.
   A database error becomes 503 `STORE_UNAVAILABLE`. The code table lives in a `StrEnum`.
7. **`portal_plane/api/main.py`**: `create_app(settings=None, case_opener=None)`. With
   `settings=None` the env is read **in the lifespan, not at import** (decision 2), so
   `app = create_app()` stays importable and `uvicorn portal_plane.api.main:app` works.
   Routes go under `/api/v1`. `GET /api/v1/health` runs `SELECT 1`: 200 `{"status": "ok"}`, or
   503 STORE_UNAVAILABLE. `case_opener` is stored and unused until Part B.
8. **`portal_plane/api/__main__.py`** (09 P1-9): `python -m portal_plane.api [--host] [--port 8000]`
   runs uvicorn inside `run_async`, in the same shape as the case opener's `__main__`. It prints a
   one-line error when settings are missing.
9. **Docs**: `.env.example` gains `PANDA_DEMO_REVIEWER=demo-reviewer` and
   `PANDA_REPORT_GRACE_SECONDS=300`. README gets a "Portal API" section (migrate + run).
   plan.md: the portal track is rewritten as 09's 11 steps (owner Anmol), step 1 is ticked,
   "Now" is updated, and a session log line is added. CLAUDE.md's layout no longer says
   `owner: <TEAMMATE>` for portal_plane, and the current-phase line names spec 09.

## Tests first: `portal_plane/tests/conftest.py`, `test_setup.py`

`conftest.py` provides a temp schema (`CREATE SCHEMA t_<uuid>`, the URL with
`options=-csearch_path=...`, dropped afterwards; same pattern as `test_case_registry.py`) and a
`migrate(url)` helper that calls `alembic.command.upgrade` programmatically. Postgres tests run
through `run_async` + `httpx.ASGITransport`, with the lifespan entered by hand, because Starlette's
TestClient would use Windows' Proactor loop.

| # | Test |
|---|---|
| A1 | no `PANDA_DEMO_REVIEWER`, and a blank one → PortalConfigError naming it |
| A2 | password "S3cretPW" missing from repr/str of the settings |
| A3 | `postgresql://u:p@h/db` → `postgresql+psycopg://u:p@h/db` |
| A4 `postgres` | upgrade head twice on an empty schema: the six tables exist; the second run changes nothing (same tables, same alembic revision) |
| A5 `postgres` | `report_store.save` of the sample report works on the migrated schema |
| A6 `postgres` | GET /api/v1/health → 200 `{"status": "ok"}` |
| A7 | database on a closed local port → GET health 503 STORE_UNAVAILABLE |
| A8 | a POST with a bad body → 422 `{code: INVALID_INPUT, message}`; the bad value doesn't appear in the answer |
| A9 | source scan of `portal_plane/api`: no update/delete on `audit_actions` (ORM `update(AuditAction`/`delete(AuditAction`, SQL `UPDATE audit_actions` / `DELETE FROM audit_actions`) |
| extra | `PANDA_REPORT_GRACE_SECONDS` default 300; "abc" or -1 → PortalConfigError |
| extra | an unknown route → 404 `{code: NOT_FOUND}` |
| extra `postgres` | the models match the migrated schema (alembic `compare_metadata` finds no difference), so later migrations can't drift from models.py |

A8 has no real POST route yet in Part A, so the test adds a tiny one to the app it builds (the
handler is app-wide). No existing test changes.

## Decisions (mine; change any before I start)

1. **The report store opens lazily.** `open_report_store` waits for the database at start, so the
   app could not start with Postgres down, and A7 (health answers 503) would be impossible. Opening
   it on first use keeps `data_plane` unchanged.
2. **Settings are read at startup, not at import**, so the spec's
   `uvicorn portal_plane.api.main:app` command works and tests can import `main` without env.
3. **Migrations use a sync engine.** Alembic's async template would need the Windows loop fix
   again; the app itself stays async.
4. If mypy refuses a migration file name that starts with a digit, it is named `r0001_initial.py`
   (the revision id stays `0001`).

## Done when

pytest (with `PANDA_TEST_POSTGRES_URL` set locally), ruff check, ruff format --check and mypy all
pass. Then stop for "commit, push and open the PR".
