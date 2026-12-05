"""Tests for the NPPES adapter and its recording tool (spec 03-evidence Part C).

No test here touches the network except the ones marked `live` (skipped by
default). The reply below is hand-written and made up; it only has the shape
of a real NPPES reply.
"""

import copy
import json
import os
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from agent_plane.evs.adapters.base import EvidenceRequest, SourceUnavailable
from agent_plane.evs.adapters.nppes import (
    NO_MAPPING_DETAIL,
    NPPES_DEFAULT_URL,
    NppesAdapter,
    NppesSettings,
)
from agent_plane.evs.adapters.record_nppes import (
    MadeUpCheckFailed,
    check_made_up,
    main,
    make_up,
    record,
)
from common.aio import run_async
from common.evidence import AssertionStatus, DataGroup, EvidenceBundle, QualityLabel, SourceId
from common.search_plan import SourceTask, TaskOrigin, task_id_for

LIVE_NPI = os.environ.get("PANDA_LIVE_NPPES_NPI", "")
AS_NPI = "1000000101"
FIXTURES = Path(__file__).parent / "fixtures" / "nppes"
# Fixture file -> the made-up NPI it was recorded with (--as-npi).
RECORDED = {
    "nppes_individual.json": "1000000101",
    "nppes_organization.json": "1000000202",
    "nppes_not_found.json": "1999999876",
    "nppes_error.json": "1000000303",
}
BASE_URL = "https://nppes.test/api/"
ALL_FIELDS = ("npi_type", "provider_name", "provider_suffix", "gender", "degree")
_S = AssertionStatus

_ADDRESS = {
    "country_code": "US",
    "country_name": "United States",
    "address_purpose": "LOCATION",
    "address_type": "DOM",
    "address_1": "77 FAKE ROAD",
    "address_2": "FLOOR 3",
    "city": "FAKETON",
    "state": "MA",
    "postal_code": "021151234",
    "telephone_number": "617-111-2222",
    "fax_number": "617-111-3333",
}

HAND_MADE_REPLY: dict[str, Any] = {
    "result_count": 1,
    "results": [
        {
            "created_epoch": "1117584000000",
            "enumeration_type": "NPI-1",
            "last_updated_epoch": "1623628800000",
            "number": "1234567893",
            "basic": {
                "first_name": "JANETTE",
                "last_name": "DOEWORTH",
                "middle_name": "QUINN",
                "credential": "M.D.",
                "name_prefix": "DR.",
                "name_suffix": "JR.",
                "sex": "F",
                "sole_proprietor": "NO",
                "enumeration_date": "2005-06-01",
                "last_updated": "2021-06-14",
                "status": "A",
            },
            "addresses": [dict(_ADDRESS)],
            "practiceLocations": [dict(_ADDRESS, address_purpose="PRACTICE")],
            "taxonomies": [
                {
                    "code": "207Q00000X",
                    "taxonomy_group": "",
                    "desc": "Family Medicine",
                    "state": "MA",
                    "license": "LIC98765",
                    "primary": True,
                }
            ],
            "identifiers": [
                {
                    "code": "05",
                    "desc": "MEDICAID",
                    "issuer": "",
                    "identifier": "MCD445566",
                    "state": "MA",
                }
            ],
            "endpoints": [
                {
                    "endpointType": "DIRECT",
                    "endpoint": "jdoeworth@direct.fake.example",
                    "affiliation": "N",
                    "country_name": "United States",
                    "address_1": "77 FAKE ROAD",
                    "city": "FAKETON",
                    "postal_code": "02115",
                }
            ],
            "other_names": [
                {
                    "type": "Former Name",
                    "code": "1",
                    "first_name": "JANETTE",
                    "last_name": "ROEBURY",
                }
            ],
        }
    ],
}

ERROR_REPLY: dict[str, Any] = {
    "Errors": [
        {
            "description": "Field number requires number to be exactly 10 digits",
            "field": "number",
            "number": "12345",
        }
    ]
}


