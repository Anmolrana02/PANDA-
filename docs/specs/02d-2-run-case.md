# Feature spec: 02d-2 - run one case end to end (skeleton steps, run_case, command)

Save as `docs/specs/02d-2-run-case.md`.
Owner: Anmol. Phase in plan.md: 2. Status: draft v1 (2026-12-05).
Second of two specs for the run-case step. Needs 02c (checkpointer,
`common/aio.py`) and 02d-1 (`directory_store`, `report_store`) built first.
Checked against all 1000 real Gold providers and the real 02a/02b code. See
"Checked facts".

## Goal

One command runs one provider's case through all 7 steps and saves a valid
report with all 29 fields, built from the provider's real Gold record, where
the teammate's API can read it. This completes the walking skeleton
(plan.md, Phase 2: "Done when the teammate can read the report from their API").

## Decisions (Anmol, 2026-12-05)

1. The report uses the provider's real Gold values. Every row is
   CANNOT_BE_VERIFIED, with no sources.
2. Reason codes: PENDING_MENTOR fields use NO_SOURCE_RULE. Other fields use
   MISSING_EVIDENCE_VALUE when Gold has a value for that row, and NO_VALUE
   when Gold is empty.
3. `gold_value`: one Gold column is written as its plain value. Several
   columns are written as JSON of the columns, e.g.
   `{"first_name": "Jane", "middle_name": null, "last_name": "Roe"}`.
4. `data_group`: provider fields IDENTITY, location fields LOCATION, from
   one small table in `skeleton_steps.py`. A mentor question is added.
5. The fake plan and collect steps only move the status. There is no search
   plan and no evidence, so no trust weights are invented.
6. Placeholders: route = `"needs_review"`; every row's confidence is
   unscored with action `"needs_review"` (the guide's words; mentor
   question 3 is still open).
7. An office with no address parts shows its location_name, or
   `"Location <practice_location_id>"` if that is empty too.
8. A crash leaves the case resumable, and the error goes to the caller.
9. Started by an async function plus a command.
10. The caller passes the case id; the command makes one if none is given.
    The same id again continues that case.
11. A case that already finished is returned as saved; nothing runs again.
12. The representation comes from the required setting `PANDA_REPRESENTATION`.
13. The fake steps live in `agent_plane/graph/skeleton_steps.py`.
14. The command's case type defaults to TARGETED (`--case-type COVERAGE`
    changes it).

---

## Part A - agent_plane/graph/skeleton_steps.py

### Inputs and outputs

- `build_skeleton_report(gold, state, representation) -> ValidationReport`:
  a pure function (no I/O) that builds the 29-field report.
- `make_skeleton_steps(gold, representation, store) -> dict[NodeName, Step]`:
  the 7 async steps for `build_case_graph` (02b).
- `ReportSaver`: a `Protocol` with `async def save(self, report) -> SaveResult`.
  `report_store.ReportStore` (02d-1) fits it, and so does a fake store in
  tests.
- `DATA_GROUP_BY_LEVEL`: read-only mapping, PROVIDER → IDENTITY,
  LOCATION → LOCATION.

### Report rules (build_skeleton_report)

R1. Envelope:
    - `report_id = report_id_for(state.case_id)` (02d-1);
    - case_id, practitioner_npi (= state.npi) and the three versions are
      copied from the state;
    - `validated_at` is the current UTC time.
R2. One entry per catalog field (29), all with `representation`. Order:
    - provider fields, in catalog order;
    - then `practice_locations`;
    - then the other location fields, in catalog order.
    The contract requires the SET entry before every BY_LOCATION entry, and
    plain catalog order puts `practice_address` first (checked fact 2).
R3. Every entry:
    - `comparison_mode` = the catalog mode;
    - `data_group` from `DATA_GROUP_BY_LEVEL`;
    - `status` CANNOT_BE_VERIFIED;
    - `sources = ()`;
    - `rationale`: `"No source rule yet (waiting for the mentor)."` for
      PENDING_MENTOR fields, and `"Skeleton run: no sources were asked
      yet."` for the rest.
R4. Rows:
    - A provider field has one row, `"<field>:provider"`, valued from its
      Gold columns.
    - A location field has one row per Gold location, in Gold order. Each
      row carries:
      - id `"<field>:<practice_location_id>"`;
      - `location_group_id` and `directory_location_id` = that id;
      - the location's value in each of the field's Gold columns (item i of
        each list);
      - the same `location_context` in every location entry.
R5. `gold_value` (decision 3):
    - None when the field has no Gold columns, or every one is empty. Empty
      means None, `""` or `[]`.
    - One column: the value itself if it is text, otherwise its JSON.
    - Several columns: JSON of `{column: value}` in catalog column order.
