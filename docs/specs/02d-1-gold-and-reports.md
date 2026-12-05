# Feature spec: 02d-1 - read Gold, save reports (data_plane/stores)

Save as `docs/specs/02d-1-gold-and-reports.md`.
Owner: Anmol. `data_plane/` is shared, and the table is the teammate's (their
Alembic migration owns it), so **the teammate must agree** to the table in
Part B. Phase in plan.md: 2. Status: draft v1 (2026-12-05).
First of two specs for the run-case step. 02d-2 (skeleton steps, run_case,
the command) uses what this spec builds.
Checked against the real `gold_.csv` (1000 providers) and a real Postgres 16.
See "Checked facts".

## Goal

The agent can read one provider's published (Gold) record, with a version
that changes whenever the Gold file changes. It can also save a validation
report where the teammate's API can read it with plain SQL. After this, the
skeleton steps (02d-2) can build a report from real Gold values and save it.

## Decisions (Anmol, 2026-12-05)

1. The skeleton report is built from the provider's real Gold row (02d-2).
2. `gold_version` is a fingerprint of the Gold file's contents.
3. Reports are saved in a Postgres table `validation_reports` in the
   portal's `panda` database. The teammate's Alembic migration owns the table.
4. Until that migration exists, the table is defined in one shared SQL file.
   Our tests run it; the teammate's first migration runs the same file.
5. A report is saved under an id made from the case id, so saving twice never
   makes a duplicate.
6. `directory_store` hands back a Pydantic `GoldRecord`: npi, gold_version
   and the row's values, checked on load.