def _keys(value: Any) -> Any:
    """The reply's shape: same nesting, keys only."""
    if isinstance(value, dict):
        return {key: _keys(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_keys(item) for item in value]
    return None


# --- C11: make_up ---


def test_c11_names_numbers_addresses_and_ids_are_made_up() -> None:
    original = copy.deepcopy(HAND_MADE_REPLY)

    made, replaced = make_up(HAND_MADE_REPLY, AS_NPI)

    assert HAND_MADE_REPLY == original  # input not changed
    assert _keys(made) == _keys(original)
    result = made["results"][0]
    assert result["number"] == AS_NPI
    assert result["basic"] == {
        "first_name": "MADEUP FIRST_NAME",
        "last_name": "MADEUP LAST_NAME",
        "middle_name": "MADEUP MIDDLE_NAME",
        "credential": "M.D.",
        "name_prefix": "MADEUP NAME_PREFIX",
        "name_suffix": "MADEUP NAME_SUFFIX",
        "sex": "F",
        "sole_proprietor": "NO",
        "enumeration_date": "2005-06-01",
        "last_updated": "2021-06-14",
        "status": "A",
    }
    for address in (result["addresses"][0], result["practiceLocations"][0]):
        assert address["address_1"] == "1 MADEUP STREET"
        assert address["address_2"] == "SUITE 0"
        assert address["city"] == "MADEUPVILLE"
        assert address["postal_code"] == "000000000"
        assert address["telephone_number"] == "555-555-0100"
        assert address["fax_number"] == "555-555-0100"
        assert (address["state"], address["country_name"]) == ("MA", "United States")
    taxonomy = result["taxonomies"][0]
    assert taxonomy == dict(original["results"][0]["taxonomies"][0], license="MADEUP-LICENSE")
    assert result["identifiers"][0]["identifier"] == "MADEUP-IDENTIFIER"
    assert result["identifiers"][0]["desc"] == "MEDICAID"
    assert result["endpoints"][0]["endpoint"] == "MADEUP-ENDPOINT"
    assert result["other_names"][0]["last_name"] == "MADEUP LAST_NAME"
    assert result["other_names"][0]["type"] == "Former Name"
    assert result["created_epoch"] == "1117584000000"
    assert {"JANETTE", "DOEWORTH", "1234567893", "617-111-2222", "MCD445566"} <= replaced
    check_made_up(json.dumps(made), replaced)  # nothing original is left


def test_c11_error_reply_number_is_made_up() -> None:
    made, replaced = make_up(ERROR_REPLY, "1000000303")

    assert made["Errors"][0]["number"] == "1000000303"
    assert made["Errors"][0]["field"] == "number"
    assert made["Errors"][0]["description"] == ERROR_REPLY["Errors"][0]["description"]
    assert replaced == frozenset({"12345"})


def test_c11b_the_check_refuses_an_original_left_in_the_output() -> None:
    with pytest.raises(MadeUpCheckFailed) as err:
        check_made_up('{"note": "seen by janette"}', frozenset({"JANETTE", "MA"}))
    assert str(err.value) == "1 replaced value(s) still in the output; file not written"


def test_c11b_short_values_are_not_checked() -> None:
    check_made_up('{"state": "MA"}', frozenset({"MA", "Q"}))


# --- C11c: the tool, offline ---


def _client(reply: object, status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["version"] == "2.1"
        return httpx.Response(status, json=reply)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_c11c_record_writes_only_made_up_values(tmp_path: Path) -> None:
    out = tmp_path / "nppes" / "nppes_individual.json"

    summary = record("1234567893", AS_NPI, out, client=_client(HAND_MADE_REPLY))

    text = out.read_text(encoding="utf-8")
    assert json.loads(text)["results"][0]["number"] == AS_NPI
    assert "JANETTE" not in text and "1234567893" not in text
    assert "1234567893" not in summary and "JANETTE" not in summary
    assert summary == f"saved {out} (npi ...7893): result_count 1, 26 values made up"


def test_c11c_record_refuses_a_bad_made_up_npi(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as err:
        record("1234567893", "12", tmp_path / "x.json", client=_client(HAND_MADE_REPLY))
    assert str(err.value) == "--as-npi must be 10 digits"
    assert not (tmp_path / "x.json").exists()


def test_c11c_record_refuses_a_non_200_reply(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as err:
        record("1234567893", AS_NPI, tmp_path / "x.json", client=_client({}, status=503))
    assert str(err.value) == "NPPES replied HTTP 503; nothing written"


# --- C10 (tool): the real registry ---


@pytest.mark.live
@pytest.mark.skipif(not LIVE_NPI, reason="set PANDA_LIVE_NPPES_NPI to run")
def test_c10_tool_records_a_live_reply(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "live.json"

    code = main(["--npi", LIVE_NPI, "--as-npi", AS_NPI, "--out", str(out)])

    assert code == 0
    assert LIVE_NPI not in capsys.readouterr().out
    assert LIVE_NPI not in out.read_text(encoding="utf-8")


# --- adapter helpers ---

Reply = Callable[[httpx.Request], httpx.Response]


def _text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _basic(name: str) -> dict[str, Any]:
    basic: dict[str, Any] = json.loads(_text(name))["results"][0]["basic"]
    return basic


def _ok(text: str) -> Reply:
    return lambda request: httpx.Response(200, text=text)


def _status(code: int) -> Reply:
    return lambda request: httpx.Response(code, text="")


def _fails(kind: type[httpx.TransportError]) -> Reply:
    def reply(request: httpx.Request) -> httpx.Response:
        raise kind("made-up failure", request=request)

    return reply


class _Fake:
    """A transport that plays replies in order (the last one repeats) and a wait that records."""

    def __init__(self, *replies: Reply) -> None:
        self.replies = replies
        self.requests: list[httpx.Request] = []
        self.waits: list[float] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.replies[min(len(self.requests), len(self.replies)) - 1](request)

    async def wait(self, seconds: float) -> None:
        self.waits.append(seconds)


def _request(npi: str = "1000000101", fields: tuple[str, ...] = ALL_FIELDS) -> EvidenceRequest:
    task = SourceTask(
        task_id=task_id_for(SourceId.NPPES, DataGroup.IDENTITY),
        source_id=SourceId.NPPES,
        data_group=DataGroup.IDENTITY,
        fields=fields,
        trust_weights=dict.fromkeys(fields, 0.85),
        search_params={"npi": npi},
        origin=TaskOrigin.TRUST_MATRIX,
    )
    return EvidenceRequest(
        case_id="case-nppes",
        npi=npi,
        gold_version="gold-sha256-000000000000",
        trust_matrix_version="client-test-v1",
        supplement_version="panda-test-v1",
        correlation_id=f"case-nppes:{task.task_id}",
        task=task,
    )


def _fetch(fake: _Fake, request: EvidenceRequest, cache_dir: Path) -> EvidenceBundle:
    async def go() -> EvidenceBundle:
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)) as client:
            adapter = NppesAdapter(BASE_URL, cache_dir, client=client, wait=fake.wait)
            return await adapter.fetch(request)

    return run_async(go())


def _by_field(bundle: EvidenceBundle) -> dict[str, Any]:
    return {item.field_name: item for item in bundle.assertions}


def _url(npi: str) -> str:
    return f"{BASE_URL}?version=2.1&number={npi}"


# --- C1-C3: what NPPES returns ---


def test_c1_individual(tmp_path: Path) -> None:
    basic = _basic("nppes_individual.json")
    assert basic.get("credential") and basic.get("middle_name"), "record an NPI with both"

    bundle = _fetch(_Fake(_ok(_text("nppes_individual.json"))), _request(), tmp_path)

    got = _by_field(bundle)
    assert [a.field_name for a in bundle.assertions] == list(ALL_FIELDS)
    assert (got["npi_type"].status, got["npi_type"].raw_value) == (_S.FOUND, "NPI-1")
    assert json.loads(got["provider_name"].raw_value) == {
        "first_name": basic["first_name"],
        "middle_name": basic["middle_name"],
        "last_name": basic["last_name"],
    }
    assert got["degree"].raw_value == basic["credential"]
    assert got["gender"].raw_value == basic["sex"]
    suffix = basic.get("name_suffix") or None
    assert got["provider_suffix"].raw_value == suffix
    assert got["provider_suffix"].status is (_S.FOUND if suffix else _S.NO_VALUE)
    for item in bundle.assertions:
        assert item.url_or_identifier == _url("1000000101")
        assert item.source_last_update == date.fromisoformat(basic["last_updated"])
        assert item.quality_label is QualityLabel.STATED
        assert item.adapter_version == "nppes-v1"
        assert item.normalized_value is None
        assert item.location_ref is None
    assert bundle.source_id is SourceId.NPPES
    assert bundle.correlation_id == "case-nppes:nppes:identity"


def test_c2_organization(tmp_path: Path) -> None:
    request = _request("1000000202")
    bundle = _fetch(_Fake(_ok(_text("nppes_organization.json"))), request, tmp_path)

    got = _by_field(bundle)
    assert got["npi_type"].raw_value == "NPI-2"
    assert got["provider_name"].status is _S.NO_VALUE
    assert got["gender"].status is _S.NO_VALUE


def test_c3_not_found(tmp_path: Path) -> None:
    request = _request("1999999876")
    bundle = _fetch(_Fake(_ok(_text("nppes_not_found.json"))), request, tmp_path)

    assert {a.status for a in bundle.assertions} == {_S.NOT_FOUND}
    assert {a.url_or_identifier for a in bundle.assertions} == {_url("1999999876")}


# --- C4-C6: failures and retries ---


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (lambda: _ok(_text("nppes_error.json")), "NPPES: error reply"),
        (lambda: _ok("<html>busy</html>"), "NPPES: reply is not JSON"),
    ],
)
def test_c4_error_or_non_json_reply(
    tmp_path: Path, reply: Callable[[], Reply], message: str
) -> None:
    with pytest.raises(SourceUnavailable) as err:
        _fetch(_Fake(reply()), _request(), tmp_path)
    assert str(err.value) == message


def test_c5_two_503_then_success(tmp_path: Path) -> None:
    fake = _Fake(_status(503), _status(503), _ok(_text("nppes_individual.json")))

    bundle = _fetch(fake, _request(), tmp_path)

    assert len(fake.requests) == 3
    assert fake.waits == [1, 3]
    assert _by_field(bundle)["npi_type"].status is _S.FOUND


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (_fails(httpx.ReadTimeout), "NPPES: timeout"),
        (_fails(httpx.ConnectError), "NPPES: connection error"),
        (_status(429), "NPPES: HTTP 429"),
        (_status(500), "NPPES: HTTP 500"),
    ],
)
def test_c6_still_failing_after_3_attempts(tmp_path: Path, reply: Reply, message: str) -> None:
    fake = _Fake(reply)

    with pytest.raises(SourceUnavailable) as err:
        _fetch(fake, _request(), tmp_path)
    assert str(err.value) == message
    assert len(fake.requests) == 3
    assert fake.waits == [1, 3]


