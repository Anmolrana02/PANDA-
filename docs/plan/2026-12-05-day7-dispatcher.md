# Plan: spec 07 Part C, dispatcher and shared runtime

## Context

Part B opens cases but nothing runs them. Part C adds the dispatcher, which
claims PENDING cases, runs them through the graph and records the result, so
the portal can follow a case from open to finished.

Branch `feat/07c-dispatcher`, from `main` if Part B (`12b3adb`) has merged by
then, else stacked on it. **First step after approval:** copy this plan to
`docs/plan/2026-12-05-day7-dispatcher.md`.

## Files

- `agent_plane/graph/runtime.py` (C1): `open_runtime(environ)` reads every
  setting, opens the checkpointer, report store and tracer once, and gives a
  `Runtime` with `run(request)`. The `run_case` command uses it; its behaviour
  and tests stay the same.
- `agent_plane/evs/transport.py` (C2): `EvidenceTransport` and
  `InProcessTransport(adapters)`; `make_collect_step` takes a transport.
- `agent_plane/case_opener/dispatcher.py` (C3): `DispatcherSettings`,
  `Dispatcher` (claim, run, renew the lease, finish / retry / exhaust), and a
  host that starts and stops it. Also `python -m
  agent_plane.case_opener.dispatcher`.
- `app.py` / `__main__.py` (C4): the case opener starts the dispatcher when
  `PANDA_DISPATCHER_ENABLED` is true; `/health` shows its state.
- `.env.example` (four `PANDA_DISPATCH*` settings), README,
  `docs/decisions/006-no-service-bus-yet.md`, `docs/architecture.md`.

Failure reasons hold the error type and a fixed sentence only, never the error
message. Logs show the case id and error type.

## Where I'd differ from the spec

- **New adapters for every case**, not once. The web adapters remember each
  case's page read, so in a long-running process they would grow without limit
  and a retried case would get its old failed read back.
- **Attempt cap on claim:** a case claimed more than the maximum number of
  times (it keeps crashing the process) is exhausted without running.
- **Lost lease:** if a renewal is refused, that run is cancelled, so two workers
  don't keep writing the same case.
- If the runtime can't start because a setting is missing, `/health` says
  `not configured: ...` and cases stay PENDING. For other start failures (such
  as the report database being down) the dispatcher tries again every 10 s.

## Tests first (`agent_plane/tests/test_dispatcher.py`)

Memory registry and a fake runtime unless noted:

- a case runs once and becomes DONE; with concurrency 2 and 5 cases, never more
  than 2 at once;
- one timeout then success; three failures → EXHAUSTED; unknown NPI → EXHAUSTED
  at once; versions changed before the first run → never run; too many claims;
- a lease taken over mid-run: the first worker's result is refused; a refused
  renewal cancels the run; stopping claims nothing new;
- no failure reason or log line contains the NPI;
- settings; `/health` states; the transport; fresh adapters per case;
- end to end: POST a case, one dispatcher pass, progress shows HITL_PENDING or
  CLOSED and DONE (made-up Gold and CAQH, fake NPPES); the same on `postgres`.

**Existing test change (approving this approves it):** in `test_collect.py`,
the two `make_collect_step(adapters, ...)` calls wrap the adapters in
`InProcessTransport`. The spec allows this; no assertion changes.

## Verification

- `pytest` with Postgres, `ruff`, `ruff format --check`, `mypy`.
- Local trial (approving this approves it): start the case opener with the
  dispatcher, sources `caqh` only and tracing off, open one case for one Gold
  NPI and watch it finish. Nothing leaves your machine. It writes one report and
  one case row to your local databases, which I'll delete afterwards.
