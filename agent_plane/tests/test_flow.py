"""Tests for the graph wiring (spec 02b): build_case_graph, EXPECTED_STATUS, the step checks."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import StateGraph
from langgraph.graph.state import CompiledStateGraph
from pydantic import ValidationError

from agent_plane.graph.langgraph_flow import (
    EXPECTED_STATUS,
    Step,
    StepContractError,
    build_case_graph,
)
from agent_plane.graph.state import CHECKPOINT_ALLOWED_TYPES, CaseState, NodeName, move_to
from common.search_plan import CaseType
from common.states import AgentCaseState, InvalidTransition
from common.validation_report import ValidationReport

SAMPLE_REPORT = Path(__file__).parents[2] / "common" / "tests" / "fixtures" / "sample_report.json"
ROUTE = "needs_review"
_S = AgentCaseState
_N = NodeName


# --- helpers ---


def _report(**overrides: Any) -> ValidationReport:
    """The hand-checked sample report, with any top-level field replaced."""
    data: dict[str, Any] = json.loads(SAMPLE_REPORT.read_text(encoding="utf-8"))
    data.update(overrides)
    return ValidationReport.model_validate(data)


def _start_state() -> CaseState:
    """The starting state for the sample report's case (ids read, not retyped)."""
    report = _report()
    return CaseState(
        case_id=report.case_id,
        npi=report.practitioner_npi,
        case_type=CaseType.TARGETED,
        gold_version=report.gold_version,
        trust_matrix_version=report.trust_matrix_version,
        supplement_version=report.supplement_version,
    )


def _mover(name: NodeName, target: AgentCaseState, ran: list[str], **extra: Any) -> Step:
    """A fake step that records its run, moves to `target` and returns `extra` too."""

    async def step(state: CaseState) -> dict[str, Any]:
        ran.append(name)
        return {"status": move_to(state, target), **extra}

    return step


def _good_steps(
    ran: list[str], outreach_to: AgentCaseState = _S.HITL_PENDING
) -> dict[NodeName, Step]:
    """7 fake steps that follow the status table."""

    async def write_ledger(state: CaseState) -> dict[str, Any]:
        ran.append(_N.WRITE_LEDGER)
        return {"report_saved": True}

    return {
        _N.PLAN_EVIDENCE: _mover(_N.PLAN_EVIDENCE, _S.PLANNED, ran),
        _N.COLLECT_EVIDENCE: _mover(_N.COLLECT_EVIDENCE, _S.RETRIEVING, ran),
        _N.VALIDATE: _mover(_N.VALIDATE, _S.VALIDATING, ran, report=_report()),
        _N.SCORE: _mover(_N.SCORE, _S.SCORING, ran),
        _N.ROUTE: _mover(_N.ROUTE, _S.ROUTING, ran, route=ROUTE),
        _N.WRITE_LEDGER: write_ledger,
        _N.OUTREACH: _mover(_N.OUTREACH, outreach_to, ran),
    }


def _returning(value: Any) -> Step:
    """A fake step that returns `value` as it is."""

    async def step(state: CaseState) -> Any:
        return value

    return step


def _saver() -> InMemorySaver:
    return InMemorySaver(serde=JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_ALLOWED_TYPES))


def _config(thread: str) -> Any:
    return {"configurable": {"thread_id": thread}}


def _run(steps: dict[NodeName, Step]) -> dict[str, Any]:
    """Build, compile and run the graph from the starting state, without a checkpointer."""
    graph = build_case_graph(steps).compile()
    result: dict[str, Any] = asyncio.run(graph.ainvoke(_start_state()))
    return result


ALL_IN_ORDER = [str(name) for name in NodeName]


# --- 1-4: a good run ---


def test_01_good_steps_end_at_hitl_pending() -> None:
    final = CaseState.model_validate(_run(_good_steps([])))
    assert final.status is _S.HITL_PENDING
    assert final.route == ROUTE
    assert final.report_saved is True


def test_02_outreach_may_close_the_case() -> None:
    final = CaseState.model_validate(_run(_good_steps([], outreach_to=_S.CLOSED)))
    assert final.status is _S.CLOSED


def test_03_steps_run_in_node_order_once_each() -> None:
    graph = build_case_graph(_good_steps([])).compile()

    async def collect() -> list[str]:
        order: list[str] = []
        async for update in graph.astream(_start_state(), stream_mode="updates"):
            order.extend(update.keys())
        return order

    assert asyncio.run(collect()) == ALL_IN_ORDER


def test_04_graph_has_exactly_the_seven_nodes() -> None:
    graph = build_case_graph(_good_steps([])).compile()
    assert set(graph.get_graph().nodes) == {*ALL_IN_ORDER, "__start__", "__end__"}


# --- 5-7: refused when building ---


def test_05_missing_step_is_refused() -> None:
    steps = _good_steps([])
    del steps[_N.SCORE]
    with pytest.raises(ValueError, match="SCORE"):
        build_case_graph(steps)


def test_06_extra_step_is_refused() -> None:
    steps: dict[Any, Step] = {**_good_steps([]), "EXTRA": _returning({})}
    with pytest.raises(ValueError, match="EXTRA"):
        build_case_graph(steps)


def test_07_non_async_step_is_refused() -> None:
    def route(state: CaseState) -> dict[str, Any]:
        return {}

    steps: dict[NodeName, Any] = {**_good_steps([]), _N.ROUTE: route}
    with pytest.raises(TypeError, match="ROUTE"):
        build_case_graph(steps)


# --- 8-12: a step that breaks the status table ---


