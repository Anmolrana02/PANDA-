# The hand-checked evaluation set (spec 08)

The two CSVs here hold real NPIs and names. They are gitignored, kept out of the
Docker image and never uploaded. Back them up yourself: your checking is only
here.

- `eval_set.csv`: which providers, in order (`eval-01`...).
- `labels.csv`: 13 rows per provider for you to fill in.

## Make them

```
uv run --env-file .env python -m agent_plane.eval.pick_providers --count 10
uv run --env-file .env python -m agent_plane.eval.label_sheet
```

Later, `--count 20` adds 10 providers and keeps everything you filled in.

## How to check a row

Do not look at the agent's answers first.

1. Open the links in the row (`nppes_link`, `website_link`, `search_link`).
2. Ask: **is `gold_value` right in the real world today?**
3. In `truth` write `RIGHT`, `WRONG` or `UNKNOWN` (you couldn't tell).
   Judge only what a careful person can confirm today: NPPES for npi_type, name
   and gender; the practice's own site or a recent listing for office facts.
4. If `WRONG` and you found the right value, put it in `right_value`.
   For `provider_name` and `practice_address`, copy `gold_value` and edit it, so
   it keeps the same shape.
5. Paste the page you relied on into `evidence_url`; add the date in
   `checked_on`.

For `practice_locations` the question is whether the provider practises at that
office at all.

In Excel, save as **CSV UTF-8**. Find typing mistakes at any time with:

```
uv run python -m agent_plane.eval.labels
```

## Run the evaluation

```
uv run --env-file .env python -m agent_plane.eval.run_eval --offline
```

- `--offline` makes no LangSmith call. Without it, the run becomes an experiment
  on the `panda-eval` dataset: eval ids, finding keys, statuses and numbers only.
- Sources default to `caqh,nppes` (no credits). Add web evidence with
  `--sources caqh,nppes,provider_website,google_search`; that spends Firecrawl and
  Gemini credits. Pages are reused (`--cache-days`), Gemini is asked every time.
- `--count 20` once 20 providers are checked.
- The numbers are printed and saved in `.cache/panda/eval/`. If any case fails
  there are no numbers.

Step-by-step guide for a person checking the sheet: `docs/eval-labelling-guide.md`.
