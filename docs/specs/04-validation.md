# Feature spec: 04 - validation (compare Gold with evidence, real findings)

Save as `docs/specs/04-validation.md`.
Owner: Anmol (working alone; no teammate sign-off needed from now on).
Phase in plan.md: 4. Status: draft v1 (2026-12-05).
One spec per phase, **one PR per part**: A → B → C → D.
Start after spec 03 Part D (collect step) is merged.
All numbers below were measured on the real `gold_.csv` (1000 providers) and
`caqh_.csv` (832 providers) on 2026-12-05.

## What Phase 4 delivers

The VALIDATE step stops faking. For every case it:
- matches each source's offices to Gold's offices;
- compares Gold with the evidence for **all 24 fields that have rules**
  (not just the first 13: the whole project is built today);
- writes real CONFIRMED / DISCREPANCY / CANNOT_BE_VERIFIED rows, with the
  source values, the winning source and a recommended value.
Confidence scores stay empty until spec 05.

## Decisions

Anmol's (2026-12-05):
1. **Degree:** equal after cleanup → CONFIRMED; different → CANNOT_BE_VERIFIED,
   reason NOT_COMPARABLE (Gold holds licences, CAQH holds degrees). Mentor
   question 12.
2. **Specialty:** word overlap. Every Gold specialty overlaps → CONFIRMED;
   none → DISCREPANCY VALUE_MISMATCH; some → NOT_COMPARABLE.
3. **npi_type:** NPI-1 / "Individual" / INDIVIDUAL = individual; NPI-2 /
   ORGANIZATION = organization; CAQH "Both" → NOT_COMPARABLE. Mentor
   question 13.
4. **Gender:** wording cleaned up first; "Prefer not to say" on either side →
   NOT_COMPARABLE.
5. **Office matching:** cleaned street (without suite) + first 5 zip digits;
   several Gold candidates → the one whose location name also matches; still
   several → ambiguous.
6. **Offices only in a source** become reported-only location groups
   (`addr:` ids, after the Gold offices), DISCREPANCY NEW_EVIDENCE_VALUE.
7. **Gold offices no source reports:** CANNOT_BE_VERIFIED,
   NOT_REPORTED_FOR_LOCATION.
8. **Winner:** the source with the best trust rank and a usable value wins;
   the others are still listed.
9. **New reason codes** NOT_COMPARABLE and AMBIGUOUS_MATCH, added to the
   contract.
10. **Names:** case, spaces and punctuation are ignored; a middle initial
    matches a middle name starting with it; Gold missing a middle name that
    a source has → DISCREPANCY MISSING_DIRECTORY_VALUE.
11. **Recommended value** = the winning source's raw value.
12. **Claude Code writes everything**, including normalizers and comparators.
    The "hand-written" note in CLAUDE.md and architecture.md is removed.
13. **Field status** = worst row status: FATAL_FLAW > DISCREPANCY >
    CANNOT_BE_VERIFIED > CONFIRMED.
14. **Reported-only id:** `addr:<cleaned street>|<zip-5>`.

Claude's defaults (marked **[default]** in the rules; change any of them):
- D1. Values that mean "nothing" (`0000;0000` hours, "12:00 AM-12:00 AM",
  "None-None", "null") count as empty.
- D2. Languages: "English" is ignored on both sides. CAQH lists only
  non-English languages (776 of 832 CAQH providers have none), so comparing
  with English would make false alarms.
- D3. A source that gives no middle name while Gold has one is not a
  contradiction (first and last name decide).
- D4. Gold empty in a yes/no field while the source says Y or N → DISCREPANCY
  MISSING_DIRECTORY_VALUE, as the guide says ("evidence supplies a missing
  baseline value"). This is many rows (telehealth: Gold has Y for 118 of
  2604 offices, empty otherwise; CAQH has Y for 1588).
- D5. Board certifications and medical school use word overlap, like
  specialty.
- D6. Field rationales are fixed sentences built from the outcome (no LLM).

---

## Part A - contract update (common/validation_report.py)

A1. `ReasonCode` gets two new values:
    - `NOT_COMPARABLE`: the sources and Gold use words that can't be
      compared;
    - `AMBIGUOUS_MATCH`: a source office matched more than one Gold office,
      or the source didn't say which office.