R6. Each row:
    - `validation_status` CANNOT_BE_VERIFIED;
    - `reason_code` per decision 2;
    - `comparison_type` ONLY_IN_GOLD when `gold_value` is set, MISSING_VALUE
      when it is None;
    - no evidence value and no recommended value;
    - `confidence = Confidence(scored=False, action="needs_review")`.
R7. `location_context.display_address` is built from address line 1, line 2,
    city, state and zip, in the sample report's format:
    - `"20 BRISTOL RD, Damariscotta ME 04543"`;
    - empty parts are skipped;
    - lines 1 and 2 are joined by a space.
    If all five are empty, use location_name, else
    `"Location <practice_location_id>"` (decision 7). `location_name` and
    `practice_location_id` are filled from Gold (empty name → None).
R8. The function does no I/O and makes no LLM or network calls. The same
    inputs give the same report except `validated_at`.

### Step rules (make_skeleton_steps)

| Step | Does | Returns |
|---|---|---|
| PLAN_EVIDENCE | nothing else | `status` PLANNED |
| COLLECT_EVIDENCE | nothing else | `status` RETRIEVING |
| VALIDATE | `build_skeleton_report(gold, state, representation)` | `status` VALIDATING, `report` |
| SCORE | nothing else (rows are already unscored) | `status` SCORING |
| ROUTE | | `status` ROUTING, `route` "needs_review" |
| WRITE_LEDGER | `await store.save(state.report)`; SAVED and ALREADY_SAVED are both fine | `report_saved` True |
| OUTREACH | | `status` HITL_PENDING |

Every status change uses `move_to` (02a). The steps follow 02b's status table.

### Acceptance tests (agent_plane/tests/test_skeleton_steps.py)

Use the 02d-1 fixture `data_plane/tests/fixtures/gold_mini/gold_.csv`
(read with `get_gold_record`) and a `CaseState` matching its gold_version.

| # | Given | When | Then |
|---|---|---|---|
| A1 | the 2-location provider | build_skeleton_report | valid `ValidationReport`; 29 entries; 0 conflicts; every entry and row CANNOT_BE_VERIFIED; every `sources` empty |
| A2 | same | entry order | provider fields in catalog order, then practice_locations, then the other location fields in catalog order |
| A3 | same | location entries | each has 2 rows, ids `<field>:<location id>` in Gold order; groups and location_context the same across all location entries |
| A4 | same | the 5 PENDING_MENTOR entries | every row NO_SOURCE_RULE; rationale "No source rule yet (waiting for the mentor)." |
| A5 | a fixture field with a value (e.g. phone at location 1) | its row | MISSING_EVIDENCE_VALUE, ONLY_IN_GOLD, gold_value the plain text |
| A6 | a fixture field that is empty in Gold (non-pending) | its row | NO_VALUE, MISSING_VALUE, gold_value None |
| A7 | provider_name | its row | gold_value is JSON with keys first_name, middle_name, last_name, in that order |
| A8 | every row | confidence | scored False, score None, action "needs_review" |
| A9 | a fixture location with all address parts empty, with a name / without a name | display_address | the location_name / "Location <id>" |
| A10 | a fixture location with address parts | display_address | "<line 1>, <city> <state> <zip>" |
| A11 | data groups | entries | provider fields IDENTITY, location fields LOCATION |
| A12 | representation "HPHC" | every entry | representation "HPHC"; `report.finding_keys()` builds without error |
| A13 | the 7 steps + a fake ReportSaver, build_case_graph, InMemorySaver | run with `run_async(graph.ainvoke(...))` | final HITL_PENDING, route "needs_review", report_saved True; the fake store got the report once |
| A14 `seed` | all real Gold providers | build_skeleton_report for each | every one is a valid report |

---

## Part B - agent_plane/graph/run_case_graph.py

### Inputs and outputs

- `CaseRequest`: a frozen Pydantic model with `npi` (`Npi`), `case_id`
  (`NonEmptyStr`) and `case_type` (`CaseType`, default TARGETED).
- `RunSettings.from_env(environ=os.environ)`: a frozen Pydantic model with
  `representation` (`NonEmptyStr`) from `PANDA_REPRESENTATION`. Missing or
  empty: `RunConfigError` naming the setting.
- `async def run_case(request, *, saver, store, representation,
  seed_dir=SEED_DIR, trust_path=TRUST_PATH, supplement_path=SUPPLEMENT_PATH)
  -> CaseState`.
