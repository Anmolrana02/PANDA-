"""Tests for the Provider Website adapter (spec 06-web Part C). Only the live test calls out."""

import json
import os
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from agent_plane.evs.adapters import record_web
from agent_plane.evs.adapters.base import EvidenceRequest, SourceUnavailable
from agent_plane.evs.adapters.firecrawl_web import FirecrawlWebAdapter
from agent_plane.evs.adapters.nppes import NppesSettings
from agent_plane.evs.adapters.web_common import (
    FIRECRAWL_SCRAPE_URL,
    WebConfigError,
    WebSettings,
    firecrawl_post,
)
from agent_plane.evs.llm_extract import FakeExtractor, OfficeFacts, ProviderFacts, Quoted
from agent_plane.evs.retrieve_core import retrieve
from agent_plane.graph.run_case_graph import build_adapters, main
from agent_plane.graph.state import CaseState
from agent_plane.graph.validation.office_audit import match_offices
from agent_plane.graph.validation.validation_agent import build_report
from common.aio import run_async
from common.evidence import AssertionStatus, DataGroup, EvidenceBundle, QualityLabel, SourceId
from common.search_plan import CaseType, SearchPlan, SourceTask, TaskOrigin, task_id_for
from common.states import AgentCaseState
from common.validation_report import ValidationReport, ValidationStatus
from data_plane.stores.directory_store import get_gold_record

TESTS = Path(__file__).parent
FIXTURE = TESTS / "fixtures" / "web" / "scrape_provider.json"
GOLD_MINI = TESTS.parents[1] / "data_plane" / "tests" / "fixtures" / "gold_mini"
CAQH_MINI = TESTS / "fixtures" / "caqh_mini"
PAGE: str = json.loads(FIXTURE.read_text(encoding="utf-8"))["data"]["markdown"]
NPI = "1000000101"
URL = "https://clinic.example.org"
URL_2 = "https://other.example.org"
KEY = "fc-S3cretKey"
WEBSITE = SourceId.PROVIDER_WEBSITE
_ID, _LOC = DataGroup.IDENTITY, DataGroup.LOCATION
_S = AssertionStatus
ID_FIELDS = ("provider_name", "specialty", "languages", "role", "degree")
LOC_FIELDS = (
    "practice_locations",
    "practice_address",
    "location_name",
    "phone",
    "accepting_new_patients",
)

OFFICE = OfficeFacts(
    name="Example Clinic 1",
    address_line_1="10 Example St",
    city="Springfield",
    state="MA",
    zip="01103",
    phone="413-555-0100",
    accepting_new_patients=Quoted[Any](value="Y", quote="We are accepting new patients"),
)
FACTS = ProviderFacts(
    first_name="Jamie",
    last_name="Example",
    degree="MD",
    specialties=("Family Medicine", "Sports Medicine"),
    languages=("English", "Spanish"),
    role=Quoted[Any](value="PCP", quote="primary care physician in Springfield"),
    offices=(OFFICE,),
)

Handler = Callable[[httpx.Request], httpx.Response]


def _reply(markdown: str = PAGE, status: int = 200) -> httpx.Response:
    data = {"markdown": markdown, "metadata": {"statusCode": status}}
    return httpx.Response(200, json={"success": True, "data": data})


class _Web:
    """A fake Firecrawl. `pages` maps a scraped URL to its replies, used in order."""

    def __init__(self, **replies: list[httpx.Response]) -> None:
        self.replies = replies
        self.requests: list[httpx.Request] = []
        self.waits: list[float] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = json.loads(request.content)["url"]
        queue = self.replies["second" if url == URL_2 else "first"]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    async def wait(self, seconds: float) -> None:
        self.waits.append(seconds)


def _web(*first: httpx.Response, second: tuple[httpx.Response, ...] = ()) -> _Web:
    return _Web(first=list(first) or [_reply()], second=list(second))


def _adapter(
    web: _Web, cache_dir: Path, facts: ProviderFacts = FACTS, cache_days: int = 7
) -> tuple[FirecrawlWebAdapter, FakeExtractor]:
    extractor = FakeExtractor(facts)
    client = httpx.AsyncClient(transport=httpx.MockTransport(web.handle))
    adapter = FirecrawlWebAdapter(
        SecretStr(KEY), cache_dir, extractor, client=client, cache_days=cache_days, wait=web.wait
    )
    return adapter, extractor


