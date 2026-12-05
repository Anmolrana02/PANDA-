"""Tests for the demo pass (spec 08-eval Part D, D2).

The real case opener app with an in-memory registry and the real dispatcher and
graph, on made-up data (gold_mini, caqh_mini). No server, database or internet.
"""

import re
import shutil
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from langgraph.checkpoint.memory import InMemorySaver

from agent_plane.case_opener.app import CaseOpenerSettings, create_app
from agent_plane.case_opener.dispatcher import DispatcherHost, DispatcherSettings
from agent_plane.eval import demo_run
from agent_plane.eval.pick_providers import Pick
from agent_plane.graph.checkpointer import make_serializer
from agent_plane.graph.runtime import open_runtime
from common.aio import run_async
from common.validation_report import ValidationReport
from data_plane.seed.load_seed import GOLD_FILE, TRUST_FILE
from data_plane.stores.case_registry import MemoryCaseRegistry
from data_plane.stores.report_store import CaseOutcome, SaveResult

TESTS = Path(__file__).parent
GOLD_MINI = TESTS.parents[1] / "data_plane" / "tests" / "fixtures" / "gold_mini"
CAQH_MINI = TESTS / "fixtures" / "caqh_mini"
TRUST = TESTS / "fixtures" / "rules_planner" / TRUST_FILE
KEY = "test-key-0123456789abcdef"
NPIS = ("1000000101", "1000000202")
PICKS = [Pick(eval_id=f"eval-0{i}", npi=npi, group="x") for i, npi in enumerate(NPIS, start=1)]


class _Store:
    def __init__(self) -> None:
        self.outcomes: dict[str, CaseOutcome | None] = {}
        self.staged: dict[str, tuple[dict[str, Any], ...]] = {}

    async def save(
        self, report: ValidationReport, outcome: CaseOutcome | None = None
    ) -> SaveResult:
        self.outcomes[report.case_id] = outcome
        return SaveResult.SAVED

    async def save_staged_actions(self, case_id: str, actions: Sequence[Mapping[str, Any]]) -> None:
        self.staged[case_id] = tuple(dict(a) for a in actions)

    async def get_outcome(self, case_id: str) -> CaseOutcome | None:
        return self.outcomes.get(case_id)

    async def get_staged_actions(self, case_id: str) -> tuple[dict[str, Any], ...]:
        return self.staged.get(case_id, ())


@pytest.fixture
def seed(tmp_path: Path) -> Path:
    folder = tmp_path / "seed"
    folder.mkdir()
    shutil.copy(GOLD_MINI / GOLD_FILE, folder / GOLD_FILE)
    shutil.copy(CAQH_MINI / "caqh_.csv", folder / "caqh_.csv")
    shutil.copy(TRUST, folder / TRUST_FILE)
    return folder


def _environ(seed: Path) -> dict[str, str]:
    return {
        "CASE_OPENER_API_KEY": KEY,
        "CHECKPOINT_BACKEND": "memory",
        "CHECKPOINT_POSTGRES_URL": "postgresql://unused@localhost/unused",
        "PANDA_SEED_DIR": str(seed),
        "PANDA_REPRESENTATION": "HPHC",
        "PANDA_ENABLED_SOURCES": "caqh",
        "PANDA_CACHE_DIR": str(seed.parent / "cache"),
        "LANGSMITH_TRACING": "false",
    }


@asynccontextmanager
async def _opener(
    seed: Path, store: _Store, *, dispatch: bool = True
) -> AsyncGenerator[httpx.AsyncClient]:
    """The app and its dispatcher, with a client that sends the key."""
    environ = _environ(seed)
    registry = MemoryCaseRegistry()
    saver = InMemorySaver(serde=make_serializer())
    host = DispatcherHost(
        registry,
        lambda: open_runtime(
            environ,
            open_saver=lambda: nullcontext(saver),
            open_store=lambda: nullcontext(store),
        ),
        DispatcherSettings(enabled=dispatch),
        "test",
        poll_seconds=0.01,
    )
    app: FastAPI = create_app(
        CaseOpenerSettings.from_env(environ), registry=registry, saver=saver, dispatcher=host
    )
    await host.start()
    try:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://opener", headers={"X-Panda-Key": KEY}
        ) as client:
            yield client
    finally:
        await host.stop()


