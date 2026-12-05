"""The messages between the portal and the case opener (spec 07-infra Part A).

Both planes import this file (portal spec P1, N5). Refused input is never
echoed in a validation error, because it holds an NPI.
"""

from enum import StrEnum
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from common.evidence import NonEmptyStr, Npi
from common.states import AgentCaseState, DispatchState

__all__ = [
    "FAILURE_REASON_MAX",
    "CaseOpenerError",
    "CaseOpenerErrorCode",
    "CaseProgress",
    "OpenCaseRequest",
    "OpenCaseResponse",
]

FAILURE_REASON_MAX = 200


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class OpenCaseRequest(_Frozen):
    """Open a case for one NPI. The same request id again returns the same case."""

    request_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,100}$")]
    npi: Npi
    gold_version: NonEmptyStr | None = None
    """The Gold version the portal showed; None accepts today's."""


class OpenCaseResponse(_Frozen):
    agent_case_id: NonEmptyStr
    created: bool


class CaseProgress(_Frozen):
    """How one case is going."""

    agent_case_id: NonEmptyStr
    agent_state: AgentCaseState
    dispatch_state: DispatchState
    attempts: Annotated[int, Field(ge=0)]
    failure_reason: Annotated[str, Field(max_length=FAILURE_REASON_MAX)] | None
    finished_at: AwareDatetime | None


class CaseOpenerErrorCode(StrEnum):
    NOT_IN_DIRECTORY = "NOT_IN_DIRECTORY"
    GOLD_VERSION_CHANGED = "GOLD_VERSION_CHANGED"
    REQUEST_ID_REUSED = "REQUEST_ID_REUSED"
    TRY_AGAIN = "TRY_AGAIN"
    NOT_FOUND = "NOT_FOUND"
    INVALID_INPUT = "INVALID_INPUT"
    UNAUTHORIZED = "UNAUTHORIZED"


class CaseOpenerError(_Frozen):
    """The body of every error answer. The message never holds a full NPI."""

    code: CaseOpenerErrorCode
    message: NonEmptyStr
