"""Staged follow-up tasks for the portal, one per finding that isn't CONFIRMED (spec 05 C4).

Pure: no I/O. OUTREACH (Part D) saves the result with the report.
"""

from agent_plane.graph.routing.router import Route
from agent_plane.graph.state import StagedAction, StagedActionKind
from common.validation_report import ValidationReport, ValidationRow, ValidationStatus

__all__ = ["stage_actions"]

_V, _K = ValidationStatus, StagedActionKind


def stage_actions(report: ValidationReport, route: Route) -> tuple[StagedAction, ...]:
    """D9, in report row order; nothing for an auto-confirmed case."""
    if route is Route.AUTO_CONFIRM:
        return ()
    rows = [row for entry in report.validations for row in entry.validation_rows]
    staged = []
    for row, key in zip(rows, report.finding_keys(), strict=True):
        kind = _kind(row)
        if kind is None:
            continue
        staged.append(
            StagedAction(
                finding_key=key.to_str(),
                field=key.field_name,
                location_key=key.location_key,
                kind=kind,
                reason=row.reason_code,
            )
        )
    return tuple(staged)


def _kind(row: ValidationRow) -> StagedActionKind | None:
    """Plan default 3: fatal first, then outreach, review, verify; CONFIRMED stages nothing."""
    status = row.validation_status
    if status is _V.FATAL_FLAW:
        return _K.ESCALATE
    if status is _V.DISCREPANCY:
        return _K.OUTREACH if row.confidence.action == "PROVIDER_OUTREACH" else _K.REVIEW
    if status is _V.CANNOT_BE_VERIFIED:
        return _K.VERIFY
    return None
