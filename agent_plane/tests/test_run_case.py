"""Tests for running one case (spec 02d-2 Part B): run_case, RunSettings and the command."""

import os
import shutil
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from agent_plane.graph.checkpointer import make_serializer
from agent_plane.graph.langgraph_flow import build_case_graph
from agent_plane.graph.run_case_graph import (
    CaseRequest,
    PinnedVersionChanged,
    RunConfigError,
    RunSettings,
    main,
    run_case,
)
from agent_plane.graph.skeleton_steps import make_skeleton_steps
from agent_plane.graph.state import CaseState
from agent_plane.tests.fake_adapters import fake_adapters
from common.aio import run_async
from common.evidence import SourceId
from common.states import AgentCaseState
from common.validation_report import ValidationReport
from data_plane.seed.load_seed import GOLD_FILE, SUPPLEMENT_PATH, rule_versions
from data_plane.stores.directory_store import (
    ProviderNotInDirectory,
    get_gold_record,
    gold_fingerprint,
)
from data_plane.stores.report_store import (
    CaseOutcome,
    ReportStoreSettings,
    SaveResult,
    open_report_store,
)

FIXTURES = Path(__file__).parents[2] / "data_plane" / "tests" / "fixtures"
GOLD_MINI = FIXTURES / "gold_mini"
TRUST = Path(__file__).parent / "fixtures" / "rules_planner" / "trust.csv"
SUPPLEMENT = SUPPLEMENT_PATH
ENABLED = frozenset({SourceId.CAQH, SourceId.NPPES})
TABLE_SQL = Path(__file__).parents[2] / "data_plane" / "stores" / "sql" / "validation_reports.sql"
TWO_LOCATIONS = "1000000101"
THREE_LOCATIONS = "1000000202"
UNKNOWN_NPI = "1999999876"
REPRESENTATION = "HPHC"
TEST_PG_URL = os.environ.get("PANDA_TEST_POSTGRES_URL", "")


def needs_postgres[F: Callable[..., Any]](test: F) -> F:
    """Mark a test as needing a real Postgres; skip it when no test URL is set."""
    skip = pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set")
    marked: F = pytest.mark.postgres(skip(test))
    return marked


# --- helpers ---


class FakeStore:
    """A ReportSaver that keeps reports by id and can be told to fail once."""

    def __init__(self, fail_next: bool = False) -> None:
        self.fail_next = fail_next
        self.saves = 0
        self.reports: dict[str, ValidationReport] = {}
        self.staged: dict[str, tuple[dict[str, Any], ...]] = {}

    async def save(
        self, report: ValidationReport, outcome: CaseOutcome | None = None
    ) -> SaveResult:
        self.saves += 1
        if self.fail_next:
            self.fail_next = False
            raise ConnectionError("report store unavailable")
        if report.report_id in self.reports:
            return SaveResult.ALREADY_SAVED
        self.reports[report.report_id] = report
        return SaveResult.SAVED

    async def save_staged_actions(self, case_id: str, actions: Sequence[Mapping[str, Any]]) -> None:
        self.staged[case_id] = tuple(dict(a) for a in actions)


def _saver() -> InMemorySaver:
    return InMemorySaver(serde=make_serializer())


def _request(npi: str = TWO_LOCATIONS, case_id: str | None = None) -> CaseRequest:
    return CaseRequest(npi=npi, case_id=case_id or f"case-{uuid4().hex[:12]}")


def _run(
    request: CaseRequest,
    saver: BaseCheckpointSaver[Any],
    store: FakeStore,
    seed_dir: Path = GOLD_MINI,
) -> CaseState:
    return run_async(
        run_case(
            request,
            saver=saver,
            store=store,
            representation=REPRESENTATION,
            seed_dir=seed_dir,
            trust_path=TRUST,
            supplement_path=SUPPLEMENT,
            enabled_sources=ENABLED,
            adapters=fake_adapters(),
        )
    )


def _saved_values(saver: BaseCheckpointSaver[Any], case_id: str) -> dict[str, Any]:
    """The values saved in the checkpoint for a case ({} when there is none)."""
    gold = get_gold_record(TWO_LOCATIONS, seed_dir=GOLD_MINI)
    graph = build_case_graph(make_skeleton_steps(gold, REPRESENTATION, FakeStore())).compile(
        checkpointer=saver
    )
    config: Any = {"configurable": {"thread_id": case_id}}
    snapshot = run_async(graph.aget_state(config))
    return dict(snapshot.values)


def _start_and_crash(saver: BaseCheckpointSaver[Any], store: FakeStore) -> CaseRequest:
    """A case that crashed in WRITE_LEDGER (the store failed once)."""
    request = _request()
    store.fail_next = True
    with pytest.raises(ConnectionError):
        _run(request, saver, store)
    return request


# --- C1: settings ---


@pytest.mark.parametrize("env", [{}, {"PANDA_REPRESENTATION": ""}])
def test_c1_representation_must_be_set(env: dict[str, str]) -> None:
    with pytest.raises(RunConfigError, match="PANDA_REPRESENTATION"):
        RunSettings.from_env(env)


# --- C2-C8: run_case ---


