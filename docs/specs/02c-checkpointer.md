# Feature spec: 02c - checkpoints (graph/checkpointer.py + common/aio.py)

Save as `docs/specs/02c-checkpointer.md`.
Owner: Anmol. Part A is in `common/`, so **the teammate must agree** before it
merges. Phase in plan.md: 2. Status: draft v1 (2026-12-05).
Builds on 02a (`state.py`, merged) and 02b (`langgraph_flow.py`, branch
`feat/02b-flow`: merge it first). Implements decision 004 v2.
The Postgres behaviour below was checked against a real Postgres 16 with
langgraph-checkpoint-postgres 3.2.1, psycopg 3.3.9 and the real 02b graph.
See "Checked facts".

## Goal

A case's progress is saved after every step, in Postgres, so a case that
crashes can be resumed later, even from a new process. The database is chosen
by one setting, so Cosmos can replace Postgres later without touching the graph.

## Decisions (Anmol, 2026-12-05)

1. Postgres now, Cosmos later, chosen by `CHECKPOINT_BACKEND` (decision 004).
2. Locally: one `postgres:16` container; checkpoints in their own database
   `panda_checkpoints`, portal tables in `panda`.
3. The checkpoint tables are created (if missing) every time the checkpointer
   is opened.
4. Postgres is reached through a connection pool, so several cases can run at
   the same time.
5. `CHECKPOINT_BACKEND` not set: refused with a clear error.
6. Windows: one shared helper, `run_async`, starts async code on a loop that
   works on Windows. It lives in `common/aio.py` (shared).
7. The Postgres tests also run in CI (a Postgres service in ci.yml).

---

## Part A - common/aio.py (shared: teammate must agree)

### Why

Async Postgres (psycopg) refuses Windows' default event loop (checked fact 5).
Every place that starts async code calls `run_async` instead of `asyncio.run`.

### Rules

A1. `run_async(coro)` runs the coroutine to the end and returns its result.
    An exception inside reaches the caller as the same type.
A2. On Windows (`sys.platform == "win32"`) it runs on
    `asyncio.SelectorEventLoop`; everywhere else on Python's default loop. The
    choice is made by a small pure function `_loop_factory(platform: str)`
    (SelectorEventLoop for "win32", None otherwise), so it can be tested on
    any machine. Implementation: `asyncio.run(coro, loop_factory=...)`
    (Python 3.12+).
A3. Nothing else in the file. No global loop, no `set_event_loop_policy`
    (deprecated).

### Acceptance tests (common/tests/test_aio.py)

| # | Given | When | Then |
|---|---|---|---|
| A1 | `_loop_factory("win32")` | call | `asyncio.SelectorEventLoop` |
| A2 | `_loop_factory("linux")`, `_loop_factory("darwin")` | call | None |
| A3 | a coroutine returning 42 | run_async | 42 |
| A4 | a coroutine raising `KeyError("x")` | run_async | `KeyError` reaches the test |

---

## Part B - agent_plane/graph/checkpointer.py and the Postgres setup

### Inputs and outputs

- Input: settings from the environment (or passed in, for tests).
- Output: `open_checkpointer(settings=None)`, an **async context manager**
  that gives a ready LangGraph checkpointer and closes its connections on
  exit:

  ```python
  async with open_checkpointer() as saver:
      graph = build_case_graph(steps).compile(checkpointer=saver)
      await graph.ainvoke(start, {"configurable": {"thread_id": case_id}})
  ```

- Also exported: `CheckpointBackend`, `CheckpointSettings`,
  `CheckpointConfigError`, `make_serializer()`.

### Settings

`CheckpointSettings` is a frozen Pydantic model (`extra="forbid"`), built by
`CheckpointSettings.from_env(environ=os.environ)`:

| Setting | Field | Rule |
|---|---|---|
| `CHECKPOINT_BACKEND` | backend: `CheckpointBackend` | `memory`, `postgres` or `cosmos`. Values are lower case, like `SourceId` (they are typed in .env files). Not set or empty: refused. |
| `CHECKPOINT_POSTGRES_URL` | postgres_url: `SecretStr` or None | needed when backend is postgres. A `SecretStr`, so it never shows in `repr`, logs or errors (it holds a password). |
| `CHECKPOINT_POOL_MAX_SIZE` | pool_max_size: int | at least 1. Default 5 (see "Open"). |

