"""Adapter for trust-matrix source "Google Searches" (spec 06-web Part D).

Google's search API is closed to new customers, so Firecrawl search serves this
source (decision 005). One search per case returns up to 5 result pages as
markdown. A result must name the provider and show the NPI or an office zip or
city (D11), so a namesake elsewhere is never read.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from agent_plane.evs.adapters.web_common import (
    FIRECRAWL_SEARCH_URL,
    CollectedPages,
    FetchedPage,
    FirecrawlError,
    SearchResults,
    WebAdapter,
    firecrawl_post,
    page_markdown,
)
from common.evidence import SourceId

__all__ = ["SEARCH_LIMIT", "WebSearchAdapter"]

SEARCH_LIMIT = 5
_NO_RESULTS_DETAIL = "no search results"


class WebSearchAdapter(WebAdapter):
    """Searches the web for the provider and reads the result pages."""

    source_id = SourceId.GOOGLE_SEARCH
    adapter_version = "firecrawl-search-v1"
    is_search = True

    async def collect(self, params: Mapping[str, str]) -> CollectedPages:
        """The result pages of the task's query, from the cache or Firecrawl."""
        query = params["query"]
        results = self._cache.get_search(query)
        if results is None:
            try:
                results = await self._search(query)
            except FirecrawlError as error:
                return CollectedPages((), (str(error),), url=FIRECRAWL_SEARCH_URL)
            if results.pages or not results.failures:  # all failed: try again next time
                self._cache.put_search(query, results)
        found = CollectedPages(results.pages, results.failures, url=FIRECRAWL_SEARCH_URL)
        if results.pages or results.failures:
            return found
        return CollectedPages((), (), FIRECRAWL_SEARCH_URL, _NO_RESULTS_DETAIL)

    async def _search(self, query: str) -> SearchResults:
        reply = await firecrawl_post(
            self._client,
            FIRECRAWL_SEARCH_URL,
            self._api_key,
            {
                "query": query,
                "limit": SEARCH_LIMIT,
                "scrapeOptions": {"formats": ["markdown"], "onlyMainContent": True},
            },
            self._wait,
        )
        now = datetime.now(UTC)
        pages: list[FetchedPage] = []
        failures: list[str] = []
        for item in _web_results(reply)[:SEARCH_LIMIT]:
            url = item.get("url") if isinstance(item, Mapping) else None
            try:
                if not isinstance(url, str) or not url:
                    raise FirecrawlError("result without a URL")
                pages.append(FetchedPage(url=url, markdown=page_markdown(item), fetched_at=now))
            except FirecrawlError as error:
                failures.append(str(error))
        return SearchResults(pages=tuple(pages), failures=tuple(failures), fetched_at=now)


def _web_results(reply: Mapping[str, Any]) -> list[Any]:
    """The reply's `data.web` list; none when there are no web results."""
    data = reply.get("data")
    if not isinstance(data, Mapping):
        raise FirecrawlError("search failed")
    results = data.get("web", [])
    if not isinstance(results, list):
        raise FirecrawlError("search failed")
    return results
