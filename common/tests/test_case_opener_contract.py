"""Tests for the portal / case opener messages (spec 07-infra Part A, A1)."""

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from common.case_opener_contract import (
    CaseOpenerError,
    CaseOpenerErrorCode,
    CaseProgress,
    OpenCaseRequest,
    OpenCaseResponse,
)
from common.states import AgentCaseState, DispatchState

NPI = "1000000004"


def _progress(**changes: Any) -> CaseProgress:
    values: dict[str, Any] = {
        "agent_case_id": "case-1",
        "agent_state": AgentCaseState.CREATED,
        "dispatch_state": DispatchState.PENDING,
        "attempts": 0,
        "failure_reason": None,
        "finished_at": None,
    }
    return CaseProgress(**{**values, **changes})


@pytest.mark.parametrize("request_id", ["a", "batch-7.npi_2", "x" * 100])
def test_a1_good_request_ids(request_id: str) -> None:
    request = OpenCaseRequest(request_id=request_id, npi=NPI)

    assert request.request_id == request_id
    assert request.gold_version is None


@pytest.mark.parametrize("request_id", ["", "has space", "x" * 101, "a/b", "a\n"])
def test_a1_bad_request_ids_are_refused(request_id: str) -> None:
    with pytest.raises(ValidationError):
        OpenCaseRequest(request_id=request_id, npi=NPI)


def test_a1_a_refused_request_never_echoes_the_npi() -> None:
    with pytest.raises(ValidationError) as error:
        OpenCaseRequest(request_id="has space", npi="123456789012")

    assert "123456789012" not in str(error.value)


def test_a1_a_failure_reason_has_at_most_200_characters() -> None:
    assert _progress(failure_reason="x" * 200).failure_reason == "x" * 200
    with pytest.raises(ValidationError):
        _progress(failure_reason="x" * 201)


def test_a1_attempts_and_finished_at_are_checked() -> None:
    assert _progress(finished_at=datetime.now(UTC)).finished_at is not None
    with pytest.raises(ValidationError):
        _progress(attempts=-1)
    with pytest.raises(ValidationError):
        _progress(finished_at=datetime(2026, 12, 5))  # no time zone


def test_a1_messages_are_frozen_and_take_no_extra_fields() -> None:
    response = OpenCaseResponse(agent_case_id="case-1", created=True)

    with pytest.raises(ValidationError):
        response.created = False
    with pytest.raises(ValidationError):
        OpenCaseRequest.model_validate({"request_id": "a", "npi": NPI, "extra": 1})


def test_a1_the_error_body_and_its_codes() -> None:
    body = CaseOpenerError(code=CaseOpenerErrorCode.NOT_FOUND, message="no such case")

    assert body.model_dump(mode="json") == {"code": "NOT_FOUND", "message": "no such case"}
    assert [code.value for code in CaseOpenerErrorCode] == [
        "NOT_IN_DIRECTORY",
        "GOLD_VERSION_CHANGED",
        "REQUEST_ID_REUSED",
        "TRY_AGAIN",
        "NOT_FOUND",
        "INVALID_INPUT",
        "UNAUTHORIZED",
    ]
