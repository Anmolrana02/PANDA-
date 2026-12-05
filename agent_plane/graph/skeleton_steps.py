"""The 7 fake steps of the walking skeleton (spec 02d-2 Part A).

The report is built from the provider's real Gold record. No source is asked,
so every row is CANNOT_BE_VERIFIED, with no sources, no evidence value and an
unscored placeholder confidence. The plan, collect and score steps only move
the status: no search plan, no evidence and no trust weights are invented.
"""

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, Protocol

from agent_plane.graph.langgraph_flow import Step
from agent_plane.graph.state import CaseState, NodeName, move_to
from common.evidence import DataGroup
from common.field_catalog import ComparisonMode, Coverage, FieldLevel, FieldSpec, all_fields
from common.finding_key import PROVIDER_SCOPE
from common.states import AgentCaseState
from common.validation_report import (
    ComparisonType,
    Confidence,
    LocationContext,
    ReasonCode,
    ValidationEntry,
    ValidationReport,
    ValidationRow,
    ValidationStatus,
)
from data_plane.stores.directory_store import LOCATION_COLUMNS, GoldRecord
from data_plane.stores.report_store import SaveResult, report_id_for

__all__ = [
    "DATA_GROUP_BY_LEVEL",
    "ROUTE_PLACEHOLDER",
    "ReportSaver",
    "build_skeleton_report",
    "gold_value",
    "location_context",
    "make_skeleton_steps",
    "office_values",
    "ordered_fields",
]

# Placeholders until mentor question 3 (one action vocabulary) is answered.
ROUTE_PLACEHOLDER = "needs_review"
ACTION_PLACEHOLDER = "needs_review"
PENDING_RATIONALE = "No source rule yet (waiting for the mentor)."
SKELETON_RATIONALE = "Skeleton run: no sources were asked yet."

# How a field's data group is chosen until mentor question 10 is answered.
DATA_GROUP_BY_LEVEL: Mapping[FieldLevel, DataGroup] = MappingProxyType(
    {FieldLevel.PROVIDER: DataGroup.IDENTITY, FieldLevel.LOCATION: DataGroup.LOCATION}
)

_LOCATION_ID = "practice_location_id"
_STREET = ("provider_address_line_1", "provider_address_line_2")
_PLACE = ("provider_city", "provider_state", "provider_zip")
_S = AgentCaseState
_UNVERIFIED = ValidationStatus.CANNOT_BE_VERIFIED


class ReportSaver(Protocol):
    """Anything that saves a report: report_store.ReportStore, or a fake in tests."""

    async def save(self, report: ValidationReport) -> SaveResult: ...


def ordered_fields() -> tuple[FieldSpec, ...]:
    """Provider fields, then the SET location field, then the other location fields."""
    fields = all_fields()
    provider = [f for f in fields if f.level is FieldLevel.PROVIDER]
    set_fields = [f for f in fields if f.mode is ComparisonMode.SET]
    location = [
        f for f in fields if f.level is FieldLevel.LOCATION and f.mode is not ComparisonMode.SET
    ]
    return (*provider, *set_fields, *location)


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == []


def gold_value(columns: Sequence[str], values: Mapping[str, Any]) -> str | None:
    """One column: its value (JSON unless text). Several: JSON of {column: value}."""
    picked = [values.get(column) for column in columns]
    if not columns or all(_is_empty(value) for value in picked):
        return None
    if len(columns) == 1:
        value = picked[0]
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return json.dumps(dict(zip(columns, picked, strict=True)), ensure_ascii=False)


def office_values(gold: GoldRecord, index: int) -> dict[str, Any]:
    """The values at one location: item `index` of each location column."""
    return {column: gold.values[column][index] for column in LOCATION_COLUMNS}


def _text(value: Any) -> str:
    return "" if _is_empty(value) else str(value)


def _display_address(office: Mapping[str, Any]) -> str:
    """'line 1 line 2, city state zip', skipping empty parts; else the name or the id."""
    street = " ".join(part for part in (_text(office.get(c)) for c in _STREET) if part)
    place = " ".join(part for part in (_text(office.get(c)) for c in _PLACE) if part)
    address = ", ".join(part for part in (street, place) if part)
    if address:
        return address
    name = _text(office.get("location_name"))
    return name or f"Location {office[_LOCATION_ID]}"


def location_context(office: Mapping[str, Any]) -> LocationContext:
    name = _text(office.get("location_name"))
    return LocationContext(
        display_address=_display_address(office),
        location_name=name or None,
        practice_location_id=office[_LOCATION_ID],
    )


