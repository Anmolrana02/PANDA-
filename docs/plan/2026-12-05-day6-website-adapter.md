# Plan: spec 06 Part C, Provider Website adapter and web-office dropping

## Context

Part A gave the web tasks their inputs; Part B turns page text into grounded
facts. Part C connects them to a real source: Firecrawl fetches the office web
pages in Gold, and the facts become evidence like CAQH's. After this a case can
run with `caqh,nppes,provider_website`. 205 of 1,000 providers have a web
address.

Branch `feat/06c-website-adapter`, stacked on `feat/06b-llm-extract` (dbf1d14,
its PR is merging). **First step after approval:** copy this plan to
`docs/plan/2026-12-05-day6-website-adapter.md`.

## Files

**`evs/adapters/web_common.py` (new, shared with Part D)**
- `WebSettings.from_env`: `FIRECRAWL_API_KEY` (SecretStr, required),
  `PANDA_CACHE_DIR`, `PANDA_WEB_CACHE_DAYS` (default 7, 0 = never reuse), plus
  `ExtractSettings`. Errors never show a key.
- Page cache `<cache>/web/<sha256(url)>.json` with the fetch time; evidence
  `retrieved_at` is that time, also on a cache hit.
- Firecrawl POST: 60 s timeout, retries after 1 s and 3 s on timeout, transport
  error, 5xx, 429 (as `NppesAdapter`). A reply with `success` false, empty
  markdown, or page `statusCode` >= 400 is a failed page.
- `facts_to_assertions(...)`: the one table from field to `ProviderFacts` slot.

**`evs/adapters/firecrawl_web.py`**: `FirecrawlWebAdapter(api_key, cache_dir,
extractor, client=None, cache_days=7, wait=...)`, `firecrawl-web-v1`.
Per distinct `urls`: fetch, skip pages failing `right_person`, join with
separator lines, extract once, `ground` against the markdown only. The identity
and location tasks share that one run (shielded task), so one scrape per URL and
one Gemini call. Counts (fetched, failed, not named, kept, dropped) go to
`record_numbers`.

**`evs/adapters/record_web.py`**: `--url --out` saves one raw reply and reminds
you to replace real values by hand. Test fixtures themselves are hand-written
from Firecrawl's documented shape (made-up values).

**`graph/validation/office_audit.py`** [Anmol: web sources only]
`OFFICE_DROPPING_SOURCES = {PROVIDER_WEBSITE, GOOGLE_SEARCH}`. Their office with
no Gold match, or no usable address, is marked `dropped` (new field, default
False) and creates no `addr:` group. `OfficeMap.dropped_counts()`. A web office
that fits two Gold offices stays ambiguous. CAQH and NPPES unchanged.

**`graph/validation/validation_agent.py`**: leave dropped offices out of the
entry (rows and `sources`); the step records the counts in the trace.

**`graph/tracing.py`**: move `record_numbers` here from `llm_extract.py`, so
validation does not import the Gemini module.

**`graph/run_case_graph.py`**: `build_adapters(..., web=None)`; `main` reads
`WebSettings` before the case starts when a web source is enabled, and closes
the web adapter and extractor.

**`.env.example`**: `PANDA_WEB_CACHE_DAYS=7`,
`PANDA_ENABLED_SOURCES=caqh,nppes,provider_website`.

## Evidence rules (spec C4, plus my defaults, recorded in the spec)

- Every FOUND value: `raw_value` by the spec 03 rule with Gold column names,
  `TRANSFORMED`, no source date, URL of the page that holds it.
- `provider_name` needs both first and last name, else NO_VALUE (a lone last
  name would read as a mismatch).
- Specialty: first is primary, the rest additional.
- Offices are `web-<n>` in reply order; address JSON uses the 5 address columns.
  No offices on the page: one NO_VALUE per location field.
- Value over 2,000 characters: NO_VALUE with a detail.
- Some URLs fail: failures listed in `status_detail` of NO_VALUE rows. All
  fail: `SourceUnavailable("firecrawl: <reason>")`. All pages fail the
  right-person check: NOT_FOUND, "provider not named on page".

**Known limits:** a page that gives a partial address (no suite, or the state
spelled out) can show as a mismatch; office hours worded unlike our parsers are
NOT_COMPARABLE; only the first 30,000 characters of the joined pages are read.

## Tests first

`tests/test_firecrawl_web.py` (MockTransport, FakeExtractor): spec C7 list
(end to end to gold_mini's office; 25 offices, 1 match → 24 dropped; provider
not named; cache hit makes no call; retries; all URLs fail; ungrounded phone
absent; `live` scrape of example.com), plus one fetch for both tasks, the
mapping defaults, and a missing key refused before the case starts. Office
dropping cases added to the validation tests.

**One existing test changes (approving this approves it):**
`test_collect.py::test_d10_build_adapters` uses website as its "no adapter"
example; it becomes `google_search`, and website without web settings is refused.

## Verification

- `pytest` with Postgres, `ruff`, `ruff format --check`, `mypy`.
- Live: `uv run --env-file .env pytest -m live agent_plane/tests/test_firecrawl_web.py`
  (1 Firecrawl credit).
- **One real case** (approving this approves it): a provider that has a web
  address, sources `caqh,nppes,provider_website`, using your `.env`. This sends
  that real office URL to Firecrawl, and its page text and the provider's name
  to Gemini, at most 3 pages. I report counts and statuses only.
