"""A case's fields (spec P1 Part C1-C2). Reading never opens or retries anything (guide 2.2)."""

import asyncio
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from common.case_opener_contract import CaseOpenerErrorCode
from common.states import PortalBatchState
from data_plane.stores.report_store import ReportStore
from portal_plane.api.db import get_report_store, get_session
from portal_plane.api.deps import get_case_opener, get_settings
from portal_plane.api.errors import ApiError, ErrorCode, store_unavailable
from portal_plane.api.models import AuditBatch, AuditCase
from portal_plane.api.schemas import CaseFieldsAnswer
from portal_plane.api.services.case_opener_client import (
    CaseOpener,
    CaseOpenerCallError,
)
from portal_plane.api.services.case_state import (
    UNKNOWN_TO_OPENER,
    CaseStatus,
    status_before_progress,
    status_from_progress,
)
from portal_plane.api.services.gold_view import gold_by_npi
from portal_plane.api.services.review_findings import build_review_findings
from portal_plane.api.services.validation_report_service import (
    expert_keys,
    latest_actions,
    read_report,
)
from portal_plane.api.settings import PortalSettings

__all__ = ["router"]

router = APIRouter()


async def _progress_status(
    opener: CaseOpener, agent_case_id: str | None, settings: PortalSettings
) -> CaseStatus:
    if agent_case_id is None:  # SENT always has one; defensive
        return CaseStatus("failed", failure_reason=UNKNOWN_TO_OPENER)
    try:
        progress = await opener.get_progress(agent_case_id)
    except CaseOpenerCallError as error:
        if error.code is CaseOpenerErrorCode.NOT_FOUND:
            return CaseStatus("failed", failure_reason=UNKNOWN_TO_OPENER)
        raise store_unavailable("the case opener") from error
    return status_from_progress(progress, datetime.now(UTC), settings.report_grace_seconds)


@router.get("/cases/{case_id}/fields")
async def get_case_fields(
    case_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    store: Annotated[ReportStore, Depends(get_report_store)],
    settings: Annotated[PortalSettings, Depends(get_settings)],
    opener: Annotated[CaseOpener, Depends(get_case_opener)],
) -> CaseFieldsAnswer:
    case = await session.get(AuditCase, case_id)
    if case is None:
        raise ApiError(ErrorCode.NOT_FOUND, "case not found")
    gold = await asyncio.to_thread(gold_by_npi, settings.seed_dir)
    parts = await read_report(store, case.agent_case_id)
    status = status_before_progress(
        in_gold=case.npi in gold,
        has_report=parts is not None,
        send_state=case.send_state,
        send_error=case.send_error,
    ) or await _progress_status(opener, case.agent_case_id, settings)

    findings = []
    if status.state == "ready" and parts is not None:
        batch = await session.get(AuditBatch, case.batch_id)
        assert batch is not None  # foreign key
        findings = build_review_findings(
            parts.report,
            parts.staged,
            await latest_actions(session, case.case_id),
            await expert_keys(session, case.batch_id, case.case_id),
            PortalBatchState(batch.state),
        )
    outcome = parts.outcome if parts is not None else None
    return CaseFieldsAnswer(
        case_id=case.case_id,
        npi=case.npi,
        state=status.state,
        pending_step=status.pending_step,
        failure_reason=status.failure_reason,
        route=outcome.route if outcome else None,
        case_score=outcome.case_score if outcome else None,
        coverage=outcome.coverage if outcome else None,
        staged_count=sum(1 for finding in findings if finding.needs_decision),
        findings=findings,
    )
