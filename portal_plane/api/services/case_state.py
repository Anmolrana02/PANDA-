"""Works out how a portal case is going (spec P1 C2, guide 6.1). Pure.

First match wins:

| # | Situation                                                         | state / pending_step              |
|---|-------------------------------------------------------------------|-----------------------------------|
| 1 | NPI no longer in Gold                                             | not_in_directory                  |
| 2 | a report exists for the agent case                                | ready                             |
| 3 | send_state NOT_SENT or SENDING                                    | pending / start_being_tried       |
| 4 | send_state SEND_FAILED                                            | failed, reason = send_error       |
| 5 | dispatch EXHAUSTED, or agent CANCELLED                            | failed, reason from case opener   |
| 6 | dispatch PENDING, or DISPATCHING while the agent is still CREATED | pending / waiting_for_worker      |
| 7 | agent CREATED to ROUTING                                          | pending / worker_on_it            |
| 8 | agent CLOSED or HITL_PENDING, finished < grace ago                | pending / results_arriving        |
| 9 | agent CLOSED or HITL_PENDING, later than that                     | failed, "finished without a report" |

Row 6 is corrected by spec 09 P1-12: the case opener keeps a case DISPATCHING for
the whole run, so DISPATCHING alone would hide row 7. Rows 1-4 need no case
opener call (`status_before_progress`); rows 5-9 read its progress.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from common.case_opener_contract import CaseProgress
from common.states import AgentCaseState, DispatchState

__all__ = [
    "FINISHED_WITHOUT_REPORT",
    "UNKNOWN_TO_OPENER",
    "CaseStatus",
    "PendingStep",
    "State",
    "status_before_progress",
    "status_from_progress",
]

FINISHED_WITHOUT_REPORT = "finished without a report"
UNKNOWN_TO_OPENER = "the case opener has no record of this case"
_STOPPED = "the agent stopped working on this case"
_A = AgentCaseState
_WORKING = frozenset({_A.CREATED, _A.PLANNED, _A.RETRIEVING, _A.VALIDATING, _A.SCORING, _A.ROUTING})
_FINISHED = frozenset({_A.CLOSED, _A.HITL_PENDING})


State = Literal["ready", "pending", "failed", "not_in_directory"]
PendingStep = Literal["start_being_tried", "waiting_for_worker", "worker_on_it", "results_arriving"]


@dataclass(frozen=True)
class CaseStatus:
    state: State
    pending_step: PendingStep | None = None
    failure_reason: str | None = None


def _pending(step: PendingStep) -> CaseStatus:
    return CaseStatus("pending", pending_step=step)


def _failed(reason: str) -> CaseStatus:
    return CaseStatus("failed", failure_reason=reason)


def status_before_progress(
    *, in_gold: bool, has_report: bool, send_state: str, send_error: str | None
) -> CaseStatus | None:
    """Rows 1-4. None means the case opener's progress is needed (rows 5-9)."""
    if not in_gold:
        return CaseStatus("not_in_directory")
    if has_report:
        return CaseStatus("ready")
    if send_state in ("NOT_SENT", "SENDING"):
        return _pending("start_being_tried")
    if send_state == "SEND_FAILED":
        return _failed(send_error or "not sent")
    return None


def status_from_progress(progress: CaseProgress, now: datetime, grace_seconds: int) -> CaseStatus:
    """Rows 5-9, for a sent case that has no report yet."""
    agent, dispatch = progress.agent_state, progress.dispatch_state
    if dispatch is DispatchState.EXHAUSTED or agent is _A.CANCELLED:
        return _failed(progress.failure_reason or _STOPPED)
    if dispatch is DispatchState.PENDING or (
        dispatch is DispatchState.DISPATCHING and agent is _A.CREATED
    ):
        return _pending("waiting_for_worker")
    if agent in _WORKING:
        return _pending("worker_on_it")
    if agent in _FINISHED:
        finished = progress.finished_at
        if finished is None or now - finished < timedelta(seconds=grace_seconds):
            return _pending("results_arriving")
        return _failed(FINISHED_WITHOUT_REPORT)
    return _failed(_STOPPED)
