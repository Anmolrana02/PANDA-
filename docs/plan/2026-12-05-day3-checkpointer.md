# Day 3 session plan: 02c - checkpoints (`common/aio.py` + `graph/checkpointer.py`) (2026-12-05)

Spec: `docs/specs/02c-checkpointer.md` (draft v1). Decision:
`docs/decisions/004-switchable-checkpoint-store.md` (v2). Both are untracked
and get committed on the new branch.

## Context

The graph (02b) must save its progress after every step, so a crashed case can
be resumed later, even from a new process. Decision 004 replaces Cosmos with
Postgres for now. `CHECKPOINT_BACKEND` picks memory, postgres or cosmos (cosmos
is not set up yet). Async psycopg refuses Windows' default event loop, so a
shared `run_async` helper goes into `common/aio.py`.

Repo facts checked:
- PR #11 (02b) is merged into `origin/main` (`ab4be7d`).
- Placeholders today: `agent_plane/graph/checkpointer.py` (a Cosmos
  docstring), `docker-compose.yml` (`services: {}`). `.env.example` has no
  checkpoint lines.
- `ci.yml` runs ruff, mypy and pytest on ubuntu, with no services.
- The pattern for skipping tests is in `data_plane/tests/test_load_seed.py:30`
  (a `skipif` per test). It is used again here, so the root `conftest.py`
  doesn't change.
- Reuse from 02a: `CHECKPOINT_ALLOWED_TYPES`, `CaseState`, `NodeName`,
  `move_to`. Reuse from 02b: `build_case_graph`, `Step`.
- **Docker is installed, but the daemon isn't running** ("cannot find
  dockerDesktopLinuxEngine"). You'll need to start Docker Desktop before
  step 6.
- Docs that still say Cosmos: `docs/spec.md:167`, `docs/architecture.md:44`,
  `:61`, `:118`, `CLAUDE.md:49`, `docs/plan.md:25`, `:30`, `:51`.

**Approving this plan also accepts:**
- the spec's "Open" defaults: pool size 5, a fixed 10-second wait for the pool
  to open, and the 02b tests keep `asyncio.run`;
- the new dependencies `langgraph-checkpoint-postgres` and `psycopg[binary]`
  (the spec says so).

Part A is in `common/`. As with 01c, I write it now and the teammate agrees
in the PR review before merge. The PR body will say so.

## 0. Branch

```
git checkout -b feat/02c-checkpointer origin/main   # untracked spec + decision 004 + this plan move with us
```

## Part A - `common/aio.py` (one commit)

1. Tests first: `common/tests/test_aio.py`, tests A1-A4.
   - A1 checks `_loop_factory("win32") is asyncio.SelectorEventLoop`.
   - A2 is parametrized over linux and darwin and checks None.
   - A3 checks `run_async(coro()) == 42`.
   - A4 checks that `KeyError` reaches the test.
   - Show that they fail (ImportError).
2. `common/aio.py`, stdlib only:
   - `_loop_factory(platform) -> Callable[[], asyncio.AbstractEventLoop] | None`
   - `run_async[T](coro: Coroutine[Any, Any, T]) -> T`, which calls
     `asyncio.run(coro, loop_factory=_loop_factory(sys.platform))`.
   - `__all__ = ["run_async"]`, and nothing else (rule A3).
3. Run ruff, mypy and pytest. Commit:
   `feat(common): run_async with a Windows-safe event loop (spec 02c part A)`.

## Part B - checkpointer and the Postgres setup (one commit)

### B.1 Dependencies and config
- Run `uv add langgraph-checkpoint-postgres "psycopg[binary]"`.
- Add a pytest marker to `pyproject.toml`:
  `postgres: needs a real Postgres (CHECKPOINT_TEST_POSTGRES_URL)`.
