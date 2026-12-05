# Plan - spec 04 Part B: normalizers and comparators (day 5, 2026-12-05)

## Context

Part D's validation step needs one question answered for every field: does this
Gold value agree with this source value? Part B answers it with pure functions
and no I/O:
- `normalizers.py` holds the shared cleanup (text, words, lists, yes/no, phone,
  zip, street, hours);
- `comparators.py` holds `compare(field_name, gold_text, evidence_text) -> Comparison`,
  with one rule per field (spec table "Per-field rules").

Empty values are not handled here; Part D handles them.

Branch `feat/04b-comparators`, stacked on `feat/04a-reason-codes`, so it carries
Part A's docs (the CLAUDE.md rule now says Claude Code writes these files). The
PR is opened after Part A merges, so its diff will show Part B only.

## What I checked in the data (shapes and distinct values only)

- Raw values follow spec 03 decision 9 on both sides:
  - one column: plain text;
  - several columns: JSON `{column: value}`.
- Gold location columns are lists per office. A Gold provider-level field built
  from them is JSON:
  - role: `["Specialist", "Specialist"]`;
  - specialty: `{"primary_specialty": [...], "additional_specialties": [...]}`.
- CAQH hours come in the two layouts the spec names, plus `null` and `None`
  entries. Gold hours always look like `MON: 0800;1700 | ... | WEEKDAY: ...`.
- NPPES `sex` is "F" or "M"; Gold says "female" or "male".

## Gaps in the spec, filled with defaults (change any of them)

1. **Gender from NPPES:** F → FEMALE and M → MALE, before comparing. Without
   this, every NPPES gender would be a MISMATCH. It fits decision 4 ("wording
   cleaned up first").
2. **practice_locations:** it has no row in the table because it is office
   matching (Part C). `compare` raises `ValueError` for it, like a PENDING_MENTOR field.
3. **JSON values:**
   - Text that parses as JSON (a list or an object) is read as all of its text
     leaves, with nulls skipped.
   - Text that isn't JSON is one value. For example, CAQH `{8:30 AM, ...}` starts
     with `{` but isn't JSON.
4. **Word-overlap fields** (specialty, board_certifications, medical_school):
   - values split on `|` and `;`, never on commas, on both sides (CAQH
     "Social Worker, Clinical" is one specialty);
   - a value with no words left after stop words (e.g. "General Practice")
     overlaps only when its `clean_text` equals an evidence value's.
5. **Names:** spaces are ignored too ("MARY ANN" = "MARYANN"), following decision
   10's "case, spaces and punctuation are ignored".
6. **Malformed input:** provider_name or practice_address text that isn't a JSON
   object raises `ValueError`. That would be a bug in an adapter or the Gold
   reader, not data.
7. **Hours:**
   - A pair whose open and close are both midnight counts as no hours (D1), as
     does a day with only one of the two times.
   - Unrecognised pieces are skipped. If nothing is recognised, the result is
     "no hours", so the outcome is NOT_COMPARABLE.
8. **provider_suffix:** "OTHER" on either side → NOT_COMPARABLE (the spec says
   evidence; Gold never has it).

## Step 1 - failing tests (then stop)

`agent_plane/tests/test_comparators.py`, names made up, no seed data:
- every pair in the spec's acceptance table, plus the three normalizer examples;
- for every field in the table: at least one MATCH and one MISMATCH, plus a
  NOT_COMPARABLE where the rule allows one;
- normalizers on their own:
  - `clean_text`, `words`, `words_overlap` (WORK/WORKER yes; PSYCHIATRY/PSYCHIATRIC
    yes; PSYCHIATRY/PSYCHOLOGY no; a 3-letter prefix no);
  - `split_list`, `yes_no`;
  - `phone_digits` (10 digits; 11 starting with 1; too short → None);
  - `zip5`, `street_key` (suite, `#`, APT dropped), `address_key`;
  - both hour parsers on every layout, including the empty forms (D1);
- the defaults above: NPPES "F" = "female"; practice_locations and an unknown
  field raise; JSON-looking CAQH hours still parse; malformed name JSON raises;
- `Comparison` is frozen.

The tests fail first on the missing imports.

## Step 2 - code (then stop)

- `normalizers.py`: the functions from the spec's "Shared cleanup" list.
- `comparators.py`:
  - `ComparisonOutcome` (MATCH, MISMATCH, NOT_COMPARABLE, GOLD_MISSING_PART);
  - the frozen `Comparison(outcome, gold_clean, evidence_clean)`;
  - `compare` dispatching through a read-only table of field → rule, plus one
    small function per rule;
  - all stop words and word-shortening lists as module constants.
- The old "HAND-WRITTEN" docstrings in both files are replaced.
- `agent_plane/tests/test_validation.py` is a one-line empty placeholder, so I
  leave it for Part D.

## Step 3 - verify and close out (then stop)

- pytest (with Postgres), ruff, ruff format, mypy.
- Tick Part B in the spec's Progress and in plan.md, add a session-log line,
  update the CLAUDE.md phase line, and list the defaults above in the spec's
  Progress notes.
- Stop for "commit, push".
