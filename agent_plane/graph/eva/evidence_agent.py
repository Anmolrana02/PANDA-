"""Node 2, collect evidence: runs the Search Plan's tasks and gathers the Evidence Bundles (spec 03 D2).

One EvidenceRequest per task, run through retrieve_core at the same time, at
most `concurrency` at once; the bundles are kept in plan task order. A source
failure comes back as UNAVAILABLE evidence; a bug in our code stops the case.
"""

import asyncio
import os
import re
from collections.abc import Mapping
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field

from agent_plane.evs.adapters.base import EvidenceRequest, SourceAdapter
from agent_plane.evs.retrieve_core import retrieve
from agent_plane.graph.langgraph_flow import Step
from agent_plane.graph.state import CaseState, move_to
from common.evidence import EvidenceBundle, SourceId
from common.search_plan import SourceTask
from common.states import AgentCaseState

__all__ = [
    "CONCURRENCY_VAR",
    "DEFAULT_CONCURRENCY",
    "CollectConfigError",
    "CollectSettings",
    "make_collect_step",
]

CONCURRENCY_VAR = "PANDA_EVIDENCE_CONCURRENCY"
DEFAULT_CONCURRENCY = 4


class CollectConfigError(ValueError):
    """PANDA_EVIDENCE_CONCURRENCY is not a whole number of 1 or more."""


class CollectSettings(BaseModel):
    """How many source calls may run at once."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    concurrency: int = Field(default=DEFAULT_CONCURRENCY, ge=1)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Read PANDA_EVIDENCE_CONCURRENCY; unset or empty means 4."""
        raw = environ.get(CONCURRENCY_VAR, "")
        text = raw.strip()
        if not text:
            return cls()
        if not re.fullmatch(r"[0-9]+", text) or int(text) < 1:
            raise CollectConfigError(
                f"{CONCURRENCY_VAR} must be a whole number of 1 or more, got {raw!r}"
            )
        return cls(concurrency=int(text))


def make_collect_step(adapters: Mapping[SourceId, SourceAdapter], concurrency: int) -> Step:
    """The async COLLECT_EVIDENCE step for build_case_graph."""
    if concurrency < 1:
        raise ValueError("concurrency must be 1 or more")
    by_source = dict(adapters)

    async def collect_evidence(state: CaseState) -> dict[str, Any]:
        plan = state.search_plan
        if plan is None:
            raise ValueError("COLLECT_EVIDENCE needs a search plan")
        for task in plan.tasks:  # all checked before any source is asked
            if task.source_id not in by_source:
                raise ValueError(f"no adapter for source {task.source_id.value}")
        bundles = await _run_all(state, plan.tasks, by_source, concurrency)
        return {"status": move_to(state, AgentCaseState.RETRIEVING), "evidence_bundles": bundles}

    return collect_evidence


async def _run_all(
    state: CaseState,
    tasks: tuple[SourceTask, ...],
    adapters: Mapping[SourceId, SourceAdapter],
    concurrency: int,
) -> tuple[EvidenceBundle, ...]:
    """Every task at once, at most `concurrency` running; results in task order.

    If one raises, the others are cancelled and the error goes up unchanged.
    """
    gate = asyncio.Semaphore(concurrency)

    async def one(task: SourceTask) -> EvidenceBundle:
        async with gate:
            return await retrieve(adapters[task.source_id], _request(state, task))

    running = [asyncio.create_task(one(task)) for task in tasks]
    try:
        return tuple(await asyncio.gather(*running))
    except BaseException:
        for item in running:
            item.cancel()
        raise


def _request(state: CaseState, task: SourceTask) -> EvidenceRequest:
    return EvidenceRequest(
        case_id=state.case_id,
        npi=state.npi,
        gold_version=state.gold_version,
        trust_matrix_version=state.trust_matrix_version,
        supplement_version=state.supplement_version,
        correlation_id=f"{state.case_id}:{task.task_id}",
        task=task,
    )
