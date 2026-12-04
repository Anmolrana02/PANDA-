# Feature spec: 02a - the case state (graph/state.py)

Save as `docs/specs/02a-state.md`.
Owner: Anmol. Phase in plan.md: 2. Status: draft v2 (2026-12-05; v2 uses a
Pydantic model for the state instead of a TypedDict, at Anmol's request).
Written against `main` at the 01c merge (PR #9). The LangGraph behaviour below
was checked by running it with langgraph 1.2.25 and the real `common/` classes
(sample_report.json, a real SearchPlan and EvidenceBundle). See "Checked facts".

## Goal

There is one typed object that holds everything about one case as it moves
through the 7 nodes. A node adds to it. It never changes what an earlier node
wrote, except where this spec says a value is replaced. After this, 02b can
build the graph on top of it, and 02c can save it to a checkpoint.

## Inputs and outputs

- Input: the values the case opener knows at the start: case id, NPI, case
  type, the three pinned versions, and optionally the requested fields.
- Output: `CaseState`, a frozen Pydantic model, plus a few helpers:
  - `move_to(state, new_status)` returns the next status, but only if the move
    is allowed.
  - `NodeName` and `NodeError` record what went wrong in a node.
  - `CHECKPOINT_ALLOWED_TYPES` is the list of our classes that a checkpoint may
    load back.

## What is in the state

`CaseState` is a Pydantic v2 model with `frozen=True` and `extra="forbid"`,
like every model in `common/`.

| Field | Type | Default | Set by | How a node update is applied |
|---|---|---|---|---|
| case_id | `NonEmptyStr` | required | start | never changes |
| npi | `Npi` | required | start | never changes |
| case_type | `CaseType` (search_plan.py) | required | start | never changes |
| requested_fields | tuple[str, ...] | all 29, catalog order | start | never changes |
| gold_version | `NonEmptyStr` | required | start | never changes |
| trust_matrix_version | `NonEmptyStr` | required | start | never changes |
| supplement_version | `NonEmptyStr` | required | start | never changes |
| status | `AgentCaseState` | CREATED | nodes | replaced; nodes must use `move_to` |
| search_plan | `SearchPlan` or None | None | plan evidence | replaced (written once) |
| evidence_bundles | tuple[`EvidenceBundle`, ...] | () | collect evidence | **added to the end** (`Annotated[..., operator.add]`) |
| report | `ValidationReport` or None | None | validate; score replaces it | replaced |
| route | `NonEmptyStr` or None | None | route | replaced |
| report_saved | bool | False | write ledger | replaced |
| errors | tuple[`NodeError`, ...] | () | any node | **added to the end** (`Annotated[..., operator.add]`) |

`NonEmptyStr` and `Npi` come from `common/evidence.py`. The starting state is
simply `CaseState(case_id=..., npi=..., case_type=..., gold_version=...,
trust_matrix_version=..., supplement_version=...)`.

## Rules

1. Starting values:
   - `requested_fields`: when not given, all 29 names in catalog order
     (`all_fields()`). A name not in the catalog is refused, and the error
     names it. A repeated name is refused, and so is an empty tuple.
   - The NPI is text of exactly 10 digits, leading zeros kept (`Npi`).
   - case_id and the three versions must not be empty.
2. `move_to(state, new)` calls `require_transition(state.status, new)` from
   `common/states.py` and returns `new`. An illegal move raises
   `InvalidTransition`. `state.py` defines no move rules of its own.
   - **The status field has no merge function.** Nodes write `status` only
     through `move_to`. See checked fact 1.
3. A node returns a dict of only the fields it changes. For evidence and
   errors it returns **only the new items**, as a tuple. LangGraph adds them
   to the end, in the order the nodes ran. Returning the full tuple again
   would duplicate it.
4. Because the model is frozen, a node cannot change the state object it is
   given. Assigning a field raises `ValidationError`.
5. `NodeName` is a StrEnum of the 7 nodes, in graph order: PLAN_EVIDENCE,
   COLLECT_EVIDENCE, VALIDATE, SCORE, ROUTE, WRITE_LEDGER, OUTREACH. Values are
   their upper-case names (repo convention).
6. `NodeError` is a frozen Pydantic model (`extra="forbid"`) with:
   - `node`: a `NodeName`.
   - `error_type`: non-empty text, the exception class name, such as
     `"InvalidTransition"`.
   - `message`: non-empty text, at most 500 characters. It is refused if it
     contains 10 or more digits in a row, so a full NPI can never be stored or
     traced (CLAUDE.md: log only the last four digits). The error names the
     rule, never the value.
   - `at`: a time with a time zone, stored in UTC (repo convention).
7. Consistency rules: a `model_validator(mode="after")` on `CaseState`.
   Each failure raises with "state rule N: ...".
   LangGraph rebuilds the model before every node, so these rules run
   automatically between nodes (checked fact 4).
   - 7a. If `search_plan` is set, its case_id, npi, case_type,
     gold_version, trust_matrix_version, supplement_version and
     requested_fields equal the state's.
   - 7b. Every evidence bundle's case_id, npi and three versions equal the
     state's.
   - 7c. If `report` is set, its case_id, practitioner_npi (= npi) and three
     versions equal the state's.
   - 7d. `report_saved=True` needs a `report`.
   - 7e. `status` CLOSED or HITL_PENDING needs `report_saved=True`
     (CLAUDE.md: a case is not finished until its report is saved). CANCELLED
     does not need it.
   - 7f. `route` may only be set when status is ROUTING, CLOSED or
     HITL_PENDING (route is decided in the ROUTING step).
8. `route` stays plain text, like `Confidence.action`, until the mentor answers
   spec.md question 3.
9. **The final result must be checked again.** What the last node returns,
   and what `graph.invoke` and `get_state().values` hand back, is a plain dict
   that LangGraph does not check (checked fact 4). Whoever reads the final
   result (02d) turns it back into a model with `CaseState.model_validate(...)`.
   That re-runs every rule above. This spec only states the rule; 02d
   implements it.
10. `CHECKPOINT_ALLOWED_TYPES` is a tuple of `(module, class name)` pairs. It
    covers every class defined in the six `common/` contract files and in
    `state.py` (including `CaseState` and `NodeError`). Build it by listing
    the classes defined in those modules, not by typing names by hand, so a new
    contract class can't be forgotten. 02c passes it to the checkpoint
    serializer (checked fact 2).
11. `state.py` has no LLM calls, no internet access, no database access, no
    reading files, no global mutable state. It imports only `common/`, the
    standard library, Pydantic and (in tests) LangGraph.

## Field scores and the case score

- Field scores already live inside the report: `ValidationRow.confidence`. The
  score node returns a new report with confidence filled in, which replaces
  the old one. That is why `report` is "replaced", not "added to".
- The **case-level** score (score + coverage + band) has no contract yet. It
  is defined in Phase 5 (spec 05), which adds a field to `CaseState` then
  (with a default of None, so nothing here breaks). Not added now so that we
  don't guess its shape.

## Out of scope

- Nodes, edges, the graph itself (02b).
- Saving checkpoints, Postgres or Cosmos (02c, decision 004).
- Running a case end to end and checking the final result (02d), tracing (02e).
- The Gold record. The state carries `gold_version` only. Nodes that need the
  published record read it by version from `data_plane/stores/directory_store.py`
  (Phase 3+). Copying it into the state would make a second copy of a
  read-only record in every checkpoint.
- The case-level score (Phase 5, see above).

## Acceptance tests

Write these BEFORE any code, in `agent_plane/tests/test_state.py`. Build
plans, bundles and reports from small helpers in the test file. Reuse
`common/tests/fixtures/sample_report.json` for the report. Read its case_id,
NPI and versions from the loaded report and build the matching state from
them; do not retype them.

| # | Given | When | Then |
|---|---|---|---|
| 1 | the required values only | CaseState(...) | status CREATED, 29 requested fields in catalog order, bundles (), errors (), report_saved False, search_plan / report / route None |
| 2 | requested_fields ("degree", "phone") | CaseState(...) | kept as given, same order |
| 3 | requested_fields ("not_a_field",) | CaseState(...) | refused, error names the field |
| 4 | requested_fields ("degree", "degree") | CaseState(...) | refused: repeated field |
| 5 | requested_fields () | CaseState(...) | refused |
| 6 | npi "12345" or "12345678ab" | CaseState(...) | refused |
| 7 | npi "0000000012" | CaseState(...) | accepted, leading zeros kept |
| 8 | empty case_id or any empty version, or an extra key | CaseState(...) | refused |
| 9 | a state | assign `state.status = ...` | raises ValidationError (frozen) |
| 10 | status CREATED | move_to(PLANNED) | returns PLANNED |
| 11 | status RETRIEVING | move_to(CLOSED) | raises InvalidTransition |
| 12 | status CLOSED | move_to(CANCELLED) | raises InvalidTransition (final state) |
| 13 | a tiny 2-node LangGraph using CaseState, each node returns one bundle | invoke | 2 bundles, in node order |
| 14 | a tiny 3-node LangGraph with an in-memory checkpointer; the 2nd node calls move_to with an illegal move | invoke, then get_state | invoke raises InvalidTransition; get_state still works, shows the 1st node's status, and `next` is the failed node |
| 15 | a tiny 2-node LangGraph; the 1st node sets route while status is CREATED | invoke | raises ValidationError naming "state rule 7f"; the 2nd node never runs |
| 16 | a 1-node LangGraph whose node returns a bundle from another case | invoke, then CaseState.model_validate(result) | invoke itself does not catch it (last node); model_validate raises "state rule 7b" (documents rule 9) |
| 17 | NodeError with message "NPI 1000000004 not found" | create | refused, error does not contain the digits |
| 18 | NodeError with message "NPI ...0004 not found" | create | accepted |
| 19 | NodeError with a 501-character message, or an extra key | create | refused |
| 20 | NodeError with a time without a time zone | create | refused; with +05:30 it is stored in UTC |
| 21 | state + plan whose supplement_version differs | CaseState(...) | "state rule 7a" |
| 22 | state + a bundle with another case_id | CaseState(...) | "state rule 7b" |
| 23 | state + report whose trust_matrix_version differs | CaseState(...) | "state rule 7c" |
| 24 | report_saved True, no report | CaseState(...) | "state rule 7d" |
| 25 | status HITL_PENDING, report_saved False | CaseState(...) | "state rule 7e"; same with CLOSED; CANCELLED passes |
| 26 | route "needs_review" while status VALIDATING | CaseState(...) | "state rule 7f" |
| 27 | route "" while status ROUTING | CaseState(...) | refused (empty text) |
| 28 | CHECKPOINT_ALLOWED_TYPES | inspect | contains ("common.states", "AgentCaseState"), ("common.evidence", "EvidenceBundle"), ("common.validation_report", "ValidationReport"), ("common.search_plan", "SearchPlan"), ("agent_plane.graph.state", "CaseState"), ("agent_plane.graph.state", "NodeError"); every class defined in the six common modules is in it |
| 29 | a full state (plan, 1 bundle, sample report, 1 NodeError, route) and `JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_ALLOWED_TYPES)` with env `LANGGRAPH_STRICT_MSGPACK=true` (monkeypatch) | dumps_typed then loads_typed | equal to the original; status is `AgentCaseState`, bundle is `EvidenceBundle`, report is `ValidationReport` (not str / dict) |
| 30 | same state, serializer with an EMPTY allow-list, strict on | dumps then loads | does not come back as our classes (proves the list is needed; documents LangGraph behaviour) |

Tests 13-16, 29 and 30 need LangGraph. They use `InMemorySaver` and
`JsonPlusSerializer` only. No database, no network.

## Checked facts (run 2026-12-05, langgraph 1.2.25, langgraph-checkpoint 4.3.2)

1. **Don't check moves inside a merge function.** I tried putting the move
   check in a merge function on `status`. An illegal move raised
   `InvalidTransition`, but LangGraph had already saved the bad write in the
   checkpoint. After that, `get_state` raised the same error every time, so
   the case could not be read or resumed. When the node calls `move_to`
   itself, the same mistake raises inside the node, the checkpoint stays
   readable, and `next` points at the failed node. Checked with both a
   TypedDict and a Pydantic state. Hence rule 2.
2. **Checkpoints need an allow-list for our classes.** With the default
   serializer, loading our classes logs "Deserializing unregistered type ...
   This will be blocked in a future version" for every class. With
   `LANGGRAPH_STRICT_MSGPACK=true` and an empty allow-list, they come back
   **silently** as plain strings and dicts. With
   `JsonPlusSerializer(allowed_msgpack_modules=[(module, name), ...])` they
   come back as the real frozen classes, equal to the original, and read-only
   maps stay `mappingproxy`. `InMemorySaver(serde=...)` and
   `PostgresSaver(conn, serde=...)` both accept this serializer. Hence rule 10
   and tests 29-30.
3. `operator.add` on tuples works as the merge function for bundles and
   errors, starting from `()`, in a Pydantic state too.
4. **What a Pydantic state checks, and what it doesn't.** With a frozen
   Pydantic `CaseState`:
   - Each node receives a real `CaseState` object, with real enum values.
   - Starting input is checked: a bad starting value raises `ValidationError`.
   - The model, including its `model_validator`, is rebuilt before every
     node (5 times in a 4-node run). A node that breaks a rule is caught
     before the next node runs.
   - **Not checked:** what the last node returns. A last node returning
     `{"status": "NOT_A_STATUS"}` or a junk bundle went through, and
     `invoke` returned a plain dict. `get_state().values` is also a dict.
     `CaseState.model_validate(result)` on that dict catches it. Hence rule 9
     and test 16.

## Files

- New: `agent_plane/tests/test_state.py`
- Changed: `agent_plane/graph/state.py` (today a one-line placeholder)
- Changed: `pyproject.toml` / `uv.lock`: add `langgraph` (checked with
  1.2.25). **Anmol approves this dependency by accepting this spec.** The
  Postgres checkpoint package is added in 02c, not here.
- Changed: `docs/plan.md` (tick 02a, session log line)

## Tasks

- [x] `uv add langgraph`
- [x] Write tests 1-30, show them failing
- [x] Write state.py
- [x] ruff, ruff format, mypy (strict), pytest all pass
- [x] Tick 02a in docs/plan.md, add a session log line

## Choices made in this spec (Anmol: confirm or change before building)

1. Pydantic model for the state (Anmol's decision, v2).
2. The Gold record is not in the state (see Out of scope).
3. The case-level score waits for spec 05.
4. `route` is plain text until mentor question 3 is answered (same as
   `Confidence.action`).
5. `requested_fields` defaults to all 29 (the walking skeleton needs all 29 in
   the report).
6. `NodeError` refuses 10+ digits in a row in its message.

## Notes for the next session

- 02b uses `NodeName` for node names and `move_to` in every node that changes
  status. Nodes return dicts of changed fields only.
- 02c passes `CHECKPOINT_ALLOWED_TYPES` to the serializer for every saver
  (memory, Postgres, later Cosmos). Decision 004 says how the saver is chosen.
- 02d checks the final result with `CaseState.model_validate` (rule 9).