def test_c6b_other_http_errors_are_not_retried(tmp_path: Path) -> None:
    fake = _Fake(_status(404))

    with pytest.raises(SourceUnavailable) as err:
        _fetch(fake, _request(), tmp_path)
    assert str(err.value) == "NPPES: HTTP 404"
    assert len(fake.requests) == 1
    assert fake.waits == []


# --- C7-C9 ---


@pytest.mark.parametrize("name", ["nppes_individual.json", "nppes_not_found.json"])
def test_c7_every_200_reply_is_cached(tmp_path: Path, name: str) -> None:
    npi = RECORDED[name]
    _fetch(_Fake(_ok(_text(name))), _request(npi), tmp_path)

    assert (tmp_path / "nppes" / f"{npi}.json").read_text(encoding="utf-8") == _text(name)


def test_c8_a_field_without_mapping(tmp_path: Path) -> None:
    request = _request(fields=("phone", "degree"))
    bundle = _fetch(_Fake(_ok(_text("nppes_individual.json"))), request, tmp_path)

    phone = _by_field(bundle)["phone"]
    assert phone.status is _S.UNAVAILABLE
    assert phone.status_detail == NO_MAPPING_DETAIL == "NPPES adapter has no mapping for this field"


@pytest.mark.parametrize("name", sorted(RECORDED))
def test_c9_fixtures_hold_only_made_up_values(name: str) -> None:
    data = json.loads(_text(name))

    made, _ = make_up(data, RECORDED[name])

    assert made == data  # making it up again changes nothing: it is all made up already