def _task(group: DataGroup, fields: tuple[str, ...], urls: tuple[str, ...]) -> SourceTask:
    return SourceTask(
        task_id=task_id_for(WEBSITE, group),
        source_id=WEBSITE,
        data_group=group,
        fields=fields,
        trust_weights=dict.fromkeys(fields, 0.6),
        search_params={
            "urls": json.dumps(list(urls)),
            "provider_name": "Jamie Example",
            "last_name": "Example",
        },
        origin=TaskOrigin.TRUST_MATRIX,
    )


def _request(task: SourceTask, case_id: str = "case-web") -> EvidenceRequest:
    return EvidenceRequest(
        case_id=case_id,
        npi=NPI,
        gold_version="gold-sha256-000000000000",
        trust_matrix_version="client-test",
        supplement_version="supplement-test",
        correlation_id=f"{case_id}:{task.task_id}",
        task=task,
    )


def _fetch(
    adapter: FirecrawlWebAdapter,
    group: DataGroup,
    fields: tuple[str, ...],
    urls: tuple[str, ...] = (URL,),
) -> EvidenceBundle:
    return run_async(retrieve(adapter, _request(_task(group, fields, urls))))


def _by_field(bundle: EvidenceBundle) -> dict[str, Any]:
    return {a.field_name: a for a in bundle.assertions}


def _both(adapter: FirecrawlWebAdapter) -> tuple[EvidenceBundle, EvidenceBundle]:
    """The identity and location tasks at the same time, as the collect step runs them."""

    async def run() -> tuple[EvidenceBundle, EvidenceBundle]:
        import asyncio

        first, second = await asyncio.gather(
            retrieve(adapter, _request(_task(_ID, ID_FIELDS, (URL,)))),
            retrieve(adapter, _request(_task(_LOC, LOC_FIELDS, (URL,)))),
        )
        return first, second

    return run_async(run())


def _report(*bundles: EvidenceBundle) -> ValidationReport:
    tasks = (_task(_ID, ID_FIELDS, (URL,)), _task(_LOC, LOC_FIELDS, (URL,)))
    plan = SearchPlan(
        case_id="case-web",
        npi=NPI,
        case_type=CaseType.TARGETED,
        gold_version="gold-sha256-000000000000",
        trust_matrix_version="client-test",
        supplement_version="supplement-test",
        plan_version="planner-v2",
        requested_fields=(*ID_FIELDS, *LOC_FIELDS),
        tasks=tasks,
    )
    state = CaseState(
        case_id="case-web",
        npi=NPI,
        case_type=CaseType.TARGETED,
        gold_version="gold-sha256-000000000000",
        trust_matrix_version="client-test",
        supplement_version="supplement-test",
        requested_fields=plan.requested_fields,
        status=AgentCaseState.RETRIEVING,
        search_plan=plan,
        evidence_bundles=bundles,
    )
    return build_report(state, get_gold_record(NPI, seed_dir=GOLD_MINI), "HPHC")


def _entry(report: ValidationReport, field: str) -> Any:
    return next(e for e in report.validations if e.field == field)


def _row(report: ValidationReport, field: str, group: str) -> Any:
    return next(r for r in _entry(report, field).validation_rows if r.location_group_id == group)


# --- C7: one page, end to end ---


def test_c7_one_page_gives_evidence_matched_to_a_gold_office(tmp_path: Path) -> None:
    web = _web()
    adapter, extractor = _adapter(web, tmp_path)

    identity, location = _both(adapter)

    assert len(web.requests) == 1  # one scrape and one extraction for both tasks
    assert len(extractor.calls) == 1
    assert extractor.calls[0][1] == "Jamie Example"
    assert f"--- page: {URL} ---" in extractor.calls[0][0]
    found = _by_field(location)
    assert {a.status for a in location.assertions} == {_S.FOUND}
    assert found["phone"].raw_value == "413-555-0100"
    assert found["phone"].location_ref.practice_location_id == "web-1"
    assert found["phone"].url_or_identifier == URL
    assert found["phone"].quality_label is QualityLabel.TRANSFORMED
    assert found["phone"].source_last_update is None
    assert found["phone"].adapter_version == "firecrawl-web-v1"
    assert json.loads(found["practice_address"].raw_value) == {
        "provider_address_line_1": "10 Example St",
        "provider_address_line_2": None,
        "provider_city": "Springfield",
        "provider_state": "MA",
        "provider_zip": "01103",
    }
    assert found["accepting_new_patients"].raw_value == "Y"

    report = _report(identity, location)

    assert _entry(report, "provider_name").status is ValidationStatus.CONFIRMED
    assert _row(report, "practice_locations", "PL-11").validation_status is (
        ValidationStatus.CONFIRMED
    )
    assert _row(report, "practice_address", "PL-11").evidence_sources == (WEBSITE,)
    assert _row(report, "phone", "PL-11").evidence_sources == (WEBSITE,)
    assert _row(report, "practice_address", "PL-12").evidence_sources == ()


