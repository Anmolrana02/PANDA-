"""The interface every source adapter follows (spec 03-evidence Part B).

An adapter gets an EvidenceRequest (one planned task plus the case's ids and
versions) and returns one EvidenceBundle. It never sees CaseState or Gold.
When the source itself fails (timeout, bad reply, file missing) the adapter
raises SourceUnavailable; any other exception is a bug in our code.
"""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict

from common.evidence import (
    AssertionStatus,
    EvidenceAssertion,
    EvidenceBundle,
    NonEmptyStr,
    Npi,
    QualityLabel,
    SourceId,
)
from common.search_plan import SourceTask

__all__ = [
    "EvidenceRequest",
    "SourceAdapter",
    "SourceUnavailable",
    "field_text",
    "make_bundle",
    "unavailable_bundle",
]


class EvidenceRequest(BaseModel):
    """Everything an adapter may know about the case. Later the Service Bus message (Phase 7)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: NonEmptyStr
    npi: Npi
    gold_version: NonEmptyStr
    trust_matrix_version: NonEmptyStr
    supplement_version: NonEmptyStr
    correlation_id: NonEmptyStr
    task: SourceTask


class SourceUnavailable(Exception):
    """The source failed (timeout, bad reply, file missing). Not a bug in our code."""


class SourceAdapter(Protocol):
    """One evidence source."""

    source_id: SourceId
    adapter_version: str

    async def fetch(self, request: EvidenceRequest) -> EvidenceBundle:
        """Ask the source for the task's fields and return one bundle."""
        ...


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == []


def field_text(columns: Sequence[str], values: Sequence[Any]) -> str | None:
    """A field's raw value as text (decision 9).

    None when every value is empty; one column: the value if it is text, else
    its JSON; several columns: JSON of {column: value} in the given order.
    """
    if all(_is_empty(value) for value in values):
        return None
    if len(columns) == 1:
        value = values[0]
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return json.dumps(dict(zip(columns, values, strict=True)), ensure_ascii=False)


def make_bundle(
    request: EvidenceRequest,
    source_id: SourceId,
    assertions: Sequence[EvidenceAssertion],
    now: datetime,
) -> EvidenceBundle:
    """The bundle for a request: the request's case fields and versions, then the assertions."""
    return EvidenceBundle(
        case_id=request.case_id,
        npi=request.npi,
        source_id=source_id,
        data_group=request.task.data_group,
        gold_version=request.gold_version,
        trust_matrix_version=request.trust_matrix_version,
        supplement_version=request.supplement_version,
        correlation_id=request.correlation_id,
        created_at=now,
        assertions=tuple(assertions),
    )


def unavailable_bundle(
    request: EvidenceRequest, source_id: SourceId, adapter_version: str, detail: str
) -> EvidenceBundle:
    """One UNAVAILABLE assertion per task field, each saying why."""
    now = datetime.now(UTC)
    assertions = [
        EvidenceAssertion(
            case_id=request.case_id,
            npi=request.npi,
            field_name=name,
            data_group=request.task.data_group,
            source_id=source_id,
            raw_value=None,
            status=AssertionStatus.UNAVAILABLE,
            status_detail=detail,
            url_or_identifier=f"{source_id.value}:unavailable",
            retrieved_at=now,
            quality_label=QualityLabel.STATED,
            adapter_version=adapter_version,
        )
        for name in request.task.fields
    ]
    return make_bundle(request, source_id, assertions, now)
