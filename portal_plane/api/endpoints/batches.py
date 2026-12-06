"""The batch view (spec P1 C6), taking a batch (D1) and finishing it (E1-E4)."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from data_plane.stores.report_store import ReportStore
from portal_plane.api.db import get_report_store, get_session
from portal_plane.api.deps import get_settings
from portal_plane.api.errors import ApiError, ErrorCode
from portal_plane.api.models import Audit, AuditBatch, AuditCase
from portal_plane.api.schemas import (
    BatchAnswer,
    BatchCaseItem,
    CapturedKeyItem,
    FinishedBatchAnswer,
    ProgressItem,
)
from portal_plane.api.services.action_service import take_batch
from portal_plane.api.services.finish_service import finish_batch
from portal_plane.api.services.gold_view import gold_by_npi, provider_name, text_or_none
from portal_plane.api.settings import PortalSettings

__all__ = ["batch_answer", "router"]

router = APIRouter()


async def batch_answer(
    session: AsyncSession, settings: PortalSettings, batch_id: str
) -> BatchAnswer:
    """The batch view; name and type are null for an NPI Gold no longer has (guide 6.2)."""
    batch = await session.get(AuditBatch, batch_id)
    if batch is None:
        raise ApiError(ErrorCode.NOT_FOUND, "batch not found")
    audit = await session.get(Audit, batch.audit_id)
    assert audit is not None  # foreign key
    cases = (
        await session.scalars(
            select(AuditCase).where(AuditCase.batch_id == batch_id).order_by(AuditCase.position)
        )
    ).all()
    gold = await asyncio.to_thread(gold_by_npi, settings.seed_dir)
    items = []
    for case in cases:
        row = gold.get(case.npi)
        items.append(
            BatchCaseItem(
                case_id=case.case_id,
                npi=case.npi,
                name=(provider_name(row) or None) if row is not None else None,
                npi_type=text_or_none(row.get("npi_type")) if row is not None else None,
                fully_actioned=case.fully_actioned,
                send_state=case.send_state,
            )
        )
    return BatchAnswer(
        batch_id=batch.batch_id,
        audit_id=audit.audit_id,
        audit_name=audit.name,
        position=batch.position,
        state=batch.state,
        assignee=batch.assignee,
        cases=items,
        progress=ProgressItem(
            done=sum(1 for case in cases if case.fully_actioned), total=len(cases)
        ),
    )


@router.get("/batches/{batch_id}")
async def get_batch(
    batch_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[PortalSettings, Depends(get_settings)],
) -> BatchAnswer:
    return await batch_answer(session, settings, batch_id)


@router.post("/batches/{batch_id}/take")
async def post_take(
    batch_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[PortalSettings, Depends(get_settings)],
) -> BatchAnswer:
    """D1: OPEN → ASSIGNED to the demo reviewer."""
    await take_batch(session, settings, batch_id)
    return await batch_answer(session, settings, batch_id)


@router.post("/batches/{batch_id}/finish")
async def post_finish(
    batch_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    store: Annotated[ReportStore, Depends(get_report_store)],
    settings: Annotated[PortalSettings, Depends(get_settings)],
) -> FinishedBatchAnswer:
    """E1-E3: first finish (to CLOSED or EXPERT_REVIEW) or second finish (to CLOSED)."""
    captured = await finish_batch(session, store, batch_id)
    return FinishedBatchAnswer(
        batch=await batch_answer(session, settings, batch_id),
        expert_review_keys=[
            CapturedKeyItem(case_id=key.case_id, finding_key=key.finding_key) for key in captured
        ],
    )