def test_c7_the_request_sent_to_firecrawl(tmp_path: Path) -> None:
    web = _web()
    adapter, _ = _adapter(web, tmp_path)

    _fetch(adapter, _ID, ("degree",))

    (sent,) = web.requests
    assert str(sent.url) == FIRECRAWL_SCRAPE_URL == "https://api.firecrawl.dev/v2/scrape"
    assert sent.headers["Authorization"] == f"Bearer {KEY}"
    assert json.loads(sent.content) == {
        "url": URL,
        "formats": ["markdown"],
        "onlyMainContent": True,
    }


def test_c7_only_the_matching_office_of_a_long_list_is_used(tmp_path: Path) -> None:
    others = [
        OfficeFacts(address_line_1=f"{n} Other Road", zip="02903", phone=f"401-555-{n:04d}")
        for n in range(100, 124)
    ]
    listing = "\n".join(f"{o.address_line_1}, Providence 02903, {o.phone}" for o in others)
    page = f"{PAGE}\n{listing}\n"
    facts = FACTS.model_copy(update={"offices": (OFFICE, *others)})
    adapter, _ = _adapter(_web(_reply(page)), tmp_path, facts)

    identity, location = _both(adapter)
    report = _report(identity, location)
    gold = get_gold_record(NPI, seed_dir=GOLD_MINI)

    offices = match_offices(gold, location.assertions)
    assert offices.dropped_counts() == {WEBSITE: 24}
    assert [g.group_id for g in offices.groups] == ["PL-11", "PL-12"]
    rows = _entry(report, "practice_address").validation_rows
    assert [r.location_group_id for r in rows] == ["PL-11", "PL-12"]
    refs = _row(report, "practice_address", "PL-11").evidence_location_refs
    assert [r.source_location_id for r in refs] == ["web-1"]
    assert [s.value for s in _entry(report, "phone").sources] == ["413-555-0100"]


def test_c7_a_page_that_does_not_name_the_provider_is_skipped(tmp_path: Path) -> None:
    adapter, extractor = _adapter(_web(_reply("Dr. Riley Sample, Springfield")), tmp_path)

    bundle = _fetch(adapter, _LOC, ("phone", "practice_address"))

    assert extractor.calls == []
    assert [(a.status, a.status_detail) for a in bundle.assertions] == [
        (_S.NOT_FOUND, "provider not named on page")
    ] * 2
    assert bundle.assertions[0].url_or_identifier == URL


# --- cache (D7) ---


def test_c7_a_cache_hit_makes_no_call_and_keeps_the_fetch_time(tmp_path: Path) -> None:
    web = _web()
    first, _ = _adapter(web, tmp_path)
    before = datetime.now(UTC)
    bundle = _fetch(first, _ID, ("degree",))
    second, _ = _adapter(web, tmp_path)

    again = _fetch(second, _ID, ("degree",))

    assert len(web.requests) == 1
    assert again.assertions[0].retrieved_at == bundle.assertions[0].retrieved_at >= before
    assert len(list((tmp_path / "web").glob("*.json"))) == 1


def test_c7_zero_cache_days_always_fetches(tmp_path: Path) -> None:
    web = _web()
    for _ in range(2):
        adapter, _extractor = _adapter(web, tmp_path, cache_days=0)
        _fetch(adapter, _ID, ("degree",))

    assert len(web.requests) == 2


def test_a_broken_cache_file_is_fetched_again(tmp_path: Path) -> None:
    web = _web()
    first, _ = _adapter(web, tmp_path)
    _fetch(first, _ID, ("degree",))
    next((tmp_path / "web").glob("*.json")).write_text("not json", encoding="utf-8")
    second, _ = _adapter(web, tmp_path)

    assert _fetch(second, _ID, ("degree",)).assertions[0].status is _S.FOUND
    assert len(web.requests) == 2


# --- retries and failures ---


def test_c7_server_errors_and_429_are_retried(tmp_path: Path) -> None:
    web = _web(httpx.Response(500), httpx.Response(429), _reply())
    adapter, _ = _adapter(web, tmp_path)

    bundle = _fetch(adapter, _ID, ("degree",))

    assert bundle.assertions[0].status is _S.FOUND
    assert len(web.requests) == 3
    assert web.waits == [1.0, 3.0]