7. The connection setting is the existing `DATABASE_URL`.
8. All Postgres tests use one setting, `PANDA_TEST_POSTGRES_URL` (renamed from
   02c's `CHECKPOINT_TEST_POSTGRES_URL`; spec 02c is updated to match).

---

## Part A - data_plane/stores/directory_store.py (read Gold)

### Inputs and outputs

- Input: an NPI, and the seed folder (default `SEED_DIR` from
  `load_seed.py`, holding `gold_.csv`).
- Output: `get_gold_record(npi, seed_dir=SEED_DIR) -> GoldRecord`, and
  `gold_fingerprint(path) -> str`.

### Rules

A1. `gold_fingerprint(path)` returns `"gold-sha256-"` + the first 12 hex
    characters of the SHA-256 of the file's bytes. The same bytes always give
    the same value; one changed byte gives a different value. A missing file
    raises `FileNotFoundError`.
A2. `GoldRecord` is a frozen Pydantic model (`extra="forbid"`):
    - `npi`: `Npi` (from `common/evidence.py`);
    - `gold_version`: `NonEmptyStr`;
    - `values`: a read-only mapping of Gold column name to value, kept exactly
      as `load_gold` returns it. Use `MappingProxyType` plus a
      `field_serializer`, like `Confidence.factors` in `common/`.
    It refuses, naming the problem:
    - `values["npi"]` different from `npi`;
    - a Gold column named in the field catalog (`gold_columns` of any field,
      plus `practice_location_id`) missing from `values`;
    - location columns (the `gold_columns` of every LOCATION-level field,
      plus `practice_location_id`) that are not lists, or lists of different
      lengths;
    - no locations at all, an empty location id, or a repeated location id.
A3. `GoldRecord.location_ids` (a property) returns the
    `practice_location_id` list as a tuple, in Gold order.
A4. `get_gold_record(npi, seed_dir)`:
    - checks the NPI format first (10 digits) and raises `ValueError` before
      reading any file;
    - reads Gold with `load_gold(seed_dir)` on every call (no cache: no
      hidden global state, CLAUDE.md);
    - takes `gold_version` from `gold_fingerprint(seed_dir / GOLD_FILE)`;
    - raises `ProviderNotInDirectory` (a `LookupError`) when the NPI is not
      in Gold. Its message shows only the last four digits of the NPI.
A5. Read-only: nothing in this file writes anything. The trust-rule reading
    mentioned in the file's docstring is not part of this spec.

### Acceptance tests (data_plane/tests/test_directory_store.py)

Use a new made-up Gold file, `data_plane/tests/fixtures/gold_mini/gold_.csv`.
It is in the client format (every line wrapped in extra quotes, so
`load_gold` reads it), has all 46 Gold columns (same order as
`common/tests/fixtures/gold_columns.txt`), and holds 2 invented providers:
one with 2 locations, one with 3. No real data. The existing
`sample_gold.csv` has only 5 columns, so it is not used here.

| # | Given | When | Then |
|---|---|---|---|
| A1 | gold_mini | gold_fingerprint twice | same value, starts with "gold-sha256-", 12 hex characters after it |
| A2 | a copy of gold_mini with one character changed (tmp_path) | gold_fingerprint | different value |
| A3 | a missing file | gold_fingerprint | FileNotFoundError |
| A4 | gold_mini, the 2-location provider's NPI | get_gold_record | GoldRecord with that NPI, gold_version = gold_fingerprint of the file, location_ids has 2 ids in file order |
| A5 | an NPI not in gold_mini | get_gold_record | ProviderNotInDirectory; the message has the last four digits only |
| A6 | npi "12345" | get_gold_record with a seed_dir that does not exist | ValueError (format checked before reading) |
| A7 | a GoldRecord built by hand whose values["npi"] differs | create | refused |
| A8 | values missing `phone_number` | create | refused, names phone_number |
| A9 | `phone_number` list one item shorter than `practice_location_id` | create | refused |
| A10 | a repeated location id, or an empty location list | create | refused |
| A11 | a GoldRecord | assign to `values["npi"]` | TypeError (read-only) |
| A12 | a GoldRecord | `model_dump_json`, then `model_validate_json` | equal to the original |
| A13 `seed` | the real gold_.csv | get_gold_record for the first NPI in the file | loads; 2 or more locations (real data: 2-7) |

---

## Part B - data_plane/stores/report_store.py (save and read reports)

### The table (shared: teammate must agree)

`data_plane/stores/sql/validation_reports.sql`. Columns follow the guide's
"row-level envelope" (section 5.1) plus our three pinned versions:

```sql
CREATE TABLE IF NOT EXISTS validation_reports (
    report_id            text PRIMARY KEY,
    case_id              text NOT NULL UNIQUE,
    practitioner_npi     char(10) NOT NULL,
    gold_version         text NOT NULL,
    trust_matrix_version text NOT NULL,
    supplement_version   text NOT NULL,
    total_validations    integer NOT NULL,
    total_conflicts      integer NOT NULL,
    validations          jsonb NOT NULL,   -- the schema-7 entries, as ValidationReport writes them
    conflicts            jsonb NOT NULL,
    validated_at         timestamptz NOT NULL,
    saved_at             timestamptz NOT NULL DEFAULT now()
);
```

The teammate's API reads it with SQL and can turn a row back into a
`ValidationReport` with `ValidationReport.model_validate(row)` (checked fact 3).

### Settings

`ReportStoreSettings` is a frozen Pydantic model with
`ReportStoreSettings.from_env(environ=os.environ)`:

| Setting | Field | Rule |
|---|---|---|
| `DATABASE_URL` | database_url: `SecretStr` | required; never shown in `repr`, logs or errors |

### Rules

B1. `from_env` raises `ReportStoreConfigError` (a `ValueError`) when
    `DATABASE_URL` is missing or empty, naming the setting. No error, `repr`
    or `str` contains the URL or its password.
B2. `report_id_for(case_id)` returns `"report-" + case_id`. Empty case id:
    `ValueError`.
B3. `open_report_store(settings=None)` is an async context manager (settings
    None: `from_env()`). It opens an `AsyncConnectionPool` (psycopg_pool,
    `min_size=1`, `max_size=5`, `autocommit=True`, `row_factory=dict_row`),
    waits at most 10 seconds for it to open, yields a `ReportStore`, and
    closes the pool on exit, also when the body raised.
B4. It does **not** create the table (the teammate's migration owns it). A
    missing table shows up as psycopg's `UndefinedTable` error, unchanged.
B5. `await store.save(report) -> SaveResult`:
    - refuses (`ValueError`) a report whose `report_id` is not
      `report_id_for(report.case_id)`;
    - inserts one row from `report.model_dump(mode="json")`, with
      `validations` and `conflicts` as JSONB, `ON CONFLICT (report_id) DO
      NOTHING`;
    - returns `SaveResult.SAVED` when the row was inserted, and
      `SaveResult.ALREADY_SAVED` when the same report was already there;
    - if a row with that report_id exists but holds a **different** report,
      raises `ReportConflictError` and changes nothing (see "Open").
    `SaveResult` is a StrEnum: SAVED, ALREADY_SAVED.
B6. `await store.get(case_id) -> ValidationReport | None`: reads the row by
    case id and returns it as a `ValidationReport` (full contract checks run).
    None when there is no row.
B7. Nothing here logs report contents, full NPIs or the URL. It imports only
    `common/`, the standard library, Pydantic, psycopg and psycopg_pool.

### Acceptance tests (data_plane/tests/test_report_store.py)

Tests marked `postgres` use `PANDA_TEST_POSTGRES_URL`. Not set: skipped. Set
but unreachable: they fail. Each test runs the shared SQL file on the test
database first (it is safe to repeat) and uses its own random case id. Run
async code with `run_async` from `common/aio.py` (spec 02c Part A). Reports
are made from `common/tests/fixtures/sample_report.json`, given a new
case id / report id where needed.

| # | Given | When | Then |
|---|---|---|---|
| B1 | environ without DATABASE_URL (and with it empty) | from_env | ReportStoreConfigError naming DATABASE_URL |
| B2 | DATABASE_URL with password "S3cretPW" | from_env, then repr / str | "S3cretPW" appears in neither |
| B3 | case id "case-7" | report_id_for | "report-case-7"; "" raises ValueError |
| B4 | a report whose report_id is not report-<case_id> | save | ValueError, nothing written |
| B5 `postgres` | a new report | save | SAVED; one row; total_validations and total_conflicts match the report |
| B6 `postgres` | the same report again | save | ALREADY_SAVED; still one row |
| B7 `postgres` | a saved report | get(case_id) | equal to the original `ValidationReport` |
| B8 `postgres` | a case id with no report | get | None |
| B9 `postgres` | a saved report, then a different report with the same case id (another validated_at) | save | ReportConflictError; the stored row is unchanged |
| B10 `postgres` | a saved report | plain SQL: `validations->0->>'field'` and `jsonb_array_length(validations)` | the first entry's field name and the entry count (what the teammate's API can do) |
| B11 `postgres` | a database without the table | open_report_store, then save | psycopg `UndefinedTable` reaches the test |
| B12 `postgres` | the body of `async with open_report_store()` raises | after the block | the pool is closed |

---

## Checked facts (run 2026-12-05)

1. **Real Gold** (`gold_.csv`, read with `load_gold`): 1000 providers; every
   NPI is unique text of exactly 10 digits; every location column is a list,
   and within each provider all location lists have the same length; 2-7
   locations per provider (514 have 2); no repeated location id within a
   provider. `lob_source` is "commercial" for all 1000 (nothing says "HPHC";
   the representation comes from a setting in 02d-2).
2. **Saving twice:** with the SQL above on Postgres 16, inserting the sample
   report twice with `ON CONFLICT (report_id) DO NOTHING` gave row counts 1,
   then 0. Running the `CREATE TABLE IF NOT EXISTS` file twice was fine.
3. **Round trip:** reading the row back and passing the envelope columns
   plus `validations` and `conflicts` to `ValidationReport.model_validate`
   gave a report equal to the original. `practitioner_npi` came back as the
   text "1000000004" (`char(10)` keeps the leading zeros).
4. **Plain SQL works on the JSON:** `validations->0->>'field'` returned
   "degree" and `jsonb_array_length(validations)` returned 4 for the sample
   report.

## Files

- Changed: `data_plane/stores/directory_store.py`, `data_plane/stores/report_store.py`
  (both one-line placeholders today)
- New: `data_plane/stores/sql/validation_reports.sql` (shared with the teammate)
- New: `data_plane/tests/fixtures/gold_mini/gold_.csv`,
  `data_plane/tests/test_directory_store.py`, `data_plane/tests/test_report_store.py`
- No new dependency (psycopg and psycopg_pool come with 02c).
- Changed: `docs/plan.md` (tick 02d-1, session log line), `README.md` (one line:
  the table's SQL file, and that the teammate's migration runs it)

## Tasks

- [x] Part A: tests A1-A13 failing, then directory_store.py
- [x] Part B: SQL file, tests B1-B12 failing, then report_store.py
- [ ] Part B: teammate agrees to the table
- [x] Run the `postgres` tests against local Postgres
- [x] ruff, ruff format, mypy (strict), pytest all pass
- [x] Tick 02d-1 in docs/plan.md, session log line

## Out of scope

- Building the skeleton report, the skeleton steps, run_case, the command,
  `PANDA_REPRESENTATION` (02d-2).
- Reading the trust rules through `directory_store` (Phase 3).
- The teammate's Alembic migration and API code.
- Databricks (decision 001 is still open; this is the local/demo store).

## Open (Anmol: say if you want them different)

- **Same id, different report:** `save` refuses with `ReportConflictError`
  (rule B5), and nothing is overwritten. It's a safety choice: a resumed case
  reuses the report from its saved state, so the content should always be
  the same; a difference means a bug. The other option is to overwrite.
- **A Gold row with no locations** is refused (rule A2). The real data always
  has 2-7.
- Report store pool: max 5 connections, wait at most 10 seconds (fixed, like
  02c).

## Notes for the next session

- Built 2026-12-05. Additions the spec didn't name: `ReportStore.closed`
  (read-only, for test B12); B11 opens the store with
  `options=-csearch_path=<empty schema>` so a missing table can be shown on the
  one test database.

- 02d-2: the skeleton steps read `get_gold_record`, build a 29-field report
  (real Gold values, every row CANNOT_BE_VERIFIED, pending fields
  NO_SOURCE_RULE), and save it in WRITE_LEDGER with `store.save`.
- Anmol's decisions already made for 02d-2 (2026-12-05):
  - On a crash, the case is left resumable (status stays at the last finished
    step) and the error is re-raised to the caller.
  - Started by an async function plus a command:
    `uv run python -m agent_plane.graph.run_case_graph --npi <NPI>`.
  - The caller passes the case id; the command makes one if none is given.
    Passing the same id again resumes that case.
  - Calling run_case for a case that already finished returns the saved
    result; nothing runs again.
  - The representation comes from a required setting, `PANDA_REPRESENTATION`
    (value HPHC in `.env.example`); never typed into code.
  - The 7 fake steps live in `agent_plane/graph/skeleton_steps.py`.