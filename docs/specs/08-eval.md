# Feature spec: 08 - evaluation on hand-checked providers (LangSmith experiment) and the demo pass

Save as `docs/specs/08-eval.md`.
Owner: Anmol (solo). Phase in plan.md: 8. Status: draft v1 (2026-12-05 10:40).
Checked against the repo (main @ 819e703), the real Gold/CAQH files and
langsmith 0.16.8 (the locked version; see "Checked facts").
One spec per phase, **one PR per part**: A → B → C → D.
Parts A and B can start now. Part C needs spec 05 (scores and routes).
Run the experiment again after spec 06 to show what web evidence adds.

## What Phase 8 delivers

- A fixed, fair list of providers to check by hand, and a sheet that makes
  checking quick.
- Honest numbers: how often the agent is right when it confirms a Gold
  value, how many wrong Gold values it catches, how often it says nothing,
  and whether it ever auto-closed a case that had a wrong value.
- The numbers run as a **LangSmith experiment** (one per code version and
  source setup), and go into `docs/eval-results.md` and the README.
- The demo pass: 5 providers end to end, and a check that traces show what
  they should.

## Decisions

Claude's defaults unless marked [Anmol]. Change any before building.

- D1. **Size: 10 providers today, 20 later, with nothing redone** [Anmol].
  The picker makes one fixed, ordered list of 20; "10" is simply its first
  10, and the first 10 are balanced on their own. Growing to 20 = run the
  picker and the sheet with `--count 20`: labels already made are kept, only
  new rows are added, and the LangSmith dataset gets 10 more examples.
  Every result is also reported for "the first 10", so today's numbers and
  later numbers can be compared directly.
- D2. **What gets checked: 13 findings per provider.** The 13 first-build
  fields; location fields only on the provider's **first Gold office** (in
  Gold's order). Per provider: npi_type, provider_name, provider_suffix,
  gender, degree, specialty, role, plus practice_locations,
  practice_address, location_name, phone, website, accepting_new_patients on
  that office. 10 providers ≈ 130 checks (about 2 hours).
- D3. **What a label says:** is Gold's value right in the real world today?
  `RIGHT`, `WRONG` (with the right value when you found it) or `UNKNOWN`
  (you couldn't tell). UNKNOWN rows are left out of every number (and
  counted, so the README says how many).
- D4. **Blind checking:** the sheet shows Gold's value and helpful links,
  never the agent's answer, so the labels aren't nudged by it.
- D5. **How the agent's answer is read:** CONFIRMED = "Gold is right";
  DISCREPANCY or FATAL_FLAW = "Gold is wrong"; CANNOT_BE_VERIFIED = "no
  answer".
- D6. **Picking providers** (measured counts of eligible providers in
  brackets): only providers with at most 4 Gold offices and an address on
  the first office; the first four groups are INDIVIDUAL providers. Quotas
  for the 20: CAQH + website 8 (143), CAQH only 6 (518), website only 3
  (10), neither 2 (119), ORGANIZATION 1 (4 eligible of 7, none in CAQH).
  Inside each group the order is by sha256 of seed + NPI (seed 2026), and
  the list takes one from each group in turn until the quotas are full, so
  every prefix is balanced. Same seed → same list.
- D7. **Privacy:** the provider list and labels hold NPIs and Gold facts,
  so they stay on the laptop (gitignored, like the CSVs). LangSmith gets
  only `eval-01`... ids, finding keys (field + office id) and the words
  RIGHT/WRONG and the agent's statuses: no NPIs, names or values (same rule
  as 02e's hidden traces).
- D8. **Repeatable and cheap:** eval runs use the NPPES and web caches with
  a very long life (`--cache-days 3650` by default), so a re-run costs no
  credits and gives the same evidence. First run with web sources on:
  at most about 10 × (3 page scrapes + 1 search with 5 pages) Firecrawl
  calls and about 20 Gemini calls.
- D9. **Two runs for the README story:** sources `caqh,nppes` and all four
  sources (after spec 06), as two experiments on the same dataset.

---

## Part A - the provider list, the checking sheet and the labels (agent_plane/eval/)

A1. Folder `data_plane/eval/` (gitignored, like `data_plane/seed/*.csv`;
    a committed `README.md` inside says what goes there).