@pytest.mark.parametrize(
    ("reply", "reason", "calls"),
    [
        (httpx.Response(500), "HTTP 500", 3),
        (httpx.Response(402), "HTTP 402", 1),
        (httpx.Response(200, json={"success": False}), "scrape failed", 1),
        (httpx.Response(200, text="oops"), "reply is not JSON", 1),
        (_reply(status=404), "page status 404", 1),
        (_reply(markdown=" "), "empty page", 1),
    ],
)
def test_c7_all_urls_failing_makes_the_source_unavailable(
    tmp_path: Path, reply: httpx.Response, reason: str, calls: int
) -> None:
    web = _web(reply)
    adapter, extractor = _adapter(web, tmp_path)

    bundle = _fetch(adapter, _ID, ("degree", "provider_name"))

    assert [(a.status, a.status_detail) for a in bundle.assertions] == [
        (_S.UNAVAILABLE, f"firecrawl: {reason}")
    ] * 2
    assert len(web.requests) == calls
    assert extractor.calls == []
    assert not list(tmp_path.rglob("*.json"))  # failures are not cached


def test_c7_some_urls_failing_uses_the_rest(tmp_path: Path) -> None:
    web = _web(_reply(status=404), second=(_reply(),))
    adapter, _ = _adapter(web, tmp_path)

    bundle = _fetch(adapter, _ID, ("degree", "provider_suffix"), (URL, URL_2))

    found = _by_field(bundle)
    assert found["degree"].status is _S.FOUND
    assert found["degree"].url_or_identifier == URL_2
    assert found["provider_suffix"].status is _S.NO_VALUE
    assert found["provider_suffix"].status_detail == (
        "firecrawl: 1 of 2 pages failed (page status 404)"
    )


def test_an_extraction_failure_makes_the_source_unavailable(tmp_path: Path) -> None:
    class Broken:
        async def extract(self, page_text: str, hint: str) -> ProviderFacts:
            raise SourceUnavailable("gemini: ClientError")

    client = httpx.AsyncClient(transport=httpx.MockTransport(_web().handle))
    adapter = FirecrawlWebAdapter(SecretStr(KEY), tmp_path, Broken(), client=client)

    identity, location = _both(adapter)

    for bundle in (identity, location):
        assert {a.status_detail for a in bundle.assertions} == {"gemini: ClientError"}


# --- facts to evidence (C4) ---


def test_c7_an_ungrounded_phone_is_not_in_the_bundle(tmp_path: Path) -> None:
    office = OFFICE.model_copy(update={"phone": "999-999-9999"})
    facts = FACTS.model_copy(update={"offices": (office,)})
    adapter, _ = _adapter(_web(), tmp_path, facts)

    bundle = _fetch(adapter, _LOC, ("phone",))

    (phone,) = bundle.assertions
    assert (phone.status, phone.raw_value) == (_S.NO_VALUE, None)
    assert "999" not in bundle.model_dump_json()


def test_provider_values_use_gold_column_names(tmp_path: Path) -> None:
    adapter, _ = _adapter(_web(), tmp_path)

    found = _by_field(_fetch(adapter, _ID, (*ID_FIELDS, "gender", "npi_type")))

    assert json.loads(found["provider_name"].raw_value) == {
        "first_name": "Jamie",
        "middle_name": None,
        "last_name": "Example",
    }
    assert json.loads(found["specialty"].raw_value) == {
        "primary_specialty": "Family Medicine",
        "additional_specialties": ["Sports Medicine"],
    }
    assert json.loads(found["languages"].raw_value) == ["English", "Spanish"]
    assert found["role"].raw_value == "PCP"
    assert found["degree"].raw_value == "MD"
    assert found["gender"].status is _S.NO_VALUE
    assert (found["npi_type"].status, found["npi_type"].status_detail) == (
        _S.UNAVAILABLE,
        "web adapter has no mapping for this field",
    )
    assert all(a.location_ref is None for a in found.values())


def test_a_name_without_a_first_name_is_no_value(tmp_path: Path) -> None:
    adapter, _ = _adapter(_web(), tmp_path, ProviderFacts(last_name="Example"))

    (name,) = _fetch(adapter, _ID, ("provider_name",)).assertions

    assert name.status is _S.NO_VALUE


def test_a_value_over_the_limit_is_dropped(tmp_path: Path) -> None:
    long_name = "Example " * 300
    adapter, _ = _adapter(
        _web(_reply(f"{PAGE}\n{long_name}")), tmp_path, ProviderFacts(medical_school=long_name)
    )

    (school,) = _fetch(adapter, _ID, ("medical_school",)).assertions

    assert (school.status, school.status_detail) == (_S.NO_VALUE, "value too long")