# --- C12 and the edge cases agreed in the Part C plan ---


def test_c12_settings() -> None:
    default = NppesSettings.from_env({})
    assert (default.base_url, default.cache_dir) == (NPPES_DEFAULT_URL, Path(".cache/panda"))
    assert NppesSettings.from_env({"NPPES_API_URL": ""}).base_url == NPPES_DEFAULT_URL
    custom = NppesSettings.from_env({"NPPES_API_URL": BASE_URL, "PANDA_CACHE_DIR": "c"})
    assert (custom.base_url, custom.cache_dir) == (BASE_URL, Path("c"))


def _individual(change: Callable[[dict[str, Any]], None]) -> str:
    data = json.loads(_text("nppes_individual.json"))
    change(data)
    return json.dumps(data)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda d: d.update(result_count=2, results=d["results"] * 2),
            "NPPES: more than one result",
        ),
        (
            lambda d: d["results"][0]["basic"].update(last_updated="soon"),
            "NPPES: last_updated is not a date",
        ),
        (
            lambda d: d["results"][0]["basic"].update(credential="M" * 2001),
            "NPPES: value for degree is longer than 2000 characters",
        ),
    ],
)
def test_c13_odd_replies_are_refused(
    tmp_path: Path, change: Callable[[dict[str, Any]], None], message: str
) -> None:
    with pytest.raises(SourceUnavailable) as err:
        _fetch(_Fake(_ok(_individual(change))), _request(), tmp_path)
    assert str(err.value) == message


def test_c14_aclose_leaves_a_given_client_open(tmp_path: Path) -> None:
    async def go() -> bool:
        async with httpx.AsyncClient() as client:
            await NppesAdapter(BASE_URL, tmp_path, client=client).aclose()
            return client.is_closed

    assert run_async(go()) is False


# --- C10: the real registry ---


@pytest.mark.live
@pytest.mark.skipif(not LIVE_NPI, reason="set PANDA_LIVE_NPPES_NPI to run")
def test_c10_live_registry_gives_a_valid_bundle(tmp_path: Path) -> None:
    async def go() -> EvidenceBundle:
        adapter = NppesAdapter(NPPES_DEFAULT_URL, tmp_path)
        try:
            return await adapter.fetch(_request(LIVE_NPI))
        finally:
            await adapter.aclose()

    bundle = run_async(go())
    assert len(bundle.assertions) == len(ALL_FIELDS)