A2. `pick_providers.py --count N [--seed 2026]` writes
    `data_plane/eval/eval_set.csv`: `eval_id` (`eval-01`...), `npi`, `group`,
    in list order (D6). Rules:
    - N must be ≤ 20 (the quotas' total);
    - if the file exists, its rows must equal the first rows of the new
      list (else stop: "eval set changed; use the same seed"); new rows are
      appended. So `--count 10` today and `--count 20` later agree.
A3. `label_sheet.py` writes/extends `data_plane/eval/labels.csv`, one row
    per D2 finding of every provider in the eval set:
    `eval_id, npi, finding_key` (`FindingKey.to_str()`), `field`,
    `office` (the Gold office's address, for your eyes only), `gold_value`,
    `truth` (empty), `right_value`, `evidence_url`, `note`, `checked_on`,
    and three helper link columns: the NPPES registry page for the NPI, the
    Gold website of that office (if any), and a Google search link for
    "first last city". Existing rows are never changed; rows for new
    providers are added at the end. The finding keys come from the same
    code as reports (spec 04), so they match the agent's findings exactly.
A4. `labels.py`: `Label` (frozen Pydantic: `truth` RIGHT/WRONG/UNKNOWN,
    WRONG may carry `right_value`) and `load_labels(path) ->
    dict[eval_id, dict[finding_key, Label]]`. Rows with an empty `truth` are
    "not checked yet" and skipped with a count. A `truth` outside the three
    words, or a finding key not in D2's list, stops with the row number.
A5. How to check (written into `data_plane/eval/README.md` and the main
    README): open the links, decide RIGHT/WRONG/UNKNOWN from what a careful
    person can confirm today (NPPES for npi_type, name, gender; the
    practice's own site or a recent listing for office facts), paste the URL
    you relied on in `evidence_url`.
A6. Tests (`agent_plane/tests/test_eval_inputs.py`, gold_mini-style fake
    Gold with enough providers per group):
    - same seed → same list; first 10 of `--count 20` = `--count 10`;
    - each prefix of 5, 10 and 20 has at least one provider from every
      group that has quota left;
    - providers with 5 offices or no first-office address are never picked;
    - extending 10 → 20 keeps the first 10 rows of both files byte for byte;
    - 13 sheet rows per provider; no agent output in the sheet;
    - loader: bad truth word / unknown key → error with the row number;
      empty truth → skipped and counted;
    - `seed`: the real picker gives 20 providers with the D6 quotas (print
      the groups in the PR, not the NPIs).

---

## Part B - the numbers (agent_plane/eval/metrics.py, pure)

B1. Input: for each provider, its labels and the agent's findings
    (finding key → status, recommended value, score) and the case route.
    Output: a frozen `EvalResult` with the counts behind every rate.
B2. Over all labelled findings with truth RIGHT or WRONG:
    | Number | Meaning |
    |---|---|
    | answered rate | share not CANNOT_BE_VERIFIED |
    | accuracy | right answers ÷ answered (CONFIRMED on RIGHT, flagged on WRONG) |
    | confirm precision | CONFIRMED on RIGHT ÷ all CONFIRMED |
    | catch rate | WRONG values flagged ÷ all WRONG values (a CANNOT_BE_VERIFIED counts as missed) |
    | flag precision | flagged on WRONG ÷ all flagged |
    | fix accuracy | flagged WRONG rows whose recommended value matches `right_value` (spec 04 comparator for that field) ÷ flagged WRONG rows that have a `right_value` |
    | unsafe auto-confirms | cases routed `auto_confirm` that have any WRONG label: **must be 0** |
    | score gap | average score of right answers − average score of wrong answers (should be > 0) |
B3. Each number also per field, and again for "first 10" (D1). Every rate
    comes with its count ("7 of 9"); a rate with a zero denominator is
    "n/a", never 0. Accuracy also gets a 95% Wilson interval, because 130
    findings is a small sample and the README should say so.
B4. Pure: no I/O, the same output for the same input.
B5. Tests (`agent_plane/tests/test_eval_metrics.py`), small made-up cases
    with hand-worked answers:
    - 4 RIGHT all CONFIRMED + 2 WRONG (1 flagged, 1 CANNOT_BE_VERIFIED) →
      answered 5/6, accuracy 5/5, catch rate 1/2, flag precision 1/1;
    - a CONFIRMED on a WRONG value lowers confirm precision and accuracy;
    - recommended "(401) 432-1000" vs right value "401-432-1000" → fix
      counted as right (phone comparator);
    - an auto_confirm case with one WRONG label → unsafe auto-confirms 1;
    - UNKNOWN labels change nothing; zero denominators → "n/a";
    - Wilson interval for 5/5 and for 50/60 matches a worked value;
    - "first 10" numbers use only eval-01..eval-10.

---

## Part C - the LangSmith experiment (agent_plane/eval/run_eval.py)

C1. Command:
    `uv run python -m agent_plane.eval.run_eval [--sources caqh,nppes]
    [--count 10] [--cache-days 3650] [--offline]`.
C2. **Dataset** `panda-eval` (setting `PANDA_EVAL_DATASET`): one example per
    eval id, `inputs = {"eval_id": "eval-03"}`,
    `outputs = {"truth": {finding_key: "RIGHT" | "WRONG"}}` (UNKNOWN left
    out), metadata `{"group": ...}`. Before each run the command syncs the
    dataset with `labels.csv`: adds missing examples, updates changed
    truths (LangSmith keeps dataset versions, so old experiments stay tied
    to the labels they used). Nothing else is uploaded (D7).
C3. **Target:** reads `eval_set.csv` locally to turn the eval id into the
    NPI, runs the case through the spec 07 runtime with the **memory
    checkpointer** and a **fake report store** (eval runs never write to
    Postgres), case id `eval-<short experiment id>-<eval id>`, the chosen
    sources, and the long cache life (D8). It returns only:
    `{"statuses": {key: status}, "scores": {key: score | None},
    "recommended_match": {key: bool | None}, "route": ..., "case_score": ...}`.
    `recommended_match` is worked out inside the target (comparing with the
    local `right_value`), so no values leave the laptop.
C4. **Evaluators:** per example, feedback `agree.<field>` (1 = right
    answer, 0 = wrong answer; no feedback for CANNOT_BE_VERIFIED or
    unlabelled findings) and `answered.<field>`; summary evaluators give
    every B2 number, overall and "first 10" (keys like `accuracy`,
    `catch_rate`, `unsafe_auto_confirms`, `accuracy.first10`).
C5. **Experiment** name prefix `panda-<code_version>-<sources>`; metadata:
    code_version, policy_version, planner and adapter versions, Gold and
    trust versions, enabled sources, count, cache days. `max_concurrency` 2
    (Gemini and Firecrawl rate limits).
C6. Tracing stays as 02e set it (hidden inputs and outputs, anonymized
    errors): each case's trace sits under the experiment.
C7. `--offline`: runs the same evaluation with `upload_runs=False` (no
    LangSmith calls; marked beta in langsmith 0.16.8, checked working) and
    prints the table. Used by tests and when there is no key.
C8. Every run also writes `.cache/panda/eval/<experiment>.json` (the
    `EvalResult`, ids only), so Part D can export without LangSmith.
C9. Tests (`agent_plane/tests/test_run_eval.py`, offline, fake runtime):
    - dataset sync builds the right examples from a labels file, and holds
      no NPI or value (checked by a search of everything it would upload);
    - target output has no NPI, name or value;
    - evaluators give the expected feedback for a made-up case;
    - adding 10 providers adds 10 examples and changes none;
    - `live` (skipped by default, needs `LANGSMITH_API_KEY`): one real
      experiment on 2 examples appears with its summary scores.

---

## Part D - results, README and the demo pass

D1. `export.py [--experiment <name> | --latest]` reads the local JSON (C8)
    and writes `docs/eval-results.md`: date, versions, sources, providers
    checked, findings labelled / UNKNOWN, the B2 table overall and per field,
    "first 10" numbers, the Wilson interval, and one plain paragraph on what
    the numbers mean and their limits (small sample, labels by one person).
    It also replaces the block between `<!-- eval:start -->` and
    `<!-- eval:end -->` in README.md with the headline lines. No NPIs
    anywhere (a test checks the output for 10-digit numbers).
D2. **Demo pass** (plan.md Phase 8): `demo_run.py --count 5` runs the first
    5 eval providers through the case opener + dispatcher (spec 07) on the
    local compose stack and prints route, case score, coverage and the
    number of staged actions per case (ids only). Expected and fine: most
    cases HITL_PENDING (old CAQH data, spec 05).
D3. **Trace check** (plan.md Phase 8): a test on 02e's trace config asserts
    the metadata keys (case id, Gold version, trust versions, supplement
    version, code_version, policy_version) and that inputs and outputs are
    hidden; the README lists what a reviewer of the trace sees (steps,
    sources called, Gemini calls with tokens and cost, no provider data).
D4. README: "How good is it?" section (the eval block), "How the evaluation
    works" (labels, blind sheet, the numbers in B2, how to grow 10 → 20),
    and the demo steps.
D5. Tests: export on a made-up result matches a saved expected file; no
    10-digit numbers in the export; the README block is replaced, not
    duplicated, when run twice.

## How to grow from 10 to 20 later (no code change)

1. `uv run python -m agent_plane.eval.pick_providers --count 20`
2. `uv run python -m agent_plane.eval.label_sheet` (adds 130 empty rows)
3. Fill the new rows in `data_plane/eval/labels.csv`.
4. `uv run python -m agent_plane.eval.run_eval --count 20` (dataset gets 10
   more examples), then `export.py --latest`.
The "first 10" numbers in the new results line up with today's.

## Progress

- Part A done (2026-12-05): `pick_providers.py`, `label_sheet.py`, `labels.py`,
  `data_plane/eval/README.md`.
  - "Website" in D6 means any office has one (matches the counts in fact 2).
  - The eval CSVs are also kept out of the Docker image (it copies all of
    `data_plane`) and denied to Claude.
  - `right_value` for `provider_name` and `practice_address` must have the
    shape of `gold_value`; the loader checks it.
  - `load_labels` returns `LoadedLabels(labels, not_checked)`. It also refuses a
    repeated row and a `right_value` on RIGHT or UNKNOWN; truth may be any case.
  - For `practice_locations` the sheet's `gold_value` is the office's address.
  - `uv run python -m agent_plane.eval.labels` checks the sheet.
  - The real list of 10 was made: caqh_web 3, caqh_only 2, web_only 2,
    neither 2, organization 1.

- Part B done (2026-12-05): `agent_plane/eval/metrics.py`.
  - A labelled (RIGHT or WRONG) finding the agent didn't report raises an error,
    as does a provider listed twice.
  - `recommended_match`: no recommendation is "not fixed"; adding only a middle
    name counts as fixed; `practice_locations` is left out (no comparator).
  - Score gap uses answered findings with a score.
  - `EvalResult.everyone` holds all providers (`all` is a Python word).

- Part C done (2026-12-05): `agent_plane/eval/run_eval.py`.
  - D8 corrected: a re-run reuses Firecrawl pages and searches only. Gemini is
    called again (its answers can differ) and so is NPPES (free).
  - Sources default to `caqh,nppes`.
  - LangSmith's runner puts the last commit's author name and email on every
    experiment; this is switched off for our runs.
  - Run inputs, outputs and error messages are always hidden. Offline runs queue
    nothing for upload.
  - A failed case means no numbers and no result file.

- Part D done (2026-12-05): `export.py`, `demo_run.py`.
  - D3 as it really is: a trace shows web page counts and Gemini token counts,
    but no cost, and showed nothing for CAQH or NPPES. The collect step now adds
    `evidence-sources` (answers and unavailable per source; "not found" counts
    as an answer).
  - `export` refuses when nothing is labelled, and when its text would hold a
    10-digit number. `docs/eval-results.md` is made by the first real export.
  - `demo_run` talks to an opener that is already running and uses its sources.
  - Demo pass on 5 eval providers, CAQH only: all 5 ended HITL_PENDING. Their
    traces held the versions, the 7 steps and `evidence-sources`, with no
    inputs, outputs or NPI-like numbers. Gemini calls were not exercised.
- Still open: publishing the numbers, after the hand check.

## Checked facts (2026-12-05)

1. `validation.csv` (the client's sample reports) can't serve as labels:
   only 10 of its 100 records parse, and none of those 10 NPIs is in our
   Gold file. Hence hand-checking.
2. Gold groups (all 1000 providers): CAQH + website 189, CAQH only 643,
   website only 18, neither 150; the 7 ORGANIZATION providers are not in
   CAQH. Eligible under D6 (INDIVIDUAL, at most 4 offices, first office has
   an address): 143 / 518 / 10 / 119, plus 4 ORGANIZATION. Gold providers
   have 2 to 17 distinct offices (846 of 1000 have at most 4).
3. langsmith 0.16.8 (uv.lock): `aevaluate(target, data, evaluators,
   summary_evaluators, experiment_prefix, metadata, max_concurrency,
   upload_runs, ...)`. An evaluator written as
   `(inputs, outputs, reference_outputs)` may return
   `{"results": [{"key": ..., "score": ...}, ...]}`; summary evaluators
   take `(outputs, reference_outputs)`. Ran locally with
   `upload_runs=False`: per-example results came back without any server.

## Files

- A: `agent_plane/eval/pick_providers.py`, `label_sheet.py`, `labels.py`,
  `data_plane/eval/README.md`, `.gitignore` (`data_plane/eval/*.csv`), tests
- B: `agent_plane/eval/metrics.py`, `agent_plane/tests/test_eval_metrics.py`
- C: `agent_plane/eval/run_eval.py`, `agent_plane/tests/test_run_eval.py`,
  `.env.example` (`PANDA_EVAL_DATASET=panda-eval`)
- D: `agent_plane/eval/export.py`, `demo_run.py`, `docs/eval-results.md`,
  README, tests
- `docs/spec.md` section 12 (the evaluation line: 10 now, 20 later),
  `docs/plan.md` (Phase 8 lines)

## Out of scope

- A second person checking the labels (the README says labels are by one
  person).
- Checking all 24 fields (D2 keeps the 13 first-build fields; adding fields
  later is a change to D2's list plus new sheet rows).
- An LLM judge: the labels are human, the comparison is plain code.

## Open (Claude's defaults: change before building if you disagree)

- D2-D9 above. D1 was decided by Anmol (10 now, 20 later without rework).