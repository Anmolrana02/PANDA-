# Feature spec: 02b - the graph wiring (graph/langgraph_flow.py)

Save as `docs/specs/02b-flow.md`.
Owner: Anmol. Phase in plan.md: 2. Status: draft v1 (2026-12-05).
Builds on spec 02a (`agent_plane/graph/state.py`, branch `feat/02a-state`):
merge that PR first. The LangGraph behaviour below was checked by running it
with langgraph 1.2.25 and the real `CaseState`. See "Checked facts".

## Goal

There is one function that wires the 7 steps of a case into a LangGraph graph,
in the right order, and checks that every step leaves the case in the status
it should. The steps themselves are passed in, so later phases can swap real
steps in without touching this file.

## Decisions (Anmol, 2026-12-05)

1. **Status means "the last step that finished".** Each step sets its own
   status when it ends.
2. **A crash stops the case but keeps it resumable.** The graph catches
   nothing. The error goes up, the checkpoint keeps the work done so far, and
   the case can be re-run from the failed step. Marking a case CANCELLED is
   not done here (02d decides).
3. **The 7 step functions are passed in.** 02b tests use tiny fake steps; 02d
   supplies the fake-report steps for the walking skeleton; Phases 3-6 supply
   the real ones.
4. **Async.** Every step is an `async def` function. The graph is run with
   `ainvoke` / `astream`.
5. **The graph checks each step's status** after the step returns.
6. **A non-async step is refused** when the graph is built.
7. **The builder returns an uncompiled graph.** 02d compiles it with the
   checkpointer from 02c.

## Inputs and outputs

- Input: `steps`, a mapping from `NodeName` (state.py) to an async step
  function. A step takes a `CaseState` and returns a dict of only the fields
  it changes (spec 02a rule 3).
- Output: `build_case_graph(steps)` returns a LangGraph `StateGraph` over
  `CaseState`, **not compiled**.
- Also exported:
  - `Step`: the type of a step function, `Callable[[CaseState], Awaitable[dict[str, Any]]]`.
  - `EXPECTED_STATUS`: what each step must leave as the status.
  - `StepContractError`: raised when a step breaks the table below.

## What each step must leave as the status

| Step (`NodeName`) | Status after the step | Notes |
|---|---|---|
| PLAN_EVIDENCE | PLANNED | |
| COLLECT_EVIDENCE | RETRIEVING | |
| VALIDATE | VALIDATING | |
| SCORE | SCORING | |
| ROUTE | ROUTING | |
| WRITE_LEDGER | **no change** (must not return `status`) | sets `report_saved` |
| OUTREACH | CLOSED or HITL_PENDING | which one is the step's choice |

All status changes go through `move_to` inside the step (spec 02a rule 2), so
an illegal move is still refused by `common/states.py`. The table is an extra
check on top: it catches a step that forgets its status, or sets a legal but
wrong one.

## Rules

1. `build_case_graph(steps)` refuses, before building anything:
   - a missing step: the error lists the missing `NodeName`s;
   - an extra key that is not one of the 7 `NodeName`s: the error lists it;
   - a step that is not an `async def` function
     (`inspect.iscoroutinefunction` is False): `TypeError` naming the step.
2. Node ids are the `NodeName` values (`"PLAN_EVIDENCE"`, ...). Edges run in
   `NodeName` order: START → PLAN_EVIDENCE → COLLECT_EVIDENCE → VALIDATE →
   SCORE → ROUTE → WRITE_LEDGER → OUTREACH → END. No other edges, no
   conditional edges.
3. Each step is wrapped. The wrapper awaits the step, then checks its result
   and raises `StepContractError` (message names the step) when:
   - the result is not a dict (None included);
   - the step should set a status (every row except WRITE_LEDGER) and the
     result has no `status`, or one not allowed by `EXPECTED_STATUS`;
   - the step is WRITE_LEDGER and the result has a `status` key.
   Otherwise it returns the result unchanged. The wrapper keeps the step's
   name and docstring (`functools.wraps`), so traces stay readable.
4. `EXPECTED_STATUS` is a read-only mapping (`MappingProxyType`, repo
   convention) with exactly the 7 `NodeName`s. WRITE_LEDGER maps to None
   ("no change"); every other step maps to a frozenset of allowed statuses.
5. The graph catches no exceptions. An error inside a step (including
   `InvalidTransition` from `move_to`, `ValidationError` from a state rule,
   and `StepContractError`) reaches the caller **as the same exception type**.
   The graph never sets CANCELLED and never writes to `errors`.
6. `langgraph_flow.py` does not compile the graph, choose a checkpointer, set
   up tracing, call the internet, read files or touch a database. It imports
   only `state.py`, `common/`, the standard library and LangGraph.

## Out of scope

- Real steps (Phases 3-6) and the fake-report steps for the skeleton (02d).
- Compiling, checkpointers, Postgres or Cosmos (02c, decision 004).
- Marking a crashed case CANCELLED, checking the final result with
  `CaseState.model_validate` (02d; spec 02a rule 9).
- Tracing (02e).
- Any branching (for example, skipping steps on a fatal flag). Every route
  still goes through WRITE_LEDGER and OUTREACH, as in the guide.

## Acceptance tests

Write these BEFORE any code, in `agent_plane/tests/test_flow.py`. Use small
fake async steps defined in the test file. Build the starting state and the
report from `common/tests/fixtures/sample_report.json` (read its case_id,
NPI and versions; do not retype them). Run async code with `asyncio.run(...)`
inside normal test functions (no new test dependency, see "Open").
Use `InMemorySaver` where a checkpointer is needed. No database, no network.

