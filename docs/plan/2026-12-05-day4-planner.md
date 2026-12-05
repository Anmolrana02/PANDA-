# Plan - spec 03 Part A: the planner (day 4, 2026-12-05)

## Context

Phase 3 starts. `docs/specs/03-evidence.md` (one spec per phase, one PR per
part) replaces the never-written `03a-planner.md`. Part A swaps the skeleton's
PLAN_EVIDENCE step for a real one: read the trust rules (client + supplement),
build a `SearchPlan`, refuse if the rule versions differ from the case's pinned
ones. Nothing calls the internet; the plan holds no Gold values.

02e is merged (origin/main `9ae6dec`), so the spec's precondition holds.

## Checked before planning

- A13 on the real rules (counts only, no rows printed): caqh:identity 10,
  nppes:identity 5 (npi_type, provider_name, provider_suffix, gender, degree),
  caqh:location 13; unplanned = the 5 PENDING_MENTOR fields + practice_organization
  (NO_ALLOWED_SOURCE); Website and Google skipped for both groups. 84 active rules.
  No field has two different scores from one source. **Matches the spec.**
- `trust_score` is loaded as text ("0.85"), so A-P3 "as a number" means `float(...)`.
- `docs/specs/03a-planner.md` does not exist, so there is nothing to delete.

## Spec problems - need your OK (I wait on these)

1. **Existing tests break when A-W1 wires the planner in.** `test_run_case.py`
   (C2-C10) and `test_tracing.py` T17 run `run_case` on the 00b fixtures
   `data_plane/tests/fixtures/rules_client.csv` / `rules_supplement.csv`, which
   have no `trust_score` column (spec checked fact 4). The real planner would
   fail on `degree`. Also `enabled_sources` is a new keyword, and `main()` now
   needs `PANDA_ENABLED_SOURCES`. The spec says only "run_case_graph.py and its
   tests". **Proposed exact test changes:**
   - `test_run_case.py`: `TRUST` → `agent_plane/tests/fixtures/rules_planner/trust.csv`,
     `SUPPLEMENT` → the committed `data_plane/policy/trust_supplement.csv`;
     `_run` passes `enabled_sources=frozenset({SourceId.CAQH, SourceId.NPPES})`;
     C9 and C10 add `monkeypatch.setenv("PANDA_ENABLED_SOURCES", "caqh,nppes")`.
     `_rule_options()` picks up the new paths. No assertion changes.
   - `test_tracing.py` T17: the same two paths + `enabled_sources=`. T18 is
     unchanged (tracing is checked first, so it still fails with TraceConfigError).
   - The 00b fixtures stay as they are (00b tests use them).
2. **Missing or non-numeric `trust_score`** is not covered by the spec. Proposal:
   `ValueError` naming the field and source (same style as A-P3), never a default.
   No new test unless you want one (it would be A10c).
3. `run_case(enabled_sources=...)` is **required** (no default), like the other
   settings that are refused when missing.
4. One extra wiring test, beyond the spec, in `test_planner.py`: **A14** - `run_case`
   on gold_mini + the planner fixture saves a state whose `search_plan` equals
   `build_search_plan(...)`'s. Otherwise A-W1 has no test. Say if you'd rather skip it.

Unknown `source_system` (A-P2) is checked only on rules matched to a requested
field, as the spec places it.

## Branch

`git switch -c feat/03a-planner origin/main`. The untracked
`docs/specs/03-evidence.md` comes along and is committed in this PR.

## Step 1 - fixture and failing tests (then stop)

- `agent_plane/tests/fixtures/rules_planner/trust.csv`: client format (each line
  wrapped in quotes, BOM-free UTF-8 is fine since the loader uses utf-8-sig),
  exactly the supplement's 22 columns, `matrix_version client-planner-test-v1`;
  rows as the spec lists (degree CAQH/Website/NPPES 0.85/0.60/0.30; first/middle/
  last_name CAQH 0.85, NPPES 0.30; phone_number CAQH 0.85, Google 0.30; org_name
  Website 0.85, Google 0.60; one inactive npi_type NPPES row).
  rule_notes "Made-up client rule".
- `agent_plane/tests/test_planner.py`: A1-A13 (+A14 if approved), states built with
  `rule_versions(FIXTURE_TRUST, SUPPLEMENT_PATH)`. A10 builds its rules list in
  memory (copy of the fixture rows with last_name → 0.60 / a "Fax" row). A13 marked
  `seed` and skipped when the CSVs are absent, like other seed tests. Error tests
  match exact message text.
- Show them failing (ImportError on `eva_planner`). Stop.

## Step 2 - code (then stop)

`agent_plane/graph/eva/eva_planner.py`:
- `PLANNER_VERSION = "planner-v1"`, `SEARCH_INPUT_SOURCES = frozenset({CAQH, NPPES})`,
  `PlannerConfigError(ValueError)`, `RuleVersionMismatch(Exception)`.
- `PlannerSettings` (frozen Pydantic, `enabled_sources: frozenset[SourceId]`) with
  `from_env(environ=os.environ)` implementing A-S1/A-S2.
- `build_search_plan(state, rules, enabled_sources)`: small helpers -
  `_source_for(row)` (via `SourceId.trust_matrix_name`), `_scores_for(field, rules)`
  → `{SourceId: float}` with the A-P3 consistency check, then one loop over
  requested fields collecting task fields / skipped pairs / unplanned; sort tasks
  and skips by (group order IDENTITY, LOCATION; source order CAQH, NPPES, Website,
  Google). Group from `FieldLevel` (PROVIDER → IDENTITY, LOCATION → LOCATION);
  reuse `DATA_GROUP_BY_LEVEL` from skeleton_steps if it is the same mapping, else
  a local one. Reuses `task_id_for`, `get_field`, `Coverage`.
- `make_plan_step(enabled_sources, trust_path, supplement_path) -> Step`: A-T1 using
  `rule_versions` and `load_active_rules` from `data_plane/seed/load_seed.py`, `move_to`.

Wiring:
- `run_case_graph.py`: `run_case(..., enabled_sources)` replaces
  `steps[NodeName.PLAN_EVIDENCE]` with `make_plan_step(...)`; `main()` reads
  `PlannerSettings.from_env()` right after `RunSettings.from_env()` (before anything
  opens) and passes it on.
- `.env.example`: `PANDA_ENABLED_SOURCES=caqh,nppes` + Phase 6 comment.
- Apply the test changes from problem 1.

No `CHECKPOINT_ALLOWED_TYPES` change: `SearchPlan` is already in the state.

## Step 3 - verify and close out (then stop)

- `uv run pytest` (with local Postgres if Docker is up, else note the skips),
  `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy .`.
- Try once on a real NPI: `uv run python -m agent_plane.graph.run_case_graph --npi <NPI>`
  with `PANDA_ENABLED_SOURCES=caqh,nppes`; print only the summary (last 4 digits).
- Tick Part A in the spec; spec notes; `docs/plan.md`: Phase 3 line 1 ticked,
  "Now" points at Part B, Phase 3 heading stays `03-evidence.md`, one session-log
  line. CLAUDE.md "Current phase" line still names 03a-planner.md - update it to
  "03-evidence.md Part B" (tell you, since it is a shared file).
- Stop. Commit/push/PR only when you say so (no gh: compare link + PR body file).
