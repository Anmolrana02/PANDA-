"""Tests for the checkpointer (spec 02c Part B): settings, memory saver, Postgres saver.

Tests marked `postgres` need CHECKPOINT_TEST_POSTGRES_URL. Not set: skipped.
Set but unreachable: they fail, so CI cannot pass by accident.
"""

import asyncio
import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from agent_plane.graph.checkpointer import (
    CheckpointBackend,
    CheckpointConfigError,
    CheckpointSettings,
    make_serializer,
    open_checkpointer,
)
from agent_plane.graph.langgraph_flow import Step, build_case_graph
from agent_plane.graph.state import CaseState, NodeName, move_to
from common.aio import run_async
from common.search_plan import CaseType
from common.states import AgentCaseState
from common.validation_report import ValidationReport

SAMPLE_REPORT = Path(__file__).parents[2] / "common" / "tests" / "fixtures" / "sample_report.json"
SECRET = "S3cretPW"
SECRET_URL = f"postgresql://panda:{SECRET}@localhost:5432/x"
TEST_PG_URL = os.environ.get("CHECKPOINT_TEST_POSTGRES_URL", "")
CHECKPOINT_TABLES = {
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
    "checkpoint_migrations",
}
ALL_IN_ORDER = [str(name) for name in NodeName]
_S = AgentCaseState
_N = NodeName


def needs_postgres[F: Callable[..., Any]](test: F) -> F:
    """Mark a test as needing a real Postgres; skip it when no test URL is set."""
    skip = pytest.mark.skipif(not TEST_PG_URL, reason="CHECKPOINT_TEST_POSTGRES_URL not set")
    marked: F = pytest.mark.postgres(skip(test))
    return marked


# --- helpers ---


def _report() -> ValidationReport:
    data: dict[str, Any] = json.loads(SAMPLE_REPORT.read_text(encoding="utf-8"))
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
    async def step(state: CaseState) -> dict[str, Any]:
        ran.append(name)
        return {"status": move_to(state, target), **extra}

    return step


def _steps(ran: list[str], broken: list[bool] | None = None) -> dict[NodeName, Step]:
    """7 good fake steps; VALIDATE raises RuntimeError while `broken[0]` is True."""
    flag = broken if broken is not None else [False]
    good_validate = _mover(_N.VALIDATE, _S.VALIDATING, ran, report=_report())

    async def validate(state: CaseState) -> dict[str, Any]:
        if flag[0]:
            ran.append(_N.VALIDATE)
            raise RuntimeError("boom")
        return await good_validate(state)

    async def write_ledger(state: CaseState) -> dict[str, Any]:
        ran.append(_N.WRITE_LEDGER)
        return {"report_saved": True}

    return {
        _N.PLAN_EVIDENCE: _mover(_N.PLAN_EVIDENCE, _S.PLANNED, ran),
        _N.COLLECT_EVIDENCE: _mover(_N.COLLECT_EVIDENCE, _S.RETRIEVING, ran),
        _N.VALIDATE: validate,
        _N.SCORE: _mover(_N.SCORE, _S.SCORING, ran),
        _N.ROUTE: _mover(_N.ROUTE, _S.ROUTING, ran, route="needs_review"),
        _N.WRITE_LEDGER: write_ledger,
        _N.OUTREACH: _mover(_N.OUTREACH, _S.HITL_PENDING, ran),
    }


def _settings(**env: str) -> CheckpointSettings:
    return CheckpointSettings.from_env(env)


def _pg_settings(url: str = TEST_PG_URL) -> CheckpointSettings:
    return _settings(CHECKPOINT_BACKEND="postgres", CHECKPOINT_POSTGRES_URL=url)


def _config() -> Any:
    return {"configurable": {"thread_id": f"test-{uuid4().hex}"}}


# --- B1-B6: settings ---


@pytest.mark.parametrize("env", [{}, {"CHECKPOINT_BACKEND": ""}])
def test_b1_backend_must_be_set(env: dict[str, str]) -> None:
    with pytest.raises(CheckpointConfigError, match="memory, postgres or cosmos"):
        CheckpointSettings.from_env(env)


def test_b2_unknown_backend_is_refused() -> None:
    with pytest.raises(CheckpointConfigError) as caught:
        _settings(CHECKPOINT_BACKEND="nosql")
    for value in ("memory", "postgres", "cosmos"):
        assert value in str(caught.value)


def test_b3_postgres_needs_a_url() -> None:
    with pytest.raises(CheckpointConfigError, match="CHECKPOINT_POSTGRES_URL"):
        _settings(CHECKPOINT_BACKEND="postgres")


def test_b4_the_password_never_shows() -> None:
    settings = _pg_settings(SECRET_URL)
    assert settings.backend is CheckpointBackend.POSTGRES
    assert SECRET not in repr(settings)
    assert SECRET not in str(settings)


@pytest.mark.parametrize("size", ["0", "abc"])
def test_b5_bad_pool_size_is_refused_without_the_password(size: str) -> None:
    with pytest.raises(CheckpointConfigError) as caught:
        _settings(
            CHECKPOINT_BACKEND="postgres",
            CHECKPOINT_POSTGRES_URL=SECRET_URL,
            CHECKPOINT_POOL_MAX_SIZE=size,
        )
    assert SECRET not in str(caught.value)
    assert "CHECKPOINT_POOL_MAX_SIZE" in str(caught.value)


def test_b6_pool_size_defaults_to_5() -> None:
    assert _pg_settings(SECRET_URL).pool_max_size == 5


