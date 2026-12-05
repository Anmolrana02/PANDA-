# Plan: spec 06 Part D, web search adapter ("Google Searches")

## Context

Part C showed the website source gives little: Gold's addresses are mostly home
pages. Web search is therefore the main web source, with a Google task for 935
of 1,000 providers. After this part all four trust-matrix sources work.

Branch `feat/06d-web-search`, stacked on `feat/06c-website-adapter` (its PR is
merging). **First step after approval:** copy this plan to
`docs/plan/2026-12-05-day6-web-search.md`.

## Files

**`evs/adapters/web_common.py`**: move the shared flow out of `firecrawl_web.py`
into a `WebAdapter` base (one read per case shared by both tasks, right-person
filter, extract, ground, counts, bundle). Each adapter only says how to get its
pages. Add caching of a search's result list (empty results are cached too).

**`evs/adapters/google_search.py`**: `WebSearchAdapter(api_key, cache_dir,
extractor, ...)`, `firecrawl-search-v1`. `POST /v2/search` with the task's
`query`, `limit` 5, markdown of main content. Same timeout and retries as C.
Results come from `data.web`; a result with no markdown, or status >= 400, is a
failed page.

**Right person (D11, search rule):** last name, plus NPI or an office zip or city.

**`run_case_graph.py`**: build the adapter, one `GeminiExtractor` shared by both
web adapters (its `aclose` made safe to call twice).

**Also:** `record_web.py --query`; `.env.example` lists all four sources;
`docs/decisions/005-web-search-through-firecrawl.md`; README "turning on web
sources" (keys, credits, cache).

## Evidence rules

- Facts become assertions through the same table as Part C.
- No results → NOT_FOUND "no search results". No result names the provider →
  NOT_FOUND "provider not named on page".
- Call fails, or every result page fails → UNAVAILABLE `firecrawl: <reason>`.

## One change beyond the spec

Gemini reads at most 30,000 characters. The real page in Part C was 48,000, so
with 5 search results only the first page, or part of it, would ever be read.
Each page will get an equal share of the limit, starting shortly before the
first mention of the surname. This applies to both web adapters. Grounding
still checks the full pages.

## Tests first

`tests/test_web_search.py` with a hand-written, made-up search reply
(MockTransport, FakeExtractor): values found; the request body; a namesake in
another city with no NPI is skipped; no results; failed result pages; all fail;
retries; cache hit (also for empty results); one search and one extraction for
both tasks; each page gets its share of the text; wiring and shared extractor;
`live` (skipped by default).

**One existing test changes (approving this approves it):**
`test_collect.py::test_d10_build_adapters`: every source now has an adapter, so
its refusal case becomes "google_search without web settings is refused".

## Verification

- `pytest` with Postgres, `ruff`, `ruff format --check`, `mypy`.
- Live search test: about 7 Firecrawl credits (2 for the search, 1 per page),
  with a made-up, non-person query.
- **Real trial** (approving this approves it): 5 real providers, all four
  sources, using your `.env`. At most about 45 Firecrawl credits and 10 Gemini
  calls. It sends each provider's name, degree, city and state to Firecrawl
  search, and the result pages and name to Gemini. No reports are saved to your
  database; I report counts and scores only.
