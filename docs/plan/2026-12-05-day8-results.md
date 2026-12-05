# Plan: spec 08 Part D, results, demo pass and trace check

## Context

Last part of spec 08. It turns a saved evaluation result into the published
numbers, shows 5 providers running end to end, and checks what a trace shows.
It can be built while your friend labels `eval-01`; the real numbers come later
with two commands and no code change. Parts A-C are on `main`.

Branch `feat/08d-results`, from `main`. **First step after approval:** copy this
plan to `docs/plan/2026-12-05-day8-results.md`.

## Where the spec promises more than traces show

D3 and `plan.md` say a reviewer of a trace sees "sources called, Gemini calls
with tokens and cost". Today:

- web sources and Gemini token counts appear;
- **CAQH and NPPES calls do not appear**;
- **cost is not shown** (LangSmith's cost column stays empty).

I propose: add one `evidence-sources` entry to each trace with counts per source
(answers and unavailable, numbers only), and have the README say "token counts,
not cost". No prices get hard-coded.

## Files

- `agent_plane/eval/export.py` `[--experiment <name> | --latest]`: reads
  `.cache/panda/eval/*.json`; writes `docs/eval-results.md` and replaces the
  README block between `<!-- eval:start -->` and `<!-- eval:end -->`.
  - Content as D1 lists it, with the counts of unavailable source answers.
  - **Refuses when nothing is labelled**, so no page of "n/a" gets published.
  - Refuses to write if its text holds a 10-digit number.
- `agent_plane/eval/demo_run.py` `[--count 5] [--url http://127.0.0.1:8100]`:
  opens the first eval providers on a **running** case opener, waits, then reads
  route, score, coverage and staged-action count from the report database.
  Prints eval ids and case ids only.
- Collect step: the `evidence-sources` trace entry (through the existing
  `record_numbers`).
- Docs: README ("How good is it?" saying "not measured yet" for now, how the
  evaluation works, demo steps, what a trace shows, a short architecture
  summary), spec 08 Progress, `plan.md`, `CLAUDE.md`. No new dependency.

`docs/eval-results.md` is **not** committed in this part: it is created by
`export` once real labels exist.

## Demo sources

The demo uses whatever sources the running case opener has. Your `.env` may
enable web sources, which spend credits, so the README says to start it with
`PANDA_ENABLED_SOURCES=caqh,nppes` unless you want them.

## Tests first (`agent_plane/tests/test_eval_export.py`, `test_demo_run.py`)

- Export of a made-up result matches a saved expected file; no 10-digit numbers;
  running twice replaces the README block; nothing labelled or no result file
  gives one error line.
- Demo against the real app with an in-memory registry and fake store: ids only
  in the output; a failed case or timeout is reported and exits 1.
- Trace: against the fake LangSmith server, a case trace has the pinned
  versions, code and policy version and `evidence-sources`, and no inputs or
  outputs.

## Verification (approving this approves it)

- `pytest`, `ruff`, `ruff format --check`, `mypy`.
- **Demo pass on 5 of your eval providers**, CAQH only, tracing on: starts the
  case opener locally with a throwaway key, saves 5 cases in your local
  database, then I delete those rows and stop the opener. Nothing goes to NPPES,
  Firecrawl or Gemini.
- **Read those 5 traces back** from your LangSmith project and report which of
  the promised items are there, and that no inputs, outputs or NPIs are. The
  traces stay in your project, like any case run.
- Not run: export on real numbers (no labels yet), web sources.
