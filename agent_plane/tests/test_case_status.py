"""Tests for reading a case's status from its checkpoint (spec 07-infra Part A, A4)."""

import json
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from agent_plane.graph.checkpointer import CheckpointSettings, open_checkpointer
from agent_plane.graph.langgraph_flow import Step, build_case_graph
from agent_plane.graph.run_case_graph import read_case_status
from agent_plane.graph.state import CaseState, NodeName, move_to
from common.aio import run_async
from common.search_plan import CaseType
from common.states import AgentCaseState
from common.validation_report import ValidationReport

TEST_PG_URL = os.environ.get("PANDA_TEST_POSTGRES_URL", "")
SAMPLE = Path(__file__).parents[2] / "common" / "tests" / "fixtures" / "sample_report.json"
_N, _S = NodeName, AgentCaseState
BOTH = [
    "memory",
    pytest.param(
        "postgres",
        marks=[
            pytest.mark.postgres,
            pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set"),
        ],
    ),
]


def _report() -> ValidationReport:
    return ValidationReport.model_validate(json.loads(SAMPLE.read_text(encoding="utf-8")))


def _move(target: AgentCaseState, **extra: Any) -> Step:
    async def step(state: CaseState) -> dict[str, Any]:
        return {"status": move_to(state, target), **extra}

    return step


def _steps(crash_at_validate: bool) -> dict[NodeName, Step]:
    async def validate(state: CaseState) -> dict[str, Any]:
        if crash_at_validate:
            raise RuntimeError("boom")
        return {"status": move_to(state, _S.VALIDATING), "report": _report()}

    async def write_ledger(state: CaseState) -> dict[str, Any]:
        return {"report_saved": True}

    return {
        _N.PLAN_EVIDENCE: _move(_S.PLANNED),
        _N.COLLECT_EVIDENCE: _move(_S.RETRIEVING),
        _N.VALIDATE: validate,
        _N.SCORE: _move(_S.SCORING),
        _N.ROUTE: _move(_S.ROUTING, route="needs_review"),
        _N.WRITE_LEDGER: write_ledger,
        _N.OUTREACH: _move(_S.HITL_PENDING),
    }


def _status_after_run(kind: str, crash: bool) -> tuple[Any, Any]:
    """The status before and after running one case on a fresh thread id."""
    env = {"CHECKPOINT_BACKEND": kind, "CHECKPOINT_POSTGRES_URL": TEST_PG_URL}
    report = _report()
    case_id = f"test-{uuid4().hex}"
    start = CaseState(
        case_id=report.case_id,
        npi=report.practitioner_npi,
        case_type=CaseType.TARGETED,
        gold_version=report.gold_version,
        trust_matrix_version=report.trust_matrix_version,
        supplement_version=report.supplement_version,
    )

    async def body() -> tuple[Any, Any]:
        async with open_checkpointer(CheckpointSettings.from_env(env)) as saver:
            before = await read_case_status(saver, case_id)
            graph = build_case_graph(_steps(crash)).compile(checkpointer=saver)
            config: Any = {"configurable": {"thread_id": case_id}}
            try:
                await graph.ainvoke(start, config)
            except RuntimeError:
                pass
            return before, await read_case_status(saver, case_id)

    return run_async(body())


@pytest.mark.parametrize("kind", BOTH)
def test_a4_none_before_a_run_and_the_final_status_after(kind: str) -> None:
    before, after = _status_after_run(kind, crash=False)

    assert before is None
    assert after is AgentCaseState.HITL_PENDING


@pytest.mark.parametrize("kind", BOTH)
def test_a4_a_case_that_stopped_midway_shows_where_it_got_to(kind: str) -> None:
    _, after = _status_after_run(kind, crash=True)

    assert after is AgentCaseState.RETRIEVING
