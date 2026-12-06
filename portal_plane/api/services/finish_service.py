"""Finish Batch and Expert Review (spec P1 Part E; guide 6.6).

One transaction with the batch row locked (`SELECT ... FOR UPDATE`), so a
finish never interleaves with a save or another finish: the second caller
waits, then sees the new state and gets a 409. On any 409 nothing is written.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.states import PortalBatchState, require_transition
from data_plane.stores.report_store import ReportStore
from portal_plane.api.errors import ApiError, ErrorCode
from portal_plane.api.models import AuditAction, AuditCase, ExpertReviewFinding
from portal_plane.api.services.action_service import locked_batch
from portal_plane.api.services.field_outcome import Decision, Stage, is_final
from portal_plane.api.services.validation_report_service import read_report

__all__ = ["CapturedKey", "finish_batch"]

_P = PortalBatchState


@dataclass(frozen=True)
class CapturedKey:
    case_id: str
    finding_key: str


@dataclass(frozen=True)
class _Latest:
    decision: Decision
    stage: Stage


async def _latest(session: AsyncSession, case_id: str) -> dict[str, _Latest]:
    """The latest action per key with its stage (actions are appended, so the last wins)."""
    rows = await session.scalars(
        select(AuditAction)
        .where(AuditAction.case_id == case_id)
        .order_by(AuditAction.created_at, AuditAction.action_id)
    )
    return {row.finding_key: _Latest(Decision(row.decision), Stage(row.stage)) for row in rows}


def _incomplete(missing: list[dict[str, object]]) -> ApiError:
    return ApiError(
        ErrorCode.BATCH_INCOMPLETE,
        "some findings still need a decision",
        {"missing": missing},
    )


def _move(batch_state: _P, target: _P) -> _P:
    require_transition(batch_state, target)
    return target


async def _first_finish(
    session: AsyncSession, store: ReportStore, cases: list[AuditCase]
) -> list[CapturedKey]:
    """E1: every case reported and every staged key decided; ESCALATE keys are captured."""
    missing: list[dict[str, object]] = []
    escalated: list[CapturedKey] = []
    settled: list[AuditCase] = []
    for case in cases:
        parts = await read_report(store, case.agent_case_id)
        if parts is None:
            missing.append({"case_id": case.case_id, "report_missing": True, "keys": []})
            continue
        latest = await _latest(session, case.case_id)
        staged = [str(action["finding_key"]) for action in parts.staged]
        undecided = [key for key in staged if key not in latest]
        if undecided:
            missing.append({"case_id": case.case_id, "report_missing": False, "keys": undecided})
            continue
        settled.append(case)
        escalated.extend(
            CapturedKey(case.case_id, key)
            for key, action in latest.items()
            if action.decision is Decision.ESCALATE
        )
    if missing:
        raise _incomplete(missing)
    for case in settled:  # P1: fully_actioned is recomputed on every finish
        case.fully_actioned = True
    return escalated


async def _second_finish(session: AsyncSession, batch_id: str, cases: list[AuditCase]) -> None:
    """E2: every captured key has a final latest action made in stage EXPERT."""
    captured = (
        await session.scalars(
            select(ExpertReviewFinding)
            .where(ExpertReviewFinding.batch_id == batch_id)
            .order_by(ExpertReviewFinding.captured_at, ExpertReviewFinding.finding_key)
        )
    ).all()
    missing: list[dict[str, object]] = []
    for case in cases:
        keys = [row.finding_key for row in captured if row.case_id == case.case_id]
        if not keys:
            continue
        latest = await _latest(session, case.case_id)
        open_keys = [
            key
            for key in keys
            if key not in latest
            or not is_final(latest[key].decision)
            or latest[key].stage is not Stage.EXPERT
        ]
        if open_keys:
            missing.append({"case_id": case.case_id, "report_missing": False, "keys": open_keys})
    if missing:
        raise _incomplete(missing)


async def finish_batch(
    session: AsyncSession, store: ReportStore, batch_id: str
) -> list[CapturedKey]:
    """Finish the batch; answers the keys captured for Expert Review (empty unless it went there)."""
    batch = await locked_batch(session, batch_id)
    state = _P(batch.state)
    cases = list(
        (
            await session.scalars(
                select(AuditCase).where(AuditCase.batch_id == batch_id).order_by(AuditCase.position)
            )
        ).all()
    )
    now = datetime.now(UTC)
    captured: list[CapturedKey] = []
    if state in (_P.ASSIGNED, _P.IN_PROGRESS):
        captured = await _first_finish(session, store, cases)
        if state is _P.ASSIGNED:
            state = _move(state, _P.IN_PROGRESS)
        state = _move(state, _P.REVIEWER_DECIDED)
        batch.reviewer_decided_at = now
        for key in captured:
            session.add(
                ExpertReviewFinding(
                    batch_id=batch_id,
                    case_id=key.case_id,
                    finding_key=key.finding_key,
                    captured_at=now,
                )
            )
        state = _move(state, _P.EXPERT_REVIEW if captured else _P.CLOSED)
    elif state is _P.EXPERT_REVIEW:
        await _second_finish(session, batch_id, cases)
        state = _move(state, _P.CLOSED)
    else:
        raise ApiError(ErrorCode.INVALID_STATE, "this batch cannot be finished now")
    batch.state = state.value
    if state is _P.CLOSED:
        batch.closed_at = now
    await session.commit()
    return captured
