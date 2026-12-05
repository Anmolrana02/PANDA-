# Day 3 session plan: 02d-1 - read Gold, save reports (`data_plane/stores`) (2026-12-05)

Spec: `docs/specs/02d-1-gold-and-reports.md` (draft v1). Untracked; it gets
committed on the new branch.

## Context

The walking skeleton (02d-2) needs to build a report from a provider's real
Gold row and save it where the teammate's API can read it with plain SQL.
This spec builds those two stores:
- `directory_store.get_gold_record`, with a `gold_version` that is a
  fingerprint of the Gold file;
- `report_store`, a Postgres table `validation_reports` in the portal's
  `panda` database, saved under an id that makes saving twice harmless.

Repo facts checked:
- PR #12 (02c) is merged into `origin/main` (`6bfa4f4`). The local
  `postgres:16` container is up and healthy.
- `directory_store.py` and `report_store.py` are one-line placeholders.
- Reuse:
  - `load_gold`, `SEED_DIR` and `GOLD_FILE` from `data_plane/seed/load_seed.py`.
    `load_gold` returns rows with lists already parsed; list items stay text.
  - `Npi` and `NonEmptyStr` from `common/evidence.py`.
  - `all_fields()`, `FieldLevel` and `.gold_columns` from `common/field_catalog.py`.
  - The read-only mapping pattern: `_read_only` / `field_serializer` around
    `Confidence.factors` in `common/validation_report.py:127-170`.
  - `run_async` from `common/aio.py`.
- From the catalog: 32 catalog Gold columns (all present in
  `gold_columns.txt`). The location columns are the 18 `gold_columns` of
  LOCATION fields, which already include `practice_location_id`.
- `ValidationReport` accepts `total_validations`, `total_conflicts` and
  `conflicts` in its input and checks them against the entries
  (`validation_report.py:414`). So a database row validates straight back
  into a report and the totals are checked too, matching checked fact 3.
- Rename for decision 8: `CHECKPOINT_TEST_POSTGRES_URL` becomes
  `PANDA_TEST_POSTGRES_URL` in `agent_plane/tests/test_checkpointer.py`
  (the variable name and docstring only; no test logic changes), `ci.yml`,
  `pyproject.toml` (the marker text), `README.md` and `docs/specs/02c-checkpointer.md`.
  The spec makes this change, so editing that test file is allowed.

**Approving this plan also accepts:**
- the spec's 3 "Open" defaults: a conflicting report is refused with
  `ReportConflictError`, a Gold row with no locations is refused, and the pool
  is max 5 with a 10 s wait;
- 2 small additions the spec doesn't name (below): a read-only
  `ReportStore.closed` property for test B12, and B11 done with an empty
  schema.

`data_plane/` is shared, and the SQL table is the teammate's. They agree in the
PR review before merge, as with 02c.

## 0. Branch

```
git checkout -b feat/02d-1-gold-and-reports origin/main
```

## Part A - `directory_store.py` (one commit)

1. **Fixture:** `data_plane/tests/fixtures/gold_mini/gold_.csv`.
   - A small one-off Python script (in the scratchpad, not committed) writes
     it in the client's double-wrapped format: an inner CSV line, wrapped
     again as one quoted cell. The 46 columns come in the order of
     `gold_columns.txt`.
   - It holds 2 invented providers: NPI `1000000101` with 2 locations, and
     `1000000202` with 3. Location columns are JSON lists of the same length;
     the other columns are plain text or `null`.
   - It is checked by loading it with `load_gold` before the tests are written.
2. **Tests first:** `data_plane/tests/test_directory_store.py`, tests A1-A13.
   - A2 copies the file into `tmp_path` and changes one character.
   - A7-A12 build a `GoldRecord` from the loaded mini row with one thing
     broken.
   - A13 gets marks `seed` + `skipif` (gold_.csv absent), in the same pattern
     as `test_load_seed.py:30`. It reads only the first NPI and asserts
     counts, never printing values.
   - Show that they fail (ImportError).
3. **Code:**
   - `gold_fingerprint(path)` returns `"gold-sha256-" + sha256(bytes).hexdigest()[:12]`.
   - `GoldRecord`, frozen, `extra="forbid"`:
     - `npi: Npi`, `gold_version: NonEmptyStr`.
     - `values: Mapping[str, Any]`, frozen by a `field_validator` with
       `MappingProxyType` and written out by a `field_serializer` as a dict.
     - A `model_validator` checks, in order: the npi matches; no catalog
       column is missing (the error names the columns); location columns are
       lists of the same length; locations are non-empty, with no empty and
       no repeated ids.
     - The `location_ids` property returns a tuple.
     - The required columns and location columns are worked out once from
       the catalog, as module-level `frozenset` constants (not mutable state).
   - `class ProviderNotInDirectory(LookupError)`.
   - `get_gold_record(npi, seed_dir=SEED_DIR)`:
     - checks `^\d{10}$` first and raises `ValueError` without echoing the
       value;
     - then `load_gold`, a linear search, and `gold_fingerprint(seed_dir / GOLD_FILE)`;
     - when the NPI is missing, raises
       `ProviderNotInDirectory(f"provider ...{npi[-4:]} is not in the directory")`.
4. Run ruff, mypy and pytest. Commit:
   `feat(data_plane): get_gold_record with a Gold file fingerprint (spec 02d-1 part A)`.

## Part B - `report_store.py` and the shared SQL (one commit)

