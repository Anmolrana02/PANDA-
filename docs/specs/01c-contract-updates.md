# Feature spec: 01c - contract updates before the skeleton

Save as `docs/specs/01c-contract-updates.md`.
Owner: Anmol + teammate (common/ is shared: BOTH must agree before merging).
Phase in plan.md: 1b. Status: draft v3 (2026-12-04; v3 fixes the empty-sources rule in Part D).
Why: decision 002 (our own rules for uncovered fields) and decision 003
(LangSmith). Changes four finished contracts. `states.py` and `finding_key.py`
do not change.

Do the parts in order, one at a time, /clear between parts. For each part:
change the existing tests first so they fail, then change the code.

**Changing existing tests is allowed in this spec.** The rules below changed,
so every existing test that checks an old rule is updated to the new rule,
not only the tests named here. That includes every test that uses COVERED,
and every test that uses office_hours as an example of a field with no rule.
Update them, show them failing, then change the code. Never delete a test
without replacing what it checked.

---

## Part A - common/field_catalog.py

### What changes

`Coverage` now says WHERE a field's rules come from, not just yes/no.

| Old value | New value | Meaning |
|---|---|---|
| COVERED | CLIENT_RULE | active rules in the client's trust.csv |
| (new) | TEAM_RULE | rules in our trust_supplement.csv |
| PENDING_MENTOR | PENDING_MENTOR | no rule yet; waits for the mentor |

### New coverage per field

| Field | Coverage | trust_fields (rule names) |
|---|---|---|
| provider_name, provider_suffix, gender, degree, specialty, role, practice_address, practice_locations, location_name, phone, website, accepting_new_patients | CLIENT_RULE | unchanged |
| npi_type | TEAM_RULE | npi_type (client rows exist but are all inactive) |
| board_certifications | TEAM_RULE | board_certifications |
| medical_school | TEAM_RULE | provider_medical_school |
| languages | TEAM_RULE | provider_languages |
| office_hours | TEAM_RULE | office_hours |
| weekend_hours | TEAM_RULE | weekend_hours |
| patient_age_restrictions | TEAM_RULE | patient_age_restrictions |
| office_languages | TEAM_RULE | office_languages |
| accommodations | TEAM_RULE | office_services_ada |
| interpreter_services | TEAM_RULE | office_services_interpreter |
| telehealth | TEAM_RULE | remote_service_type |
| practice_organization | TEAM_RULE | org_name |
| accreditation_status, network_participation, license_status, license_number, expiration_date | PENDING_MENTOR | none |

Totals: 12 CLIENT_RULE, 12 TEAM_RULE, 5 PENDING_MENTOR = 29.

"First 13 fields" in plan.md = the 12 CLIENT_RULE fields + npi_type.

### Rule changes

- Old rule 7 ("every trust name is in trust.csv") becomes: every trust name of
  a CLIENT_RULE field is in the client field-name fixture
  (`trust_field_names.txt`); every trust name of a TEAM_RULE field is in the
  new supplement field-name fixture (`supplement_field_names.txt`).
- Old rule 8 ("COVERED iff it has a trust name") becomes: CLIENT_RULE and
  TEAM_RULE fields have at least one trust name; PENDING_MENTOR fields have none.
- The "ignored + catalog trust names = all 21 client trust names" check keeps
  working on client names only. `npi_type` counts as a catalog trust name.
- Helpers: `covered_fields()` returns CLIENT_RULE + TEAM_RULE (24).
  New `first_build_fields()` returns the 13 (CLIENT_RULE + npi_type), in
  catalog order. New `pending_fields()` returns the 5.
- New fixture `common/tests/fixtures/supplement_field_names.txt`: one field
  name per line (same style as `trust_field_names.txt`), the 12 distinct
  `canonical_field_name` values in trust_supplement.csv.

### Acceptance tests (new; plus every existing COVERED test updated)

