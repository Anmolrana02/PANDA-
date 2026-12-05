"""Creates audits and cases, and asks the case opener to start them (spec P1 Part B2, B4).

Gold is read on every call (no cache). Error messages never hold a full NPI:
unknown providers are named by their last four digits. Sending claims each case
with one conditional UPDATE, so two senders at once never open a case twice.
"""

import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from common.states import PortalBatchState
from data_plane.seed.load_seed import GOLD_FILE, load_gold
from data_plane.stores.directory_store import gold_fingerprint
from portal_plane.api.errors import ApiError, ErrorCode
from portal_plane.api.models import Audit, AuditBatch, AuditCase, new_id
from portal_plane.api.schemas import AuditAnswer, AuditListItem, BatchItem, CaseItem
from portal_plane.api.services.case_opener_client import CaseOpener, CaseOpenerCallError
from portal_plane.api.settings import PortalSettings

__all__ = [
    "BATCH_SIZE",
    "MAX_NPIS",
    "SendState",
    "audit_answer",
    "create_audit",
    "list_audits",
    "read_gold",
    "send_case",
    "send_in_background",
    "send_pending_cases",
]

_log = logging.getLogger(__name__)

BATCH_SIZE = 20  # guide 1.3
MAX_NPIS = 100  # P1 open default 2
MAX_NAME = 200


class SendState(StrEnum):
    """How sending one case to the agent went (guide 4 step 2)."""

    NOT_SENT = "NOT_SENT"
    SENDING = "SENDING"
    SENT = "SENT"
    SEND_FAILED = "SEND_FAILED"


def read_gold(seed_dir: Path) -> tuple[dict[str, dict[str, Any]], str]:
    """Gold rows by NPI, in file order, and the Gold version (fingerprint)."""
    rows = {str(row["npi"]): row for row in load_gold(seed_dir) if row.get("npi")}
    return rows, gold_fingerprint(seed_dir / GOLD_FILE)


def _invalid(message: str) -> ApiError:
    return ApiError(ErrorCode.INVALID_INPUT, message)


def _checked_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise _invalid("name must not be blank")
    if len(cleaned) > MAX_NAME:
        raise _invalid(f"name must be at most {MAX_NAME} characters")
    return cleaned


def _check_npis(npis: Sequence[str]) -> None:
    if not 1 <= len(npis) <= MAX_NPIS:
        raise _invalid(f"give 1 to {MAX_NPIS} NPIs")
    if any(len(npi) != 10 or not npi.isdigit() for npi in npis):
        raise _invalid("every NPI must be exactly 10 digits")
    if len(set(npis)) != len(npis):
        raise _invalid("an NPI is listed more than once")


async def create_audit(
    session: AsyncSession, settings: PortalSettings, *, name: str, npis: Sequence[str]
) -> Audit:
    """Check the input, then save the audit, its batches of 20 and its cases in one transaction."""
    cleaned = _checked_name(name)
    _check_npis(npis)
    gold, gold_version = await asyncio.to_thread(read_gold, settings.seed_dir)
    unknown = [f"...{npi[-4:]}" for npi in npis if npi not in gold]
    if unknown:
        raise ApiError(
            ErrorCode.NOT_IN_DIRECTORY,
            f"{len(unknown)} provider(s) not in the directory: {', '.join(unknown)}",
            {"unknown": unknown},
        )
    audit = Audit(
        audit_id=new_id("aud"),
        name=cleaned,
        gold_version=gold_version,
        representation=settings.representation,
        created_by=settings.reviewer,
        created_at=datetime.now(UTC),
    )
    session.add(audit)
    for start in range(0, len(npis), BATCH_SIZE):
        batch = AuditBatch(
            batch_id=new_id("bat"),
            audit_id=audit.audit_id,
            position=start // BATCH_SIZE + 1,
            state=PortalBatchState.OPEN.value,
        )
        session.add(batch)
        for offset, npi in enumerate(npis[start : start + BATCH_SIZE]):
            session.add(
                AuditCase(
                    case_id=new_id("pcase"),
                    audit_id=audit.audit_id,
                    batch_id=batch.batch_id,
                    position=offset + 1,
                    npi=npi,
                    send_state=SendState.NOT_SENT.value,
                    send_attempts=0,
                    fully_actioned=False,
                )
            )
    await session.commit()
    return audit


async def audit_answer(session: AsyncSession, audit_id: str) -> AuditAnswer:
    """One audit with its batches and cases, in order. Unknown id: 404 NOT_FOUND."""
    audit = await session.get(Audit, audit_id)
    if audit is None:
        raise ApiError(ErrorCode.NOT_FOUND, "audit not found")
    batches = (
        await session.scalars(
            select(AuditBatch).where(AuditBatch.audit_id == audit_id).order_by(AuditBatch.position)
        )
    ).all()
    cases = (
        await session.scalars(
            select(AuditCase).where(AuditCase.audit_id == audit_id).order_by(AuditCase.position)
        )
    ).all()
    items = []
    for batch in batches:
        mine = [
            CaseItem(
                case_id=case.case_id,
                npi=case.npi,
                position=case.position,
                send_state=case.send_state,
                send_error=case.send_error,
            )
            for case in cases
            if case.batch_id == batch.batch_id
        ]
        items.append(
            BatchItem(
                batch_id=batch.batch_id,
                position=batch.position,
                state=batch.state,
                assignee=batch.assignee,
                case_count=len(mine),
                cases=mine,
            )
        )
    return AuditAnswer(
        audit_id=audit.audit_id,
        name=audit.name,
        gold_version=audit.gold_version,
        representation=audit.representation,
        created_by=audit.created_by,
        created_at=audit.created_at,
        batches=items,
    )


