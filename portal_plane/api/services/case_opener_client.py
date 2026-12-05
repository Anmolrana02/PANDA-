"""Talks to the case opener (spec P1 Part B3, spec 09 P1-6).

`HttpCaseOpener` uses the contract in `common/case_opener_contract.py`: open a
case (`POST /api/v1/cases`) and ask how it is going (`GET /api/v1/cases/{id}`),
with the shared key in `X-Panda-Key`. A call takes at most 10 seconds and is
never retried here (the reviewer's Retry does that). Every failure becomes a
`CaseOpenerCallError` whose `reason` is the short `send_error` text; it never
holds the key, an NPI or the answer's body. `FakeCaseOpener` stands in for tests.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from urllib.parse import quote
from uuid import uuid4

import httpx
from pydantic import SecretStr, ValidationError

from common.case_opener_contract import (
    CaseOpenerError,
    CaseOpenerErrorCode,
    CaseProgress,
    OpenCaseRequest,
    OpenCaseResponse,
)
from common.states import AgentCaseState, DispatchState

__all__ = [
    "CALL_TIMEOUT_SECONDS",
    "KEY_HEADER",
    "CaseOpener",
    "CaseOpenerCallError",
    "FakeCaseOpener",
    "HttpCaseOpener",
    "OpenCall",
    "SendError",
]

CALL_TIMEOUT_SECONDS = 10.0
KEY_HEADER = "X-Panda-Key"


class SendError:
    """The short reasons saved in `audit_cases.send_error` (spec 09 P1-6)."""

    NOT_IN_DIRECTORY = "not in directory"
    GOLD_VERSION_CHANGED = "gold version changed"
    UNAVAILABLE = "case opener unavailable"
    KEY_WRONG = "case opener key wrong"
    REQUEST_ID_REUSED = "request id reused"
    OTHER = "case opener error"


_REASONS: Mapping[CaseOpenerErrorCode, str] = {
    CaseOpenerErrorCode.NOT_IN_DIRECTORY: SendError.NOT_IN_DIRECTORY,
    CaseOpenerErrorCode.GOLD_VERSION_CHANGED: SendError.GOLD_VERSION_CHANGED,
    CaseOpenerErrorCode.TRY_AGAIN: SendError.UNAVAILABLE,
    CaseOpenerErrorCode.UNAUTHORIZED: SendError.KEY_WRONG,
    CaseOpenerErrorCode.REQUEST_ID_REUSED: SendError.REQUEST_ID_REUSED,
}


class CaseOpenerCallError(Exception):
    """A call to the case opener failed. `reason` is the send_error text."""

    def __init__(self, reason: str, code: CaseOpenerErrorCode | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code


class CaseOpener(Protocol):
    """What the portal needs from the case opener (P1 B3, N1-N4)."""

    async def open_case(self, request_id: str, npi: str, gold_version: str | None) -> str:
        """Open (or find again, for the same request id) a case; gives its agent case id."""
        ...

    async def get_progress(self, agent_case_id: str) -> CaseProgress:
        """How the agent case is going."""
        ...


def _error_from(response: httpx.Response) -> CaseOpenerCallError:
    try:
        body = CaseOpenerError.model_validate(response.json())
    except (ValueError, ValidationError):
        return CaseOpenerCallError(SendError.OTHER)
    return CaseOpenerCallError(_REASONS.get(body.code, SendError.OTHER), body.code)


class HttpCaseOpener:
    """The real client: one connection pool per app, closed with `aclose()`."""

    def __init__(
        self,
        base_url: str,
        api_key: SecretStr,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = CALL_TIMEOUT_SECONDS,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={KEY_HEADER: api_key.get_secret_value()},
            timeout=timeout,
            transport=transport,
        )

    def __repr__(self) -> str:
        return f"HttpCaseOpener(base_url={str(self._client.base_url)!r})"

    async def _send(self, method: str, path: str, body: object | None = None) -> httpx.Response:
        try:
            return await self._client.request(method, path, json=body)
        except httpx.HTTPError as error:  # timeout, refused, broken connection
            raise CaseOpenerCallError(SendError.UNAVAILABLE) from error

    async def open_case(self, request_id: str, npi: str, gold_version: str | None) -> str:
        request = OpenCaseRequest(request_id=request_id, npi=npi, gold_version=gold_version)
        response = await self._send("POST", "/api/v1/cases", request.model_dump(mode="json"))
        if response.status_code not in (200, 201):
            raise _error_from(response)
        try:
            return OpenCaseResponse.model_validate(response.json()).agent_case_id
        except (ValueError, ValidationError) as error:
            raise CaseOpenerCallError(SendError.OTHER) from error

    async def get_progress(self, agent_case_id: str) -> CaseProgress:
        response = await self._send("GET", f"/api/v1/cases/{quote(agent_case_id, safe='')}")
        if response.status_code != 200:
            raise _error_from(response)
        try:
            return CaseProgress.model_validate(response.json())
        except (ValueError, ValidationError) as error:
            raise CaseOpenerCallError(SendError.OTHER) from error

    async def aclose(self) -> None:
        await self._client.aclose()


@dataclass(frozen=True)
class OpenCall:
    """One open_case call the fake received."""

    request_id: str
    npi: str
    gold_version: str | None


@dataclass
class FakeCaseOpener:
    """An in-memory case opener for tests."""

    cases: dict[str, CaseProgress] = field(default_factory=dict)
    open_calls: list[OpenCall] = field(default_factory=list)
    progress_calls: list[str] = field(default_factory=list)
    _by_request: dict[str, str] = field(default_factory=dict)
    _failures: dict[int, str] = field(default_factory=dict)
    progress_unavailable: bool = False
    """When True, get_progress fails as if the case opener were down."""

    def fail_call(self, number: int, reason: str) -> None:
        """Make the `number`-th open_case call (1-based, counting all calls) fail with `reason`."""
        self._failures[number] = reason

    def fail_next(self, reason: str) -> None:
        """Make the next open_case call fail with `reason`."""
        self.fail_call(len(self.open_calls) + 1, reason)

    def set_progress(
        self,
        agent_case_id: str,
        *,
        agent_state: AgentCaseState,
        dispatch_state: DispatchState,
        failure_reason: str | None = None,
        finished_at: datetime | None = None,
        attempts: int = 1,
    ) -> None:
        self.cases[agent_case_id] = CaseProgress(
            agent_case_id=agent_case_id,
            agent_state=agent_state,
            dispatch_state=dispatch_state,
            attempts=attempts,
            failure_reason=failure_reason,
            finished_at=finished_at,
        )

    async def open_case(self, request_id: str, npi: str, gold_version: str | None) -> str:
        self.open_calls.append(OpenCall(request_id, npi, gold_version))
        reason = self._failures.pop(len(self.open_calls), None)
        if reason is not None:
            raise CaseOpenerCallError(reason)
        if request_id not in self._by_request:
            agent_case_id = f"case-{uuid4().hex}"
            self._by_request[request_id] = agent_case_id
            self.set_progress(
                agent_case_id,
                agent_state=AgentCaseState.CREATED,
                dispatch_state=DispatchState.PENDING,
                attempts=0,
            )
        return self._by_request[request_id]

    async def get_progress(self, agent_case_id: str) -> CaseProgress:
        self.progress_calls.append(agent_case_id)
        if self.progress_unavailable:
            raise CaseOpenerCallError(SendError.UNAVAILABLE)
        progress = self.cases.get(agent_case_id)
        if progress is None:
            raise CaseOpenerCallError(SendError.OTHER, CaseOpenerErrorCode.NOT_FOUND)
        return progress