| # | Given | When | Then |
|---|---|---|---|
| 1 | 7 good fake steps (VALIDATE returns the sample report, ROUTE sets route, WRITE_LEDGER sets report_saved, OUTREACH moves to HITL_PENDING) | build, compile, ainvoke the starting state | final result validates with `CaseState.model_validate`; status HITL_PENDING, route set, report_saved True |
| 2 | same, but OUTREACH moves to CLOSED | ainvoke | final status CLOSED |
| 3 | the good steps | astream with stream_mode="updates" | steps run in `NodeName` order, each once |
| 4 | the built graph | get_graph() node ids | exactly the 7 `NodeName` values plus start and end |
| 5 | steps without SCORE | build_case_graph | refused, error names SCORE |
| 6 | steps with an extra key "EXTRA" | build_case_graph | refused, error names EXTRA |
| 7 | ROUTE is a normal `def` function | build_case_graph | `TypeError` naming ROUTE |
| 8 | SCORE returns {} | ainvoke with a checkpointer | `StepContractError` naming SCORE; get_state still works, status VALIDATING, next is ("SCORE",) |
| 9 | VALIDATE returns `{"status": AgentCaseState.RETRIEVING}` written in directly, without `move_to` (a status that is not illegal to keep, but wrong for VALIDATE) | ainvoke | `StepContractError` naming VALIDATE (wrong status) |
| 10 | WRITE_LEDGER returns `{"report_saved": True, "status": ...}` | ainvoke | `StepContractError` naming WRITE_LEDGER |
| 11 | OUTREACH returns `{}` | ainvoke | `StepContractError` naming OUTREACH |
| 12 | PLAN_EVIDENCE returns None | ainvoke | `StepContractError` naming PLAN_EVIDENCE |
| 13 | VALIDATE raises `RuntimeError("boom")` | ainvoke with a checkpointer | `RuntimeError` reaches the test (not wrapped); get_state: status RETRIEVING, next ("VALIDATE",), status is not CANCELLED, errors is () |
| 14 | after test 13, VALIDATE fixed (a flag in the test) | ainvoke(None, same config) | only VALIDATE..OUTREACH run (PLAN and COLLECT not run again); final status HITL_PENDING |
| 15 | COLLECT_EVIDENCE calls `move_to(state, VALIDATING)` | ainvoke | `InvalidTransition` reaches the test |
| 16 | VALIDATE returns a report whose case_id differs from the case | ainvoke | `ValidationError` naming "state rule 7c"; SCORE never runs |
| 17 | EXPECTED_STATUS | inspect | exactly the 7 `NodeName`s; WRITE_LEDGER is None; OUTREACH is {CLOSED, HITL_PENDING}; assigning to it raises TypeError |
| 18 | the result of build_case_graph | inspect | it is a `StateGraph`, not compiled; `.compile()` works with and without a checkpointer |
| 19 | a wrapped step | inspect the graph node | keeps the fake step's `__name__` |

## Checked facts (run 2026-12-05, langgraph 1.2.25, the real `CaseState`)

1. **Async steps with a Pydantic state work.** 7 `async def` steps on
   `CaseState`, run with `ainvoke` and an `InMemorySaver` using
   `CHECKPOINT_ALLOWED_TYPES` in strict mode: the final result is a dict,
   `CaseState.model_validate` accepts it, the route and status are right.
2. **Crash, then resume, works.** VALIDATE raised `RuntimeError`. The error
   reached the caller unchanged. `aget_state` showed status RETRIEVING and
   next ("VALIDATE",). After the fix, `ainvoke(None, config)` ran only
   VALIDATE, SCORE, ROUTE, WRITE_LEDGER, OUTREACH, and finished at
   HITL_PENDING. Plan and collect did not run again.
3. **Sync run of an async graph fails.** `graph.invoke(...)` on async steps
   raises `TypeError: No synchronous function provided to "PLAN_EVIDENCE"`.
   02d must use `ainvoke` / `astream`.
4. **The wrapper check works.** A wrapped SCORE step returning `{}` raised
   `StepContractError: SCORE: must set status to [SCORING], got None`, and
   the case stayed readable at VALIDATING with next ("SCORE",).
5. Node ids in `get_graph()` are the `NodeName` values, and `astream`
   updates come in `NodeName` order.

## Files

- New: `agent_plane/tests/test_flow.py`
- Changed: `agent_plane/graph/langgraph_flow.py` (today a one-line placeholder)
- No new dependency (langgraph is already added by 02a).
- Changed: `docs/plan.md` (tick 02b, session log line)

## Tasks

- [x] Write tests 1-19, show them failing
- [x] Write langgraph_flow.py
- [x] ruff, ruff format, mypy (strict), pytest all pass
- [x] Tick 02b in docs/plan.md, add a session log line

## Open (Anmol: say if you want it different)

- Async tests use `asyncio.run(...)` inside normal tests, so no new
  dependency is needed (CLAUDE.md: ask before adding one). The other option
  is adding `pytest-asyncio` as a dev dependency.
- The error class is named `StepContractError`.

## Notes for the next session

- 02c: the checkpointer; it must work with `ainvoke` (async saver for
  Postgres: `AsyncPostgresSaver`). Check this in 02c before relying on it.
- 02d: compiles `build_case_graph(fake_steps)` with the 02c checkpointer, runs
  it with `ainvoke`, checks the result with `CaseState.model_validate`, and
  decides what a crash means for the case (CANCELLED or left resumable).
- Built 2026-12-05: `_wrap` returns `Callable[..., Awaitable[...]]`, because
  LangGraph's node protocol names its parameter `state` and mypy refuses a
  plain `Callable[[CaseState], ...]` in `add_node`. Steps passed in are still
  typed as `Step`.