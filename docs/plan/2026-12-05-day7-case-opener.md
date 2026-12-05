# Plan: spec 07 Part B, case opener service and HTTP API

## Context

Part A (merged, #33) gave the shared messages, the case registry and a way to
read a case's status. Part B puts an HTTP API in front of them so the portal can
open a case and ask how it is going. Cases stay PENDING until Part C adds the
dispatcher.

Branch `feat/07b-case-opener` from `main`. **First step after approval:** copy
this plan to `docs/plan/2026-12-05-day7-case-opener.md`.

**New dependencies (approving this approves them):** `fastapi` and `uvicorn`.

## Files

- `agent_plane/case_opener/service.py` (B1): `CaseOpenerService` with `open` and
  `progress`. Reuses `get_gold_record`, `gold_fingerprint`, `rule_versions`,
  `read_case_status` and the registry.
- `agent_plane/case_opener/app.py` (B2, B3): `CaseOpenerSettings.from_env`,
  `create_app(settings, registry=None, saver=None)`, `POST /api/v1/cases`,
  `GET /api/v1/cases/{id}`, `GET /health`, the `X-Panda-Key` check and the
  error body.
- `agent_plane/case_opener/__main__.py` (B5): uvicorn on port 8100 inside
  `run_async`.
- `data_plane/seed/load_seed.py` (B4): `seed_dir_from_env()`; the `run_case`
  command uses it too (its `--seed-dir` / `--trust-path` flags still win).
- `data_plane/stores/case_registry.py`: add `get_by_request(request_id)`, and
  give up on a database connection after 10 s instead of 30.
- `run_case_graph.py`: a public `new_case_id()` shared by the command and the
  opener.
- `.env.example` (`CASE_OPENER_API_KEY`, `PANDA_SEED_DIR`), README (how to run
  it), `pyproject.toml` / `uv.lock`.

## Choices the spec leaves open

- **Request id checked first:** a repeated request returns its case even if
  Gold has changed since. This is why the registry needs `get_by_request`.
- **Listens on this machine only** (127.0.0.1) unless `--host` says otherwise;
  Docker (Part D) will pass `0.0.0.0`.
- **Unexpected errors** answer 500 with code TRY_AGAIN, and the log shows only
  the error type, so an NPI can't leak through a traceback.
- **Postgres down at start:** the command stops with one error line. Down later:
  503 TRY_AGAIN, also from `/health`.
- `/health` reports the dispatcher as `"off"` until Part C; the `runtime`
  argument of `create_app` also arrives then.

## Tests first (`agent_plane/tests/test_case_opener.py`)

Made-up Gold (`gold_mini`), memory registry and checkpointer:

- new case: 201, PENDING, versions pinned; same request id: 200, same case;
- same request id with another NPI: 409; unknown NPI: 404 showing only the
  last four digits; wrong Gold pin: 409; no pin: accepted;
- missing or wrong key: 401 (before the body is checked); `/health` needs none;
- bad input: 422 that never repeats what was sent;
- progress: CREATED / PENDING before any run, the checkpoint's status after;
- unknown case id: 404; unexpected error: type only in the log;
- settings: missing or short key refused; `PANDA_SEED_DIR` empty or set;
- `postgres`: opens its own pool and answers; database gone: 503.

No existing test changes.

## Verification

- `pytest` with Postgres, `ruff`, `ruff format --check`, `mypy`.
- Local trial (approving this approves it): start the command on port 8100 with
  a throwaway key, open one case for one Gold NPI, read its progress, stop it.
  Nothing leaves your machine. It leaves one PENDING row in `agent_cases`, which
  I'll delete afterwards.

## For you and the teammate

Your `.env` will need `CASE_OPENER_API_KEY` (at least 16 characters); the
teammate needs the same value and must send it as `X-Panda-Key`.