# --- B7-B10: cosmos, memory, serializer ---


def test_b7_cosmos_is_not_set_up_yet() -> None:
    async def body() -> None:
        async with open_checkpointer(_settings(CHECKPOINT_BACKEND="cosmos")):
            pass

    with pytest.raises(CheckpointConfigError, match="not set up yet"):
        run_async(body())


def test_b8_memory_gives_an_in_memory_saver() -> None:
    async def body() -> object:
        async with open_checkpointer(_settings(CHECKPOINT_BACKEND="memory")) as saver:
            return saver

    assert isinstance(run_async(body()), InMemorySaver)


def test_b9_memory_crash_then_resume() -> None:
    ran: list[str] = []
    broken = [True]
    config = _config()

    async def body() -> dict[str, Any]:
        async with open_checkpointer(_settings(CHECKPOINT_BACKEND="memory")) as saver:
            graph = build_case_graph(_steps(ran, broken)).compile(checkpointer=saver)
            with pytest.raises(RuntimeError, match="boom"):
                await graph.ainvoke(_start_state(), config)
            broken[0] = False
            ran.clear()
            result: dict[str, Any] = await graph.ainvoke(None, config)
            return result

    result = run_async(body())
    assert ran == ALL_IN_ORDER[2:]
    assert CaseState.model_validate(result).status is _S.HITL_PENDING


def test_b10_serializer_keeps_our_classes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "true")
    serde = make_serializer()
    report = _report()
    loaded = serde.loads_typed(serde.dumps_typed(report))
    assert type(loaded) is ValidationReport
    assert loaded == report


# --- B11-B16: real Postgres ---


@needs_postgres
def test_b11_setup_is_safe_to_repeat_and_creates_the_tables() -> None:
    async def body() -> set[str]:
        async with open_checkpointer(_pg_settings()):
            pass
        async with open_checkpointer(_pg_settings()) as saver:
            pool: Any = saver.conn  # type: ignore[attr-defined]  # the Postgres saver's pool
            async with pool.connection() as conn:
                rows = await conn.execute(
                    "SELECT tablename FROM pg_tables WHERE tablename LIKE 'checkpoint%'"
                )
                return {row["tablename"] for row in await rows.fetchall()}

    assert CHECKPOINT_TABLES <= run_async(body())


@needs_postgres
def test_b12_crash_then_resume_from_a_new_checkpointer() -> None:
    ran: list[str] = []
    broken = [True]
    config = _config()

    async def crash() -> None:
        async with open_checkpointer(_pg_settings()) as saver:
            graph = build_case_graph(_steps(ran, broken)).compile(checkpointer=saver)
            with pytest.raises(RuntimeError, match="boom"):
                await graph.ainvoke(_start_state(), config)

    async def resume() -> tuple[CaseState, tuple[str, ...], dict[str, Any]]:
        async with open_checkpointer(_pg_settings()) as saver:
            graph = build_case_graph(_steps(ran, broken)).compile(checkpointer=saver)
            snapshot = await graph.aget_state(config)
            saved = CaseState.model_validate(snapshot.values)
            broken[0] = False
            ran.clear()
            result: dict[str, Any] = await graph.ainvoke(None, config)
            return saved, snapshot.next, result

    run_async(crash())
    saved, next_steps, result = run_async(resume())

    assert saved.status is _S.RETRIEVING
    assert next_steps == ("VALIDATE",)
    assert ran == ALL_IN_ORDER[2:]
    final = CaseState.model_validate(result)
    assert final.status is _S.HITL_PENDING
    assert final.report == _report()


@needs_postgres
def test_b13_three_cases_at_the_same_time() -> None:
    async def body() -> list[dict[str, Any]]:
        async with open_checkpointer(_pg_settings()) as saver:
            graph = build_case_graph(_steps([])).compile(checkpointer=saver)
            runs = [graph.ainvoke(_start_state(), _config()) for _ in range(3)]
            return list(await asyncio.gather(*runs))

    results = run_async(body())
    assert [CaseState.model_validate(r).status for r in results] == [_S.HITL_PENDING] * 3


@needs_postgres
def test_b14_status_read_straight_from_postgres_is_plain_text() -> None:
    config = _config()

    async def body() -> object:
        async with open_checkpointer(_pg_settings()) as saver:
            graph = build_case_graph(_steps([])).compile(checkpointer=saver)
            await graph.ainvoke(_start_state(), config)
            snapshot = await graph.aget_state(config)
            return snapshot.values["status"]

    status = run_async(body())
    assert type(status) is str
    assert status == "HITL_PENDING"


@needs_postgres
def test_b15_unreachable_database_fails_fast_without_the_password() -> None:
    url = f"postgresql://panda:{SECRET}@localhost:1/x"

    async def body() -> None:
        async with open_checkpointer(_pg_settings(url)):
            pass

    started = time.monotonic()
    with pytest.raises(Exception) as caught:  # psycopg_pool.PoolTimeout or a connection error
        run_async(body())
    # 10 s open timeout, plus up to 5 s psycopg spends closing the pool on Windows (spec 02c).
    assert time.monotonic() - started < 20
    assert SECRET not in str(caught.value)


@needs_postgres
def test_b16_pool_is_closed_when_the_body_raises() -> None:
    class Sentinel(Exception):
        pass

    holder: list[Any] = []

    async def body() -> None:
        async with open_checkpointer(_pg_settings()) as saver:
            holder.append(saver)
            raise Sentinel

    with pytest.raises(Sentinel):
        run_async(body())
    assert holder[0].conn.closed is True
