"""Node 5, route: the case's route and its final state (spec 05-scoring Part C).

Plain deterministic Python: it reads row statuses and actions, the case score
and the policy file's coverage line. No I/O, no LLM.
"""

from collections.abc import Iterator
from enum import StrEnum

from agent_plane.graph.scoring.acl_engine import ConfidencePolicy
from agent_plane.graph.state import CaseScore, ScoreBand
from common.states import AgentCaseState
from common.validation_report import ValidationReport, ValidationRow, ValidationStatus

__all__ = ["Route", "choose_route", "terminal_status"]


class Route(StrEnum):
    """The case routes (the guide's words, spec 05 C1)."""

    AUTO_CONFIRM = "auto_confirm"
    NEEDS_REVIEW = "needs_review"
    ESCALATE = "escalate"
    FATAL = "fatal"
    PROVIDER_OUTREACH = "provider_outreach"
    EXPERT = "expert"


def _rows(report: ValidationReport) -> Iterator[ValidationRow]:
    for entry in report.validations:
        yield from entry.validation_rows


def choose_route(
    report: ValidationReport, case_score: CaseScore, policy: ConfidencePolicy
) -> Route:
    """D8, first match wins. A missing score or band never auto-confirms."""
    rows = list(_rows(report))
    statuses = {row.validation_status for row in rows}
    actions = {row.confidence.action for row in rows}
    if ValidationStatus.FATAL_FLAW in statuses:
        return Route.FATAL
    if "EXPERT" in actions:
        return Route.EXPERT
    if "PROVIDER_OUTREACH" in actions:
        return Route.PROVIDER_OUTREACH
    band = case_score.band
    if (
        band is ScoreBand.HIGH
        and case_score.coverage >= policy.auto_confirm_min_coverage
        and ValidationStatus.DISCREPANCY not in statuses
    ):
        return Route.AUTO_CONFIRM
    if band in (ScoreBand.HIGH, ScoreBand.MEDIUM):
        return Route.NEEDS_REVIEW
    return Route.ESCALATE


def terminal_status(route: Route) -> AgentCaseState:
    """C3: only an auto-confirmed case closes; every other route waits for a person."""
    return AgentCaseState.CLOSED if route is Route.AUTO_CONFIRM else AgentCaseState.HITL_PENDING
