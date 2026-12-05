"""Tests for the web search adapter (spec 06-web Part D). Only the live test calls out."""

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from agent_plane.evs.adapters import record_web
from agent_plane.evs.adapters.base import EvidenceRequest
from agent_plane.evs.adapters.firecrawl_web import FirecrawlWebAdapter
from agent_plane.evs.adapters.google_search import WebSearchAdapter
from agent_plane.evs.adapters.nppes import NppesSettings
from agent_plane.evs.adapters.web_common import (
    FIRECRAWL_SEARCH_URL,
    FetchedPage,
    WebSettings,
    firecrawl_post,
    page_shares,
)
from agent_plane.evs.llm_extract import (
    FakeExtractor,
    GeminiExtractor,
    OfficeFacts,
    ProviderFacts,
)
from agent_plane.evs.retrieve_core import retrieve
from agent_plane.graph.run_case_graph import build_adapters
from common.aio import run_async
from common.evidence import AssertionStatus, DataGroup, EvidenceBundle, SourceId
from common.search_plan import SourceTask, TaskOrigin, task_id_for

TESTS = Path(__file__).parent
FIXTURE = TESTS / "fixtures" / "web" / "search_provider.json"
CAQH_MINI = TESTS / "fixtures" / "caqh_mini"
REPLY: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
OURS, NAMESAKE = (item["url"] for item in REPLY["data"]["web"])
NPI = "1000000101"
KEY = "fc-S3cretKey"
QUERY = "Jamie Example MD Springfield MA"
GOOGLE = SourceId.GOOGLE_SEARCH
_ID, _LOC = DataGroup.IDENTITY, DataGroup.LOCATION
_S = AssertionStatus

FACTS = ProviderFacts(
    degree="MD",
    specialties=("Family Medicine",),
    offices=(OfficeFacts(address_line_1="10 Example St", zip="01103", phone="413-555-0100"),),
)


def _item(url: str, markdown: str | None, status: int = 200) -> dict[str, Any]:
    return {"url": url, "markdown": markdown, "metadata": {"statusCode": status}}


def _results(*items: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"success": True, "data": {"web": list(items)}})


class _Search:
    """A fake Firecrawl search: its replies are used in order, the last one again."""

    def __init__(self, *replies: httpx.Response) -> None:
        self.replies = list(replies) or [httpx.Response(200, json=REPLY)]
        self.requests: list[httpx.Request] = []
        self.waits: list[float] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]

    async def wait(self, seconds: float) -> None:
        self.waits.append(seconds)


def _adapter(
    search: _Search, cache_dir: Path, facts: ProviderFacts = FACTS, **more: Any
) -> tuple[WebSearchAdapter, FakeExtractor]:
    extractor = FakeExtractor(facts)
    client = httpx.AsyncClient(transport=httpx.MockTransport(search.handle))
    adapter = WebSearchAdapter(
        SecretStr(KEY), cache_dir, extractor, client=client, wait=search.wait, **more
    )
    return adapter, extractor


def _task(group: DataGroup, fields: tuple[str, ...]) -> SourceTask:
    return SourceTask(
        task_id=task_id_for(GOOGLE, group),
        source_id=GOOGLE,
        data_group=group,
        fields=fields,
        trust_weights=dict.fromkeys(fields, 0.3),
        search_params={
            "query": QUERY,
            "provider_name": "Jamie Example",
            "last_name": "Example",
            "zips": '["01103"]',
            "cities": '["Springfield"]',
        },
        origin=TaskOrigin.TRUST_MATRIX,
    )


def _request(task: SourceTask) -> EvidenceRequest:
    return EvidenceRequest(
        case_id="case-search",
        npi=NPI,
        gold_version="gold-sha256-000000000000",
        trust_matrix_version="client-test",
        supplement_version="supplement-test",
        correlation_id=f"case-search:{task.task_id}",
        task=task,
    )


def _fetch(
    adapter: WebSearchAdapter, group: DataGroup = _ID, fields: tuple[str, ...] = ("degree",)
) -> EvidenceBundle:
    return run_async(retrieve(adapter, _request(_task(group, fields))))


def _statuses(bundle: EvidenceBundle) -> list[tuple[AssertionStatus, str | None]]:
    return [(a.status, a.status_detail) for a in bundle.assertions]


