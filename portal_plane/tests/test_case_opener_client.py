"""Tests for the case opener client (spec P1 Part B3, spec 09 P1-6). No network: httpx MockTransport."""

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from common.aio import run_async
from common.states import AgentCaseState, DispatchState
from portal_plane.api.services.case_opener_client import (
    CaseOpenerCallError,
    FakeCaseOpener,
    HttpCaseOpener,
)
from portal_plane.tests.conftest import TEST_KEY

BASE = "http://opener.test:8100"
NPI = "1000000101"


def _client(handler: Any) -> HttpCaseOpener:
    return HttpCaseOpener(BASE, SecretStr(TEST_KEY), transport=httpx.MockTransport(handler))


def _error(status: int, code: str) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"code": code, "message": "refused"})

    return handler


def _open(opener: HttpCaseOpener) -> str:
    async def go() -> str:
        try:
            return await opener.open_case("pcase-1-a1", NPI, "gold-sha256-abc")
        finally:
            await opener.aclose()

    return run_async(go())


@pytest.mark.parametrize(
    ("status", "code", "reason"),
    [
        (404, "NOT_IN_DIRECTORY", "not in directory"),
        (409, "GOLD_VERSION_CHANGED", "gold version changed"),
        (503, "TRY_AGAIN", "case opener unavailable"),
        (401, "UNAUTHORIZED", "case opener key wrong"),
        (409, "REQUEST_ID_REUSED", "request id reused"),
        (422, "INVALID_INPUT", "case opener error"),
        (500, "SOMETHING", "case opener error"),
    ],
)
def test_error_codes_give_send_error_words(status: int, code: str, reason: str) -> None:
    with pytest.raises(CaseOpenerCallError) as caught:
        _open(_client(_error(status, code)))
    assert caught.value.reason == reason


@pytest.mark.parametrize(
    "failure", [httpx.ReadTimeout("slow"), httpx.ConnectError("connection refused")]
)
def test_timeout_and_refused_are_unavailable(failure: Exception) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise failure

    with pytest.raises(CaseOpenerCallError) as caught:
        _open(_client(handler))
    assert caught.value.reason == "case opener unavailable"


def test_an_answer_that_does_not_parse_is_an_error() -> None:
    with pytest.raises(CaseOpenerCallError) as caught:
        _open(_client(lambda request: httpx.Response(201, text="<html>")))
    assert caught.value.reason == "case opener error"


@pytest.mark.parametrize("status", [200, 201])
def test_open_gives_the_agent_case_id_and_sends_the_contract(status: int) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json={"agent_case_id": "case-9", "created": status == 201})

    assert _open(_client(handler)) == "case-9"
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == f"{BASE}/api/v1/cases"
    assert request.headers["X-Panda-Key"] == TEST_KEY
    assert json.loads(request.content) == {
        "request_id": "pcase-1-a1",
        "npi": NPI,
        "gold_version": "gold-sha256-abc",
    }


def test_progress_parses_and_carries_the_key() -> None:
    seen: list[httpx.Request] = []
    body = {
        "agent_case_id": "case-9",
        "agent_state": "VALIDATING",
        "dispatch_state": "DISPATCHING",
        "attempts": 1,
        "failure_reason": None,
        "finished_at": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=body)

    async def go() -> Any:
        opener = _client(handler)
        try:
            return await opener.get_progress("case-9")
        finally:
            await opener.aclose()

    progress = run_async(go())
    assert progress.agent_state is AgentCaseState.VALIDATING
    assert progress.dispatch_state is DispatchState.DISPATCHING
    assert str(seen[0].url) == f"{BASE}/api/v1/cases/case-9"
    assert seen[0].headers["X-Panda-Key"] == TEST_KEY


def test_every_call_carries_the_key_even_on_errors() -> None:
    keys: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("X-Panda-Key"))
        return httpx.Response(503, json={"code": "TRY_AGAIN", "message": "busy"})

    with pytest.raises(CaseOpenerCallError):
        _open(_client(handler))
    assert keys == [TEST_KEY]


def test_the_key_is_never_in_repr_or_errors() -> None:
    opener = _client(_error(401, "UNAUTHORIZED"))
    assert TEST_KEY not in repr(opener)
    with pytest.raises(CaseOpenerCallError) as caught:
        _open(opener)
    assert TEST_KEY not in str(caught.value)


# --- the fake used by the other tests ---


def test_fake_same_request_id_same_case_and_failures() -> None:
    fake = FakeCaseOpener()

    async def go() -> None:
        first = await fake.open_case("pcase-1-a1", NPI, "g")
        assert await fake.open_case("pcase-1-a1", NPI, "g") == first
        assert await fake.open_case("pcase-1-a2", NPI, "g") != first
        fake.fail_next("case opener unavailable")
        with pytest.raises(CaseOpenerCallError):
            await fake.open_case("pcase-2-a1", NPI, "g")
        fake.set_progress(
            first,
            agent_state=AgentCaseState.HITL_PENDING,
            dispatch_state=DispatchState.DONE,
            finished_at=datetime(2026, 12, 5, tzinfo=UTC),
        )
        progress = await fake.get_progress(first)
        assert progress.agent_state is AgentCaseState.HITL_PENDING

    run_async(go())
    assert len(fake.cases) == 2
    assert [call.request_id for call in fake.open_calls] == [
        "pcase-1-a1",
        "pcase-1-a1",
        "pcase-1-a2",
        "pcase-2-a1",
    ]