A2. `ALLOWED_REASONS[CANNOT_BE_VERIFIED]` gains both. Nothing else changes.
A3. Update `docs/common-notes.md`, `docs/spec.md` (mentor questions 12:
    licence vs degree list; 13: what CAQH npi_type "Both" means), and the
    sample report tests if they list the codes.
A4. Tests (`common/tests/test_contracts.py`):
    - a row CANNOT_BE_VERIFIED + NOT_COMPARABLE, and one with
      AMBIGUOUS_MATCH, are valid;
    - CONFIRMED + NOT_COMPARABLE is refused (rule 13);
    - the existing tests still pass.

---

## Part B - normalizers and comparators (agent_plane/graph/validation/normalizers.py, comparators.py)

Pure functions only, with no I/O. Raw values arrive as the adapters wrote
them: plain text for one column, JSON for several (spec 03 decision 9);
Gold values use the same rule (spec 02d-2).

### The result of a comparison

`compare(field_name, gold_text, evidence_text) -> Comparison`, where
`Comparison` is a frozen Pydantic model with:
- `outcome`: `MATCH`, `MISMATCH`, `NOT_COMPARABLE` or `GOLD_MISSING_PART`;
- `gold_clean` and `evidence_clean`: the cleaned forms, for tests and
  debugging (never shown as the recommendation).
`GOLD_MISSING_PART` is used only by provider_name (decision 10). Both inputs
are non-empty here; empty cases are handled in Part D.

### Shared cleanup (normalizers.py)

- `clean_text(s)`: upper case; `&` → `AND`; every character that is not a
  letter or digit → space; repeated spaces → one; trimmed.
- `words(s, stop)`: the words of `clean_text(s)` with 3 or more letters, not
  in `stop`.
- `words_overlap(a, b)`: two words overlap when they are equal, when one
  starts with the other and the shorter has at least 4 letters
  (WORK/WORKER), or when both have at least 6 letters and share the first 6
  (PSYCHIATRY/PSYCHIATRIC, but not PSYCHIATRY/PSYCHOLOGY).
- `split_list(s)`: splits on `,` `|` `;`, cleans each part, drops empty
  ones, returns a set.
- `yes_no(s)`: Y, YES, TRUE, 1 → `"Y"`; N, NO, FALSE, 0 → `"N"`; otherwise
  None.
- `phone_digits(s)`: digits only; 11 digits starting with 1 → drop the 1;
  must then be 10 digits, else None.
- `zip5(s)`: the first 5 digits, else None.
- `street_key(line1)`: `clean_text`, then common words shortened (STREET→ST,
  AVENUE→AVE, ROAD→RD, DRIVE→DR, BOULEVARD→BLVD, PARKWAY→PKWY, PLACE→PL,
  LANE→LN, COURT→CT, HIGHWAY→HWY, SUITE→STE, FLOOR→FL, BUILDING→BLDG,
  NORTH→N, SOUTH→S, EAST→E, WEST→W), then everything from the first STE,
  FL, UNIT, APT, RM, BLDG or `#` dropped.
- `address_key(line1, zip)`: `street_key + "|" + zip5`.
- `parse_week_hours(s)`: reads Gold `MON: 0800;1700 | ... | FRI: ...` and
  both CAQH layouts (`{8:30 AM, 5:00 PM, ...}` as Mon-Fri pairs, and
  `Mon: 8:00 AM-5:00 PM, ...`). Returns `{day: (open, close)}` in minutes
  for days with real hours [default D1: 0000;0000, None-None,
  12:00 AM-12:00 AM and null mean no hours]. The Gold `WEEKDAY:` part is
  ignored (it repeats MON-FRI).
- `parse_weekend_hours(s)`: Gold `SatOpen;SatClose;SunOpen;SunClose` and
  CAQH `Sat: 8:00 AM-5:00 PM, Sun: None-None`, with the same output and the
  same empty rule.

### Per-field rules (comparators.py)

