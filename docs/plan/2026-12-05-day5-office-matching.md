# Plan - spec 04 Part C: office matching (day 5, 2026-12-05)

## Context

Location fields (phone, hours, website...) are compared office by office.
Before Part D can compare, it must know which source office is which Gold
office. Part C builds that map:
`match_offices(gold, assertions) -> OfficeMap`, in
`agent_plane/graph/validation/office_audit.py`. It is pure, with no I/O.

Branch `feat/04c-office-matching`, stacked on `feat/04b-comparators` (Part C
uses `address_key` and the name cleanup from Part B). The PR is opened after
Part B merges.

## Measured on the real data (counts only)

- CAQH has 2,876 offices, and every one has its own office id.
- By `address_key` (street + zip-5):
  - 1,458 match exactly one Gold office (the spec measured 1,446);
  - 316 match several;
  - 882 match none;
  - 220 have no usable street or zip.
- So the spec's "about half" holds.

## Shapes (frozen Pydantic models)

- `OfficeStatus`: MATCHED, AMBIGUOUS, NOT_REPORTED, REPORTED_ONLY.
- `OfficeGroup(group_id, context: LocationContext, status)`.
- `OfficeAssignment(source_id, office_id, group_id: str | None, candidates: tuple[str, ...])`.
  - `group_id` is None when the office is ambiguous.
  - `candidates` holds the Gold group ids it was ambiguous between, for Part D's
    AMBIGUOUS_MATCH rows and for debugging.
- `OfficeMap(groups: tuple[OfficeGroup, ...], assignments: tuple[OfficeAssignment, ...])`
  with `group_of(source_id, office_id) -> str | None`.
  - The spec's "assignment" mapping becomes a tuple plus a lookup, because a
    dict keyed by models doesn't serialise.

## Rules (spec C1-C6) and the gaps, filled with defaults

1. A source office is `(source_id, location_ref.practice_location_id)`. Its
   address is that office's FOUND `practice_address` assertion. Assertions
   without a `location_ref` (e.g. CAQH "lists no offices") are skipped.
2. **Default:** an office whose `practice_location_id` is None is identified by
   its `display_address`. That never happens in CAQH today, but other sources
   may do it.
3. **Default:** "no usable address" means one of:
   - no FOUND `practice_address`;
   - text that isn't a JSON object;
   - an empty `street_key`;
   - no `zip5`.

   Such an office is ambiguous (C1) with no candidates, so it marks no Gold
   group AMBIGUOUS. It isn't "between" particular offices.
4. **Default:** a Gold office with no usable address can't be a candidate. It
   ends up NOT_REPORTED unless something else matches it.
5. C2 tie-break: the cleaned `location_name` must be equal on both sides.
   - The source name comes from `location_ref.location_name`.
   - "Cleaned as in the comparators" means `clean_text` plus dropping a trailing
     INC/LLC/PC... To share it, I move Part B's private `_company` into
     `normalizers.py` as a public `company_name`, and comparators use it. No
     behaviour change.
6. C3:
   - Reported-only offices share a group by `address_key`, across sources.
   - The group's context comes from the first source office seen:
     `location_ref.display_address` (the adapters already build it the
     skeleton's way) and the source's name, with `practice_location_id` None.
   - "First seen" follows assertion order (bundles in plan order).
7. **Gold group contexts** reuse the skeleton's `_at_location` /
   `_location_context` (`agent_plane/graph/skeleton_steps.py`). They become
   public (`office_values`, `location_context`) so office_audit imports them
   instead of copying them. Renaming them is the only change to that file.
8. C4/C5/C6 as written. Several offices from one source may share a group.
   The output order is Gold groups in Gold order, then reported-only groups in
   first-seen order; assignments come in first-seen order.

## Step 1 - failing tests (then stop)

`agent_plane/tests/test_office_audit.py`, with made-up Gold records and CAQH-shaped
assertions built by small helpers:
- C1-C6 from the spec's table;
- C7 `seed`: every real Gold provider through the real CAQH adapter. It must
  run, and between 40% and 60% of CAQH offices must be MATCHED;
- extra tests for the defaults:
  - an office with no address is ambiguous with no candidates and marks no
    Gold group;
  - a Gold office without an address is never a candidate;
  - an office id of None falls back to the display address;
  - two sources reporting the same new address share one group, and the first
    one seen gives the context;
  - two offices of one source assigned to the same Gold group;
  - the same input in gives the same output, and the model is frozen;
  - assertions without a `location_ref` are ignored.

The tests fail first on the missing import.

## Step 2 - code (then stop)

- `office_audit.py`: the models, `match_offices` and small helpers (`_source_offices`,
  `_gold_keys`, `_pick`, `_reported_only`).
- `normalizers.company_name`, with comparators switched to it.
- skeleton_steps: the two helpers renamed to public names.

## Step 3 - verify and close out (then stop)

- pytest (with Postgres and seed), ruff, ruff format, mypy.
- Tick Part C in the spec Progress (with defaults and the C7 count), plan.md,
  session log, CLAUDE.md phase line, memory.
- Stop for "commit, push".
