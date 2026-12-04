# Feature spec: 00b - trust supplement loader

Save as `docs/specs/00b-trust-supplement-loader.md`.
Owner: Anmol. Phase in plan.md: 1b. Status: draft.
Why: decision 002 (`docs/decisions/002-own-rules-for-uncovered-fields.md`).

## Goal

Load our own source rules (`data_plane/policy/trust_supplement.csv`) next to
the client's trust matrix, and give the planner ONE list of active rules,
where a client rule always beats one of ours.

## Inputs and outputs

- Input: `data_plane/seed/trust.csv` (client, gitignored, every line wrapped in
  extra quotes) and `data_plane/policy/trust_supplement.csv` (ours, committed,
  a normal CSV with NO extra quotes, same 22 columns).
- Output:
  - `load_trust_supplement()` -> the supplement rows, same row shape as
    `load_trust_matrix()` already returns.
  - `load_active_rules()` -> active rules from both files, merged. Each rule
    keeps its own `matrix_version`, so you can always tell where it came from.
  - `rule_versions()` -> `{"trust_matrix_version": "client-v2.0-...",
    "supplement_version": "panda-supplement-v0.1-2026-12-04"}`.

## Rules

1. The "unwrap the extra quotes" step runs only when a line is wrapped. The
   supplement is not wrapped and must load as-is.
2. Both files must have exactly the same column names. If not, raise an
   error that names the missing or extra columns.
3. Each file has exactly one `matrix_version`. Two versions in one file is an
   error.
4. Only rows with `is_active` = "true" are returned by `load_active_rules()`.
   Case and surrounding spaces are ignored, but the value must be "true" or
   "false". Anything else (e.g. "yes", "ture", empty) is an error that names
   the file, the line number and the bad value.
5. A rule is identified by (`canonical_field_name`, `source_system`). If the
   same pair is active in both files, the CLIENT row wins and the supplement
   row is dropped.
6. A field that has at least one active client row takes no supplement rows at
   all (the client owns that field). Exception: a field whose client rows are
   all inactive (today: `npi_type`) may use supplement rows.
7. Every supplement row's `rule_notes` starts with "PANDA team rule". Anything
   else is an error, so a client row never sneaks into our file.
8. The loader only reads. It never writes either file.
9. Unit tests use small made-up CSVs in `data_plane/tests/fixtures/`.
   Tests that read the client CSVs (2, 3) use the repo's existing `seed`
   marker and skip when the CSV is not there (same as the Phase 0 loader
   tests). Test 1 reads our committed supplement and needs no marker.

## Out of scope

- Scoring or planning with the rules (Phase 3 and 5).
- Loading the rules into Databricks or any other store.

## Acceptance tests

| # | Given | When | Then |
|---|---|---|---|
| 1 | real trust_supplement.csv | load supplement | 29 rows, 12 fields, one version `panda-supplement-v0.1-2026-12-04` |
| 2 | real trust.csv + supplement | load_active_rules | 55 client rows + 29 supplement rows = 84 (seed marker) |
| 3 | real files | rule_versions | both versions returned, both non-empty (seed marker) |
| 4 | two small fixture files with the same rows: one with every line wrapped, one not wrapped | read each | both give the same rows |
| 5 | supplement missing a column | load | error names the column |
| 6 | supplement with two versions | load | error |
| 7 | same (field, source) active in both fixtures | merge | client row kept, supplement row dropped |
| 8 | field with one active client row + supplement rows for another source | merge | only the client row(s) for that field |
| 9 | field whose client rows are all inactive | merge | supplement rows used |
| 10 | supplement row whose rule_notes does not start with "PANDA team rule" | load | error |
| 11 | supplement row with is_active "false" | load_active_rules | row not returned |
| 12 | a row with is_active "yes", "ture" or empty (either file) | load | error names the file, line number and bad value; " TRUE " and "False" are accepted |

## Files

- New: `data_plane/policy/trust_supplement.csv` (CSV only, no `__init__.py`)
- Changed: `data_plane/seed/load_seed.py`
- Changed: `data_plane/tests/test_load_seed.py` + new fixture CSVs
- Changed: `.gitignore` - the repo ignores every `*.csv`, so add the line
  `!data_plane/policy/*.csv` AFTER that rule. Check with
  `git check-ignore data_plane/policy/trust_supplement.csv` (prints nothing).
- Hand-written by owner: none

## Tasks

- [x] Copy trust_supplement.csv into data_plane/policy/
- [x] Write failing tests 1-12
- [x] Change load_seed.py until they pass
- [x] ruff, mypy, pytest pass
- [x] Tick the task in docs/plan.md, add a session log line

## Notes for the next session

- Rule 1 is applied per file, not per line: a file is wrapped when its header
  line reads as one cell. This keeps the Gold/CAQH unwrap code unchanged; no
  real file mixes wrapped and plain lines.
- Rule 5 has no code of its own: a (field, source) active in both files means
  the client has an active row for that field, so rule 6 already drops ours.
- The column check (rule 2) runs in `load_active_rules` and `rule_versions`,
  where both files are loaded. Error line numbers count the header as line 1.
- Tests are `test_00b_*` in `data_plane/tests/test_load_seed.py`; 2 and 3 use
  the `seed` marker.