"""End-to-end tests for the four real steps and their wiring (spec 05-scoring Part D).

Every case runs through `run_case` with an in-memory checkpointer and a fake
store, except D7 (real Postgres) and D8 (real seed files).
"""

import csv
import os
from collections import Counter
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from agent_plane.evs.adapters.base import (
    EvidenceRequest,
    SourceAdapter,
    SourceUnavailable,
    make_bundle,
)
from agent_plane.evs.adapters.caqh import CaqhAdapter
from agent_plane.graph import run_case_graph
from agent_plane.graph.action.outreach import make_outreach_step
from agent_plane.graph.checkpointer import make_serializer
from agent_plane.graph.eva.eva_planner import RuleVersionMismatch
from agent_plane.graph.langgraph_flow import Step, build_case_graph
from agent_plane.graph.routing.router import Route, make_route_step, terminal_status
from agent_plane.graph.run_case_graph import CaseRequest, main, run_case
from agent_plane.graph.scoring.acl_engine import load_policy
from agent_plane.graph.scoring.score_step import make_score_step
from agent_plane.graph.skeleton_steps import gold_value, make_skeleton_steps
from agent_plane.graph.state import CaseState, ScoreBand, StagedActionKind
from agent_plane.graph.tracing import case_run_config
from agent_plane.ledger.ledger_writer import make_ledger_step
from agent_plane.tests.fake_adapters import FakeAdapter
from common.aio import run_async
from common.evidence import AssertionStatus, EvidenceAssertion, QualityLabel, SourceId
from common.field_catalog import get_field
from common.search_plan import CaseType
from common.states import AgentCaseState
from common.validation_report import ValidationReport, ValidationStatus
from data_plane.seed.load_seed import (
    CAQH_FILE,
    GOLD_FILE,
    SEED_DIR,
    SUPPLEMENT_PATH,
    load_gold,
)
from data_plane.stores.directory_store import get_gold_record
from data_plane.stores.report_store import (
    CaseOutcome,
    ReportStoreSettings,
    SaveResult,
    open_report_store,
)

TESTS = Path(__file__).parent
GOLD_MINI = TESTS.parents[1] / "data_plane" / "tests" / "fixtures" / "gold_mini"
CAQH_MINI = TESTS / "fixtures" / "caqh_mini"
PLANNER_TRUST = TESTS / "fixtures" / "rules_planner" / "trust.csv"
SCORING_RULES = TESTS / "fixtures" / "rules_scoring"
SCORING_TRUST = SCORING_RULES / "trust.csv"
SCORING_SUPPLEMENT = SCORING_RULES / "supplement.csv"
TABLE_SQL = TESTS.parents[1] / "data_plane" / "stores" / "sql" / "validation_reports.sql"
CAQH, NPPES = SourceId.CAQH, SourceId.NPPES
ENABLED = frozenset({CAQH, NPPES})
NPI = "1000000101"
REPRESENTATION = "HPHC"
TEST_PG_URL = os.environ.get("PANDA_TEST_POSTGRES_URL", "")


# --- helpers ---


class Store:
    """A CaseStore that keeps everything and can fail once when staging actions."""

    def __init__(self, fail_staging: bool = False) -> None:
        self.fail_staging = fail_staging
        self.reports: dict[str, ValidationReport] = {}
        self.outcomes: dict[str, CaseOutcome | None] = {}
        self.staged: dict[str, tuple[dict[str, Any], ...]] = {}
        self.report_saves = 0
        self.staging_saves = 0

    async def save(
        self, report: ValidationReport, outcome: CaseOutcome | None = None
    ) -> SaveResult:
        if report.case_id in self.reports:
            return SaveResult.ALREADY_SAVED
        self.reports[report.case_id] = report
        self.outcomes[report.case_id] = outcome
        self.report_saves += 1
        return SaveResult.SAVED

    async def save_staged_actions(self, case_id: str, actions: Sequence[Mapping[str, Any]]) -> None:
        if self.fail_staging:
            self.fail_staging = False
            raise ConnectionError("report store unavailable")
        self.staged[case_id] = tuple(dict(a) for a in actions)
        self.staging_saves += 1