def test_08_missing_status_stops_the_case_but_keeps_it_readable() -> None:
    graph = build_case_graph({**_good_steps([]), _N.SCORE: _returning({})}).compile(
        checkpointer=_saver()
    )
    config = _config("case-08")

    with pytest.raises(StepContractError, match="SCORE"):
        asyncio.run(graph.ainvoke(_start_state(), config))

    snapshot = asyncio.run(graph.aget_state(config))
    assert snapshot.values["status"] == _S.VALIDATING
    assert snapshot.next == ("SCORE",)


def test_09_wrong_status_is_refused() -> None:
    async def validate(state: CaseState) -> dict[str, Any]:
        return {"status": _S.RETRIEVING}

    with pytest.raises(StepContractError, match="VALIDATE"):
        _run({**_good_steps([]), _N.VALIDATE: validate})


def test_10_write_ledger_must_not_set_status() -> None:
    step = _returning({"report_saved": True, "status": _S.ROUTING})
    with pytest.raises(StepContractError, match="WRITE_LEDGER"):
        _run({**_good_steps([]), _N.WRITE_LEDGER: step})


def test_11_outreach_must_set_a_final_status() -> None:
    with pytest.raises(StepContractError, match="OUTREACH"):
        _run({**_good_steps([]), _N.OUTREACH: _returning({})})


def test_12_a_step_must_return_a_dict() -> None:
    with pytest.raises(StepContractError, match="PLAN_EVIDENCE"):
        _run({**_good_steps([]), _N.PLAN_EVIDENCE: _returning(None)})


# --- 13-16: errors reach the caller; a crashed case can be resumed ---


def _crashing_validate(ran: list[str], broken: list[bool]) -> Step:
    """VALIDATE that raises while `broken[0]` is True, and works once it is set False."""
    good = _mover(_N.VALIDATE, _S.VALIDATING, ran, report=_report())

    async def validate(state: CaseState) -> dict[str, Any]:
        if broken[0]:
            raise RuntimeError("boom")
        return await good(state)

    return validate


def test_13_a_crash_reaches_the_caller_unchanged() -> None:
    ran: list[str] = []
    steps = {**_good_steps(ran), _N.VALIDATE: _crashing_validate(ran, [True])}
    graph = build_case_graph(steps).compile(checkpointer=_saver())
    config = _config("case-13")

    with pytest.raises(RuntimeError, match="boom") as caught:
        asyncio.run(graph.ainvoke(_start_state(), config))
    assert type(caught.value) is RuntimeError

    snapshot = asyncio.run(graph.aget_state(config))
    assert snapshot.values["status"] == _S.RETRIEVING
    assert snapshot.values["status"] != _S.CANCELLED
    assert snapshot.next == ("VALIDATE",)
    assert tuple(snapshot.values["errors"]) == ()


def test_14_a_crashed_case_resumes_from_the_failed_step() -> None:
    ran: list[str] = []
    broken = [True]
    steps = {**_good_steps(ran), _N.VALIDATE: _crashing_validate(ran, broken)}
    graph = build_case_graph(steps).compile(checkpointer=_saver())
    config = _config("case-14")
    with pytest.raises(RuntimeError):
        asyncio.run(graph.ainvoke(_start_state(), config))

    broken[0] = False
    ran.clear()
    result = asyncio.run(graph.ainvoke(None, config))

    assert ran == ALL_IN_ORDER[2:]
    assert CaseState.model_validate(result).status is _S.HITL_PENDING


def test_15_illegal_move_reaches_the_caller() -> None:
    step = _mover(_N.COLLECT_EVIDENCE, _S.VALIDATING, [])
    with pytest.raises(InvalidTransition):
        _run({**_good_steps([]), _N.COLLECT_EVIDENCE: step})


def test_16_broken_state_rule_stops_before_the_next_step() -> None:
    ran: list[str] = []
    bad_report = _report(case_id="CASE-OTHER")
    step = _mover(_N.VALIDATE, _S.VALIDATING, ran, report=bad_report)
    with pytest.raises(ValidationError, match="state rule 7c"):
        _run({**_good_steps(ran), _N.VALIDATE: step})
    assert _N.SCORE not in ran


# --- 17-19: the table and the builder result ---


def test_17_expected_status_table() -> None:
    assert set(EXPECTED_STATUS) == set(NodeName)
    assert EXPECTED_STATUS[_N.WRITE_LEDGER] is None
    assert EXPECTED_STATUS[_N.OUTREACH] == frozenset({_S.CLOSED, _S.HITL_PENDING})
    assert EXPECTED_STATUS[_N.PLAN_EVIDENCE] == frozenset({_S.PLANNED})
    assert EXPECTED_STATUS[_N.COLLECT_EVIDENCE] == frozenset({_S.RETRIEVING})
    assert EXPECTED_STATUS[_N.VALIDATE] == frozenset({_S.VALIDATING})
    assert EXPECTED_STATUS[_N.SCORE] == frozenset({_S.SCORING})
    assert EXPECTED_STATUS[_N.ROUTE] == frozenset({_S.ROUTING})
    with pytest.raises(TypeError):
        EXPECTED_STATUS[_N.SCORE] = None  # type: ignore[index]


def test_18_builder_returns_an_uncompiled_graph() -> None:
    builder = build_case_graph(_good_steps([]))
    assert isinstance(builder, StateGraph)
    assert not isinstance(builder, CompiledStateGraph)
    builder.compile()
    builder.compile(checkpointer=_saver())


def test_19_wrapped_step_keeps_its_name() -> None:
    async def my_score_step(state: CaseState) -> dict[str, Any]:
        return {"status": move_to(state, _S.SCORING)}

    builder = build_case_graph({**_good_steps([]), _N.SCORE: my_score_step})
    runnable: Any = builder.nodes["SCORE"].runnable  # afunc is not in its type hints
    assert runnable.afunc.__name__ == "my_score_step"
