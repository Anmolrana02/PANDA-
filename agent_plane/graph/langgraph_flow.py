"""Builds the LangGraph: the seven nodes and the edges between them (spec 02b).

The steps are passed in, so later phases swap real steps in without touching
this file. Each step is wrapped so the graph checks the status it leaves. The
graph catches nothing: an error stops the case, and the checkpoint keeps it
resumable from the failed step.
"""

import functools
import inspect
from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import Any

from langgraph.graph import END, START, StateGraph

from agent_plane.graph.state import CaseState, NodeName
from common.states import AgentCaseState

__all__ = [
    "EXPECTED_STATUS",
    "Step",
    "StepContractError",
    "build_case_graph",
]

Step = Callable[[CaseState], Awaitable[dict[str, Any]]]

_S = AgentCaseState
_N = NodeName

# What each step must leave as the status. None means "must not change it".
EXPECTED_STATUS: Mapping[NodeName, frozenset[AgentCaseState] | None] = MappingProxyType(
    {
        _N.PLAN_EVIDENCE: frozenset({_S.PLANNED}),
        _N.COLLECT_EVIDENCE: frozenset({_S.RETRIEVING}),
        _N.VALIDATE: frozenset({_S.VALIDATING}),
        _N.SCORE: frozenset({_S.SCORING}),
        _N.ROUTE: frozenset({_S.ROUTING}),
        _N.WRITE_LEDGER: None,
        _N.OUTREACH: frozenset({_S.CLOSED, _S.HITL_PENDING}),
    }
)


class StepContractError(Exception):
    """A step returned something the status table does not allow."""


def _check_steps(steps: Mapping[Any, Any]) -> None:
    """Refuse missing, unknown or non-async steps, before anything is built."""
    missing = [str(name) for name in NodeName if name not in steps]
    if missing:
        raise ValueError(f"missing steps: {missing}")
    unknown = sorted(str(key) for key in steps if key not in set(NodeName))
    if unknown:
        raise ValueError(f"unknown steps: {unknown}")
    for name in NodeName:
        if not inspect.iscoroutinefunction(steps[name]):
            raise TypeError(f"{name}: step must be an async def function")


def _check_result(name: NodeName, result: object) -> None:
    """Raise StepContractError unless the step's result follows the status table."""
    if not isinstance(result, dict):
        raise StepContractError(f"{name}: must return a dict, got {type(result).__name__}")
    allowed = EXPECTED_STATUS[name]
    if allowed is None:
        if "status" in result:
            raise StepContractError(f"{name}: must not set status")
        return
    status = result.get("status")
    if status not in allowed:
        expected = sorted(str(item) for item in allowed)
        raise StepContractError(f"{name}: must set status to {expected}, got {status}")


# Callable[..., ...] because LangGraph's node protocol names its parameter `state`,
# which a plain Callable[[CaseState], ...] (positional-only) does not match under mypy.
def _wrap(name: NodeName, step: Step) -> Callable[..., Awaitable[dict[str, Any]]]:
    """Await the step, check its result and return it unchanged. Catches nothing."""

    @functools.wraps(step)
    async def checked(state: CaseState) -> dict[str, Any]:
        result = await step(state)
        _check_result(name, result)
        return result

    return checked


def build_case_graph(steps: Mapping[NodeName, Step]) -> StateGraph[CaseState]:
    """Wire the 7 steps in NodeName order. Returns the graph uncompiled."""
    _check_steps(steps)
    builder = StateGraph(CaseState)
    previous = START
    for name in NodeName:
        builder.add_node(name.value, _wrap(name, steps[name]))
        builder.add_edge(previous, name.value)
        previous = name.value
    builder.add_edge(previous, END)
    return builder
