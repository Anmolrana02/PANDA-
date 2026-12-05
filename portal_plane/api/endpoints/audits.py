"""Create and list audits (spec P1 Part B2). Cases are sent after the answer, in the background."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from portal_plane.api.db import Database, get_session
from portal_plane.api.deps import get_case_opener, get_database, get_settings
from portal_plane.api.schemas import AuditAnswer, AuditListItem, NewAuditBody
from portal_plane.api.services.audit_service import (
    audit_answer,
    create_audit,
    list_audits,
    send_in_background,
)
from portal_plane.api.services.case_opener_client import CaseOpener
from portal_plane.api.settings import PortalSettings

__all__ = ["router"]

router = APIRouter()

Session = Annotated[AsyncSession, Depends(get_session)]


@router.post("/audits", status_code=201)
async def post_audit(
    body: NewAuditBody,
    background: BackgroundTasks,
    session: Session,
    settings: Annotated[PortalSettings, Depends(get_settings)],
    database: Annotated[Database, Depends(get_database)],
    opener: Annotated[CaseOpener, Depends(get_case_opener)],
) -> AuditAnswer:
    audit = await create_audit(session, settings, name=body.name, npis=body.npis)
    answer = await audit_answer(session, audit.audit_id)
    background.add_task(send_in_background, database.sessions, opener, audit.audit_id)
    return answer


@router.get("/audits")
async def get_audits(session: Session) -> list[AuditListItem]:
    return await list_audits(session)


@router.get("/audits/{audit_id}")
async def get_audit(audit_id: str, session: Session) -> AuditAnswer:
    return await audit_answer(session, audit_id)
