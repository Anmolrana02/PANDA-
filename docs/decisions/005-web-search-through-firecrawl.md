# Decision 005 - "Google Searches" is served by Firecrawl search

Date: 2026-12-05. Status: accepted (Anmol, with spec 06-web).
Save as `docs/decisions/005-web-search-through-firecrawl.md`.

## Why

- The trust matrix names a source "Google Searches".
- Google's Custom Search JSON API has been closed to new customers since
  2026-01-20 and stops for everyone on 2027-01-01, so we cannot use it.
- We already use Firecrawl to fetch the office web pages.

## What we decide

- The source keeps its trust-matrix name and its trust scores.
- `agent_plane/evs/adapters/google_search.py` calls Firecrawl `POST /v2/search`
  (5 results, each page as markdown); Gemini reads them like any other page.
- Evidence shows the result page's URL, so a reviewer sees where a value came from.

## What follows from it

- Results are not Google's ranking. The README says so.
- A search with its 5 pages costs about 7 Firecrawl credits; results are cached.
- Changing the search provider again means changing only that adapter.