### Rules

B1. `from_env` raises `CheckpointConfigError` (a `ValueError`) when:
    - `CHECKPOINT_BACKEND` is not set or empty: the message says
      "set CHECKPOINT_BACKEND to memory, postgres or cosmos";
    - the value is not one of the three: the message lists the three;
    - backend is postgres and `CHECKPOINT_POSTGRES_URL` is missing: the
      message names `CHECKPOINT_POSTGRES_URL`;
    - `CHECKPOINT_POOL_MAX_SIZE` is not a whole number of at least 1.
    No error message, `repr` or `str` ever contains the Postgres URL or its
    password.
B2. `make_serializer()` returns
    `JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_ALLOWED_TYPES)`.
    Every backend uses it.
B3. backend `memory`: yields `InMemorySaver(serde=make_serializer())`.
B4. backend `postgres`:
    - opens an `AsyncConnectionPool` (psycopg_pool) on the URL with
      `min_size=1`, `max_size=pool_max_size`, and the connection options the
      saver needs: `autocommit=True`, `prepare_threshold=0`,
      `row_factory=dict_row` (the same options LangGraph's own
      `from_conn_string` uses);
    - waits for the pool to open, at most 10 seconds (see "Open"); if the
      database can't be reached, the error reaches the caller (psycopg_pool
      `PoolTimeout`, which does not contain the password: checked fact 6);
    - builds `AsyncPostgresSaver(pool, serde=make_serializer())`;
    - runs `await saver.setup()` (creates the tables if missing; safe to
      repeat: checked fact 1);
    - yields the saver; closes the pool on exit, also when the body raised.
B5. backend `cosmos`: raises `CheckpointConfigError` saying it is not set up
    yet (decision 004). No Cosmos package is installed.
B6. The thread id is the case id: callers pass
    `{"configurable": {"thread_id": case_id}}`. The checkpointer does not
    build configs itself; this rule is for 02d.
B7. Reading a saved case: values read straight from a checkpoint
    (`aget_state().values`) are not trusted as typed. With Postgres, simple
    values such as `status` come back as plain text (checked fact 3).
    Readers use `CaseState.model_validate(...)` (spec 02a rule 9). Steps are
    not affected: LangGraph rebuilds `CaseState` before each step.
B8. `checkpointer.py` imports only `state.py`, `common/`, the standard
    library, Pydantic, LangGraph and psycopg / psycopg_pool. It does not run
    a case, choose thread ids, or trace.

### Local Postgres, settings files, CI

- `docker-compose.yml` gets one service:
  - image `postgres:16`; `POSTGRES_USER=panda`, `POSTGRES_PASSWORD=panda`,
    `POSTGRES_DB=panda` (the portal's database, matching `DATABASE_URL` in
    `.env.example`); port 5432; a named volume for the data; a health check
    with `pg_isready`;
  - mounts `infra/docker/postgres-init/` into `/docker-entrypoint-initdb.d/`.
    `01-checkpoints.sql` there holds `CREATE DATABASE panda_checkpoints;`.
  - Note for the README: Postgres runs these scripts only the first time,
    with an empty data volume. If the volume already exists, create the
    database once by hand (`docker compose exec postgres createdb -U panda
    panda_checkpoints`).
  - Tell the teammate: this is the Postgres their portal will use too
    (`infra/` is theirs).
- `.env.example`:
  - add `CHECKPOINT_BACKEND=postgres`,
    `CHECKPOINT_POSTGRES_URL=postgresql://panda:panda@localhost:5432/panda_checkpoints`,
    `CHECKPOINT_POOL_MAX_SIZE=5`;
  - keep the Cosmos lines, with the comment "later, decision 004".
- `pyproject.toml`:
  - add `langgraph-checkpoint-postgres` (checked with 3.2.1; it brings
    `psycopg` and `psycopg-pool`) and `psycopg[binary]`. The `binary` extra
    ships the Postgres client library inside the package; without it, psycopg
    needs one installed on the machine (Windows and Mac usually don't have
    it). **Anmol approves these by accepting this spec.**
  - add a pytest marker: `postgres: needs a real Postgres
    (CHECKPOINT_TEST_POSTGRES_URL)`.