def test_c2_a_new_case_runs_to_the_end() -> None:
    final = _run(_request(), _saver(), FakeStore())

    assert final.status is AgentCaseState.HITL_PENDING
    assert final.route == "escalate"  # spec 05 D8: nothing scored (fake NO_VALUE)
    assert final.report_saved is True
    assert final.report is not None
    assert len(final.report.validations) == 29
    versions = rule_versions(TRUST, SUPPLEMENT)
    assert final.gold_version == gold_fingerprint(GOLD_MINI / GOLD_FILE)
    assert final.trust_matrix_version == versions["trust_matrix_version"]
    assert final.supplement_version == versions["supplement_version"]


def test_c3_unknown_provider_saves_nothing() -> None:
    saver = _saver()
    request = _request(UNKNOWN_NPI)

    with pytest.raises(ProviderNotInDirectory):
        _run(request, saver, FakeStore())

    assert _saved_values(saver, request.case_id) == {}


def test_c4_a_crash_is_resumed_without_running_validate_again() -> None:
    saver, store = _saver(), FakeStore()
    request = _start_and_crash(saver, store)
    saved = CaseState.model_validate(_saved_values(saver, request.case_id))
    assert saved.status is AgentCaseState.ROUTING
    assert saved.report is not None

    final = _run(request, saver, store)

    assert final.status is AgentCaseState.HITL_PENDING
    assert len(store.reports) == 1
    assert final.report is not None
    assert final.report.validated_at == saved.report.validated_at


def test_c5_a_finished_case_is_returned_as_saved() -> None:
    saver, store = _saver(), FakeStore()
    request = _request()
    first = _run(request, saver, store)
    saves = store.saves

    again = _run(request, saver, store)

    assert again.report == first.report
    assert again.status is AgentCaseState.HITL_PENDING
    assert store.saves == saves


def test_c6_same_case_id_with_another_npi_is_refused() -> None:
    saver, store = _saver(), FakeStore()
    request = _start_and_crash(saver, store)
    saves = store.saves

    with pytest.raises(ValueError, match="npi"):
        _run(CaseRequest(npi=THREE_LOCATIONS, case_id=request.case_id), saver, store)

    assert store.saves == saves
    assert CaseState.model_validate(_saved_values(saver, request.case_id)).status is (
        AgentCaseState.ROUTING
    )


def test_c7_changed_gold_refuses_to_resume(tmp_path: Path) -> None:
    saver, store = _saver(), FakeStore()
    request = _start_and_crash(saver, store)
    changed = tmp_path / GOLD_FILE
    shutil.copyfile(GOLD_MINI / GOLD_FILE, changed)
    changed.write_text(
        changed.read_text(encoding="utf-8").replace("Riley", "Rylee"), encoding="utf-8", newline=""
    )

    with pytest.raises(PinnedVersionChanged, match="gold_version"):
        _run(request, saver, store, seed_dir=tmp_path)


def test_c8_two_case_ids_are_two_cases() -> None:
    saver, store = _saver(), FakeStore()
    first = _run(_request(), saver, store)
    second = _run(_request(), saver, store)

    assert first.case_id != second.case_id
    assert first.status is second.status is AgentCaseState.HITL_PENDING
    assert len(store.reports) == 2


# --- C9-C10: the command ---


def _rule_options() -> list[str]:
    return [
        "--seed-dir",
        str(GOLD_MINI),
        "--trust-path",
        str(TRUST),
        "--supplement-path",
        str(SUPPLEMENT),
    ]


@needs_postgres
def test_c9_the_command_saves_a_report_in_postgres(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with psycopg.connect(TEST_PG_URL, autocommit=True) as conn:
        conn.execute(TABLE_SQL.read_text(encoding="utf-8").encode())
    for name in ("CHECKPOINT_POSTGRES_URL", "DATABASE_URL"):
        monkeypatch.setenv(name, TEST_PG_URL)
    monkeypatch.setenv("CHECKPOINT_BACKEND", "postgres")
    monkeypatch.setenv("PANDA_REPRESENTATION", REPRESENTATION)
    # CAQH only: an NPPES task would call the real registry from a test.
    monkeypatch.setenv("PANDA_ENABLED_SOURCES", "caqh")
    case_id = f"case-{uuid4().hex[:12]}"

    code = main(["--npi", TWO_LOCATIONS, "--case-id", case_id, *_rule_options()])

    out = capsys.readouterr().out
    assert code == 0
    assert "HITL_PENDING" in out
    assert "...0101" in out
    assert TWO_LOCATIONS not in out

    async def read() -> ValidationReport | None:
        async with open_report_store(ReportStoreSettings.from_env()) as store:
            return await store.get(case_id)

    saved = run_async(read())
    assert saved is not None
    assert len(saved.validations) == 29


def test_c10_the_command_reports_an_error_in_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PANDA_REPRESENTATION", REPRESENTATION)
    monkeypatch.setenv("PANDA_ENABLED_SOURCES", "caqh,nppes")

    @asynccontextmanager
    async def memory_saver() -> AsyncGenerator[BaseCheckpointSaver[Any]]:
        yield _saver()

    @asynccontextmanager
    async def fake_store() -> AsyncGenerator[FakeStore]:
        yield FakeStore()

    code = main(
        ["--npi", UNKNOWN_NPI, *_rule_options()], open_saver=memory_saver, open_store=fake_store
    )

    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert code == 1
    error_lines = [line for line in output.splitlines() if line.startswith("error: ")]
    assert len(error_lines) == 1
    assert error_lines[0].startswith("error: ProviderNotInDirectory: ")
    assert UNKNOWN_NPI not in output
