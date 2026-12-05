# Day 3 session plan: 02d-2 - run one case end to end (2026-12-05)

Spec: `docs/specs/02d-2-run-case.md` (draft v1). Untracked; it gets
committed on the new branch.

## Context

This finishes the walking skeleton. One command runs one provider's case
through the 7 graph steps and saves a valid 29-field report, built from that
provider's real Gold row, in the `validation_reports` table the teammate's
API reads. Every row is CANNOT_BE_VERIFIED because no sources are asked yet.
The fake steps go in `skeleton_steps.py`. `run_case` plus the command go in
`run_case_graph.py`.

Repo facts checked:
- PR #13 (02d-1) is merged into `origin/main` (`bf8d94a`). The local Postgres
  container is up.
- **Reuse:**
  - from 02a and 02b: `CaseState`, `move_to`, `NodeName`, `build_case_graph`,
    `Step`;
  - from 02c: `open_checkpointer`, `make_serializer`, `run_async`;
  - from 02d-1: `get_gold_record`, `GoldRecord`, `ProviderNotInDirectory`,
    `open_report_store`, `report_id_for`, `SaveResult`;
  - from `load_seed.py`: `rule_versions(trust_path, supplement_path)`,
    `SEED_DIR`, `TRUST_PATH`, `SUPPLEMENT_PATH`;
  - from `common/states.py`: `is_final`;
  - from `common/validation_report.py`: `ValidationReport`,
    `ValidationEntry`, `ValidationRow`, `LocationContext`, `Confidence`,
    `ReasonCode`, `ComparisonType`, `ValidationStatus`;
  - `DataGroup.IDENTITY` / `LOCATION` from `common/evidence.py`;
  - `PROVIDER_SCOPE` from `common/finding_key.py`.
- **Contract points that shape the code:**
  - A ONE_TO_ONE row must be `"<field>:provider"` with no location fields.
  - Location rows (BY_LOCATION and SET alike) need `location_group_id`, the
    id `"<field>:<group>"` and `directory_location_id == group`.
  - CANNOT_BE_VERIFIED allows NO_VALUE, MISSING_EVIDENCE_VALUE and
    NO_SOURCE_RULE, and no `recommended_value`.
  - With empty `sources`, every row must be CANNOT_BE_VERIFIED (rule 21).
  - `accreditation_status` is PENDING_MENTOR but has a Gold column. Its row
    gets NO_SOURCE_RULE, and its comparison type follows R6 (ONLY_IN_GOLD
    when Gold has a value).
- **Fixture:**
  - The empty non-pending fields test A6 needs already exist in `gold_mini`
    (`suffix`, `weekend_hours`, `remote_service_type` are all null).
  - Test A9 needs offices with every address part empty. `gold_mini` has
    none, so it gets one **added** provider, `1000000303`, with 2 offices:
    no address but a name, and no address and no name. The 2 existing
    providers stay byte-for-byte the same, so no 02d-1 test changes.

**Approving this plan also accepts:**
- the spec's "Open" defaults: resuming with changed versions is refused with
  `PinnedVersionChanged`, a new case id is `case-` plus 12 hex characters,
  and the test-only options `--seed-dir`, `--trust-path`, `--supplement-path`;