- `docker-compose.yml`:
  - a `postgres` service: `postgres:16`; user, password and database all
    `panda`; port 5432;
  - a named volume `postgres-data`;
  - a `pg_isready -U panda` health check;
  - `./infra/docker/postgres-init` mounted on `/docker-entrypoint-initdb.d`;
  - the header comment updated.
- New file `infra/docker/postgres-init/01-checkpoints.sql`:
  `CREATE DATABASE panda_checkpoints;`
- `.env.example`: a "Checkpoints (decision 004)" block with the 3 settings.
  The Cosmos lines get the comment "later, decision 004".
- `ci.yml`: a `services.postgres` block (`postgres:16`, `panda` user and
  password, database `panda_checkpoints`, port 5432, health-check options),
  and `CHECKPOINT_TEST_POSTGRES_URL` set in the env of the pytest step.

### B.2 Tests first: `agent_plane/tests/test_checkpointer.py`

Tests B1-B16. All async code runs through `run_async`.

Helpers:
- `_start_state` and `_report` come from `sample_report.json` (ids read, not
  retyped).
- `_steps(ran, broken)` makes fake async steps where VALIDATE crashes while
  `broken[0]` is True. They are copied from `test_flow.py`, because test
  files don't import each other.
- `_settings(**env)` calls `CheckpointSettings.from_env({...})`.

Notes per test:
- B1-B6 call `from_env` with plain dicts, never the real `os.environ`. B4 and
  B5 check that `"S3cretPW"` is not in `repr`, `str` or the error.
- B7 and B8 run `open_checkpointer(settings)` inside `run_async`.
- B9 is crash then resume on one memory saver. `ran` shows only VALIDATE to
  OUTREACH ran on the second run.
- B10 sets `monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "true")` and
  round-trips the sample report with `make_serializer()`.
- B11-B16 have `pytestmark`-style marks: `pytest.mark.postgres` plus `skipif`
  when `CHECKPOINT_TEST_POSTGRES_URL` isn't set. If it is set but the
  database can't be reached, they fail. Each test uses
  `thread_id=f"test-{uuid4().hex}"`.
  - B11: two opens, then
    `SELECT tablename FROM pg_tables WHERE tablename LIKE 'checkpoint%'`
    through the saver's pool holds the 4 tables.
  - B12: crash inside the 1st `async with`, then a 2nd `async with` on a new
    pool. There, `CaseState.model_validate(snapshot.values).status` is
    RETRIEVING and `next == ("VALIDATE",)`. After resuming: the order in
    `ran` is right, the status is HITL_PENDING, and the report equals the
    sample report.
  - B13: `asyncio.gather` of 3 `ainvoke` calls on one saver.
  - B14: `type(values["status"]) is str`.
  - B15: the URL is `postgresql://panda:S3cretPW@localhost:1/x`. The test
    expects an exception and checks the time taken is under 15 s and that
    `"S3cretPW"` is not in `str(exc)`.
  - B16: the body raises a sentinel error. After the block, the saver's pool
    (`saver.conn`) is closed.
- Show that the tests fail (ImportError) before writing any code.

### B.3 Code: `agent_plane/graph/checkpointer.py`
- `CheckpointBackend(StrEnum)`: `MEMORY = "memory"`, `POSTGRES = "postgres"`,
  `COSMOS = "cosmos"`.
- `CheckpointConfigError(ValueError)`.
- `CheckpointSettings`, frozen, `extra="forbid"`, `hide_input_in_errors=True`:
  - fields `backend`, `postgres_url: SecretStr | None`, and
    `pool_max_size: int = Field(default=5, ge=1)`;
  - `from_env(environ: Mapping[str, str] = os.environ)` parses the values by
    hand and raises `CheckpointConfigError` with the messages in rule B1. The
    URL is never formatted into a message. Pydantic's `ValidationError` is
    caught and re-raised as `CheckpointConfigError` naming the setting only.
- `make_serializer() -> JsonPlusSerializer`, built with
  `allowed_msgpack_modules=CHECKPOINT_ALLOWED_TYPES`.
