# Plan - spec 04 Part A: two new reason codes (day 5, 2026-12-05)

## Context

Phase 4 (`docs/specs/04-validation.md`) makes the VALIDATE step real. Two outcomes
it produces have no reason code today:
- Gold and the source use words that can't be compared (degree LICSW vs MSW);
- a source office matched several Gold offices, or the source didn't say which
  office.

Part A adds `NOT_COMPARABLE` and `AMBIGUOUS_MATCH` to the report contract, allowed
only with CANNOT_BE_VERIFIED. It also removes the "hand-written" notes (decision 12:
Claude Code writes everything now). The spec says Anmol works alone from now on, so
this `common/` change needs no teammate sign-off.

Branch `feat/04a-reason-codes` from origin/main. Part A doesn't touch evidence
code, so it doesn't wait for the spec 03 Part D PR; Parts B-D do.

## Checked before planning

- `ReasonCode` and `ALLOWED_REASONS` are in `common/validation_report.py`; rule 13
  checks them (message `reason <code> is not allowed for <status>`).
- No test, fixture or doc counts or lists every reason code, so nothing else breaks.
- **FATAL_FLAW** allows `frozenset(ReasonCode) - {NO_SOURCE_RULE}`, so it gains
  both new codes automatically. That fits the rule's meaning ("any reason except
  NO_SOURCE_RULE", `docs/common-notes.md`), so I keep it. Say if FATAL_FLAW should
  exclude them.
- "Hand-written" appears in CLAUDE.md (layout lines 58-64 and the "How we work"
  rule) and docs/architecture.md (lines 128-134 and 234).

## Step 1 - failing tests (then stop)

In `common/tests/test_contracts.py`, using the existing `_sample` / `_row` helpers:
- **A4a:** the sample's `practice_locations` `addr:` row (CANNOT_BE_VERIFIED) with
  reason NOT_COMPARABLE is valid; the same with AMBIGUOUS_MATCH is valid.
- **A4b:** the degree row (CONFIRMED) with NOT_COMPARABLE is refused:
  `reason NOT_COMPARABLE is not allowed for CONFIRMED`.
- **A4c (extra):** the phone row (DISCREPANCY) with AMBIGUOUS_MATCH is refused,
  with the same message shape.
- **A4d (extra):** `ALLOWED_REASONS[CANNOT_BE_VERIFIED]` holds both new codes and
  CONFIRMED and DISCREPANCY hold neither.

## Step 2 - code and docs (then stop)

- `common/validation_report.py`: the two enum values with one-line comments, added
  to the CANNOT_BE_VERIFIED set.
- `docs/common-notes.md`: the two codes and when each is used.
- `docs/spec.md` section 13: mentor questions 12 (Gold holds licences, CAQH degrees:
  may degree be compared?) and 13 (what CAQH npi_type "Both" means).
- `CLAUDE.md`, `docs/architecture.md`: remove the HAND-WRITTEN marks and the rule
  text about them (decision 12). The `common/` rule stays, with "(spec 04: Anmol
  works alone from 2026-12-05; Anmol's say-so is enough)" added.

## Step 3 - verify and close out (then stop)

- pytest (with Postgres), ruff, ruff format, mypy.
- `docs/plan.md`: a Phase 4 "Part A" line ticked, "Now" -> Part B, session log.
  Tick Part A in the spec. Stop for "commit, push".
