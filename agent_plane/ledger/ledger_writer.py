"""Node 6, write ledger: save the report and the case outcome (spec 05-scoring D-3).

The case is not finished here: OUTREACH sets the final state only after the
report and the staged actions are both saved.
"""

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from agent_plane.graph.langgraph_flow import Step
from agent_plane.graph.state import CaseState
from common.validation_report import ValidationReport
from data_plane.stores.report_store import CaseOutcome, SaveResult

__all__ = ["CaseStore", "make_ledger_step"]


class CaseStore(Protocol):
    """What the last two steps need from the report store (ReportStore matches it)."""

    async def save(
        self, report: ValidationReport, outcome: CaseOutcome | None = None
    ) -> SaveResult: ...

    async def save_staged_actions(
        self, case_id: str, actions: Sequence[Mapping[str, Any]]
    ) -> None: ...


def make_ledger_step(store: CaseStore) -> Step:
    """Save the report with its outcome once; saved before counts as saved."""

    async def write_ledger(state: CaseState) -> dict[str, Any]:
        if state.report is None or state.route is None or state.case_score is None:
            raise ValueError("WRITE_LEDGER needs a scored, routed report")
        outcome = CaseOutcome(
            route=state.route,
            case_score=state.case_score.score,
            coverage=state.case_score.coverage,
        )
        await store.save(state.report, outcome)  # SAVED or ALREADY_SAVED; a conflict raises
        return {"report_saved": True}

    return write_ledger
