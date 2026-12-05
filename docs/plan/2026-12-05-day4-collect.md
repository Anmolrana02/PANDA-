# Plan - spec 03 Part D: the collect step (day 4, 2026-12-05)

## Context

Part D of `docs/specs/03-evidence.md`, the last part of Phase 3. The COLLECT_EVIDENCE
step stops being a stub. For each task in the case's Search Plan it asks the right
adapter (CAQH, NPPES), at most N at once, and saves the Evidence Bundles in the case
state in plan order. A source failure gives UNAVAILABLE evidence and the case goes on;
a bug in our code stops the case, which stays resumable. The report is still the
skeleton's until Phase 4.

Branch `feat/03d-collect` from origin/main (Parts A-C merged, PRs #16-#18).

## Checked before planning

- `CaseState.evidence_bundles` already exists (append reducer), and `common.evidence`
  is in `CHECKPOINT_ALLOWED_TYPES`, so bundles survive a checkpoint. D9 checks it
  through `InMemorySaver` with the strict serializer.
- PLANNED -> RETRIEVING is an allowed move (`common/states.py`).
- gold_mini and caqh_mini share NPIs `1000000101` / `1000000202`, so D9 can use the
  real CAQH adapter.

## Spec gaps - my proposal (say if you want them different)

1. **`run_case` signature:** `adapters: Mapping[SourceId, SourceAdapter]` is required.
   `concurrency: int = DEFAULT_CONCURRENCY` (4) is a keyword too, because
   `make_collect_step` needs it and the spec does not say how it reaches `run_case`.
2. **`PANDA_EVIDENCE_CONCURRENCY`:**
   - unset or empty means 4;
   - otherwise it must be whole digits (spaces around are ignored) with a value of
     1 or more. "0", "x", "-1" and "1.5" are refused with `CollectConfigError`, a
     `ValueError`.
3. **"Refuses to start if an enabled source has no adapter" (D5)** can't happen
   through the setting today: the planner only allows CAQH and NPPES, and the command
   builds both. So the command uses `build_adapters(enabled, seed_dir, nppes_settings)`.
   It raises `ValueError` naming any source it has no adapter for, and extra test
   **D10** calls it with `provider_website`.
4. **Settings order in the command:** tracing, representation, planner, then
   `CollectSettings` and `NppesSettings`, all before anything opens. The adapters are
   built inside the async run. NPPES's client is closed in a `finally`.
5. **One shared fake adapter** in a new `agent_plane/tests/fake_adapters.py`. It can
   wait, raise, return a wrong correlation id, and count how many run at once. Without
   a fix, every NPPES fetch in these tests would really be sent over the internet.
6. **Test changes in existing tests (need your OK)**, because `run_case` now needs
   `adapters`:
   - `test_run_case.py` `_run`, `test_tracing.py` T17 and `test_planner.py` A14 pass
     `adapters=fake_adapters()`. No assertion changes.
   - `test_run_case.py` C9 (the command, end to end) sets
     `PANDA_ENABLED_SOURCES=caqh` instead of `caqh,nppes`. Otherwise it would call
     the real NPPES registry from a test. Its CAQH adapter reads `--seed-dir`
     (gold_mini, which has no `caqh_.csv`), so CAQH comes back UNAVAILABLE and the
     case still finishes.
   - C10 and T18 are unchanged: they fail before any fetch.
7. **The real end-to-end trial (spec task)** runs the command once on a real Gold
   NPI. That makes **one live call to NPPES**. It is part of this plan; say if you
   want to run it yourself instead.
8. Not done here: bumping `[project].version`. The handoff ties it to closing a
   phase, and Phase 2 is still waiting on the teammate.

## Step 1 - failing tests (then stop)

- `agent_plane/tests/fake_adapters.py`: `FakeAdapter` (NO_VALUE per field) and
  `fake_adapters()`.
- `agent_plane/tests/test_collect.py`: D1-D9 as in the spec, plus D10 (`build_adapters`)
  and D11 (`retrieve` raises `ValueError` for a bundle with the wrong case, source,
  group or correlation id, one case each). Exact message text.
- The existing-test changes from gap 6.
- Show them failing. Stop.

## Step 2 - code (then stop)

- `agent_plane/evs/retrieve_core.py`:
  `async retrieve(adapter, request) -> EvidenceBundle` (D1).
- `agent_plane/graph/eva/evidence_agent.py`:
  - `CollectSettings.from_env`, `CollectConfigError`, `DEFAULT_CONCURRENCY`;
  - `make_collect_step(adapters, concurrency)`: checks up front (plan present, an
    adapter for every task's source, concurrency 1 or more), then one request per task,
    an `asyncio.Semaphore`, `asyncio.gather` in plan order, status RETRIEVING.
- `run_case_graph.py`: the `adapters` and `concurrency` parameters, `build_adapters`,
  and the command wiring with NPPES closed at the end.
- `.env.example`: `PANDA_EVIDENCE_CONCURRENCY=4`, `NPPES_API_URL=`,
  `PANDA_CACHE_DIR=.cache/panda`.
- `README.md`: the run-one-case section lists the new settings.

## Step 3 - verify and close out (then stop)

- pytest (with Postgres), ruff, ruff format, mypy.
- Real trial: the command on one real Gold NPI with `PANDA_ENABLED_SOURCES=caqh,nppes`
  and Postgres. Print the summary and the saved bundles' (task, status counts) only.
- Tick Part D and "Each part" in the spec, add notes; plan.md: Phase 3 done in code,
  a session-log line, "Now" -> Phase 4 (spec `04-validation.md`, not written yet);
  update the CLAUDE.md phase line. Stop for "commit, push".
