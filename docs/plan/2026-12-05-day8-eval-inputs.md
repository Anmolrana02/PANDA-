# Plan: spec 08 Part A, provider list, checking sheet and labels

## Context

Phase 8 measures how often the agent is right, against providers you check by
hand. Part A makes the fixed list of providers and the sheet you fill in. It is
first because your checking (about 2 hours for 10 providers) can then start
while Parts B-D are built. One PR per part: A, B, C, D.

I checked the spec against the real Gold and CAQH files (counts only): its
eligible numbers (143 / 518 / 10 / 119, plus 4 organizations) match when
"website" means any office has one.

Branch `feat/08a-eval-inputs`. Part E of Phase 7 isn't on `main` yet, so it is
stacked on `feat/07e-azure` (from `main` if that has merged). **First step after
approval:** copy this plan to `docs/plan/2026-12-05-day8-eval-inputs.md`. Your
`docs/specs/08-eval.md` is committed with this part.

## Files

- `agent_plane/eval/pick_providers.py` (A2, D6): the ordered list of 20, written
  as far as `--count` to `data_plane/eval/eval_set.csv`; an existing file must be
  the start of the new list; rows are only appended.
- `agent_plane/eval/label_sheet.py` (A3, D2): 13 rows per provider in
  `data_plane/eval/labels.csv`, with three helper links. Finding keys come from
  `common/finding_key.py`, the fields from `first_build_fields()`, the Gold text
  from `gold_value` / `office_values`, as reports do. Needs
  `PANDA_REPRESENTATION`. The file opens cleanly in Excel.
- `agent_plane/eval/labels.py` (A4): `Label` and `load_labels`.
- `data_plane/eval/README.md` (A5) and a short main README section.
- `docs/spec.md` section 12, `docs/plan.md`, spec Progress, `CLAUDE.md`.

## Privacy (additions to the spec)

These two files hold real NPIs and names, so besides `.gitignore`:
- **`.dockerignore` and the CI image check:** without this they would be copied
  into the agent image, which copies all of `data_plane`.
- a deny rule in `.claude/settings.json` so I can't read them.

## Where I differ from the spec

- `right_value` for a name or address must be written like `gold_value` (copy
  and edit). The loader checks this and names the row, so a typing mistake shows
  up now and not after all the checking.
- `load_labels` returns the labels together with the "not checked yet" count.
- The loader also refuses a repeated row, and accepts `right` as `RIGHT`.

## Tests first (`agent_plane/tests/test_eval_inputs.py`)

The A6 list on a made-up Gold file, plus the additions above and the two ignore
rules. One `seed` test runs the real picker and checks the quotas.

## Verification

- `pytest`, `ruff`, `ruff format --check`, `mypy`.
- Rebuild the image and check no eval CSV is inside.
- **Make your real files** (approving this approves it): run both commands with
  `--count 10` on your seed data. I print only how many providers fall in each
  group and the number of rows. Nothing leaves your machine.

## Your part afterwards

Fill `truth` in `data_plane/eval/labels.csv` for the 130 rows, without looking
at the agent's answers. Opening the helper links sends that provider's NPI or
name to NPPES, Google or the practice's site, from your browser.
