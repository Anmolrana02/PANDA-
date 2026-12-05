"""Tests for the case opener service and HTTP API (spec 07-infra Part B).

Made-up Gold only. Tests marked `postgres` need PANDA_TEST_POSTGRES_URL and
work in their own temporary schema.
"""

import logging
import os
import shutil
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from langgraph.checkpoint.memory import InMemorySaver

from agent_plane.case_opener import __main__ as command
from agent_plane.case_opener.app import (
    CaseOpenerConfigError,
    CaseOpenerSettings,
    create_app,
    open_services,
)
from agent_plane.graph.checkpointer import make_serializer
from agent_plane.graph.langgraph_flow import build_case_graph
from agent_plane.graph.state import CaseState, NodeName, move_to
from common.aio import run_async
from common.search_plan import CaseType
from common.states import AgentCaseState, DispatchState
from data_plane.seed.load_seed import GOLD_FILE, SEED_DIR, TRUST_FILE, seed_dir_from_env
from data_plane.stores.case_registry import MemoryCaseRegistry

FIXTURES = Path(__file__).parents[2] / "data_plane" / "tests" / "fixtures"
NPI, OTHER_NPI, UNKNOWN_NPI = "1000000101", "1000000202", "9999999999"
KEY = "test-key-0123456789abcdef"
URL = "postgresql://panda:panda@localhost:5432/panda_checkpoints"
TEST_PG_URL = os.environ.get("PANDA_TEST_POSTGRES_URL", "")
PINNED = ("client-test-v1", "panda-test-v1")
AUTH = {"X-Panda-Key": KEY}


@pytest.fixture
def seed(tmp_path: Path) -> Path:
    shutil.copy(FIXTURES / "gold_mini" / GOLD_FILE, tmp_path / GOLD_FILE)
    shutil.copy(FIXTURES / "rules_client.csv", tmp_path / TRUST_FILE)
    return tmp_path


def _env(seed: Path, url: str = URL, backend: str = "memory") -> dict[str, str]:
    return {
        "CASE_OPENER_API_KEY": KEY,
        "CHECKPOINT_BACKEND": backend,
        "CHECKPOINT_POSTGRES_URL": url,
        "PANDA_SEED_DIR": str(seed),
    }


def _settings(seed: Path, **env: str) -> CaseOpenerSettings:
    settings = CaseOpenerSettings.from_env(_env(seed, **env))
    return settings.model_copy(update={"supplement_path": FIXTURES / "rules_supplement.csv"})


class _World:
    def __init__(self, seed: Path, registry: Any = None) -> None:
        self.registry = registry or MemoryCaseRegistry()
        self.saver = InMemorySaver(serde=make_serializer())
        self.app = create_app(_settings(seed), registry=self.registry, saver=self.saver)


def _call(app: FastAPI, body: Callable[[httpx.AsyncClient], Awaitable[Any]]) -> Any:
    async def run() -> Any:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://opener") as client:
            return await body(client)

    return run_async(run())


def _open(app: FastAPI, headers: dict[str, str] = AUTH, **body: Any) -> httpx.Response:
    payload = {"request_id": "req-1", "npi": NPI, **body}
    sent: httpx.Response = _call(
        app, lambda c: c.post("/api/v1/cases", json=payload, headers=headers)
    )
    return sent


def _get(app: FastAPI, path: str, headers: dict[str, str] = AUTH) -> httpx.Response:
    sent: httpx.Response = _call(app, lambda c: c.get(path, headers=headers))
    return sent


def _error(response: httpx.Response) -> tuple[int, str]:
    body = response.json()
    assert set(body) == {"code", "message"}
    return response.status_code, body["code"]


# --- opening ---


def test_b1_a_new_case_is_pending_with_its_versions_pinned(seed: Path) -> None:
    world = _World(seed)

    response = _open(world.app)

    assert response.status_code == 201
    assert response.json()["created"] is True
    case_id = response.json()["agent_case_id"]
    row = run_async(world.registry.get(case_id))
    assert case_id.startswith("case-")
    assert (row.npi, row.request_id, row.dispatch_state) == (NPI, "req-1", DispatchState.PENDING)
    assert (row.trust_matrix_version, row.supplement_version) == PINNED
    assert row.gold_version.startswith("gold-sha256-")


