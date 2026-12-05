# Filling the evaluation sheet

We check by hand what the directory says, then measure how often the agent
agrees. Start with **one provider, `eval-01` (13 rows)**, run the command, and
only then do the others.

## Rules first

- `labels.csv`, `eval_set.csv` and the seed CSVs hold real NPIs and names.
  Send them privately. Never commit them, post them or paste them into a chat
  or AI tool.
- Check by hand. Do not use an AI to fill the sheet: the numbers would then
  measure agreement between two programs.
- Do not look at any agent report or result for a provider before you have
  checked it, and do not change an answer to improve a number.

## 1. What you need

**To fill the sheet:** only `labels.csv` and a spreadsheet program. Fill it,
send it back, and skip to step 5 if someone else runs the command.

**To run the command too:**

1. Install Git and [uv](https://docs.astral.sh/uv/), then clone the repository.
   Until it is merged, use the branch: `git switch feat/08c-run-eval`.
2. In the repository folder run `uv sync`.
3. Copy `.env.example` to `.env`. No key is needed for the commands below.
4. Get these files from Anmol and put them here:

   | File | Folder |
   |---|---|
   | `gold_.csv`, `caqh_.csv`, `trust.csv` | `data_plane/seed/` |
   | `eval_set.csv`, `labels.csv` | `data_plane/eval/` |

Docker is not needed. Do not run `pick_providers`: the list is already made.

## 2. Open the sheet

Open `data_plane/eval/labels.csv`. Do the rows where `eval_id` is `eval-01`.

| Column | What it is | Do you edit it? |
|---|---|---|
| `eval_id`, `npi`, `finding_key` | identifies the row | **never** |
| `field` | what you are checking | no |
| `office` | which office the row is about | no |
| `gold_value` | what the directory says | no |
| `truth` | `RIGHT`, `WRONG` or `UNKNOWN` | **yes** |
| `right_value` | the correct value, only with `WRONG` | yes, if you found it |
| `evidence_url` | the page you relied on | yes |
| `note` | anything worth remembering | optional |
| `checked_on` | today's date, `YYYY-MM-DD` | yes |
| `nppes_link`, `website_link`, `search_link` | places to look | no |

Do not add, delete or rename columns or rows.

## 3. Decide each row

The question is always: **is `gold_value` right in the real world today?**

- `RIGHT`: a page you trust says the same. Small writing differences are still
  right (`St.` and `Street`, capital letters, phone punctuation).
- `WRONG`: a page you trust clearly says something else.
- `UNKNOWN`: you couldn't tell. This is a good answer. **Never guess**;
  `UNKNOWN` rows are left out of the numbers.

If `gold_value` is empty: `WRONG` if there really is a value, `RIGHT` if you can
confirm there is none, otherwise `UNKNOWN`.

| `field` | The question | Where to look |
|---|---|---|
| `npi_type` | individual or organization? | NPPES |
| `provider_name` | the provider's name | NPPES |
| `provider_suffix` | Jr, Sr, III and so on | NPPES |
| `gender` | gender | NPPES |
| `degree` | MD, DO, NP and so on | NPPES, practice site |
| `specialty` | what they practise | practice site, NPPES |
| `role` | their role as the directory states it | practice or plan listing |
| `practice_locations` | do they practise at this office at all? | practice site, recent listing |
| `practice_address` | the office's address | practice site, recent listing |
| `location_name` | the office's name | practice site |
| `phone` | the office's phone number | practice site |
| `website` | the office's website | open it; search |
| `accepting_new_patients` | taking new patients at this office? | practice site |

For office rows, check the office named in `office`, not another one. NPPES can
be out of date for addresses and phones, so prefer the practice's own site.

### Writing `right_value`

- Leave it empty unless `truth` is `WRONG`. Leave it empty if you know Gold is
  wrong but not what is right.
- For most fields type the value as you would expect to see it, for example
  `401-432-1000`.
- For `provider_name` and `practice_address`, **copy `gold_value` and change
  only what is wrong**. Keep the braces, quotes and every name inside, or the
  row is rejected. Check that your program has not turned `"` into curly quotes.

## 4. Save and check your typing

In Excel use **Save As → CSV UTF-8**, keep the name `labels.csv`, and close the
file before running anything.

```
uv run python -m agent_plane.eval.labels
```

After `eval-01` it should say `checked: 13`, with the other rows "not checked
yet". An error names the spreadsheet row to fix.

## 5. Run the evaluation

For `eval-01` only:

```
uv run --env-file .env python -m agent_plane.eval.run_eval --offline --sources caqh --count 1
```

This sends nothing anywhere. It prints each number as "x of y" and saves them in
`.cache/panda/eval/`. Warnings about "run compression" or "beta" can be ignored.

**Send Anmol:** the printed text, how long the 13 rows took, and any row that
was hard to decide. The printed text holds no names or NPIs.

| If you see | Do this |
|---|---|
| `row N: truth must be RIGHT, WRONG or UNKNOWN` | fix that cell |
| `row N: right_value is only for WRONG` | empty it, or change `truth` |
| `row N: write right_value like gold_value` | copy `gold_value` again and edit |
| `the columns are not the sheet's` | save as comma-separated CSV |
| `no finding for a labelled field` | stop and tell Anmol: it is not your mistake |
| `set PANDA_REPRESENTATION` or `labels are for ...` | `.env` needs `PANDA_REPRESENTATION=HPHC` |
| a file not found | check the table in step 1 |

## 6. After `eval-01` works

1. Check `eval-02` to `eval-10` the same way, then step 4.
2. Run all ten:

   ```
   uv run --env-file .env python -m agent_plane.eval.run_eval --offline --sources caqh,nppes
   ```

   This sends the ten NPIs to the public NPPES registry.
3. Send the filled `labels.csv` back privately and keep a copy: it is the only
   record of the checking.

Anmol then runs the full versions, which need keys and can cost credits:

```
# the same, recorded as a LangSmith experiment (ids, statuses and numbers only)
uv run --env-file .env python -m agent_plane.eval.run_eval --sources caqh,nppes

# with web evidence (Firecrawl and Gemini credits)
uv run --env-file .env python -m agent_plane.eval.run_eval --sources caqh,nppes,provider_website,google_search
```
