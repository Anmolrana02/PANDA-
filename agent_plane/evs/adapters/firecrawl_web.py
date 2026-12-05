"""Adapter for trust-matrix source "Provider Website" (spec 06-web Part C).

Firecrawl fetches the office web pages from the task's `urls` as markdown.
Pages that don't name the provider are skipped (D11), Gemini reads the rest and
`ground` drops what the pages don't back up. The identity and location tasks of
one case share one fetch and one extraction. Page text is untrusted data.
"""

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from pydantic import SecretStr

from agent_plane.evs.adapters.base import EvidenceRequest, SourceUnavailable, make_bundle
from agent_plane.evs.adapters.web_common import (
    DEFAULT_CACHE_DAYS,
    FIRECRAWL_SCRAPE_URL,
    FIRECRAWL_TIMEOUT_SECONDS,
    NOT_NAMED_DETAIL,
    FetchedPage,
    FirecrawlError,
    PageCache,
    Wait,
    facts_to_assertions,
    firecrawl_post,
    unfound_assertions,
)
from agent_plane.evs.llm_extract import Extractor, ProviderFacts, ground, right_person
from agent_plane.graph.tracing import record_numbers
from common.evidence import EvidenceBundle, SourceId

__all__ = ["FirecrawlWebAdapter"]


@dataclass(frozen=True)
class _Read:
    """What one case's pages said: the pages used, the facts, and failed pages."""

    pages: tuple[FetchedPage, ...]
    facts: ProviderFacts
    note: str | None


class FirecrawlWebAdapter:
    """Reads the provider's office web pages through Firecrawl and Gemini."""

    source_id = SourceId.PROVIDER_WEBSITE
    adapter_version = "firecrawl-web-v1"

    def __init__(
        self,
        api_key: SecretStr,
        cache_dir: Path,
        extractor: Extractor,
        client: httpx.AsyncClient | None = None,
        cache_days: int = DEFAULT_CACHE_DAYS,
        wait: Wait = asyncio.sleep,
    ) -> None:
        self._api_key = api_key
        self._cache = PageCache(cache_dir, cache_days)
        self._extractor = extractor
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=FIRECRAWL_TIMEOUT_SECONDS)
        self._wait = wait
        self._reads: dict[tuple[str, str], asyncio.Task[_Read]] = {}

    async def aclose(self) -> None:
        """Close the HTTP client (only if this adapter created it) and the extractor."""
        if self._owns_client:
            await self._client.aclose()
        close = getattr(self._extractor, "aclose", None)
        if close is not None:
            await close()

    async def fetch(self, request: EvidenceRequest) -> EvidenceBundle:
        """One bundle for the request's task, from the case's shared page read."""
        params = request.task.search_params
        key = (request.case_id, json.dumps(dict(params), sort_keys=True))
        if key not in self._reads:
            self._reads[key] = asyncio.create_task(
                self._read(
                    request.npi,
                    json.loads(params["urls"]),
                    params["last_name"],
                    params["provider_name"],
                )
            )
        # Shielded: one task being cancelled must not cancel the other's read.
        read = await asyncio.shield(self._reads[key])
        if not read.pages:
            assertions = unfound_assertions(
                request,
                self.source_id,
                self.adapter_version,
                json.loads(params["urls"])[0],
                NOT_NAMED_DETAIL,
            )
        else:
            assertions = facts_to_assertions(
                request, self.source_id, self.adapter_version, read.facts, read.pages, read.note
            )
        return make_bundle(request, self.source_id, assertions, datetime.now(UTC))

    async def _read(self, npi: str, urls: list[str], last_name: str, hint: str) -> _Read:
        fetched, failures = await self._fetch_pages(urls)
        if not fetched:
            raise SourceUnavailable(f"firecrawl: {failures[0]}")
        pages = tuple(
            page
            for page in fetched
            if right_person(
                page.markdown,
                last_name=last_name,
                npi=npi,
                zips=(),
                cities=(),
                is_search_result=False,
            )
        )
        facts, kept, dropped = ProviderFacts(), 0, 0
        if pages:
            joined = "\n\n".join(f"--- page: {p.url} ---\n{p.markdown}" for p in pages)
            claimed = await self._extractor.extract(joined, hint)
            # Grounded against the pages only: our separator lines hold URLs.
            facts, stats = ground(claimed, "\n\n".join(p.markdown for p in pages))
            kept, dropped = stats.kept, stats.dropped
        await record_numbers(
            "web-pages",
            {
                "pages_fetched": len(fetched),
                "pages_failed": len(failures),
                "pages_not_named": len(fetched) - len(pages),
                "values_kept": kept,
                "values_dropped": dropped,
            },
        )
        note = None
        if failures:
            note = f"firecrawl: {len(failures)} of {len(urls)} pages failed ({failures[0]})"
        return _Read(pages=pages, facts=facts, note=note)

    async def _fetch_pages(self, urls: list[str]) -> tuple[list[FetchedPage], list[str]]:
        """The pages that could be fetched, in URL order, and the failure reasons."""
        pages: list[FetchedPage] = []
        failures: list[str] = []
        for url in urls:
            try:
                pages.append(await self._page(url))
            except FirecrawlError as error:
                failures.append(str(error))
        return pages, failures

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
        page = FetchedPage(url=url, markdown=_markdown(reply), fetched_at=datetime.now(UTC))
        self._cache.put(page)
        return page


def _markdown(reply: dict[str, object]) -> str:
    """The page's markdown; FirecrawlError for a failed or empty page."""
    data = reply.get("data")
    if not isinstance(data, dict):
        raise FirecrawlError("scrape failed")
    metadata = data.get("metadata")
    status = metadata.get("statusCode") if isinstance(metadata, dict) else None
    if isinstance(status, int) and status >= 400:
        raise FirecrawlError(f"page status {status}")
    markdown = data.get("markdown")
    if not isinstance(markdown, str) or not markdown.strip():
        raise FirecrawlError("empty page")
    return markdown