async def list_audits(session: AsyncSession) -> list[AuditListItem]:
    """Every audit, newest first, with batch and case counts and the batch states."""
    audits = (await session.scalars(select(Audit).order_by(Audit.created_at.desc()))).all()
    batches = (await session.scalars(select(AuditBatch).order_by(AuditBatch.position))).all()
    counts = dict(
        (
            await session.execute(
                select(AuditCase.audit_id, func.count()).group_by(AuditCase.audit_id)
            )
        )
        .tuples()
        .all()
    )
    items = []
    for audit in audits:
        states = [batch.state for batch in batches if batch.audit_id == audit.audit_id]
        items.append(
            AuditListItem(
                audit_id=audit.audit_id,
                name=audit.name,
                created_at=audit.created_at,
                batch_count=len(states),
                case_count=counts.get(audit.audit_id, 0),
                batch_states=states,
            )
        )
    return items


async def _claim(
    sessions: async_sessionmaker[AsyncSession], case_id: str, allowed: Sequence[SendState]
) -> tuple[int, str, str] | None:
    """NOT_SENT (or an allowed state) -> SENDING, attempts + 1, committed. None if not claimed."""
    async with sessions() as session:
        claimed = (
            await session.execute(
                update(AuditCase)
                .where(
                    AuditCase.case_id == case_id,
                    AuditCase.send_state.in_([state.value for state in allowed]),
                )
                .values(
                    send_state=SendState.SENDING.value, send_attempts=AuditCase.send_attempts + 1
                )
                .returning(AuditCase.send_attempts, AuditCase.npi, AuditCase.audit_id)
                .execution_options(synchronize_session=False)
            )
        ).one_or_none()
        if claimed is None:
            await session.rollback()
            return None
        attempts, npi, audit_id = claimed
        gold_version = await session.scalar(
            select(Audit.gold_version).where(Audit.audit_id == audit_id)
        )
        await session.commit()
    return int(attempts), str(npi), str(gold_version)


async def _finish_send(
    sessions: async_sessionmaker[AsyncSession],
    case_id: str,
    agent_case_id: str | None,
    reason: str | None,
) -> None:
    values: dict[str, Any] = (
        {"send_state": SendState.SENT.value, "agent_case_id": agent_case_id, "send_error": None}
        if agent_case_id is not None
        else {"send_state": SendState.SEND_FAILED.value, "send_error": reason}
    )
    async with sessions() as session:
        await session.execute(
            update(AuditCase)
            .where(AuditCase.case_id == case_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        await session.commit()


async def send_case(
    sessions: async_sessionmaker[AsyncSession],
    opener: CaseOpener,
    case_id: str,
    *,
    retry: bool = False,
) -> bool:
    """Send one case (P1 B4). False if not claimed.

    `retry` (P1 D6) also takes a SEND_FAILED or SENT case: the caller has checked the
    case's state is `failed` (spec 09 P1-13). A failed retry keeps the old agent case link.
    """
    allowed = (
        [SendState.NOT_SENT, SendState.SEND_FAILED, SendState.SENT]
        if retry
        else [SendState.NOT_SENT]
    )
    claimed = await _claim(sessions, case_id, allowed)
    if claimed is None:
        return False
    attempts, npi, gold_version = claimed
    try:
        agent_case_id = await opener.open_case(f"{case_id}-a{attempts}", npi, gold_version)
    except CaseOpenerCallError as error:
        _log.info("case %s not sent: %s", case_id, error.reason)
        await _finish_send(sessions, case_id, None, error.reason)
    else:
        await _finish_send(sessions, case_id, agent_case_id, None)
    return True


async def send_pending_cases(
    sessions: async_sessionmaker[AsyncSession], opener: CaseOpener, audit_id: str
) -> None:
    """Send every NOT_SENT case of the audit, in batch and case order (P1 B4)."""
    async with sessions() as session:
        case_ids = (
            await session.scalars(
                select(AuditCase.case_id)
                .join(AuditBatch, AuditBatch.batch_id == AuditCase.batch_id)
                .where(
                    AuditCase.audit_id == audit_id,
                    AuditCase.send_state == SendState.NOT_SENT.value,
                )
                .order_by(AuditBatch.position, AuditCase.position)
            )
        ).all()
    for case_id in case_ids:
        await send_case(sessions, opener, case_id)


async def send_in_background(
    sessions: async_sessionmaker[AsyncSession], opener: CaseOpener, audit_id: str
) -> None:
    """`send_pending_cases` for a background task: a database failure is logged, never raised."""
    try:
        await send_pending_cases(sessions, opener, audit_id)
    except (SQLAlchemyError, OSError) as error:  # the error text may hold data: type name only
        _log.warning("sending audit %s stopped: %s", audit_id, type(error).__name__)