- The command: `uv run python -m agent_plane.graph.run_case_graph --npi <NPI>
  [--case-id <id>] [--case-type TARGETED|COVERAGE]`.

### Rules

C1. `run_case`:
    1. Reads the Gold record with `get_gold_record(request.npi, seed_dir)`.
       An unknown NPI raises `ProviderNotInDirectory` before anything is
       saved.
    2. Compiles `build_case_graph(make_skeleton_steps(gold, representation,
       store))` with `saver`. The thread id is `request.case_id`.
    3. Reads the saved case (`aget_state`). Values `{}` mean a new case
       (checked fact 4).
    4. **Already finished** (saved status is final): returns the saved case,
       turned back into a model with `CaseState.model_validate`. Nothing
       runs (decision 11).
    5. **Started but not finished**: resumes with `ainvoke(None, config)`
       (decision 10), after these checks:
       - the saved NPI must equal `request.npi`, otherwise `ValueError`;
       - the saved gold_version, trust_matrix_version and
         supplement_version must equal the current ones, otherwise
         `PinnedVersionChanged` (see "Open").
    6. **New**: builds the start state:
       - case_id, npi and case_type from the request;
       - `gold_version` from the Gold record;
       - the two rule versions from `rule_versions(trust_path,
         supplement_path)`.
       Then runs it with `ainvoke(start, config)`.
    7. The result is checked with `CaseState.model_validate(...)` (02a rule
       9) and returned.
C2. A crash in any step reaches the caller as the same exception. The case
    stays resumable; `run_case` sets no CANCELLED and catches nothing
    (decision 8).
C3. `run_case` does not open or close the checkpointer or the report store.
    The caller does that, so tests can pass an `InMemorySaver` and a fake
    store.
C4. The command (`main(argv)`):
    - reads `RunSettings.from_env()`;
    - opens `open_checkpointer()` (02c) and `open_report_store()` (02d-1);
    - calls `run_case` inside `run_async` (02c Part A);
    - case id: `--case-id`, or a new `"case-" + 12 random hex characters`
      (see "Open");
    - prints one short summary: case id, NPI as last four digits only
      (`...0004`), status, route, report id, number of entries;
    - exit code 0 on success. On any error it prints one line, "error:
      <exception type>: <message>", and exits with 1. The message never shows
      the full NPI or the database URL (they are not in our error messages,
      02a/02c/02d-1).
C5. Logs and printed text never contain a full NPI, a name, an address or a
    URL with a password (CLAUDE.md).

### Settings files

- `.env.example`: add `PANDA_REPRESENTATION=HPHC`, with a comment
  "directory view name used in reports; see spec.md question 10".

### Acceptance tests (agent_plane/tests/test_run_case.py)

Use gold_mini (02d-1), the 00b rule fixtures
(`data_plane/tests/fixtures/rules_client.csv`, `rules_supplement.csv`) as
trust_path and supplement_path, an `InMemorySaver` built with
`make_serializer()` (02c), and a fake `ReportSaver` that can be told to fail
once. Run async code with `run_async`.