def _row(spec: FieldSpec, values: Mapping[str, Any], **location: Any) -> ValidationRow:
    """One CANNOT_BE_VERIFIED row: reason from coverage and whether Gold has a value."""
    gold_text = gold_value(spec.gold_columns, values)
    if spec.coverage is Coverage.PENDING_MENTOR:
        reason = ReasonCode.NO_SOURCE_RULE
    elif gold_text is not None:
        reason = ReasonCode.MISSING_EVIDENCE_VALUE
    else:
        reason = ReasonCode.NO_VALUE
    group = location.get("location_group_id")
    return ValidationRow(
        validation_row_id=f"{spec.name}:{group or PROVIDER_SCOPE}",
        comparison_type=(
            ComparisonType.ONLY_IN_GOLD if gold_text is not None else ComparisonType.MISSING_VALUE
        ),
        gold_value=gold_text,
        validation_status=_UNVERIFIED,
        reason_code=reason,
        confidence=Confidence(scored=False, action=ACTION_PLACEHOLDER),
        **location,
    )


def _rows(spec: FieldSpec, gold: GoldRecord) -> tuple[ValidationRow, ...]:
    if spec.level is FieldLevel.PROVIDER:
        return (_row(spec, gold.values),)
    rows = []
    for index, location_id in enumerate(gold.location_ids):
        office = office_values(gold, index)
        rows.append(
            _row(
                spec,
                office,
                location_group_id=location_id,
                directory_location_id=location_id,
                location_context=location_context(office),
            )
        )
    return tuple(rows)


def _entry(spec: FieldSpec, gold: GoldRecord, representation: str) -> ValidationEntry:
    pending = spec.coverage is Coverage.PENDING_MENTOR
    return ValidationEntry(
        field=spec.name,
        representation=representation,
        comparison_mode=spec.mode,
        data_group=DATA_GROUP_BY_LEVEL[spec.level],
        status=_UNVERIFIED,
        rationale=PENDING_RATIONALE if pending else SKELETON_RATIONALE,
        sources=(),
        validation_rows=_rows(spec, gold),
    )


def build_skeleton_report(
    gold: GoldRecord, state: CaseState, representation: str
) -> ValidationReport:
    """The 29-field skeleton report for one case. Pure: no I/O, no LLM, no network."""
    return ValidationReport(
        report_id=report_id_for(state.case_id),
        case_id=state.case_id,
        practitioner_npi=state.npi,
        validated_at=datetime.now(UTC),
        gold_version=state.gold_version,
        trust_matrix_version=state.trust_matrix_version,
        supplement_version=state.supplement_version,
        validations=tuple(_entry(spec, gold, representation) for spec in ordered_fields()),
    )


def make_skeleton_steps(
    gold: GoldRecord, representation: str, store: ReportSaver
) -> dict[NodeName, Step]:
    """The 7 async steps for build_case_graph. Only WRITE_LEDGER does I/O (store.save)."""

    async def plan_evidence(state: CaseState) -> dict[str, Any]:
        return {"status": move_to(state, _S.PLANNED)}

    async def collect_evidence(state: CaseState) -> dict[str, Any]:
        return {"status": move_to(state, _S.RETRIEVING)}

    async def validate(state: CaseState) -> dict[str, Any]:
        report = build_skeleton_report(gold, state, representation)
        return {"status": move_to(state, _S.VALIDATING), "report": report}

    async def score(state: CaseState) -> dict[str, Any]:
        return {"status": move_to(state, _S.SCORING)}

    async def route(state: CaseState) -> dict[str, Any]:
        return {"status": move_to(state, _S.ROUTING), "route": ROUTE_PLACEHOLDER}

    async def write_ledger(state: CaseState) -> dict[str, Any]:
        if state.report is None:
            raise ValueError("WRITE_LEDGER needs a report")
        await store.save(state.report)  # SAVED and ALREADY_SAVED are both fine
        return {"report_saved": True}

    async def outreach(state: CaseState) -> dict[str, Any]:
        return {"status": move_to(state, _S.HITL_PENDING)}

    return {
        NodeName.PLAN_EVIDENCE: plan_evidence,
        NodeName.COLLECT_EVIDENCE: collect_evidence,
        NodeName.VALIDATE: validate,
        NodeName.SCORE: score,
        NodeName.ROUTE: route,
        NodeName.WRITE_LEDGER: write_ledger,
        NodeName.OUTREACH: outreach,
    }