class GoldEchoAdapter:
    """Answers every planned field with Gold's own value, dated today; `overrides` win."""

    adapter_version = "gold-echo-v1"

    def __init__(
        self, source_id: SourceId, seed_dir: Path, overrides: Mapping[str, str] | None = None
    ) -> None:
        self.source_id = source_id
        self.seed_dir = seed_dir
        self.overrides = overrides or {}

    async def fetch(self, request: EvidenceRequest) -> Any:
        gold = get_gold_record(request.npi, self.seed_dir)
        now = datetime.now(UTC)
        assertions = []
        for name in request.task.fields:
            raw = self.overrides.get(name, gold_value(get_field(name).gold_columns, gold.values))
            assertions.append(
                EvidenceAssertion(
                    case_id=request.case_id,
                    npi=request.npi,
                    field_name=name,
                    data_group=request.task.data_group,
                    source_id=self.source_id,
                    raw_value=raw,
                    status=AssertionStatus.FOUND if raw else AssertionStatus.NO_VALUE,
                    url_or_identifier=f"{self.source_id.value}:echo",
                    retrieved_at=now,
                    source_last_update=now.date(),
                    quality_label=QualityLabel.STATED,
                    adapter_version=self.adapter_version,
                )
            )
        return make_bundle(request, self.source_id, assertions, now)


def _gold_with_npi_type(tmp_path: Path) -> Path:
    """gold_mini with npi_type INDIVIDUAL (its made-up '1' can't be compared).

    gold_mini is wrapped (each line is one quoted cell, like the client files);
    the copy is written plain, which the loader also reads.
    """
    with (GOLD_MINI / GOLD_FILE).open(encoding="utf-8-sig", newline="") as handle:
        lines = [cells[0] for cells in csv.reader(handle)]
    header, *rows = list(csv.reader(lines))
    column = header.index("npi_type")
    for row in rows:
        row[column] = "INDIVIDUAL"
    with (tmp_path / GOLD_FILE).open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows([header, *rows])
    return tmp_path


def _request() -> CaseRequest:
    return CaseRequest(npi=NPI, case_id=f"case-{uuid4().hex[:12]}")


def _saver() -> InMemorySaver:
    return InMemorySaver(serde=make_serializer())


def _run(
    request: CaseRequest,
    *,
    saver: BaseCheckpointSaver[Any],
    store: Store,
    adapters: Mapping[SourceId, SourceAdapter],
    seed_dir: Path = GOLD_MINI,
    trust_path: Path = PLANNER_TRUST,
    supplement_path: Path = SUPPLEMENT_PATH,
) -> CaseState:
    return run_async(
        run_case(
            request,
            saver=saver,
            store=store,
            representation=REPRESENTATION,
            enabled_sources=ENABLED,
            adapters=adapters,
            seed_dir=seed_dir,
            trust_path=trust_path,
            supplement_path=supplement_path,
            policy=load_policy(),
        )
    )


def _echo_case(
    tmp_path: Path, store: Store, nppes_overrides: Mapping[str, str] | None = None
) -> CaseState:
    seed_dir = _gold_with_npi_type(tmp_path)
    adapters: dict[SourceId, SourceAdapter] = {
        CAQH: GoldEchoAdapter(CAQH, seed_dir),
        NPPES: GoldEchoAdapter(NPPES, seed_dir, nppes_overrides),
    }
    return _run(
        _request(),
        saver=_saver(),
        store=store,
        adapters=adapters,
        seed_dir=seed_dir,
        trust_path=SCORING_TRUST,
        supplement_path=SCORING_SUPPLEMENT,
    )


def _fake_adapters() -> dict[SourceId, SourceAdapter]:
    return {CAQH: FakeAdapter(CAQH), NPPES: FakeAdapter(NPPES)}


def _saved_values(saver: BaseCheckpointSaver[Any], case_id: str) -> CaseState:
    gold = get_gold_record(NPI, GOLD_MINI)
    graph = build_case_graph(make_skeleton_steps(gold, REPRESENTATION, Store())).compile(
        checkpointer=saver
    )
    config: Any = {"configurable": {"thread_id": case_id}}
    return CaseState.model_validate(run_async(graph.aget_state(config)).values)


def _row(report: ValidationReport, field: str) -> Any:
    entry = next(e for e in report.validations if e.field == field)
    (row,) = entry.validation_rows
    return row


async def _call(step: Step, state: CaseState) -> dict[str, Any]:
    """Run one step; the Step type returns a plain Awaitable, run_async wants a coroutine."""
    return await step(state)


# --- D1-D6 ---


def test_d1_a_case_finishes_and_the_store_holds_everything() -> None:
    store = Store()
    adapters: dict[SourceId, SourceAdapter] = {
        CAQH: CaqhAdapter(CAQH_MINI),
        NPPES: FakeAdapter(NPPES),
    }

    final = _run(_request(), saver=_saver(), store=store, adapters=adapters)

    assert final.route is not None
    assert final.status is terminal_status(Route(final.route))
    assert final.case_score is not None
    assert final.report_saved is True
    assert store.reports[final.case_id] == final.report
    assert store.outcomes[final.case_id] == CaseOutcome(
        route=final.route, case_score=final.case_score.score, coverage=final.case_score.coverage
    )
    assert store.staged[final.case_id] == tuple(
        a.model_dump(mode="json") for a in final.staged_actions
    )
    assert final.report is not None
    degree = _row(final.report, "degree")
    assert degree.validation_status is ValidationStatus.CONFIRMED
    assert degree.confidence.scored is True