def _demo(
    seed: Path, picks: list[Pick], *, dispatch: bool = True, timeout: float = 30
) -> tuple[list[demo_run.DemoLine], _Store]:
    async def run() -> tuple[list[demo_run.DemoLine], _Store]:
        store = _Store()
        async with _opener(seed, store, dispatch=dispatch) as client:
            lines = await demo_run.demo(
                client, store, picks, run_id="t1", poll_seconds=0.01, timeout_seconds=timeout
            )
        return lines, store

    return run_async(run())


def test_d2_each_provider_gets_a_finished_case_with_its_numbers(seed: Path) -> None:
    lines, store = _demo(seed, PICKS)

    assert [line.eval_id for line in lines] == ["eval-01", "eval-02"]
    for line in lines:
        assert line.failure is None
        assert line.state in ("HITL_PENDING", "CLOSED")
        outcome = store.outcomes[line.case_id or ""]
        assert outcome is not None
        assert (line.route, line.score, line.coverage) == (
            outcome.route,
            outcome.case_score,
            outcome.coverage,
        )
        assert line.actions == len(store.staged[line.case_id or ""])


def test_d2_the_table_shows_ids_only(seed: Path) -> None:
    lines, _store = _demo(seed, PICKS)

    text = demo_run.table(lines)

    assert "eval-01" in text and lines[0].case_id is not None and lines[0].case_id in text
    assert not any(npi in text or npi[-4:] in text.split() for npi in NPIS)
    assert not re.search(r"(?<![0-9a-f])\d{10}(?![0-9a-f])", text)


def test_a_refused_case_is_reported_and_the_others_run(seed: Path) -> None:
    unknown = Pick(eval_id="eval-02", npi="9999999999", group="x")

    lines, _store = _demo(seed, [PICKS[0], unknown])

    assert lines[0].failure is None
    assert lines[1].failure == "refused: NOT_IN_DIRECTORY"
    assert "9999999999" not in demo_run.table(lines)


def test_a_case_that_never_finishes_times_out(seed: Path) -> None:
    lines, _store = _demo(seed, PICKS[:1], dispatch=False, timeout=0.05)

    assert lines[0].failure == "not finished: dispatch PENDING"


# --- the command ---


def _main(tmp_path: Path, *args: str, **environ: str) -> int:
    eval_set = tmp_path / "eval_set.csv"
    eval_set.write_text("eval_id,npi,group\neval-01,1000000101,x\n")
    return demo_run.main(["--out", str(tmp_path), *args], environ=environ)


@pytest.mark.parametrize(
    ("args", "environ", "message"),
    [
        (("--count", "1"), {}, "CASE_OPENER_API_KEY"),
        (("--count", "1"), {"CASE_OPENER_API_KEY": KEY}, "DATABASE_URL"),
        (
            ("--count", "2"),
            {"CASE_OPENER_API_KEY": KEY, "DATABASE_URL": "postgresql://x@localhost/x"},
            "the eval set has 1",
        ),
        (
            ("--count", "1", "--url", "http://127.0.0.1:9"),
            {"CASE_OPENER_API_KEY": KEY, "DATABASE_URL": "postgresql://x@localhost/x"},
            "no case opener",
        ),
    ],
)
def test_a_wrong_setup_is_one_error_line(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    args: tuple[str, ...],
    environ: dict[str, str],
    message: str,
) -> None:
    assert _main(tmp_path, *args, **environ) == 1

    err = capsys.readouterr().err
    assert message in err and err.count("\n") == 1
    assert KEY not in err and "1000000101" not in err


def test_a_dispatcher_that_is_not_running_is_named(seed: Path) -> None:
    async def run() -> None:
        async with _opener(seed, _Store(), dispatch=False) as client:
            await demo_run.check_opener(client, wait_seconds=0.05)

    with pytest.raises(demo_run.DemoError, match="dispatcher is off"):
        run_async(run())