def test_no_offices_on_the_page_is_one_no_value_per_location_field(tmp_path: Path) -> None:
    adapter, _ = _adapter(_web(), tmp_path, ProviderFacts(degree="MD"))

    bundle = _fetch(adapter, _LOC, ("phone", "practice_address"))

    assert [(a.status, a.location_ref) for a in bundle.assertions] == [(_S.NO_VALUE, None)] * 2


def test_each_value_points_at_the_page_that_holds_it(tmp_path: Path) -> None:
    web = _web(_reply("Jamie Example, MD"), second=(_reply("Jamie Example speaks Spanish"),))
    facts = ProviderFacts(degree="MD", languages=("Spanish",))
    adapter, _ = _adapter(web, tmp_path, facts)

    found = _by_field(_fetch(adapter, _ID, ("degree", "languages"), (URL, URL_2)))

    assert found["degree"].url_or_identifier == URL
    assert found["languages"].url_or_identifier == URL_2


def test_a_website_is_not_grounded_by_our_separator_line(tmp_path: Path) -> None:
    facts = ProviderFacts(offices=(OFFICE.model_copy(update={"website": URL}),))
    adapter, _ = _adapter(_web(), tmp_path, facts)

    (site,) = _fetch(adapter, _LOC, ("website",)).assertions

    assert site.status is _S.NO_VALUE


# --- settings and wiring ---

_ENV = {"FIRECRAWL_API_KEY": KEY, "GEMINI_API_KEY": "g-key", "GEMINI_MODEL": "model-x"}


def test_web_settings_are_read_from_the_environment() -> None:
    settings = WebSettings.from_env(_ENV)

    assert settings.cache_days == 7
    assert settings.cache_dir == Path(".cache/panda")
    assert settings.extract.model == "model-x"
    assert KEY not in repr(settings)


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "set FIRECRAWL_API_KEY to use a web source"),
        (
            {**_ENV, "PANDA_WEB_CACHE_DAYS": "-1"},
            "PANDA_WEB_CACHE_DAYS must be a whole number of 0 or more, got '-1'",
        ),
    ],
)
def test_wrong_web_settings_are_refused(env: dict[str, str], message: str) -> None:
    with pytest.raises(WebConfigError) as err:
        WebSettings.from_env(env)

    assert str(err.value) == message


def test_the_command_builds_the_website_adapter(tmp_path: Path) -> None:
    nppes = NppesSettings(cache_dir=tmp_path)
    with pytest.raises(ValueError) as err:
        build_adapters(frozenset({WEBSITE}), CAQH_MINI, nppes)
    assert str(err.value) == "enabled web sources need web settings: ['provider_website']"

    adapters = build_adapters(frozenset({WEBSITE}), CAQH_MINI, nppes, WebSettings.from_env(_ENV))

    adapter = adapters[WEBSITE]
    assert isinstance(adapter, FirecrawlWebAdapter)
    run_async(adapter.aclose())


def test_a_missing_key_is_refused_before_the_case_starts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PANDA_REPRESENTATION", "HPHC")
    monkeypatch.setenv("PANDA_ENABLED_SOURCES", "caqh,provider_website")
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
    opened: list[str] = []

    @asynccontextmanager
    async def never() -> AsyncGenerator[Any]:
        opened.append("opened")
        yield None

    code = main(["--npi", NPI], open_saver=never, open_store=never)

    assert code == 1
    assert opened == []
    assert "WebConfigError: set FIRECRAWL_API_KEY" in capsys.readouterr().err


# --- the recording tool ---


def test_record_web_saves_the_reply_and_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(_web().handle))
    out = tmp_path / "reply.json"

    code = record_web.main(
        ["--url", URL, "--out", str(out)], environ={"FIRECRAWL_API_KEY": KEY}, client=client
    )

    assert code == 0
    assert json.loads(out.read_text(encoding="utf-8"))["success"] is True
    printed = capsys.readouterr().out
    assert "by hand" in printed
    assert KEY not in printed


def test_record_web_needs_the_key(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = record_web.main(["--url", URL, "--out", str(tmp_path / "r.json")], environ={})

    assert code == 1
    assert "FIRECRAWL_API_KEY" in capsys.readouterr().err


# --- live ---


@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("FIRECRAWL_API_KEY"), reason="FIRECRAWL_API_KEY not set")
def test_c7_live_one_real_scrape() -> None:
    async def scrape() -> str:
        async with httpx.AsyncClient() as client:
            key = SecretStr(os.environ["FIRECRAWL_API_KEY"])
            body = {"url": "https://example.com", "formats": ["markdown"], "onlyMainContent": True}
            reply = await firecrawl_post(client, FIRECRAWL_SCRAPE_URL, key, body)
            return str(reply["data"]["markdown"])

    assert "documentation examples" in run_async(scrape())