- Test database: tests marked `postgres` use `CHECKPOINT_TEST_POSTGRES_URL`.
  - Not set: they are **skipped** (like `seed`).
  - Set but unreachable: they **fail**, not skip, so CI can't pass by
    accident.
  - Each test uses its own random thread ids, so tests don't see each
    other's cases.
- `.github/workflows/ci.yml`: add a `postgres:16` service (user/password
  `panda`, database `panda_checkpoints`, port 5432, health check), and set
  `CHECKPOINT_TEST_POSTGRES_URL=postgresql://panda:panda@localhost:5432/panda_checkpoints`
  for the test step.

### Acceptance tests (agent_plane/tests/test_checkpointer.py)

Use `run_async` (Part A) for all async code, so the Postgres tests also work
on Windows. Use small fake async steps and the 02b graph. Build the starting
state and report from `common/tests/fixtures/sample_report.json`.

| # | Given | When | Then |
|---|---|---|---|
| B1 | environ without CHECKPOINT_BACKEND (and with it empty) | from_env | `CheckpointConfigError`, message mentions memory, postgres and cosmos |
| B2 | CHECKPOINT_BACKEND=nosql | from_env | refused, lists the three values |
| B3 | backend postgres, no URL | from_env | refused, names CHECKPOINT_POSTGRES_URL |
| B4 | backend postgres, URL `postgresql://panda:S3cretPW@localhost:5432/x` | from_env, then repr / str of the settings | accepted; "S3cretPW" appears in neither |
| B5 | same URL, CHECKPOINT_POOL_MAX_SIZE=0, and =abc | from_env | refused; "S3cretPW" not in the error |
| B6 | backend postgres, no pool size | from_env | pool_max_size 5 |
| B7 | backend cosmos | open_checkpointer | `CheckpointConfigError` "not set up yet" |
| B8 | backend memory | open_checkpointer | yields an `InMemorySaver` |
| B9 | backend memory; fake steps where VALIDATE fails the first time | run, crash, then `ainvoke(None, config)` on the same saver | crash reaches the test; resume runs only VALIDATE..OUTREACH; final result validates, status HITL_PENDING |
| B10 | make_serializer(), env LANGGRAPH_STRICT_MSGPACK=true (monkeypatch) | dumps then loads the sample report | equal to the original, a `ValidationReport` |
| B11 `postgres` | a fresh test database | open_checkpointer twice in a row | no error; the four tables exist (checkpoints, checkpoint_blobs, checkpoint_writes, checkpoint_migrations) |
| B12 `postgres` | fake steps where VALIDATE fails the first time | run and crash inside one `open_checkpointer`; **close it**; open a new one; aget_state; resume with `ainvoke(None, config)` | after reopening: `CaseState.model_validate(values).status` is RETRIEVING and next is ("VALIDATE",); resume runs only VALIDATE..OUTREACH; final status HITL_PENDING; final report equals the sample report |
| B13 `postgres` | 3 cases with different thread ids | run them at the same time (`asyncio.gather`) in one `open_checkpointer` | all 3 finish at HITL_PENDING |
| B14 `postgres` | a saved case | read `aget_state(...).values["status"]` directly | it is plain text, not `AgentCaseState` (documents rule B7) |
| B15 `postgres` | URL pointing at a port where nothing listens | open_checkpointer | an error within about 10 seconds; the password is not in it |
| B16 `postgres` | the body of `async with open_checkpointer()` raises | after the block | the pool is closed |

### Checked facts (run 2026-12-05: Postgres 16, langgraph 1.2.25, langgraph-checkpoint-postgres 3.2.1, psycopg 3.3.9, the real 02b graph)

1. **Tables must exist first.** Using the saver before `setup()` fails with
   `UndefinedTable: relation "checkpoints" does not exist`. `setup()` twice
   in a row works. It creates `checkpoints`, `checkpoint_blobs`,
   `checkpoint_writes`, `checkpoint_migrations`.
