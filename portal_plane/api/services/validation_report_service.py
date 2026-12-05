"""Reads the agent's validation report for a case, and the portal's own records about it.

Reports, outcomes and staged actions come only through `report_store` (P1 F3).
Reviewer actions and the Expert Review set come from the portal tables; the
latest action per FindingKey is the current decision (F8).
"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.validation_report import ValidationReport
from data_plane.stores.report_store import CaseOutcome, ReportStore
from portal_plane.api.models import AuditAction, ExpertReviewFinding
from portal_plane.api.schemas import LatestActionItem

__all__ = ["ReportParts", "expert_keys", "latest_actions", "read_report"]


class ReportParts:
    """A case's report with its outcome and staged actions, as the agent saved them."""

    def __init__(
        self,
        report: ValidationReport,
        outcome: CaseOutcome | None,
        staged: Sequence[dict[str, Any]],
    ) -> None:
        self.report = report
        self.outcome = outcome
        self.staged = staged


async def read_report(store: ReportStore, agent_case_id: str | None) -> ReportParts | None:
    """The saved report for the agent case, or None (not sent yet, or no report yet)."""
    if agent_case_id is None:
        return None
    report = await store.get(agent_case_id)
    if report is None:
        return None
    outcome = await store.get_outcome(agent_case_id)
    staged = await store.get_staged_actions(agent_case_id)
    return ReportParts(report, outcome, staged)


async def latest_actions(session: AsyncSession, case_id: str) -> dict[str, LatestActionItem]:
    """The latest reviewer action per finding key of a case (F8)."""
    rows = await session.scalars(
        select(AuditAction)
        .where(AuditAction.case_id == case_id)
        .order_by(AuditAction.created_at, AuditAction.action_id)
    )
    latest: dict[str, LatestActionItem] = {}
    for action in rows:
        latest[action.finding_key] = LatestActionItem(
            decision=action.decision,
            decided_value=action.decided_value,
            feedback=action.feedback,
            reviewer=action.reviewer,
            created_at=action.created_at,
        )
    return latest


async def expert_keys(session: AsyncSession, batch_id: str, case_id: str) -> frozenset[str]:
    """The finding keys of this case captured for Expert Review in this batch."""
    keys = await session.scalars(
        select(ExpertReviewFinding.finding_key).where(
            ExpertReviewFinding.batch_id == batch_id, ExpertReviewFinding.case_id == case_id
        )
    )
    return frozenset(keys)