| # | Given | When | Then |
|---|---|---|---|
| A1 | the catalog | count by coverage | 12 / 12 / 5 |
| A2 | office_hours | get_field | TEAM_RULE, trust_fields ("office_hours",) |
| A3 | npi_type | get_field | TEAM_RULE |
| A4 | license_number | get_field | PENDING_MENTOR, no trust_fields, no Gold column |
| A5 | every TEAM_RULE trust name | look up in supplement_field_names.txt | found |
| A6 | first_build_fields() | call | 13 fields, npi_type included, no other TEAM_RULE field |
| A7 | covered_fields() | call | 24 fields |
| A8 | pending_fields() | call | the 5 PENDING_MENTOR fields |

---

## Part B - common/search_plan.py

### What changes

1. New field `supplement_version: str` (non-empty), next to
   `trust_matrix_version`.
2. Old rule 4 ("task fields are COVERED") becomes: task fields are
   CLIENT_RULE or TEAM_RULE. A PENDING_MENTOR field can only be in
   `unplanned_fields`.
3. New `UnplannedReason` value `PENDING_MENTOR`, with two rules:
   - reason PENDING_MENTOR is allowed only for a field whose catalog coverage
     is PENDING_MENTOR;
   - a PENDING_MENTOR field that is unplanned must use reason PENDING_MENTOR.
   `NO_TRUST_ROWS` and `NO_ALLOWED_SOURCE` stay, for CLIENT_RULE / TEAM_RULE
   fields whose rules turn out inactive or not allowed at planning time.
4. Example and existing tests: wherever office_hours is used as "a field that
   cannot be planned" (e.g. test_s04 and the tests that list it as unplanned
   with NO_TRUST_ROWS), switch to `license_number` (or another of the 5) with
   reason PENDING_MENTOR. The main example gets
   `supplement_version="panda-supplement-v0.1-2026-12-04"`.

### Acceptance tests (new; plus existing tests updated as in point 4)

| # | Given | When | Then |
|---|---|---|---|
| B1 | plan with empty supplement_version | build | error |
| B2 | TEAM_RULE field (office_hours) in a task | build | valid |
| B3 | PENDING_MENTOR field (license_number) in a task | build | error |
| B4 | license_number unplanned with reason PENDING_MENTOR | build | valid |
| B5 | license_number unplanned with reason NO_TRUST_ROWS | build | error |
| B6 | office_hours unplanned with reason PENDING_MENTOR | build | error |
| B7 | updated example | JSON round trip | equal |

---

## Part C - common/evidence.py

### What changes

`EvidenceBundle` gets `supplement_version: str` (non-empty), next to
`trust_matrix_version`. Nothing else changes. Update every existing test that
builds a bundle.

### Acceptance tests

| # | Given | When | Then |
|---|---|---|---|
| C1 | bundle with empty supplement_version | build | error |
| C2 | bundle with both versions | JSON round trip | equal |

---

## Part D - common/validation_report.py

### What changes

1. `ValidationReport` gets `supplement_version: str` (non-empty).
2. New `ReasonCode` value `NO_SOURCE_RULE`, with strict rules both ways:
   - allowed only with CANNOT_BE_VERIFIED (FATAL_FLAW, which accepts any
     other code, must refuse NO_SOURCE_RULE);
   - allowed only for the 5 PENDING_MENTOR fields;
   - a PENDING_MENTOR field's rows must ALL be CANNOT_BE_VERIFIED with
     NO_SOURCE_RULE.
3. `rule_origin` on `ValidationEntry` is a COMPUTED field: read from the
   field catalog, never typed in. Handle a typed-in value the same way the
   report already handles typed-in totals. This means hand-built entries in
   existing tests do not need changing for rule_origin; the JSON output
   includes it so the portal can show "rule from client" vs "rule from PANDA
   team".
4. Any entry may have an empty `sources` tuple: a PENDING_MENTOR field (there
   is no source to ask), or a planned field that had no active or allowed
   source. But if an entry's `sources` is empty, ALL its rows must be
   CANNOT_BE_VERIFIED. Nothing can be confirmed or flagged without a source.
   (v2 said "every other entry keeps today's rule"; there was no such rule.)