- `open_checkpointer(settings=None)`, an `@asynccontextmanager`:
  - memory: yields `InMemorySaver(serde=...)`.
  - cosmos: raises `CheckpointConfigError("... not set up yet (decision 004)")`.
  - postgres:
    - `AsyncConnectionPool(url, min_size=1, max_size=n,
      kwargs={autocommit, prepare_threshold=0, row_factory=dict_row},
      open=False)`;
    - `try: await pool.open(wait=True, timeout=10)`, then
      `saver = AsyncPostgresSaver(pool, serde=...)`, `await saver.setup()`,
      `yield saver`;
    - `finally: await pool.close()`. This covers a failed open and a body
      that raises.
- If psycopg's pool generics need a small `cast` to pass mypy strict, I'll
  add it with a comment.

### B.4 Docs (spec Files list)
- `docs/spec.md` section 11 and the `docs/architecture.md` stores table: the
  checkpoints row becomes "PostgreSQL now (database `panda_checkpoints`),
  Cosmos later (decision 004)".
- The `architecture.md` tree: the docker-compose comment, the `checkpointer.py`
  comment, and an `aio.py` line under `common/`.
- `CLAUDE.md`: the `checkpointer.py` comment becomes "Postgres now, Cosmos
  later (decision 004)". I'll also add `aio.py` to the `common/` layout list
  there, because that list names every common file.
- `docs/common-notes.md`: a short `aio.py` section (why `run_async`, and the
  Windows loop).
- `README.md`: how to start Postgres (`docker compose up -d`), the first-run
  note (`createdb -U panda panda_checkpoints` when the volume already
  exists), and how to run the postgres tests.
- `docs/plan.md`: the Phase 0 docker-compose line and the quick-test line say
  Postgres; the 02c line is ticked; "Now" points to 02d; a session-log line.

### B.5 Run the Postgres tests locally
- You start Docker Desktop. Then I run
  `docker compose up -d`, wait for the health check, and run
  `CHECKPOINT_TEST_POSTGRES_URL=postgresql://panda:panda@localhost:5432/panda_checkpoints uv run pytest -m postgres`
  (on top of the normal run).
- If Docker can't be started, I'll stop and report. The postgres tests then
  stay skipped locally and rely on CI.

### B.6 Check and commit
- Run `uv run pytest` (the postgres tests are skipped without the URL),
  `ruff check`, `ruff format --check` and `mypy`.
- Tick the spec tasks, apart from "teammate agrees".
- Commit:
  `feat(agent_plane): switchable checkpointer, Postgres via pool (spec 02c part B)`.

## Risks (if one happens: stop and report, never change a test)
- B15 takes about 10 s by design, so the postgres test run is slower.
- B16: if `AsyncPostgresSaver` doesn't expose the pool as `.conn`, I'll
  report it rather than reach into private attributes.
- psycopg on the Windows Selector loop is not yet proven on this machine (the
  spec's checked fact 5 was read from source). B.5 proves it.

## Stop
Commit is per part as above, but **push and the PR link come only when you
say so**. Then give a compare link plus a PR body file that says the
teammate must agree to `common/aio.py` and the Postgres in `docker-compose.yml`.

## Files
- New: `common/aio.py`, `common/tests/test_aio.py`,
  `agent_plane/tests/test_checkpointer.py`,
  `infra/docker/postgres-init/01-checkpoints.sql`,
  `docs/plan/2026-12-05-day3-checkpointer.md`
- Changed: `agent_plane/graph/checkpointer.py`, `docker-compose.yml`,
  `.env.example`, `.github/workflows/ci.yml`, `pyproject.toml`, `uv.lock`,
  `docs/spec.md`, `docs/architecture.md`, `CLAUDE.md`, `docs/common-notes.md`,
  `README.md`, `docs/plan.md`, `docs/specs/02c-checkpointer.md`
- Committed as-is: `docs/decisions/004-switchable-checkpoint-store.md`
