"""Adapter for trust-matrix source "Provider Website" (spec 06-web Part C).

Firecrawl fetches the office web pages from the task's `urls` as markdown; the
shared `WebAdapter` flow does the rest. A page only has to name the provider.
"""

import json
from collections.abc import Mapping
from datetime import UTC, datetime

from agent_plane.evs.adapters.web_common import (
    FIRECRAWL_SCRAPE_URL,
    CollectedPages,
    FetchedPage,
    FirecrawlError,
    WebAdapter,
    firecrawl_post,
    page_markdown,
)
from common.evidence import SourceId

__all__ = ["FirecrawlWebAdapter"]


class FirecrawlWebAdapter(WebAdapter):
    """Reads the provider's office web pages through Firecrawl and Gemini."""

    source_id = SourceId.PROVIDER_WEBSITE
    adapter_version = "firecrawl-web-v1"

    async def collect(self, params: Mapping[str, str]) -> CollectedPages:
        """The pages that could be fetched, in URL order, and the failure reasons."""
        urls: list[str] = json.loads(params["urls"])
        pages: list[FetchedPage] = []
        failures: list[str] = []
        for url in urls:
            try:
                pages.append(await self._page(url))
            except FirecrawlError as error:
                failures.append(str(error))
        return CollectedPages(tuple(pages), tuple(failures), url=urls[0])

    async def _page(self, url: str) -> FetchedPage:
        cached = self._cache.get(url)
        if cached is not None:
            return cached
        reply = await firecrawl_post(
            self._client,
            FIRECRAWL_SCRAPE_URL,
            self._api_key,
            {"url": url, "formats": ["markdown"], "onlyMainContent": True},
            self._wait,
        )
        markdown = page_markdown(reply.get("data"))
        page = FetchedPage(url=url, markdown=markdown, fetched_at=datetime.now(UTC))
        self._cache.put(page)
        return page
