"""Taking a batch and saving a reviewer decision (spec P1 D1, D2; guide 6.4).

Both run in one transaction with the batch row locked (`SELECT ... FOR UPDATE`),
so two saves on one batch never interleave with a finish. Actions are appended,
never changed (CLAUDE.md: existing findings are never rewritten).
"""

from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.finding_key import FindingKey
from common.states import PortalBatchState, require_transition
from data_plane.stores.report_store import ReportStore
from portal_plane.api.errors import ApiError, ErrorCode
from portal_plane.api.models import AuditAction, AuditBatch, AuditCase, new_id
from portal_plane.api.schemas import NewActionBody, ProgressItem, SavedActionAnswer
from portal_plane.api.services.field_outcome import (
    Decision,
    DecisionNotAllowed,
    allowed_decisions,
    decided_value,
)
from portal_plane.api.services.review_findings import build_review_findings, stage_for
from portal_plane.api.services.validation_report_service import (
    expert_keys,
    latest_actions,
    read_report,
)
from portal_plane.api.settings import PortalSettings

__all__ = ["batch_progress", "locked_batch", "parse_key", "save_action", "take_batch"]

_READ_ONLY = frozenset({PortalBatchState.REVIEWER_DECIDED, PortalBatchState.CLOSED})


async def locked_batch(session: AsyncSession, batch_id: str) -> AuditBatch:
    """The batch row, locked until the transaction ends; 404 when unknown."""
    batch = await session.scalar(
        select(AuditBatch).where(AuditBatch.batch_id == batch_id).with_for_update()
    )
    if batch is None:
        raise ApiError(ErrorCode.NOT_FOUND, "batch not found")
    return batch


async def take_batch(session: AsyncSession, settings: PortalSettings, batch_id: str) -> None:
    """D1: OPEN → ASSIGNED to the demo reviewer; any other state → 409 INVALID_STATE."""
    batch = await locked_batch(session, batch_id)
    if batch.state != PortalBatchState.OPEN.value:
        raise ApiError(ErrorCode.INVALID_STATE, "only an open batch can be taken")
    require_transition(PortalBatchState.OPEN, PortalBatchState.ASSIGNED)
    batch.state = PortalBatchState.ASSIGNED.value
    batch.assignee = settings.reviewer
    await session.commit()


def parse_key(text: str) -> FindingKey:
    """The finding key, or 422 INVALID_INPUT (the text is never echoed)."""
    try:
        return FindingKey.from_str(text)
    except (ValueError, ValidationError):
        raise ApiError(ErrorCode.INVALID_INPUT, "finding_key is not a valid key") from None


async def batch_progress(session: AsyncSession, batch_id: str) -> ProgressItem:
    flags = (
        await session.scalars(
            select(AuditCase.fully_actioned).where(AuditCase.batch_id == batch_id)
        )
    ).all()
    return ProgressItem(done=sum(1 for flag in flags if flag), total=len(flags))


def _trimmed(text: str | None) -> str | None:
    value = (text or "").strip()
    return value or None


async def save_action(
    session: AsyncSession,
    store: ReportStore,
    settings: PortalSettings,
    case_id: str,
    body: NewActionBody,
) -> SavedActionAnswer:
    """D2 steps 1-9, in one transaction."""
    case = await session.get(AuditCase, case_id)
    if case is None:
        raise ApiError(ErrorCode.NOT_FOUND, "case not found")
    batch = await locked_batch(session, case.batch_id)
    state = PortalBatchState(batch.state)
    if state is PortalBatchState.OPEN:
        raise ApiError(ErrorCode.BATCH_NOT_TAKEN, "take the batch before saving decisions")
    if state in _READ_ONLY:
        raise ApiError(ErrorCode.BATCH_READ_ONLY, "this batch can no longer be changed")

    parts = await read_report(store, case.agent_case_id)
    if parts is None:
        raise ApiError(ErrorCode.REPORT_NOT_READY, "this case has no report yet")
    key = parse_key(body.finding_key)
    text_key = key.to_str()
    rows = {
        found.to_str(): row
        for entry in parts.report.validations
        for row, found in zip(entry.validation_rows, entry.finding_keys(), strict=True)
    }
    if text_key not in rows:
        raise ApiError(ErrorCode.NOT_FOUND, "finding not in this case's report")
    captured = await expert_keys(session, batch.batch_id, case.case_id)
    if state is PortalBatchState.EXPERT_REVIEW and text_key not in captured:
        raise ApiError(
            ErrorCode.BATCH_READ_ONLY, "only escalated findings are open in Expert Review"
        )

    row = rows[text_key]
    stage = stage_for(state)
    decision = Decision(body.decision)
    if decision not in allowed_decisions(row, stage):
        raise ApiError(ErrorCode.DECISION_NOT_ALLOWED, f"{decision.value} is not allowed here")
    try:
        value = decided_value(decision, row, body.decided_value)
    except DecisionNotAllowed as error:
        raise ApiError(ErrorCode.DECISION_NOT_ALLOWED, str(error)) from None

    assert case.agent_case_id is not None  # a report exists for it
    session.add(
        AuditAction(
            action_id=new_id("act"),
            case_id=case.case_id,
            agent_case_id=case.agent_case_id,
            finding_key=text_key,
            field_name=key.field_name,
            representation=key.representation,
            location_key=key.location_key,
            stage=stage.value,
            decision=decision.value,
            decided_value=value,
            baseline_value=row.gold_value,
            recommended_value=row.recommended_value,
            validation_status=row.validation_status.value,
            confidence_score=row.confidence.score,
            feedback=_trimmed(body.feedback),
            reviewer=settings.reviewer,
            created_at=datetime.now(UTC),
        )
    )
    if state is PortalBatchState.ASSIGNED:
        require_transition(state, PortalBatchState.IN_PROGRESS)
        batch.state = PortalBatchState.IN_PROGRESS.value
        state = PortalBatchState.IN_PROGRESS
    await session.flush()

    latest = await latest_actions(session, case.case_id)
    staged_keys = {str(action["finding_key"]) for action in parts.staged}
    case.fully_actioned = staged_keys <= latest.keys()
    await session.flush()
    findings = build_review_findings(parts.report, parts.staged, latest, captured, state)
    progress = await batch_progress(session, batch.batch_id)
    await session.commit()
    finding = next(item for item in findings if item.finding_key == text_key)
    return SavedActionAnswer(finding=finding, progress=progress)