def test_d5_values_are_found_with_the_result_url(tmp_path: Path) -> None:
    search = _Search()
    adapter, extractor = _adapter(search, tmp_path)

    async def both() -> tuple[EvidenceBundle, EvidenceBundle]:
        return await asyncio.gather(
            retrieve(adapter, _request(_task(_ID, ("degree", "specialty")))),
            retrieve(adapter, _request(_task(_LOC, ("phone", "practice_address")))),
        )

    identity, location = run_async(both())

    assert len(search.requests) == 1  # one search and one extraction for both tasks
    assert len(extractor.calls) == 1
    assert {a.status for a in (*identity.assertions, *location.assertions)} == {_S.FOUND}
    assert {a.url_or_identifier for a in identity.assertions} == {OURS}
    phone = next(a for a in location.assertions if a.field_name == "phone")
    assert (phone.raw_value, phone.url_or_identifier) == ("413-555-0100", OURS)
    assert phone.adapter_version == "firecrawl-search-v1"
    assert phone.source_id is GOOGLE


def test_d2_the_request_sent_to_firecrawl(tmp_path: Path) -> None:
    search = _Search()
    adapter, _ = _adapter(search, tmp_path)

    _fetch(adapter)

    (sent,) = search.requests
    assert str(sent.url) == FIRECRAWL_SEARCH_URL == "https://api.firecrawl.dev/v2/search"
    assert sent.headers["Authorization"] == f"Bearer {KEY}"
    assert json.loads(sent.content) == {
        "query": QUERY,
        "limit": 5,
        "scrapeOptions": {"formats": ["markdown"], "onlyMainContent": True},
    }


def test_d5_a_namesake_elsewhere_is_never_read(tmp_path: Path) -> None:
    facts = ProviderFacts(offices=(OfficeFacts(phone="503-555-0199"),))
    adapter, extractor = _adapter(_Search(), tmp_path, facts)

    bundle = _fetch(adapter, _LOC, ("phone",))

    text = extractor.calls[0][0]
    assert OURS in text
    assert NAMESAKE not in text
    assert "dentist" not in text
    assert _statuses(bundle) == [(_S.NO_VALUE, None)]  # their phone is not grounded


def test_d4_no_result_naming_the_provider_is_not_found(tmp_path: Path) -> None:
    page = REPLY["data"]["web"][1]["markdown"]
    adapter, extractor = _adapter(_Search(_results(_item(NAMESAKE, page))), tmp_path)

    bundle = _fetch(adapter)

    assert extractor.calls == []
    assert _statuses(bundle) == [(_S.NOT_FOUND, "provider not named on page")]


def test_d4_no_results_is_not_found_and_cached(tmp_path: Path) -> None:
    search = _Search(_results())
    for _ in range(2):
        adapter, _extractor = _adapter(search, tmp_path)
        bundle = _fetch(adapter)

    assert _statuses(bundle) == [(_S.NOT_FOUND, "no search results")]
    assert bundle.assertions[0].url_or_identifier == FIRECRAWL_SEARCH_URL
    assert len(search.requests) == 1


def test_d5_a_cache_hit_makes_no_call(tmp_path: Path) -> None:
    search = _Search()
    first, _ = _adapter(search, tmp_path)
    before = _fetch(first)
    second, _ = _adapter(search, tmp_path)

    again = _fetch(second)

    assert len(search.requests) == 1
    assert again.assertions[0].retrieved_at == before.assertions[0].retrieved_at


def test_failed_result_pages_are_left_out_and_noted(tmp_path: Path) -> None:
    good = REPLY["data"]["web"][0]
    reply = _results(
        good, _item("https://a.example.org", None), _item("https://b.example.org", "x", 404)
    )
    adapter, _ = _adapter(_Search(reply), tmp_path)

    found = _fetch(adapter, _ID, ("degree", "provider_suffix")).assertions

    assert found[0].status is _S.FOUND
    assert found[1].status_detail == "firecrawl: 2 of 3 pages failed (empty page)"


@pytest.mark.parametrize(
    ("reply", "reason", "calls"),
    [
        (_results(_item("https://a.example.org", None)), "empty page", 1),
        (httpx.Response(500), "HTTP 500", 3),
        (httpx.Response(402), "HTTP 402", 1),
        (httpx.Response(200, json={"success": True, "data": "?"}), "search failed", 1),
    ],
)
def test_a_failed_search_is_unavailable_and_not_cached(
    tmp_path: Path, reply: httpx.Response, reason: str, calls: int
) -> None:
    search = _Search(reply)
    adapter, extractor = _adapter(search, tmp_path)

    bundle = _fetch(adapter)

    assert _statuses(bundle) == [(_S.UNAVAILABLE, f"firecrawl: {reason}")]
    assert len(search.requests) == calls
    assert extractor.calls == []
    assert not list(tmp_path.rglob("*.json"))