def test_b1_the_same_request_id_gives_the_same_case(seed: Path) -> None:
    world = _World(seed)
    first = _open(world.app).json()["agent_case_id"]
    # Gold changes: a repeated request still gets its case.
    gold = seed / GOLD_FILE
    gold.write_bytes(gold.read_bytes() + b"\n")

    again = _open(world.app, gold_version="gold-sha256-000000000000")

    assert again.status_code == 200
    assert again.json() == {"agent_case_id": first, "created": False}
    assert len(run_async(world.registry.claim("w", 10, 60))) == 1


def test_b1_a_request_id_used_for_another_npi_is_refused(seed: Path) -> None:
    world = _World(seed)
    _open(world.app)

    assert _error(_open(world.app, npi=OTHER_NPI)) == (409, "REQUEST_ID_REUSED")


def test_b1_an_unknown_npi_shows_only_its_last_four_digits(seed: Path) -> None:
    response = _open(_World(seed).app, npi=UNKNOWN_NPI)

    assert _error(response) == (404, "NOT_IN_DIRECTORY")
    assert "...9999" in response.json()["message"]
    assert UNKNOWN_NPI not in response.text


def test_b1_a_gold_pin_must_match_today(seed: Path) -> None:
    world = _World(seed)

    wrong = _open(world.app, gold_version="gold-sha256-000000000000")
    unpinned = _open(world.app)
    row = run_async(world.registry.get(unpinned.json()["agent_case_id"]))
    right = _open(world.app, request_id="req-2", gold_version=row.gold_version)

    assert _error(wrong) == (409, "GOLD_VERSION_CHANGED")
    assert (unpinned.status_code, right.status_code) == (201, 201)


# --- the key and bad input ---


@pytest.mark.parametrize("headers", [{}, {"X-Panda-Key": "wrong-key-0123456789"}])
def test_b2_a_missing_or_wrong_key_is_refused(seed: Path, headers: dict[str, str]) -> None:
    world = _World(seed)

    assert _error(_open(world.app, headers)) == (401, "UNAUTHORIZED")
    assert _error(_get(world.app, "/api/v1/cases/case-x", headers)) == (401, "UNAUTHORIZED")
    # Refused before the body is looked at.
    assert _error(_open(world.app, headers, npi="nonsense")) == (401, "UNAUTHORIZED")
    assert run_async(world.registry.claim("w", 10, 60)) == []


def test_b2_health_needs_no_key(seed: Path) -> None:
    response = _get(_World(seed).app, "/health", {})

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "dispatcher": "off"}


@pytest.mark.parametrize(
    "body",
    [{"npi": "12345678901234"}, {"request_id": "has space"}, {"extra": "12345678901234"}],
)
def test_b2_bad_input_is_422_and_never_repeated(seed: Path, body: dict[str, Any]) -> None:
    response = _open(_World(seed).app, **body)

    assert _error(response) == (422, "INVALID_INPUT")
    assert "12345678901234" not in response.text and "has space" not in response.text


# --- progress ---


def test_b1_progress_before_any_run(seed: Path) -> None:
    world = _World(seed)
    case_id = _open(world.app).json()["agent_case_id"]

    response = _get(world.app, f"/api/v1/cases/{case_id}")

    assert response.status_code == 200
    assert response.json() == {
        "agent_case_id": case_id,
        "agent_state": "CREATED",
        "dispatch_state": "PENDING",
        "attempts": 0,
        "failure_reason": None,
        "finished_at": None,
    }


def test_b1_progress_reads_the_status_from_the_checkpoint(seed: Path) -> None:
    world = _World(seed)
    case_id = _open(world.app).json()["agent_case_id"]

    async def plan(state: CaseState) -> dict[str, Any]:
        return {"status": move_to(state, AgentCaseState.PLANNED)}

    async def stop(state: CaseState) -> dict[str, Any]:
        raise RuntimeError("stop here")

    steps = {name: stop for name in NodeName} | {NodeName.PLAN_EVIDENCE: plan}
    start = CaseState(
        case_id=case_id,
        npi=NPI,
        case_type=CaseType.TARGETED,
        gold_version="gold-1",
        trust_matrix_version=PINNED[0],
        supplement_version=PINNED[1],
    )
    graph = build_case_graph(steps).compile(checkpointer=world.saver)
    config: Any = {"configurable": {"thread_id": case_id}}
    with pytest.raises(RuntimeError):
        run_async(graph.ainvoke(start, config))

    assert _get(world.app, f"/api/v1/cases/{case_id}").json()["agent_state"] == "PLANNED"


def test_b1_an_unknown_case_is_not_found(seed: Path) -> None:
    response = _get(_World(seed).app, "/api/v1/cases/case-unknown")

    assert _error(response) == (404, "NOT_FOUND")


# --- failures ---