def test_d2_a_case_where_every_source_agrees_auto_confirms(tmp_path: Path) -> None:
    store = Store()

    final = _echo_case(tmp_path, store)

    assert final.route == Route.AUTO_CONFIRM.value
    assert final.status is AgentCaseState.CLOSED
    assert final.staged_actions == ()
    assert store.staged[final.case_id] == ()
    assert final.case_score is not None
    assert final.case_score.band is ScoreBand.HIGH
    assert final.case_score.coverage == 1.0
    assert final.report is not None
    npi_type = _row(final.report, "npi_type")
    assert npi_type.validation_status is ValidationStatus.CONFIRMED
    assert npi_type.confidence.action == "HITL"  # tier_3_fatal never allows AUTO_CLOSE


def test_d3_an_npi_type_mismatch_is_fatal(tmp_path: Path) -> None:
    store = Store()

    final = _echo_case(tmp_path, store, {"npi_type": "NPI-2"})

    assert final.route == Route.FATAL.value
    assert final.status is AgentCaseState.HITL_PENDING
    assert final.report is not None
    assert _row(final.report, "npi_type").validation_status is ValidationStatus.FATAL_FLAW
    escalations = [a for a in final.staged_actions if a.kind is StagedActionKind.ESCALATE]
    assert [a.field for a in escalations] == ["npi_type"]
    assert store.outcomes[final.case_id] is not None


def test_d4_a_store_failure_in_outreach_resumes_without_saving_twice() -> None:
    saver, store = _saver(), Store(fail_staging=True)
    request = _request()

    with pytest.raises(ConnectionError):
        _run(request, saver=saver, store=store, adapters=_fake_adapters())

    stopped = _saved_values(saver, request.case_id)
    assert stopped.status is AgentCaseState.ROUTING
    assert stopped.report_saved is True
    assert stopped.staged_actions == ()

    final = _run(request, saver=saver, store=store, adapters=_fake_adapters())

    assert final.status is AgentCaseState.HITL_PENDING
    assert store.report_saves == 1
    assert store.staging_saves == 1
    assert store.staged[request.case_id] == tuple(
        a.model_dump(mode="json") for a in final.staged_actions
    )


def test_d5_a_finished_case_is_returned_as_saved() -> None:
    saver, store = _saver(), Store()
    request = _request()
    first = _run(request, saver=saver, store=store, adapters=_fake_adapters())

    again = _run(request, saver=saver, store=store, adapters=_fake_adapters())

    assert again == first
    assert (store.report_saves, store.staging_saves) == (1, 1)


def test_d6_score_refuses_changed_rule_files(tmp_path: Path) -> None:
    final = _echo_case(tmp_path, Store())
    changed = final.model_copy(
        update={"status": AgentCaseState.VALIDATING, "trust_matrix_version": "client-changed"}
    )
    step = make_score_step(SCORING_TRUST, SCORING_SUPPLEMENT, load_policy())

    with pytest.raises(RuleVersionMismatch, match="trust_matrix_version"):
        run_async(_call(step, changed))


# --- each step on its own ---


def test_each_step_returns_its_status(tmp_path: Path) -> None:
    final = _echo_case(tmp_path, Store())
    policy, store = load_policy(), Store()

    scored = run_async(
        _call(
            make_score_step(SCORING_TRUST, SCORING_SUPPLEMENT, policy),
            final.model_copy(update={"status": AgentCaseState.VALIDATING}),
        )
    )
    routed = run_async(
        _call(make_route_step(policy), final.model_copy(update={"status": AgentCaseState.SCORING}))
    )
    at_routing = final.model_copy(update={"status": AgentCaseState.ROUTING})
    ledger = run_async(_call(make_ledger_step(store), at_routing))
    outreach = run_async(_call(make_outreach_step(store), at_routing))

    assert scored["status"] is AgentCaseState.SCORING
    assert scored["case_score"] == final.case_score
    assert routed == {"status": AgentCaseState.ROUTING, "route": "auto_confirm"}
    assert ledger == {"report_saved": True}
    assert store.outcomes[final.case_id] is not None
    assert outreach == {"status": AgentCaseState.CLOSED, "staged_actions": ()}


def test_ledger_accepts_a_report_already_saved(tmp_path: Path) -> None:
    store = Store()
    final = _echo_case(tmp_path, store)
    at_routing = final.model_copy(update={"status": AgentCaseState.ROUTING})

    assert run_async(_call(make_ledger_step(store), at_routing)) == {"report_saved": True}
    assert store.report_saves == 1


# --- D-6: summary line and trace metadata ---