1. **SQL:** `data_plane/stores/sql/validation_reports.sql`, exactly as in the
   spec, with a header comment saying the teammate's first Alembic migration
   runs this file.
2. **Rename** `CHECKPOINT_TEST_POSTGRES_URL` to `PANDA_TEST_POSTGRES_URL` in
   the 5 places listed above.
3. **Tests first:** `data_plane/tests/test_report_store.py`, tests B1-B12.
   - Helpers:
     - `_report(case_id)` takes `sample_report.json` with a new `case_id`
       and `report_id = report_id_for(case_id)`, and `case_id=f"case-{uuid4().hex}"`.
     - `_ensure_table()` runs the SQL file on `PANDA_TEST_POSTGRES_URL`
       through a psycopg `AsyncConnection` with autocommit.
     - `_count(case_id)` does a plain `SELECT count(*)`.
   - `needs_postgres` is the same mark-plus-skipif decorator as in
     `test_checkpointer.py`.
   - B4 needs no database, like the spec says (it isn't marked `postgres`).
     It builds `ReportStore(pool)` on a pool that was never opened
     (`AsyncConnectionPool(dummy_url, open=False)`). `save` must raise
     `ValueError` before touching the pool, so nothing can be written.
   - B9 saves a report, then a copy with a different `validated_at`.
     `ReportConflictError` is raised, and `get` still returns the first one.
   - B10 runs plain SQL: `validations->0->>'field'` equals
     `report.validations[0].field`, and `jsonb_array_length(validations)`
     equals the number of entries.
   - **B11 (needs a database without the table):** in the test database,
     `CREATE SCHEMA empty_<hex>`. Then open the store with the URL plus
     `?options=-csearch_path%3Dempty_<hex>`, and expect `UndefinedTable`
     from `save`. The schema is dropped in a `finally`. This keeps everything
     on one test database, so nothing extra is needed in CI.
   - B12: the body raises a sentinel error, and afterwards `store.closed is True`.
   - Show that they fail (ImportError).
4. **Code:**
   - `ReportStoreConfigError(ValueError)`.
   - `ReportStoreSettings`, frozen, `extra="forbid"`,
     `hide_input_in_errors=True`, with `database_url: SecretStr`.
     `from_env` raises "set DATABASE_URL" and never formats the URL.
   - `report_id_for(case_id)`.
   - `SaveResult(StrEnum)`: SAVED, ALREADY_SAVED.
   - `ReportConflictError(Exception)`. Its message names the case only.
   - `class ReportStore`:
     - `save(report)`:
       - checks the id, then runs `INSERT ... ON CONFLICT (report_id) DO NOTHING RETURNING report_id`,
         with `Jsonb(...)` from `psycopg.types.json` for `validations` and
         `conflicts`;
       - if a row came back, returns SAVED;
       - otherwise reads the stored row and turns it into a report. If it
         equals `report`, returns ALREADY_SAVED; if not, raises
         `ReportConflictError`.
     - `get(case_id)`: `SELECT` the columns without `saved_at`, then
       `ValidationReport.model_validate(row)`, or None.
     - The `closed` property returns `pool.closed`.
   - `open_report_store(settings=None)`, an `@asynccontextmanager`:
     `AsyncConnectionPool(min_size=1, max_size=5, kwargs={autocommit, dict_row}, open=False)`,
     then `try: await pool.open(wait=True, timeout=10); yield ReportStore(pool)`,
     then `finally: await pool.close()`. It does not create the table.
5. **Docs:**
   - `README.md`: one line about the SQL file and the teammate's migration,
     plus the renamed test setting.
   - `docs/architecture.md` tree: the `stores/sql/validation_reports.sql` line.
   - `docs/plan.md`: there is no 02d-1 line today. The Phase 2 run-case line
     gets two sub-items, 02d-1 (ticked) and 02d-2. Plus a session-log line.
   - Tick the spec tasks, apart from teammate agreement.
6. **Run the checks:**
   - `uv run pytest` (the postgres tests are skipped);
   - then `PANDA_TEST_POSTGRES_URL=postgresql://panda:panda@localhost:5432/panda_checkpoints uv run pytest`
     (all of them, including 02c's after the rename);
   - ruff, ruff format, mypy.
   - Commit:
     `feat(data_plane): report store on Postgres, shared validation_reports table (spec 02d-1 part B)`.

## Risks (if one happens: stop and report, never change a test)
- psycopg type hints for `Jsonb` and dict rows under mypy strict: I'd add
  small casts with comments if needed.
- `validated_at` round trip: Postgres keeps microseconds and gives a UTC
  datetime back, so the report should compare equal (checked fact 3).

## Stop
Commits are per part. Push and the PR come only when you say so. The PR body
will ask the teammate to agree to `validation_reports.sql` and the
`data_plane/` stores.

## Files
- New: `data_plane/tests/fixtures/gold_mini/gold_.csv`,
  `data_plane/tests/test_directory_store.py`,
  `data_plane/tests/test_report_store.py`,
  `data_plane/stores/sql/validation_reports.sql`,
  `docs/plan/2026-12-05-day3-gold-and-reports.md`
- Changed: `data_plane/stores/directory_store.py`, `data_plane/stores/report_store.py`,
  `agent_plane/tests/test_checkpointer.py` (rename only), `.github/workflows/ci.yml`,
  `pyproject.toml`, `README.md`, `docs/architecture.md`, `docs/plan.md`,
  `docs/specs/02c-checkpointer.md`, `docs/specs/02d-1-gold-and-reports.md`
