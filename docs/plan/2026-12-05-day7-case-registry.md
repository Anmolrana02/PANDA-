# Plan: spec 07 Part A, shared contract and case registry

## Context

Phase 7 lets the portal open a case over HTTP and ask how it is going, with a
dispatcher running the cases (`docs/specs/07-infra.md`, one PR per part, A→E;
F later). Part A is the base for B and C: the messages both planes share, the
table that records opened cases, and a way to read a case's status. Nothing
runs differently yet.

Branch `feat/07a-case-registry` from `main` (Part E is merged). The spec file is
not committed yet, so it goes in with this PR. **First step after approval:**
copy this plan to `docs/plan/2026-12-05-day7-case-registry.md`.

## Files

- `common/case_opener_contract.py` (A1): `OpenCaseRequest`, `OpenCaseResponse`,
  `CaseProgress`, `CaseOpenerErrorCode`, `CaseOpenerError` (the error body).
  Frozen models; inputs are never echoed in validation errors (they hold an NPI).
  This is a shared contract; your approval covers it.
- `data_plane/stores/sql/agent_cases.sql` (A2): the table and index, safe to run
  again.
- `data_plane/stores/case_registry.py` (A3): `NewAgentCase`, `AgentCaseRow`,
  `CaseRegistry` protocol, `PostgresCaseRegistry` (via
  `open_case_registry(url)`, which creates the table) and `MemoryCaseRegistry`.
  Reuses `common/states.py: require_transition` and the pool pattern of
  `report_store.py`.
- `agent_plane/graph/run_case_graph.py` (A4): `read_case_status(saver, case_id)`.

## Choices the spec leaves open

- `finish`, `retry_later` and `exhaust` return `False` and change nothing when
  refused (wrong owner, or the case is not DISPATCHING), like `renew`.
- Taking over an expired lease keeps the state DISPATCHING, so it is not a state
  move; it adds one attempt.
- A failure reason over 200 characters is refused by the registry too.
- The memory registry takes a clock, so tests control lease expiry.
- A checkpoint that exists but has no status yet reads as CREATED.

## For Part C (not built now)

A case that crashes the process every time would be claimed again and again,
because nothing in the registry caps attempts. The dispatcher will exhaust a
claimed case whose attempts exceed the maximum; I'll put that in the Part C plan.

## Tests first

`common/tests/test_case_opener_contract.py`,
`data_plane/tests/test_case_registry.py` (every behaviour test runs on memory
and, marked `postgres`, on Postgres) and `agent_plane/tests/test_case_status.py`:

- bad request ids (space, 101 characters) and a 201-character reason refused;
- same request id twice: one row, `created` False; the table SQL run twice;
- claim: oldest first, respects the limit and `next_try_at`; two connections
  claiming at once never get the same case (Postgres);
- an expired lease is claimed again and the old owner's writes are refused;
- writes on a case that isn't DISPATCHING are refused;
- status: None before a run, HITL_PENDING after a skeleton run (memory and
  Postgres).

The Postgres tests use their own temporary schema, so they can never claim real
cases in your local database. No existing test changes.

## Close-out

Spec notes; `plan.md` (Phase 7 split into parts A-F, F marked later, session
log); `docs/architecture.md` (new files); CLAUDE.md current phase.

## Verification

`pytest` with Postgres, `ruff`, `ruff format --check`, `mypy`. Everything is
local: no external service is called.
