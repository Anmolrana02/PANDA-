# PANDA - Phase 1b handoff

Written 2026-12-04, later the same day as phase-1-handoff.md (that earlier
note lives only in the claude.ai Project, not in the repo). Where the two
disagree, this file wins.

## What was decided

1. Build the 13 "first build" fields first: the 12 fields with active client
   rules + `npi_type` (its client rows are all inactive).
2. Our own source rules for 11 more fields + `npi_type`:
   `data_plane/policy/trust_supplement.csv` (decision 002). 5 fields stay
   PENDING_MENTOR and are reported as CANNOT_BE_VERIFIED / NO_SOURCE_RULE.
3. LangSmith instead of MLflow, inputs and outputs hidden (decision 003).
4. One feature spec per code file for the skeleton: 02a-state, 02b-flow,
   02c-checkpointer, 02d-run-case, 02e-tracing.

## What must change in code before graph/state.py

- 00b-trust-supplement-loader.md - loader reads our supplement.
- 01c-contract-updates.md - field_catalog (rule origin), search_plan,
  evidence, validation_report (supplement_version, rule_origin,
  NO_SOURCE_RULE). Teammate must agree.
- LangSmith switch (decision 003): .env.example, docker-compose, pyproject,
  .gitignore.

## Next

Write `docs/specs/02a-state.md`, then build graph/state.py.

## Not updated on purpose

`scaffold_panda.py` - already run in Phase 0; it never overwrites files, so
re-running it changes nothing. Its MLflow descriptions are out of date; ignore.