- **one small addition:** `main(argv, *, open_saver=open_checkpointer, open_store=open_report_store)`,
  keyword-only factories with real defaults. Test C10 ("memory backend, fake
  store") can't run without Postgres otherwise, because `main` opens the
  report store before `run_case` reads Gold.

## 0. Branch

```
git checkout -b feat/02d-2-run-case origin/main
```

## Part A - `skeleton_steps.py` (one commit)

1. **Fixture:** extend the 02d-1 generator (scratchpad script, not committed)
   with provider 3, regenerate `gold_mini/gold_.csv`, and check the first 3
   lines are unchanged (git diff shows one added line).
2. **Tests first:** `agent_plane/tests/test_skeleton_steps.py`, tests A1-A14.
   - Helpers: `_gold(npi)` calls `get_gold_record(npi, seed_dir=GOLD_MINI)`.
     `_state(gold)` builds a `CaseState` with `gold_version=gold.gold_version`
     and fixed rule versions.
   - A5 checks `phone:<first id>`: MISSING_EVIDENCE_VALUE, ONLY_IN_GOLD, and
     `gold_value ==` the fixture phone text.
   - A6 checks `provider_suffix:provider`: NO_VALUE, MISSING_VALUE, None.
   - A7 checks that `json.loads(gold_value)` keys are
     `["first_name", "middle_name", "last_name"]`.
   - A9 is provider 3: one office shows its name, the other `"Location <id>"`.
   - A10 is provider 1, office 1: `"<line1>, <city> <state> <zip>"`.
   - A13 runs the 7 steps on a fake `ReportSaver` (records each save) with
     `InMemorySaver(serde=make_serializer())`, through
     `run_async(graph.ainvoke(...))`.
   - A14 gets marks `seed` + `skipif`. It loads the real Gold once and builds
     a `GoldRecord` per row with one fingerprint, then checks each report
     validates. It asserts only counts and never prints values.
   - Show that they fail (ImportError).
3. **Code:** `agent_plane/graph/skeleton_steps.py`.
   - Constants:
     - `DATA_GROUP_BY_LEVEL`, a `MappingProxyType`;
     - `ROUTE_PLACEHOLDER = "needs_review"`;
     - the two rationale texts.
   - `ReportSaver(Protocol)`.
   - Small pure helpers:
     - `_ordered_fields()` (rule R2);
     - `_is_empty(v)`;
     - `_gold_value(columns, values)` (rule R5):
       `json.dumps(..., ensure_ascii=False)` for non-text and for several
       columns;
     - `_display_address(gold, i)` (rule R7);
     - `_location_context(gold, i)`;
     - `_row(field_spec, row_id, gold_value, location fields)` (rule R6);
     - `_entry(...)` (rule R3).
   - `build_skeleton_report(gold, state, representation)`. Location rows use
     item i of each list column.
   - `make_skeleton_steps(gold, representation, store) -> dict[NodeName, Step]`:
     7 closures following the spec's step table, each using `move_to`.
     WRITE_LEDGER accepts SAVED and ALREADY_SAVED.
   - No I/O except `store.save` inside WRITE_LEDGER.
4. Run ruff, mypy and pytest. Commit:
   `feat(agent_plane): skeleton steps build a 29-field report from Gold (spec 02d-2 part A)`.

## Part B - `run_case_graph.py` (one commit)

1. **Tests first:** `agent_plane/tests/test_run_case.py`, tests C1-C10.
   - The fake store has `saves: list`, `fail_next: bool` and `reports: dict`.
     It returns ALREADY_SAVED for the same report id.
   - Inputs: gold_mini, `data_plane/tests/fixtures/rules_client.csv` and
     `rules_supplement.csv`, and `InMemorySaver(serde=make_serializer())`.
   - C4 checks that VALIDATE didn't run again by comparing the report's
     `validated_at` from the saved ROUTING checkpoint with the final one.
   - C7 copies gold_mini to `tmp_path` with one value edited.
   - C9 (`postgres`) uses `monkeypatch.setenv` for `CHECKPOINT_BACKEND`,
     `CHECKPOINT_POSTGRES_URL`, `DATABASE_URL` (all `PANDA_TEST_POSTGRES_URL`)
     and `PANDA_REPRESENTATION=HPHC`. It runs the shared SQL first, calls
     `main([...,"--seed-dir", gold_mini, rule fixtures])`, uses `capsys`,
     and then reads the row with `open_report_store().get`.
   - C10 calls `main` with `open_saver` = a memory checkpointer context and
     `open_store` = a fake store context, plus an unknown NPI. It expects
     exit code 1, one `error: ProviderNotInDirectory:` line, and no full NPI.
   - Show that they fail (ImportError).
2. **Code:** `agent_plane/graph/run_case_graph.py`.
   - `CaseRequest`, `RunSettings` / `RunConfigError`, and
     `PinnedVersionChanged(Exception)`, whose message names the changed
     version keys, not the values.
   - `run_case(...)` follows C1 steps 1-7:
     - read Gold;
     - compile with `saver`, with config `{"configurable": {"thread_id": case_id}}`;
     - `aget_state`. If the values are empty, it's a new case. Otherwise it
       does `CaseState.model_validate(values)`:
       - finished (`is_final`): return it;
       - else check the NPI (`ValueError`) and the 3 versions
         (`PinnedVersionChanged`), then `ainvoke(None)`;
     - new: start state, then `ainvoke(start)`;
     - return `CaseState.model_validate(result)`.
     - It catches nothing.
   - `_summary(state) -> str` shows the case id, `...` plus the last 4 NPI
     digits, status, route, report id and entry count.
   - `main(argv=None, *, open_saver=..., open_store=...) -> int`:
     - argparse with `--npi` (required), `--case-id`, `--case-type`
       (choices from `CaseType`, default TARGETED), `--seed-dir`,
       `--trust-path` and `--supplement-path`;
     - `RunSettings.from_env()`;
     - an inner async function opens both factories and calls `run_case`;
     - `run_async`, then print the summary and return 0;
     - `except Exception as exc`: print `error: {type}: {msg}` to stderr and
       return 1;
     - `if __name__ == "__main__": raise SystemExit(main())`.
   - The NPI argument is never echoed.
3. **Docs:**
   - `.env.example`: `PANDA_REPRESENTATION=HPHC` with the comment.
   - `docs/spec.md` section 13: questions 10 (data_group) and 11 (HPHC).
     Question 10 mentions `docs/plan.md`'s mentor list if there is one.
   - `README.md`: "Run one case", with the env vars and the command.
   - `docs/plan.md`: tick 02d-2 and the `run_case_graph.py` line, plus a
     session-log line (trim to the last 10). "Done when: teammate can read
     the report" stays unticked until they confirm.
   - Tick the spec tasks.
4. **Try it for real:**
   - apply the SQL to database `panda`
     (`docker compose exec -T postgres psql -U panda -d panda < .../validation_reports.sql`);
   - take the first real NPI from Gold into a shell variable, without
     printing it;
   - run the command with `CHECKPOINT_BACKEND=postgres`,
     `CHECKPOINT_POSTGRES_URL=.../panda_checkpoints`,
     `DATABASE_URL=.../panda` and `PANDA_REPRESENTATION=HPHC`;
   - show the summary (last 4 digits only), then run it again with the same
     `--case-id` to show "already finished";
   - check with plain SQL: the count of rows and `jsonb_array_length` for
     that case.
5. **Checks and commit:**
   - pytest without and with `PANDA_TEST_POSTGRES_URL`, ruff, ruff format,
     mypy;
   - commit:
     `feat(agent_plane): run_case and the run-one-case command (spec 02d-2 part B)`.

## Risks (if one happens: stop and report, never change a test)
- Real Gold list items may be nested lists or dicts. `json.dumps` handles
  those, and checked fact 1 says all 1000 build, but A14 proves it.
- Postgres returns `status` as plain text (02c B14). `model_validate` before
  `is_final` takes care of that.

## Stop
Commits are per part. Push and the PR come only when you say so.

## Files
- New: `agent_plane/graph/skeleton_steps.py`,
  `agent_plane/tests/test_skeleton_steps.py`, `agent_plane/tests/test_run_case.py`,
  `docs/plan/2026-12-05-day3-run-case.md`
- Changed: `agent_plane/graph/run_case_graph.py`,
  `data_plane/tests/fixtures/gold_mini/gold_.csv` (1 provider added),
  `.env.example`, `docs/spec.md`, `README.md`, `docs/plan.md`,
  `docs/specs/02d-2-run-case.md`
