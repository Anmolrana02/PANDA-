"""Turns a validation report into rows for the review screen (spec P1 C3-C5). Pure: no I/O.

One ReviewFinding per validation row (per FindingKey). Order (C5): provider rows
in field-catalog order; then one group per location, in the order of the
practice_locations rows (inside a group: practice_locations, practice_address,
location_name, then the rest in catalog order); a location with no
practice_locations row last, in report order. The screen never re-sorts (P2 W4).
"""

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from common.field_catalog import all_fields
from common.finding_key import FindingKey
from common.states import PortalBatchState
from common.validation_report import ValidationEntry, ValidationReport, ValidationRow
from portal_plane.api.schemas import (
    ConfidenceItem,
    LatestActionItem,
    LocationItem,
    ReviewFinding,
    SourceItem,
)
from portal_plane.api.services.field_outcome import DECISION_ORDER, Stage, allowed_decisions

__all__ = ["build_review_findings", "review_state", "stage_for"]

_CATALOG_ORDER = {spec.name: index for index, spec in enumerate(all_fields())}
_LOCATION_FIRST = ("practice_locations", "practice_address", "location_name")
_LOCATION_SET = "practice_locations"
_REVIEW_STATE = {
    "ACCEPT": "COMPLETED",
    "MODIFY": "COMPLETED",
    "OUTREACH": "FLAGGED_FOR_OUTREACH",
    "ESCALATE": "ESCALATED",
}
_EDITABLE = frozenset({PortalBatchState.ASSIGNED, PortalBatchState.IN_PROGRESS})


def stage_for(batch_state: PortalBatchState) -> Stage:
    """Decisions are made in stage EXPERT while the batch is in Expert Review, else REVIEW."""
    return Stage.EXPERT if batch_state is PortalBatchState.EXPERT_REVIEW else Stage.REVIEW


def review_state(latest: LatestActionItem | None, needs_decision: bool) -> str:
    """C4: the finding's review state from its latest action."""
    if latest is not None:
        return _REVIEW_STATE.get(latest.decision, "COMPLETED")
    return "NEEDS_REVIEW" if needs_decision else "NO_ACTION_NEEDED"


def _location_order(rows: Sequence[tuple[ValidationEntry, ValidationRow, FindingKey]]) -> list[str]:
    ordered = [key.location_key for entry, _row, key in rows if entry.field == _LOCATION_SET]
    for _entry, _row, key in rows:  # locations without a practice_locations row go last
        if not key.is_provider_scope() and key.location_key not in ordered:
            ordered.append(key.location_key)
    return ordered


def _field_rank(field: str) -> tuple[int, int]:
    if field in _LOCATION_FIRST:
        return (0, _LOCATION_FIRST.index(field))
    return (1, _CATALOG_ORDER.get(field, len(_CATALOG_ORDER)))


def _sources(entry: ValidationEntry, row: ValidationRow) -> list[SourceItem]:
    wanted = set(row.evidence_sources)
    return [
        SourceItem.model_validate(source.model_dump(mode="json"))
        for source in entry.sources
        if source.source_id in wanted
    ]


def build_review_findings(
    report: ValidationReport,
    staged_actions: Sequence[Mapping[str, Any]],
    latest_actions: Mapping[str, LatestActionItem],
    expert_keys: Collection[str],
    batch_state: PortalBatchState,
) -> list[ReviewFinding]:
    """Every finding of the report, ordered and with its review state (C3-C5, D5)."""
    rows = [
        (entry, row, key)
        for entry in report.validations
        for row, key in zip(entry.validation_rows, entry.finding_keys(), strict=True)
    ]
    staged = {str(action["finding_key"]): str(action["kind"]) for action in staged_actions}
    locations = _location_order(rows)
    stage = stage_for(batch_state)

    def sort_key(item: tuple[ValidationEntry, ValidationRow, FindingKey]) -> tuple[int, ...]:
        entry, _row, key = item
        if key.is_provider_scope():
            return (0, _CATALOG_ORDER.get(entry.field, len(_CATALOG_ORDER)), 0)
        return (1, locations.index(key.location_key), *_field_rank(entry.field))

    findings = []
    for entry, row, key in sorted(rows, key=sort_key):
        text_key = key.to_str()
        latest = latest_actions.get(text_key)
        needs_decision = text_key in staged
        editable = batch_state in _EDITABLE or (
            batch_state is PortalBatchState.EXPERT_REVIEW and text_key in expert_keys
        )
        allowed = allowed_decisions(row, stage)
        location = row.location_context
        findings.append(
            ReviewFinding(
                finding_key=text_key,
                field=key.field_name,
                representation=key.representation,
                location_key=key.location_key,
                scope="provider" if key.is_provider_scope() else "location",
                location=None
                if location is None
                else LocationItem.model_validate(location.model_dump(mode="json")),
                location_number=None
                if key.is_provider_scope()
                else locations.index(key.location_key) + 1,
                outcome=row.validation_status.value,
                reason_code=row.reason_code.value,
                gold_value=row.gold_value,
                evidence_value=row.evidence_value,
                recommended_value=row.recommended_value,
                confidence=ConfidenceItem(
                    scored=row.confidence.scored,
                    score=row.confidence.score,
                    action=row.confidence.action,
                ),
                sources=_sources(entry, row),
                rationale=entry.rationale,
                rule_origin=entry.rule_origin.value,
                needs_decision=needs_decision,
                staged_kind=staged.get(text_key),
                latest_action=latest,
                review_state=review_state(latest, needs_decision),
                allowed_decisions=[d.value for d in DECISION_ORDER if d in allowed],
                editable=editable,
            )
        )
    return findings