| Field | Rule |
|---|---|
| npi_type | map NPI-1, INDIVIDUAL → I; NPI-2, ORGANIZATION → O; anything else (CAQH "Both") → NOT_COMPARABLE. Equal → MATCH, else MISMATCH (decision 3) |
| provider_name | JSON first/middle/last, each `clean_text`. First and last must be equal, else MISMATCH. Middle: equal, or one is a single letter that starts the other → MATCH; evidence has none → MATCH [default D3]; Gold has none, evidence has one → GOLD_MISSING_PART; both present and different → MISMATCH (decision 10) |
| provider_suffix | `clean_text`, dots removed (JR. = JR); evidence "OTHER" → NOT_COMPARABLE |
| gender | `clean_text` (so "Non-binary/third gender" = "non-binary / third gender"); "PREFER NOT TO SAY" on either side → NOT_COMPARABLE (decision 4) |
| degree | `clean_text` with spaces removed (M.D. = MD); equal → MATCH, else NOT_COMPARABLE (decision 1) |
| specialty | Gold: every value in primary + additional specialties (all offices, Gold stores them per office). Evidence: CAQH primary + additional specialities, split on `|`. Stop words: AND, OF, THE, MEDICINE, CLINICAL, HEALTH, GENERAL, CARE, SERVICES, PRACTICE. A Gold value overlaps when one of its words overlaps a word of some evidence value. All overlap → MATCH; none → MISMATCH; some → NOT_COMPARABLE (decision 2) |
| role | `split_list` sets equal → MATCH, else MISMATCH (Gold stores it per office; the set of all offices' values is used) |
| practice_address | JSON of the 5 columns; compare `clean_text(line1 + " " + line2)` (with the same word shortening as `street_key`, suite kept), city, state, `zip5`. All equal → MATCH, else MISMATCH |
| location_name, practice_organization | `clean_text` with a trailing INC, LLC, PC, PLLC, LLP, CORP removed; equal → MATCH, else MISMATCH |
| phone | `phone_digits`; equal → MATCH; either None → NOT_COMPARABLE; else MISMATCH |
| website | lower case; drop `http://`, `https://`, `www.`, the path and a trailing `/`; compare host names |
| accepting_new_patients, accommodations, interpreter_services, telehealth | `yes_no`; equal → MATCH; either None → NOT_COMPARABLE; else MISMATCH |
| board_certifications, medical_school | word overlap as for specialty, with extra stop words AMERICAN, BOARD, CERTIFIED, CERTIFICATION, SCHOOL, UNIVERSITY, COLLEGE, INSTITUTE [default D5]. Every Gold value overlaps → MATCH; none → MISMATCH; some → NOT_COMPARABLE |
| languages, office_languages | `split_list` sets, ENGLISH removed from both [default D2]; equal → MATCH; both empty after that → MATCH; else MISMATCH |
| patient_age_restrictions | `split_list` of group words with numbers and brackets removed ("Adolescents (13-18)" → ADOLESCENTS); sets equal → MATCH, else MISMATCH |
| office_hours | `parse_week_hours`; same days with the same open/close → MATCH; else MISMATCH; either side parses to nothing → NOT_COMPARABLE |
| weekend_hours | `parse_weekend_hours`, same rule |

A field without a rule raises `ValueError` (PENDING_MENTOR fields never
reach here).

### Acceptance tests (agent_plane/tests/test_comparators.py)

At least one MATCH, one MISMATCH and, where the table allows, one
NOT_COMPARABLE per field. These real-data pairs (taken from the measured
data, with names made up) must hold:

| Field | Gold | Evidence | Outcome |
|---|---|---|---|
| provider_name | {"first_name":"JANE","middle_name":null,"last_name":"ROE"} | {"first_name":"Jane","middle_name":"Ryan","last_name":"Roe"} | GOLD_MISSING_PART |
| provider_name | middle "R" | middle "Ryan" | MATCH |
| gender | "non-binary / third gender" | "Non-binary/third gender" | MATCH |
| gender | "female" | "Prefer not to say" | NOT_COMPARABLE |
| npi_type | "INDIVIDUAL" | "Both" / "NPI-1" / "Individual" | NOT_COMPARABLE / MATCH / MATCH |
| degree | "LICSW" | "MSW" | NOT_COMPARABLE |
| degree | "MD" | "M.D." | MATCH |
| provider_suffix | "JR" | "Jr" | MATCH |
| specialty | ["Social Work"] | {"primary_speciality":"Social Worker, Clinical", ...} | MATCH |
| specialty | ["Psychiatry"] | "Psychology" | MISMATCH |
| specialty | ["Internal Medicine"] | "Family Medicine" | MISMATCH (MEDICINE is a stop word) |
| specialty | ["Obstetrics & Gynecology"] | "Radiology, Diagnostic Radiology" | MISMATCH |
| practice_address | line1 "1 HOPPIN ST STE 204", zip "02903" | "1 Hoppin St Ste 204", "029034141" | MATCH |
| phone | "4014321000" | "(401) 432-1000" | MATCH |
| accepting_new_patients | "YES" | "Yes" | MATCH |
| office_hours | "MON: 0800;1700 | ... FRI: 0800;1700 | WEEKDAY: ..." | "{8:00 AM, 5:00 PM, ... x5}" | MATCH |
| office_hours | 08:30 Monday | 08:00 Monday | MISMATCH |
| languages | "English, Spanish" | "Spanish" | MATCH |
| website | "www.brownhealth.org" | "https://brownhealth.org/" | MATCH |

Also: `street_key("1011 Veterans Memorial Parkway Suite 2")` =
`"1011 VETERANS MEMORIAL PKWY"`; `phone_digits("1-401-432-1000")` =
`"4014321000"`; `zip5("029155061")` = `"02915"`.

---

## Part C - office matching (agent_plane/graph/validation/office_audit.py)

### Inputs and outputs

`match_offices(gold, assertions) -> OfficeMap`. `assertions` are all the
location-field assertions from the evidence bundles. `OfficeMap` is a frozen
Pydantic model with:
- `groups`: the location groups in report order. First the Gold offices,
  in Gold order (id = Gold `practice_location_id`), then the reported-only
  offices, in the order they were first seen (id =
  `"addr:" + address_key`). Each group has a `LocationContext` and a status:
  MATCHED, AMBIGUOUS, NOT_REPORTED or REPORTED_ONLY;
- `assignment`: for each source office (source id + the source's office id),
  the group it belongs to, or none if ambiguous.

### Rules

C1. A source office is identified by `(source_id,
    location_ref.practice_location_id)`. Its address comes from the
    `practice_address` assertion for that office (JSON of the 5 columns).
    A source office with no usable address can't be matched: it is
    ambiguous.
C2. Candidates are the Gold offices with the same `address_key`
    (decision 5). One candidate → matched. Several → keep those whose
    `location_name` (cleaned as in the comparators) equals the source
    office's name; one left → matched; otherwise ambiguous. None →
    reported-only.
C3. Reported-only offices with the same `address_key`, from any source,
    share one group (decision 14). Their `LocationContext` comes from the
    first source office seen: display address as the skeleton builds it,
    name from the source, and `practice_location_id` None.
C4. A Gold group's status:
    - MATCHED: at least one source office was assigned to it;
    - AMBIGUOUS: none was assigned, but some source office was ambiguous
      between it and others;
    - NOT_REPORTED: otherwise.
    Reported-only groups are REPORTED_ONLY.
C5. Several source offices from the same source may land in one Gold group.
    All their values are used in Part D (a disagreement among them is a
    DISCREPANCY like any other).
C6. The result is the same for the same inputs, and the order is fixed.

### Acceptance tests (agent_plane/tests/test_office_audit.py)

| # | Given | Then |
|---|---|---|
| C1 | Gold office "1 HOPPIN ST STE 204", 02903; CAQH "1 Hoppin St Ste 204", 029034141 | matched |
| C2 | Gold has two offices at the same street + zip, names "Brown Health" and "Lifespan"; CAQH office named "Brown Health Medical Group" vs "Brown Health" (cleaned names differ) | ambiguous; both Gold groups AMBIGUOUS |
| C3 | same, CAQH name "Brown Health" | matched to the first |
| C4 | a CAQH office whose street is in no Gold office | reported-only group `addr:<street>|<zip5>`, after the Gold groups |
| C5 | two CAQH offices at the same new address | one reported-only group |
| C6 | a Gold office nobody reports | NOT_REPORTED |
| C7 `seed` | all real providers, the real CAQH adapter | runs; about half of the CAQH offices match one Gold office (measured: 1,446 of 2,876 by street + zip-5 before name tie-breaks) |

---

## Part D - the validation step (agent_plane/graph/validation/validation_agent.py)

### Inputs and outputs

`build_report(state, gold, representation) -> ValidationReport`: pure.
`state` holds `search_plan` and `evidence_bundles`.
`make_validate_step(gold, representation) -> Step` returns
`{"status": move_to(state, VALIDATING), "report": report}`.

### Rules

V1. Envelope and entry order: as in spec 02d-2 (R1, R2). Representation
    comes from the setting. Every row's confidence is unscored, action
    "needs_review" (spec 05 fills it in).
V2. Source rank for a field: higher trust weight in the plan's task = better
    rank. The winner is the best-ranked source with a usable value (decision
    8). A source whose comparison is NOT_COMPARABLE is passed over if a
    lower-ranked source gives a MATCH or MISMATCH.
V3. A value is **usable** when the assertion is FOUND. NO_VALUE means the
    source has no value. NOT_FOUND and UNAVAILABLE mean the source gave
    nothing. AMBIGUOUS means the source gave a value but we can't tie it to
    one place.
V4. Each field, by how it was planned:
    - PENDING_MENTOR: as the skeleton (CANNOT_BE_VERIFIED, NO_SOURCE_RULE,
      no sources);
    - unplanned (NO_TRUST_ROWS, NO_ALLOWED_SOURCE): CANNOT_BE_VERIFIED, no
      sources; MISSING_EVIDENCE_VALUE when Gold has a value, NO_VALUE when
      it doesn't; the rationale names the plan reason;
    - planned: rows by V5, sources by V7.
V5. One row (provider field) or one row per location group (location field;
    practice_locations by V6). Decision table, with `G` = Gold value present
    and `U` = at least one usable source value:

    | Situation | Status | Reason | comparison_type | recommended |
    |---|---|---|---|---|
    | not G, not U, but some AMBIGUOUS | CANNOT_BE_VERIFIED | AMBIGUOUS_MATCH | MISSING_VALUE | - |
    | not G, not U | CANNOT_BE_VERIFIED | NO_VALUE | MISSING_VALUE | - |
    | G, not U, some AMBIGUOUS or group AMBIGUOUS | CANNOT_BE_VERIFIED | AMBIGUOUS_MATCH | ONLY_IN_GOLD | - |
    | G, not U, group NOT_REPORTED | CANNOT_BE_VERIFIED | NOT_REPORTED_FOR_LOCATION | ONLY_IN_GOLD | - |
    | G, not U | CANNOT_BE_VERIFIED | MISSING_EVIDENCE_VALUE | ONLY_IN_GOLD | - |
    | not G, U, reported-only group | DISCREPANCY | NEW_EVIDENCE_VALUE | ONLY_IN_EVIDENCE | winner raw |
    | not G, U | DISCREPANCY | MISSING_DIRECTORY_VALUE | ONLY_IN_EVIDENCE | winner raw |
    | G, U: winner MATCH | CONFIRMED | VALUE_MATCH | MATCHED | - |
    | G, U: winner GOLD_MISSING_PART | DISCREPANCY | MISSING_DIRECTORY_VALUE | VALUE_MISMATCH | winner raw |
    | G, U: winner MISMATCH | DISCREPANCY | VALUE_MISMATCH | VALUE_MISMATCH | winner raw |
    | G, U: every comparison NOT_COMPARABLE | CANNOT_BE_VERIFIED | NOT_COMPARABLE | VALUE_MISMATCH | - |

    `evidence_value` = the winner's raw value (None when there is no
    winner). `evidence_sources` = the sources with a usable value for this
    row, best rank first. Location rows also carry
    `evidence_location_refs` (source id + the source's office id) for every
    source office assigned to the group.
V6. practice_locations (SET), one row per group:
    - MATCHED → CONFIRMED VALUE_MATCH, MATCHED;
    - AMBIGUOUS → CANNOT_BE_VERIFIED AMBIGUOUS_MATCH;
    - NOT_REPORTED → CANNOT_BE_VERIFIED NOT_REPORTED_FOR_LOCATION,
      ONLY_IN_GOLD;
    - REPORTED_ONLY → DISCREPANCY NEW_EVIDENCE_VALUE, ONLY_IN_EVIDENCE,
      recommended = the office's display address.
    `gold_value` as the skeleton (JSON of Gold's address columns) for Gold
    groups; None for reported-only groups.
V7. Entry `sources`: one `SourceSummary` per assertion used for the entry,
    in rank order, then office order:
    - value = raw value;
    - url, data group, quality label, dates and status detail copied from
      the assertion;
    - `matches_directory` = True for MATCH, False for MISMATCH or
      GOLD_MISSING_PART, None otherwise.
    An entry with no assertions has `sources = ()`, and the contract then
    requires every row to be CANNOT_BE_VERIFIED (it always is, by V5).
V8. Entry status = the worst row status (decision 13). Rationale [default
    D6]: one fixed sentence per outcome, naming the winning source and its
    rank, e.g. "CAQH (rank 1) matches the directory." or "No source reported
    this office." It never contains Gold or evidence values.
V9. Wiring: `run_case` replaces VALIDATE with `make_validate_step(gold,
    representation)`. The skeleton's `build_skeleton_report` stays for its
    own tests only.

### Acceptance tests (agent_plane/tests/test_validation.py)

Use gold_mini, caqh_mini, the real planner (spec 03 Part A) and a fake
NPPES adapter.

| # | Given | Then |
|---|---|---|
| D1 | a full case | valid `ValidationReport`, 29 entries, every row's reason allowed for its status |
| D2 | a provider field CAQH confirms | CONFIRMED, evidence_value = CAQH raw, evidence_sources [caqh], sources list CAQH with matches_directory True |
| D3 | CAQH and NPPES disagree on a name; NPPES rank 3, CAQH rank 1 | CAQH wins; NPPES listed with matches_directory as compared |
| D4 | Gold middle name empty, CAQH has one | DISCREPANCY MISSING_DIRECTORY_VALUE, recommended = CAQH raw JSON |
| D5 | degree LICSW vs MSW | CANNOT_BE_VERIFIED NOT_COMPARABLE, no recommendation |
| D6 | a Gold office nobody reports | its location rows NOT_REPORTED_FOR_LOCATION; practice_locations row the same |
| D7 | a CAQH-only office | a reported-only group `addr:...` after the Gold groups, DISCREPANCY NEW_EVIDENCE_VALUE in practice_locations and in each location field CAQH filled |
| D8 | office_languages AMBIGUOUS from CAQH, Gold has a value | CANNOT_BE_VERIFIED AMBIGUOUS_MATCH |
| D9 | role (no CAQH column, Website not enabled) | unplanned or no usable value → CANNOT_BE_VERIFIED, no recommendation |
| D10 | practice_organization unplanned (NO_ALLOWED_SOURCE) | CANNOT_BE_VERIFIED, sources (), rationale names NO_ALLOWED_SOURCE |
| D11 | a field with rows CONFIRMED and CANNOT_BE_VERIFIED | entry CANNOT_BE_VERIFIED |
| D12 | run_case end to end (memory saver, fake store) | HITL_PENDING; saved report has real findings |
| D13 `seed` | every real Gold provider with the real CAQH adapter (NPPES faked as UNAVAILABLE) | every report valid; print the counts of status x reason per field (kept in the PR description as the first real numbers) |

## Files

- A: `common/validation_report.py`, `common/tests/test_contracts.py`,
  `docs/common-notes.md`, `docs/spec.md` (mentor questions 12, 13)
- B: `agent_plane/graph/validation/normalizers.py`, `comparators.py`,
  `agent_plane/tests/test_comparators.py`
- C: `agent_plane/graph/validation/office_audit.py`, `agent_plane/tests/test_office_audit.py`
- D: `agent_plane/graph/validation/validation_agent.py`, `agent_plane/tests/test_validation.py`,
  `agent_plane/graph/run_case_graph.py` (+ its tests)
- `CLAUDE.md`, `docs/architecture.md`: remove "hand-written" from
  normalizers.py, comparators.py (decision 12; also acl_engine.py and
  router.py, since everything is built by Claude Code now)
- Each part: tick its line in `docs/plan.md`, session log line.

## Out of scope

- Confidence scores, routing, ledger (spec 05).
- Website and Google evidence (spec 06); their values flow through the same
  comparators when they arrive.
- FATAL_FLAW: no rule produces it yet (spec 05 decides with the sensitivity
  tiers).

## Progress

- [x] Part A (2026-12-05, branch `feat/04a-reason-codes`). Notes:
  - FATAL_FLAW also accepts the two new codes, because its set is "every reason
    except NO_SOURCE_RULE" (kept on purpose).
  - Extra tests 04c (DISCREPANCY + AMBIGUOUS_MATCH refused) and 04d (the allowed
    table holds the new codes only under CANNOT_BE_VERIFIED).
  - CLAUDE.md keeps the `common/` rule, noting Anmol's say-so is enough now.
- [x] Part B (2026-12-05, branch `feat/04b-comparators`). Defaults Claude filled in
  (plan `docs/plan/2026-12-05-day5-comparators.md`):
  - gender: NPPES "F"/"M" read as FEMALE/MALE;
  - practice_locations has no comparator (office matching, Part C): `compare` raises;
  - text that parses as JSON is read as its text leaves (nulls skipped); other text,
    like CAQH `{8:30 AM, ...}`, is one value;
  - word-overlap values split on `|` and `;`, never on commas; a value with only stop
    words matches only on equal `clean_text`;
  - names ignore spaces too; provider_name / practice_address text that is not a
    JSON object raises `ValueError`;
  - hours: a day with only one time counts as no hours; unreadable pieces skipped;
  - provider_suffix "OTHER" on either side → NOT_COMPARABLE.
  Real-data trial (Gold vs CAQH, 832 providers, counts only): npi_type 388 MATCH /
  443 NOT_COMPARABLE; degree 408 / 418 NOT_COMPARABLE; specialty 815 / 13 MISMATCH /
  4 NOT_COMPARABLE; provider_name 827 / 4 MISMATCH / 1 GOLD_MISSING_PART. For Part D:
  776 providers have no CAQH languages while Gold says English (an empty case, D2).
- [x] Part C (2026-12-05, branch `feat/04c-office-matching`). Defaults Claude filled in
  (plan `docs/plan/2026-12-05-day5-office-matching.md`):
  - the spec's `assignment` is a tuple of `OfficeAssignment(source_id, office_id,
    group_id, candidates)` plus `OfficeMap.group_of(...)`; `candidates` lists the
    Gold groups an ambiguous office could be (for AMBIGUOUS_MATCH rows in Part D);
  - an office with no `practice_location_id` is known by its display address;
  - no usable address (no FOUND practice_address, not a JSON object, empty street
    key or no zip-5) → ambiguous with no candidates; it marks no Gold group AMBIGUOUS;
  - a Gold office with no usable address is never a candidate;
  - the name tie-break uses `normalizers.company_name` (moved from the comparators);
    Gold contexts use the skeleton's `office_values` / `location_context` (made public).
  Real-data run (CAQH only, counts only): 2,867 distinct CAQH offices: 1,556 matched
  to a Gold office, 881 reported-only, 213 ambiguous between Gold offices, 217 with no
  usable address. Gold groups: 1,440 MATCHED, 261 AMBIGUOUS, 1,476 NOT_REPORTED.
- [x] Part D (2026-12-05, branch `feat/04d-validation-step`). Defaults Claude filled in
  (plan `docs/plan/2026-12-05-day5-validation-step.md`):
  - rank = position by the plan's trust weight (ties keep task order); trust.csv's
    `source_rank` is not in the plan, so D3's NPPES shows as rank 2;
  - values that mean nothing (all-empty JSON, hours with no real hours) count as no
    value, on the Gold side too;
  - within the winning source, a MISMATCH beats a MATCH (C5 disagreements show);
  - entry `sources` list every assertion of the field from planned sources, with
    NO_VALUE / UNAVAILABLE and their detail;
  - location rows exist for every office group in every location field; ambiguous
    source offices add values to no row; not-requested fields are left unchecked;
  - D2-D11 use hand-built cases (gold_mini and caqh_mini share no office); D1 and
    D12 use the mini fixtures as the spec says.
  D13 (1,000 real providers, CAQH real, NPPES faked UNAVAILABLE): 11,161 CONFIRMED,
  10,947 DISCREPANCY, 48,794 CANNOT_BE_VERIFIED rows; per-field table in the PR.
  Real trial (one provider, CAQH + NPPES): HITL_PENDING, 7 entries CONFIRMED, 8
  DISCREPANCY, 14 CANNOT_BE_VERIFIED; degree confirmed by NPPES after CAQH's
  NOT_COMPARABLE (V2).