5. Update `common/tests/fixtures/sample_report.json`: add
   `supplement_version`, and add one entry for `license_number`:
   - comparison_mode ONE_TO_ONE, data_group ATTESTATION, sources empty,
     rationale "No source rule yet; waiting on the mentor."
   - one row: validation_row_id "license_number:provider",
     comparison_type MISSING_VALUE, gold_value None, evidence_value None,
     recommended_value None, validation_status CANNOT_BE_VERIFIED,
     reason_code NO_SOURCE_RULE, evidence_sources empty,
     confidence scored False, score None, action "ANALYST_REVIEW"
     (the real sample reports use ANALYST_REVIEW for unscored rows).
   Totals in the fixture change accordingly.

### Acceptance tests (new; plus existing tests updated for supplement_version)

| # | Given | When | Then |
|---|---|---|---|
| D1 | updated sample report | validate | valid |
| D2 | empty supplement_version | validate | error |
| D3 | CONFIRMED row with reason NO_SOURCE_RULE | validate | error |
| D4 | FATAL_FLAW row with reason NO_SOURCE_RULE | validate | error |
| D5 | degree (CLIENT_RULE) row with NO_SOURCE_RULE | validate | error |
| D6 | license_number row CANNOT_BE_VERIFIED + NO_VALUE | validate | error (must be NO_SOURCE_RULE) |
| D7 | license_number entry from the fixture | read rule_origin | PENDING_MENTOR; degree entry gives CLIENT_RULE; office_hours gives TEAM_RULE |
| D8 | entry JSON with a typed-in rule_origin that disagrees with the catalog | validate | same behaviour as typed-in totals |
| D9 | degree entry with empty sources and a CONFIRMED row | validate | error (no source, so every row must be CANNOT_BE_VERIFIED) |
| D10 | degree entry with empty sources, all rows CANNOT_BE_VERIFIED (e.g. NOT_CORROBORATED) | validate | valid |

---

## Files

- Changed: `common/field_catalog.py`, `common/search_plan.py`,
  `common/evidence.py`, `common/validation_report.py`
- Changed: `common/tests/test_contracts.py`,
  `common/tests/fixtures/sample_report.json`
- New: `common/tests/fixtures/supplement_field_names.txt`
- Teammate checks: their API reads `supplement_version` and `rule_origin`.

## Tasks

- [ ] Teammate agrees to these changes (comment on the PR or in chat)
      (agreed to v2 in chat; v3's empty-sources rule still needs their look on the PR)
- [x] Part A tests, then code
- [x] Part B tests, then code
- [x] Part C tests, then code
- [x] Part D tests, then code
- [x] ruff, mypy, pytest pass
- [x] Tick the task in docs/plan.md, add a session log line

## Notes (2026-12-04, after coding)

- One commit per part on `feat/01c-contract-updates`; every commit is green.
- Part A also changed `search_plan.py:184` (COVERED -> CLIENT_RULE or TEAM_RULE)
  so the Part A commit stays green; `test_s04` moved to `license_number` then
  (Part B point 4).
- Extra tests beyond the tables: a05b (supplement fixture = TEAM_RULE trust
  names, 12), a06b (first_build_fields in catalog order), b06b (TEAM_RULE field
  unplanned with NO_TRUST_ROWS / NO_ALLOWED_SOURCE stays valid), d07b
  (rule_origin in JSON), d08b (JSON round trip with rule_origin).
- Part C tests are `test_bc1` / `test_bc2`: `test_c..` is the field catalog.
- Validation report: new rules are numbered 20 (NO_SOURCE_RULE) and 21 (empty
  sources); a typed-in rule_origin fails as "rule 3", like typed-in totals.
  Rule 13 runs before rule 20, so CONFIRMED / FATAL_FLAW + NO_SOURCE_RULE
  reports the rule 13 message.
- Empty-sources error tests clear the row's `evidence_sources` too, or rule 7
  ("cites sources not in the entry's sources") fires first.