def test_summary_shows_score_coverage_and_route(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PANDA_REPRESENTATION", REPRESENTATION)
    monkeypatch.setenv("PANDA_ENABLED_SOURCES", "caqh")

    @asynccontextmanager
    async def memory_saver() -> AsyncGenerator[BaseCheckpointSaver[Any]]:
        yield _saver()

    @asynccontextmanager
    async def fake_store() -> AsyncGenerator[Store]:
        yield Store()

    code = main(
        [
            "--npi",
            NPI,
            "--seed-dir",
            str(GOLD_MINI),
            "--trust-path",
            str(PLANNER_TRUST),
            "--supplement-path",
            str(SUPPLEMENT_PATH),
        ],
        open_saver=memory_saver,
        open_store=fake_store,
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "score:" in out
    assert "coverage:" in out
    assert "route:" in out
    assert NPI not in out


def test_trace_metadata_carries_the_policy_version(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []

    def recording(*args: Any, **kwargs: Any) -> dict[str, Any]:
        config = case_run_config(*args, **kwargs)
        seen.append(config["metadata"])
        return config

    monkeypatch.setattr(run_case_graph, "case_run_config", recording)

    _run(_request(), saver=_saver(), store=Store(), adapters=_fake_adapters())

    assert [m.get("policy_version") for m in seen] == ["policy-v1"]


def test_metadata_has_no_policy_version_unless_given() -> None:
    state = CaseState(
        case_id="case-meta",
        npi=NPI,
        case_type=CaseType.TARGETED,
        gold_version="g",
        trust_matrix_version="t",
        supplement_version="s",
    )

    assert "policy_version" not in case_run_config(state, REPRESENTATION, None)["metadata"]
    given = case_run_config(state, REPRESENTATION, None, policy_version="policy-v1")
    assert given["metadata"]["policy_version"] == "policy-v1"


# --- D7: the command with real Postgres ---


@pytest.mark.postgres
@pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set")
def test_d7_the_command_saves_the_outcome_in_postgres(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with psycopg.connect(TEST_PG_URL, autocommit=True) as conn:
        conn.execute(TABLE_SQL.read_text(encoding="utf-8").encode())
    for name in ("CHECKPOINT_POSTGRES_URL", "DATABASE_URL"):
        monkeypatch.setenv(name, TEST_PG_URL)
    monkeypatch.setenv("CHECKPOINT_BACKEND", "postgres")
    monkeypatch.setenv("PANDA_REPRESENTATION", REPRESENTATION)
    monkeypatch.setenv("PANDA_ENABLED_SOURCES", "caqh")  # no live NPPES from a test
    case_id = f"case-{uuid4().hex[:12]}"

    code = main(
        [
            "--npi",
            NPI,
            "--case-id",
            case_id,
            "--seed-dir",
            str(GOLD_MINI),
            "--trust-path",
            str(PLANNER_TRUST),
            "--supplement-path",
            str(SUPPLEMENT_PATH),
        ]
    )

    assert code == 0
    capsys.readouterr()

    async def read() -> tuple[CaseOutcome | None, tuple[dict[str, Any], ...]]:
        async with open_report_store(ReportStoreSettings.from_env()) as store:
            return await store.get_outcome(case_id), await store.get_staged_actions(case_id)

    outcome, staged = run_async(read())
    assert outcome is not None
    assert outcome.route in {r.value for r in Route}
    assert outcome.coverage is not None
    assert all(item["kind"] in {k.value for k in StagedActionKind} for item in staged)


# --- D8: real providers ---


@pytest.mark.seed
@pytest.mark.skipif(
    not ((SEED_DIR / CAQH_FILE).is_file() and (SEED_DIR / GOLD_FILE).is_file()),
    reason="seed CSVs absent",
)
def test_d8_twenty_real_providers_finish() -> None:
    routes: Counter[str] = Counter()
    scores: list[float] = []
    for row in load_gold()[:20]:
        adapters: dict[SourceId, SourceAdapter] = {
            CAQH: CaqhAdapter(SEED_DIR),
            NPPES: FakeAdapter(NPPES, error=SourceUnavailable("NPPES faked")),
        }
        final = run_async(
            run_case(
                CaseRequest(npi=row["npi"], case_id=f"case-{uuid4().hex[:12]}"),
                saver=_saver(),
                store=Store(),
                representation=REPRESENTATION,
                enabled_sources=ENABLED,
                adapters=adapters,
            )
        )
        assert final.status in {AgentCaseState.CLOSED, AgentCaseState.HITL_PENDING}
        routes[final.route or "NONE"] += 1
        if final.case_score is not None and final.case_score.score is not None:
            scores.append(final.case_score.score)
    average = round(sum(scores) / len(scores), 4) if scores else None
    print("routes:", dict(routes), "average case score:", average)
    assert sum(routes.values()) == 20
