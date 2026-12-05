# Plan: spec 08 Part C, the LangSmith experiment

## Context

Part C runs the eval providers through the agent and scores the answers against
your labels, as one LangSmith experiment per code version and source set. It can
be built and tested now; real numbers appear once you have filled in labels.

Branch `feat/08c-run-eval`, from `main` if Part B has merged, else stacked on it.
**First step after approval:** copy this plan to
`docs/plan/2026-12-05-day8-run-eval.md`.

## Where the spec is wrong

D8 says a re-run costs no credits and gives the same evidence. Only Firecrawl
pages and searches are reused. **Gemini is called again every run** (about 20
calls for 10 providers with web sources, and its answers can differ), and NPPES
is asked again (free). I'd record this and leave the adapters as they are.

## Files

- `agent_plane/eval/run_eval.py`:
  `python -m agent_plane.eval.run_eval [--sources caqh,nppes] [--count 10]
  [--cache-days 3650] [--offline]`
  - syncs dataset `panda-eval` with your labels: adds and updates, never deletes;
  - runs each case through the spec 07 runtime, memory checkpointer, a report
    store that saves nothing; returns only ids, finding keys, statuses, scores,
    match yes/no, route and case score;
  - per-field feedback, the B2 numbers as summary scores, experiment metadata;
  - writes `.cache/panda/eval/<experiment>.json` for Part D.
- `.env.example` (`PANDA_EVAL_DATASET`), README, spec Progress, `plan.md`,
  `CLAUDE.md`. No new dependency.

## Choices

- **Sources default to `caqh,nppes`**, so a run spends no credits unless you ask
  for web sources.
- **Privacy is forced, not left to `.env`:** the experiment's LangSmith client
  always hides run inputs and outputs and error messages, as case traces do.
- **A case that fails stops the numbers:** the command names the eval id and
  error type, exits 1 and writes no result file. A partial score would mislead.
- The result file also counts unavailable source answers, since those look like
  "no answer" in the numbers.
- `--offline` makes no LangSmith call at all, tracing included.

## Tests first (`agent_plane/tests/test_run_eval.py`)

The C9 list with a fake runtime and a fake LangSmith client, plus: failure
handling, the dataset sync twice changes nothing, and a **privacy test** that
runs an experiment against a fake LangSmith server on your machine and searches
every byte sent for NPIs, names and values. If LangSmith's runner can't be driven
by a fake server, I'll say so and rely on the real check below.

## Verification (approving this approves it)

- `pytest`, `ruff`, `ruff format --check`, `mypy`.
- **Offline run on your 10 providers**, sources `caqh,nppes`: sends 10 NPIs to
  NPPES. No Firecrawl, Gemini or LangSmith.
- **One real experiment on 2 providers**, sources `caqh` only, in a throwaway
  dataset `panda-eval-check`: uses your LangSmith key. I then read back what
  arrived, check it for NPIs and names, and delete the dataset and experiment.
- Not run by me: the full experiment with web sources. That costs credits (at
  most about 100 Firecrawl credits and 20 Gemini calls for 10 providers) and
  waits for your labels.