def test_a_429_is_retried(tmp_path: Path) -> None:
    search = _Search(httpx.Response(429), httpx.Response(200, json=REPLY))
    adapter, _ = _adapter(search, tmp_path)

    assert _fetch(adapter).assertions[0].status is _S.FOUND
    assert search.waits == [1.0]


# --- each page gets its share of the text ---


def _page(url: str, markdown: str) -> FetchedPage:
    return FetchedPage(url=url, markdown=markdown, fetched_at=datetime(2026, 12, 5, 10, tzinfo=UTC))


def test_every_page_gets_a_share_around_the_surname() -> None:
    long_page = "a" * 5000 + " Dr. Example practises here " + "b" * 5000
    other = "Example " + "c" * 5000

    text = page_shares([_page(OURS, long_page), _page(NAMESAKE, other)], "EXAMPLE", 2000)

    assert len(text) <= 2000
    assert "Dr. Example practises here" in text
    assert f"--- page: {NAMESAKE} ---" in text
    assert "Example c" in text


def test_a_short_page_leaves_its_unused_share_to_the_others() -> None:
    long_page = "Example " + "c" * 5000

    text = page_shares([_page(OURS, "Example"), _page(NAMESAKE, long_page)], "Example", 2000)

    assert 1800 <= len(text) <= 2000


def test_the_adapter_sends_no_more_than_the_limit(tmp_path: Path) -> None:
    pages = [_item(f"https://{n}.example.org", f"Example 01103 {'z' * 900}") for n in "abcde"]
    adapter, extractor = _adapter(_Search(_results(*pages)), tmp_path, max_chars=1000)

    _fetch(adapter)

    text = extractor.calls[0][0]
    assert len(text) <= 1000
    assert all(f"https://{n}.example.org" in text for n in "abcde")


# --- wiring ---

_ENV = {"FIRECRAWL_API_KEY": KEY, "GEMINI_API_KEY": "g-key", "GEMINI_MODEL": "model-x"}


def test_the_two_web_adapters_share_one_extractor(tmp_path: Path) -> None:
    web = WebSettings.from_env(_ENV)
    enabled = frozenset({SourceId.PROVIDER_WEBSITE, GOOGLE})

    adapters = build_adapters(enabled, CAQH_MINI, NppesSettings(cache_dir=tmp_path), web)

    website, google = adapters[SourceId.PROVIDER_WEBSITE], adapters[GOOGLE]
    assert isinstance(website, FirecrawlWebAdapter)
    assert isinstance(google, WebSearchAdapter)
    assert website.extractor is google.extractor
    assert isinstance(google.extractor, GeminiExtractor)

    async def close() -> None:
        await website.aclose()
        await google.aclose()  # the shared extractor is closed twice without error

    run_async(close())


def test_record_web_can_record_a_search(tmp_path: Path) -> None:
    search = _Search()
    client = httpx.AsyncClient(transport=httpx.MockTransport(search.handle))
    out = tmp_path / "reply.json"

    code = record_web.main(
        ["--query", "example", "--out", str(out)],
        environ={"FIRECRAWL_API_KEY": KEY},
        client=client,
    )

    assert code == 0
    assert str(search.requests[0].url) == FIRECRAWL_SEARCH_URL
    assert json.loads(out.read_text(encoding="utf-8"))["data"]["web"]


@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("FIRECRAWL_API_KEY"), reason="FIRECRAWL_API_KEY not set")
def test_d5_live_one_real_search() -> None:
    async def search() -> list[dict[str, Any]]:
        async with httpx.AsyncClient() as client:
            body = {
                "query": "example domain for use in documentation",
                "limit": 5,
                "scrapeOptions": {"formats": ["markdown"], "onlyMainContent": True},
            }
            key = SecretStr(os.environ["FIRECRAWL_API_KEY"])
            reply = await firecrawl_post(client, FIRECRAWL_SEARCH_URL, key, body)
            return list(reply["data"]["web"])

    results = run_async(search())

    assert results
    assert any(item.get("url") and item.get("markdown") for item in results)