class _Broken(MemoryCaseRegistry):
    def __init__(self, error: Exception) -> None:
        super().__init__()
        self._error = error

    async def get(self, case_id: str) -> Any:
        raise self._error


def test_b2_database_down_is_503(seed: Path) -> None:
    app = _World(seed, _Broken(psycopg.OperationalError("connection refused"))).app

    assert _error(_get(app, "/api/v1/cases/case-1")) == (503, "TRY_AGAIN")
    assert _error(_get(app, "/health", {})) == (503, "TRY_AGAIN")


def test_b2_an_unexpected_error_logs_only_its_type(
    seed: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = _World(seed, _Broken(ValueError(f"npi {NPI} broke"))).app

    with caplog.at_level(logging.DEBUG):
        response = _get(app, "/api/v1/cases/case-1")

    assert _error(response) == (500, "TRY_AGAIN")
    assert NPI not in response.text and NPI not in caplog.text
    assert "ValueError" in caplog.text


def test_fastapi_telemetry_is_switched_off(seed: Path) -> None:
    config: Any = _World(seed).app._telemetry

    for name in ("tracing", "metrics", "logs", "operation_spans", "auto_configure"):
        assert config[name] is False, name


# --- settings and the command ---


@pytest.mark.parametrize(
    "missing", ["CASE_OPENER_API_KEY", "CHECKPOINT_POSTGRES_URL", "CHECKPOINT_BACKEND"]
)
def test_b3_a_missing_setting_is_named(seed: Path, missing: str) -> None:
    env = _env(seed)
    del env[missing]

    with pytest.raises(CaseOpenerConfigError, match=missing):
        CaseOpenerSettings.from_env(env)


def test_b3_a_short_key_is_refused_without_showing_it(seed: Path) -> None:
    with pytest.raises(CaseOpenerConfigError, match="16") as error:
        CaseOpenerSettings.from_env({**_env(seed), "CASE_OPENER_API_KEY": "short-secret"})

    assert "short-secret" not in str(error.value)
    assert KEY not in repr(_settings(seed))


def test_b4_the_seed_folder_comes_from_the_environment(seed: Path) -> None:
    assert seed_dir_from_env({}) == SEED_DIR
    assert seed_dir_from_env({"PANDA_SEED_DIR": ""}) == SEED_DIR
    assert seed_dir_from_env({"PANDA_SEED_DIR": str(seed)}) == seed
    assert _settings(seed).trust_path == seed / TRUST_FILE


def test_b5_the_command_reports_a_missing_setting(capsys: pytest.CaptureFixture[str]) -> None:
    assert command.main([], environ={}) == 1

    err = capsys.readouterr().err
    assert "CASE_OPENER_API_KEY" in err and len(err.strip().splitlines()) == 1


def test_b5_the_command_stops_when_postgres_is_down(
    seed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env = _env(seed, url="postgresql://panda:S3cretPW@localhost:1/none")

    assert command.main([], environ=env) == 1

    err = capsys.readouterr().err
    assert "database" in err and "S3cretPW" not in err


# --- real Postgres ---


@asynccontextmanager
async def _temp_schema() -> AsyncGenerator[str]:
    schema = f"t_{uuid4().hex}"
    async with await psycopg.AsyncConnection.connect(TEST_PG_URL, autocommit=True) as conn:
        await conn.execute(f'CREATE SCHEMA "{schema}"'.encode())
        try:
            joiner = "&" if "?" in TEST_PG_URL else "?"
            yield f"{TEST_PG_URL}{joiner}options=-csearch_path%3D{schema}"
        finally:
            await conn.execute(f'DROP SCHEMA "{schema}" CASCADE'.encode())


@pytest.mark.postgres
@pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set")
def test_b6_with_postgres_and_then_without_it(seed: Path) -> None:
    async def body() -> tuple[int, int, int]:
        async with _temp_schema() as url:
            settings = _settings(seed, url=url, backend="postgres")
            async with open_services(settings) as (registry, saver):
                app = create_app(settings, registry=registry, saver=saver)
                transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://opener", headers=AUTH
                ) as client:
                    opened = await client.post(
                        "/api/v1/cases", json={"request_id": "req-1", "npi": NPI}
                    )
                    case_id = opened.json()["agent_case_id"]
                    seen = await client.get(f"/api/v1/cases/{case_id}")
                    await registry.close()
                    down = await client.get(f"/api/v1/cases/{case_id}")
        return opened.status_code, seen.status_code, down.status_code

    assert run_async(body()) == (201, 200, 503)
