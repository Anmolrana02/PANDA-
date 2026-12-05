# Plan - spec 03 Part B: adapter interface and the CAQH adapter (day 4, 2026-12-05)

## Context

Part B of `docs/specs/03-evidence.md`. Adds the shape every source adapter follows
(`agent_plane/evs/adapters/base.py`) and the first adapter, CAQH, which reads the
local `caqh_.csv` and returns Evidence Bundles for a planned task. Raw values only,
no parsing or mapping to Gold's words (Phase 4). Nothing is wired into the graph yet
(Part D does that).

Branch `feat/03b-caqh-adapter`, stacked on `feat/03a-planner` (PR merging): B9 uses
Part A's `build_search_plan`. Rebase on main once Part A merges.

## Checked before planning (counts and types only, no values printed)

- CAQH: 832 rows, 832 unique NPIs, 39 columns, 2,876 offices; 6 providers with
  `practice_location_id == []`.
- Every location column is a list as long as `practice_location_id`, except
  `office_languages` (674 providers differ). `patient_age_restrictions` is text/None
  per provider. Matches the spec's checked facts.
- `attenstation_date` is always `YYYY-MM-DDTHH:MM:SS.fff+HH:MM`;
  `attestation_number` is a UUID.
- `OFFICE_HOURS` / `WEEKEND_HOURS` are upper case (case-insensitive match, rule B2).
- No CAQH column for `role` (B3 UNAVAILABLE).

## Spec gaps - my proposal (say if you want them different)

1. **Number of offices** = length of `practice_location_id`. A column is
   "per office" when it is a list of exactly that length.
2. **`attenstation_date` that is not an ISO date/time** (never happens today):
   `SourceUnavailable("CAQH: attestation date is not a date")`. Never guess a date.
3. **The same NPI on two CAQH rows** (never happens today): `fetch` for that NPI
   raises `SourceUnavailable("CAQH: more than one row for this NPI")`.
4. **`unavailable_bundle`** has no Part B test (only D3 uses it). Extra test
   **B10**: one UNAVAILABLE per task field, detail and `"caqh:unavailable"`, valid bundle.
5. `retrieved_at` and `created_at` use one `now` per fetch (same instant for the
   whole bundle). Tests check them as UTC and between before/after times; no clock
   parameter.
6. `display_address` and `field_text` are written in `evs/adapters/` and not
   imported from `skeleton_steps.py` (the skeleton is a placeholder and the graph
   must not depend on EVS, nor EVS on the skeleton). It is the same rule, about 15
   lines duplicated until the skeleton goes.

`agent_plane/tests/test_adapters.py` (an empty scaffold stub) stays as it is; the
spec names `test_caqh_adapter.py`.

## Step 1 - fixture and failing tests (then stop)

- `agent_plane/tests/fixtures/caqh_mini/caqh_.csv`: made up, client format (BOM,
  each line wrapped in quotes), the 39 real column names in real order (taken
  from the header only). Rows:
  - provider 1 (`1000000101`): 2 offices with made-up ids `CAQH-OFF-1/2`, names,
    addresses, phones; `office_languages` with 3 items; `patient_age_restrictions`
    text; degree, first/middle/last name set; suffix null; role has no column.
  - provider 2 (`1000000202`): every office list `[]`.
  - absent NPI used in tests: `1999999876`.
- `agent_plane/tests/test_caqh_adapter.py`: B1-B9 (+B10), exact message text.
  Requests built from `SourceTask`s by hand (no planner) except B9. B9 is `seed`
  and skipped without the real `gold_.csv` / `caqh_.csv`; it builds the real plan
  per Gold provider (Part A) and fetches every CAQH task.
- Show them failing. Stop.

## Step 2 - code (then stop)

`agent_plane/evs/adapters/base.py`:
- `EvidenceRequest` (frozen Pydantic, extra forbid): case_id, npi, gold_version,
  trust_matrix_version, supplement_version, correlation_id, task: `SourceTask`.
- `SourceAdapter` Protocol: `source_id`, `adapter_version`, `async fetch(request)`.
- `SourceUnavailable(Exception)`.
- `field_text(columns, values)` (decision 9), `unavailable_bundle(...)`.
- `make_bundle(request, source_id, assertions, now)`: shared bundle builder (B5).

`agent_plane/evs/adapters/caqh.py`:
- `CaqhAdapter(seed_dir=SEED_DIR)`: loads with `load_caqh` once; a missing file is
  remembered and `fetch` raises `SourceUnavailable`. Index by NPI; column lookup by
  lower-cased name.
- `fetch`: per task field in order, B3 rules, B4 common values; helpers
  `_provider_assertion`, `_office_assertions`, `_location_ref`, `_display_address`,
  `_source_date`. Raw value > 2,000 chars -> `SourceUnavailable` naming the field.

## Step 3 - verify and close out (then stop)

- pytest (with Postgres), ruff, ruff format, mypy.
- Run the adapter once on the real file for all Gold providers (B9 does this) and
  print status totals only; compare with the spec's checked fact 1.
- Tick Part B in the spec, notes, plan.md line + session log. Stop for "commit, push".