2. **Crash in one connection, resume from another works.** VALIDATE crashed
   with a single-connection saver. A new pool-based saver
   (`AsyncPostgresSaver(pool, serde=...)`) read the case at RETRIEVING with
   next ("VALIDATE",), resumed it, ran only VALIDATE..OUTREACH, and finished
   at HITL_PENDING with a report equal to the original. 3 cases run at the
   same time on one pool all finished.
3. **Postgres returns simple values as plain text.** Read straight from the
   checkpoint, `status` and `case_type` are `str` (memory saver: enum).
   Objects (report, plan, bundles, errors) are stored separately and need
   the allow-list: with an empty allow-list in strict mode they come back as
   dicts and LangGraph logs "Blocked deserialization of ...". Steps still
   receive a proper `CaseState`.
4. LangGraph's own `from_conn_string` connects with `autocommit=True`,
   `prepare_threshold=0`, `row_factory=dict_row` (read from its source).
   A pool must use the same options.
5. **Windows:** psycopg's own code raises "Psycopg cannot use the
   'ProactorEventLoop' to run in async mode" on Windows (read from
   `psycopg/connection_async.py`; not run on Windows here). Python 3.12's
   `asyncio.run` accepts `loop_factory`.
6. Opening a pool on an unreachable port with `timeout=3` raised
   `PoolTimeout: pool initialization incomplete after 3 sec` after 3.0 s.
   The password was not in the message.

### Files

- New: `common/aio.py`, `common/tests/test_aio.py` (Part A, teammate agrees)
- Changed: `agent_plane/graph/checkpointer.py` (one-line placeholder today)
- New: `agent_plane/tests/test_checkpointer.py`
- Changed: `docker-compose.yml`; new: `infra/docker/postgres-init/01-checkpoints.sql`
- Changed: `.env.example`, `pyproject.toml`, `uv.lock`, `.github/workflows/ci.yml`,
  root `conftest.py` only if the `postgres` skip rule needs it
- New: `docs/decisions/004-switchable-checkpoint-store.md` (v2, from the Project)
- Changed: `docs/plan.md`, `docs/spec.md` section 11, `docs/architecture.md`
  (stores table + checkpointer comment), `CLAUDE.md` (checkpointer comment),
  `docs/common-notes.md` (add `aio.py`), `README.md` (how to start Postgres,
  the first-run note)

### Tasks

- [x] Part A: tests A1-A4 failing, then `common/aio.py`
- [ ] Part A: teammate agrees
- [x] Part B: add the dependencies; tests B1-B16 failing, then `checkpointer.py`
- [x] docker-compose, init script, `.env.example`, ci.yml
- [x] Run the `postgres` tests against local Postgres (`docker compose up -d`)
- [x] ruff, ruff format, mypy (strict), pytest all pass
- [x] Docs from the Files list; tick 02c in docs/plan.md, session log line

## Out of scope

- Cosmos (decision 004: later).
- Running a case, choosing what a crash means, thread ids from case ids (02d).
- Tracing (02e).
- The portal's tables in the `panda` database (teammate).
- Deleting old checkpoints.

## Open (Anmol: say if you want them different)

- Pool size default: 5 (`CHECKPOINT_POOL_MAX_SIZE`).
- Wait for the pool to open: at most 10 seconds, fixed (not a setting).
- The existing 02b tests keep `asyncio.run` (they use the memory saver, which
  works on Windows' default loop). Only new tests use `run_async`.

## Notes for the next session

- Built 2026-12-05. B15 on Windows takes about 15 s, not 10: when
  `pool.open(wait=True, timeout=10)` times out, psycopg closes the pool itself
  and waits up to 5 s for a connection attempt that is still running (on
  Windows a refused localhost connection takes about 2 s). On Linux it is about
  10 s. Anmol chose to keep the code as specified and set B15's limit to 20 s.
- psycopg on the Windows SelectorEventLoop (via `run_async`) is now proven:
  B11-B16 pass against local Postgres 16 on Windows.
- 02d: `async with open_checkpointer() as saver`, compile
  `build_case_graph(steps)` with it, thread id = case id, run with
  `ainvoke` inside `run_async`, check the result with
  `CaseState.model_validate`.