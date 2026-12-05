# Plan: spec 08 Part B, the numbers

## Context

Part A gives hand-checked labels. Part B turns labels plus the agent's findings
into the numbers: how often it is right, how many wrong Gold values it catches,
how often it says nothing, and whether it ever auto-closed a case with a wrong
value. Pure code, made-up test cases only; it doesn't need your labels.

Branch `feat/08b-eval-metrics`, from `main` if Part A has merged, else stacked on
`feat/08a-eval-inputs`. **First step after approval:** copy this plan to
`docs/plan/2026-12-05-day8-eval-metrics.md`.

## Files

`agent_plane/eval/metrics.py` (no file or network access):

- Input per provider: its eval id, labels (`labels.Label`), findings (finding key
  → status, score, whether the recommendation matches) and the case route.
- `recommended_match(field, recommended, right_value)`: uses the spec 04
  comparator for the field. Part C calls it on your laptop, so values never
  leave it.
- `evaluate(providers) -> EvalResult` (frozen, saves to JSON): the B2 numbers
  overall, per field, and again for `eval-01`..`eval-10`. Every rate keeps its
  two counts and shows "7 of 9" or "n/a"; accuracy has a 95% Wilson interval;
  UNKNOWN labels are left out and counted.

Docs: spec Progress, `plan.md`, `CLAUDE.md`.

## Choices the spec leaves open

- **A labelled finding the agent didn't report is an error**, not "no answer".
  It almost always means a wrong representation or a changed Gold file, and
  counting it as silence would quietly spoil the numbers.
- Fix accuracy: no recommendation counts as not fixed. A recommendation that only
  adds a middle name counts as fixed. `practice_locations` has no comparator, so
  it is left out of that one number.
- Score gap uses answered findings that have a score; "n/a" if there are no right
  or no wrong ones.

## Tests first (`agent_plane/tests/test_eval_metrics.py`)

The B5 cases with hand-worked answers (answered 5 of 6, accuracy 5 of 5, catch
1 of 2; a confirmed wrong value; the phone fix; unsafe auto-confirm; UNKNOWN and
empty denominators; Wilson for 5/5 and 50/60; first 10), plus the choices above,
the same input giving the same output, and a JSON round trip. I run them and show
them failing before writing `metrics.py`.

## Verification

`pytest`, `ruff`, `ruff format --check`, `mypy`. Nothing else to run: no data and
no services.