| # | Given | When | Then |
|---|---|---|---|
| C1 | environ without PANDA_REPRESENTATION (and with it empty) | RunSettings.from_env | RunConfigError naming PANDA_REPRESENTATION |
| C2 | a new case id, the 2-location provider | run_case | HITL_PENDING, route "needs_review", report_saved True; report has 29 entries; versions = gold_mini fingerprint + the fixture rule versions |
| C3 | an NPI not in gold_mini | run_case | ProviderNotInDirectory; nothing saved in the saver (aget_state values `{}`) |
| C4 | the store fails once in WRITE_LEDGER | run_case, then run_case again with the same request | 1st call: the store's error reaches the test; saved status ROUTING (ROUTE was the last step that finished); 2nd call: finishes at HITL_PENDING; the store holds exactly one report; VALIDATE did not run again (same validated_at) |
| C5 | a finished case | run_case again with the same request | returns the saved case (equal report); no step runs (the fake store's save count does not change) |
| C6 | a started case, then the same case id with another NPI | run_case | ValueError, nothing runs |
| C7 | a started case, then Gold changed (copy of gold_mini with one value edited, tmp_path) | run_case same request | PinnedVersionChanged |
| C8 | two different case ids, same NPI | run_case both | two separate finished cases, two reports |
| C9 `postgres` | `CHECKPOINT_BACKEND=postgres` with `PANDA_TEST_POSTGRES_URL`; DATABASE_URL = the test database with the shared SQL file applied; PANDA_REPRESENTATION=HPHC; gold_mini as seed folder | `main(["--npi", <fixture NPI>, "--case-id", <random>])` | exit code 0; the printed summary has HITL_PENDING and only the last four NPI digits; the report row is in `validation_reports` and `get(case_id)` returns it |
| C10 | `main` with an unknown NPI (memory backend, fake store) | run | exit code 1; one "error: ProviderNotInDirectory: ..." line; no full NPI in the output |

For C9 and C10, `main` needs a way to take a seed folder and rule files. Add
`--seed-dir`, `--trust-path` and `--supplement-path` options (defaults: the
real ones). These options are for tests and local trials only.

---

## Checked facts (run 2026-12-05)

1. **All 1000 real Gold providers** gave a valid 29-field report with the
   rules above (checked against the real `ValidationReport` contract):
   0 failures. The first provider has 85 rows and 85 finding keys, and the
   report round-trips through JSON.
2. **Order matters:** catalog order puts `practice_address` before
   `practice_locations`. The contract needs the SET entry first, hence
   rule R2.
3. **Gold details:** 127 of 3177 offices have every address part empty
   (rule R7). Address line 2 is empty for every office. Some
   provider-level Gold values are lists (e.g. `primary_specialty`); JSON
   keeps them as they are (rule R5).
4. **Run behaviour** with the real 02a/02b code, an `InMemorySaver` and a
   fake store:
   - `aget_state` for an unknown thread id gives values `{}` and next `()`.
   - The store failed once inside WRITE_LEDGER: the error reached the
     caller.
   - Running again resumed, did not re-run VALIDATE, stored exactly one
     report, and ended at HITL_PENDING with route "needs_review".
   - A third call on the finished case returned the saved case, with an
     equal report.
5. `rule_versions()` on the real files gives
   `client-v2.0-caqh-nppes-web-google-2026-10-21` and
   `panda-supplement-v0.1-2026-12-04`.

## Files

- Changed: `agent_plane/graph/run_case_graph.py` (placeholder today)
- New: `agent_plane/graph/skeleton_steps.py`
- New: `agent_plane/tests/test_skeleton_steps.py`, `agent_plane/tests/test_run_case.py`
- Changed: `.env.example` (PANDA_REPRESENTATION)
- Changed: `docs/spec.md` section 13: add question 10: "Each report entry
  has a data_group. Our catalog and trust rules have none, and the client's
  reports use different groups for the same field (e.g. degree: attestation
  91 times, identity 26 times). How is it chosen? For now we use IDENTITY for
  provider fields and LOCATION for location fields." Also question 11: "Is
  'HPHC' the right representation name for our reports, and are there
  others?"
- Changed: `docs/plan.md` (tick 02d; "Done when" for Phase 2 if the
  teammate reads the report), `README.md` (how to run one case)
- No new dependency.

## Tasks

- [x] Part A: tests A1-A14 failing, then skeleton_steps.py
- [x] Part B: tests C1-C10 failing, then run_case_graph.py
- [x] Try the command on a real NPI with local Postgres
- [x] ruff, ruff format, mypy (strict), pytest all pass
- [x] Docs from the Files list; tick 02d in docs/plan.md, session log line

## Out of scope

- Real planner, evidence, validation, scoring, routing (Phases 3-6).
- Tracing (02e): 02e adds the run name and metadata to `run_case`.
- The case opener and dispatcher (Phase 7), CANCELLED handling.
- The teammate's API code.

## Open (Anmol: say if you want them different)

- **Resume with changed versions is refused** (`PinnedVersionChanged`,
  rule C1.5). A case pins its Gold and rule versions, and an older Gold file
  can't be read back, so finishing the case on new data would break the pin.
  The other option is to resume anyway with the new data.
- Case id made by the command: `"case-"` + 12 random hex characters.
- The test-only options `--seed-dir`, `--trust-path`, `--supplement-path`.

## Notes for the next session

- Built 2026-12-05. Additions the spec didn't name:
  - `main(argv, *, open_saver, open_store)`: keyword-only factories with the
    real defaults, so test C10 runs without Postgres.
  - gold_mini got a third provider (`1000000303`, 2 offices with no address,
    one named) for test A9; the 02d-1 lines are unchanged.
- Tried for real: first Gold NPI, Postgres backend, then the same case id
  again (returned as saved, still one row), then an unknown NPI (one error
  line, exit 1).

- 02e (tracing): `run_case` passes a LangSmith run name `case-<case_id>` and
  metadata (case_id, gold_version, trust_matrix_version, supplement_version)
  in the graph config. Inputs and outputs stay hidden.
- Tell the teammate the report is in `validation_reports` (02d-1 SQL file),
  readable with `ValidationReport.model_validate(row)`.