# PANDA - Phase 3 handoff

Written 2026-12-05 at the end of Phase 2. Where this file and an older handoff
disagree, this file wins.

## What Phase 2 built (walking skeleton, one spec per file)

- **02a** `agent_plane/graph/state.py`: frozen Pydantic `CaseState`. Status changes only through `move_to`. It also has `NodeError` (no 10-digit numbers allowed in messages), state rules 7a-7f, and `CHECKPOINT_ALLOWED_TYPES`.
- **02b** `agent_plane/graph/langgraph_flow.py`: `build_case_graph(steps)` takes the 7 async steps and returns an uncompiled graph. Each step's status is checked (`EXPECTED_STATUS`, `StepContractError`). A crash leaves the case resumable.
- **02c** `common/aio.py` and `agent_plane/graph/checkpointer.py`: `run_async`, plus `open_checkpointer()` with three backends: memory, Postgres (`AsyncPostgresSaver` on a pool) and Cosmos (refused for now). Postgres 16 runs in docker compose and in CI.
- **02d-1** `data_plane/stores/directory_store.py` and `report_store.py`:
  - `get_gold_record` sets `gold_version = gold-sha256-<12 hex>` of the Gold file;
  - `ReportStore.save/get` store one report per case in the `validation_reports` table, with id `report-<case_id>`.
- **02d-2** `agent_plane/graph/skeleton_steps.py` and `run_case_graph.py`:
  - from real Gold, a 29-field report with every entry CANNOT_BE_VERIFIED;
  - `run_case` handles new, resumed and finished cases;
  - the command is `uv run python -m agent_plane.graph.run_case_graph --npi <NPI>`.
- **02e** `agent_plane/graph/tracing.py`: one LangSmith trace per case, `case-<case_id>`.
  - Our own client forces inputs and outputs hidden, and an anonymizer keeps only an error's type.
  - Metadata: case id, the 3 pinned versions, code_version, case_type, npi_last4, representation.

## Decisions later code must respect

- **Decision 003 (LangSmith), as changed by spec 02e:**
  - Traces go only through `tracing.make_tracer`. Never make another `Client` or tracer.
  - Hiding is forced in code, not taken from `.env`.
  - Error messages never leave the machine; only the type does.
  - Tags are `["panda"]`. Never put a full NPI, name, address, Gold value or CSV row into metadata.
  - New graph code needs no tracing work. EVS adapters and LLM calls show up under the case trace on their own.
- **Decision 004 (checkpoints):**
  - Postgres now, Cosmos later, behind `open_checkpointer()`, chosen by `CHECKPOINT_BACKEND`.
  - Anything stored in the graph state must be one of `CHECKPOINT_ALLOWED_TYPES`. A new Pydantic type in the state means adding its module there; otherwise strict msgpack refuses it.
- **`run_async` on Windows:**
  - Run async code with `common.aio.run_async`, never `asyncio.run` directly.
  - psycopg's async pool needs a `SelectorEventLoop` on Windows.
  - Keep EVS and other async entry points on it.
- **Postgres in tests:**
  - Tests marked `postgres` read `PANDA_TEST_POSTGRES_URL` and are skipped when it is unset. CI sets it.
  - Locally:
    1. Start Docker Desktop, then `docker compose up -d`.
    2. Set `PANDA_TEST_POSTGRES_URL=postgresql://panda:panda@localhost:5432/panda_checkpoints`.
- **Reports live in `validation_reports`** (database `panda`; DDL in `data_plane/stores/sql/validation_reports.sql`).
  - The table is shared with the teammate's API.
  - One row per case; saving the same report again is a no-op, and a different report for the same case raises `ReportConflictError`.
  - The code never creates the table.
- `run_case` takes its checkpointer, report store and tracer as parameters. Phase 3 steps should take EVS clients the same way, so tests can pass fakes.
- Bump `[project].version` in `pyproject.toml` at the end of each phase. Traces carry it as `code_version`. It is still `0.1.0`, so bump it when Phase 2 is closed.

## Left half done, or looked wrong

- **Phase 2 "Done when"**: the teammate has not yet confirmed reading a report from their API.
- **Teammate agreement not yet ticked** (both PRs are merged):
  - spec 02c "Part A: teammate agrees" (`common/aio.py`);
  - spec 02d-1 "Part B: teammate agrees to the table".
- **02e real-key trial is not done.** Anmol runs one case with `LANGSMITH_TRACING=true` and their own key, in their own shell, and checks the trace on the LangSmith website. That also ticks the plan.md Phase 0 "LangSmith quick test".
- **CI was red on every PR from 02a to 02d-2**:
  - Ruff `EXE001` on Linux: `scaffold_panda.py` has a shebang but was committed as non-executable from Windows. Locally (Windows) it passed.
  - Fixed on the 02e branch (`4ed2957`, file is now `100755`).
  - Lesson: check the CI result on GitHub before merging, not only the local run.
- **Skeleton placeholders the real steps must replace:**
  - route `needs_review` (mentor question 3);
  - unscored confidence;
  - `data_group` IDENTITY/LOCATION (mentor question 10);
  - `PANDA_REPRESENTATION=HPHC` (mentor question 11).
- **Test timing:** test B15 (checkpointer, Postgres unreachable) allows 20 s on Windows, because psycopg's pool waits 5 s on close.
- **Spec missing:** `docs/specs/03a-planner.md` does not exist yet. plan.md's Phase 3 section still points to `03-evidence.md`. Write 03a first, as CLAUDE.md requires.

## Tests

- With local Postgres and the seed CSVs: **567 passed**.
- Without `PANDA_TEST_POSTGRES_URL`: 552 passed, 15 skipped.
- ruff, ruff format and mypy (strict) are clean, and CI on `4ed2957` is green.

## Next

Build 03a: the planner (trust rules → Search Plan). Write and review `docs/specs/03a-planner.md` first.
