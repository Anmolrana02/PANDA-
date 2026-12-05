"""Tests for the collect step (spec 03-evidence Part D): retrieve_core and evidence_agent."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from agent_plane.evs.adapters.base import EvidenceRequest, SourceAdapter, SourceUnavailable
from agent_plane.evs.adapters.caqh import CaqhAdapter
from agent_plane.evs.adapters.nppes import NppesAdapter, NppesSettings
from agent_plane.evs.retrieve_core import retrieve
from agent_plane.evs.transport import InProcessTransport
from agent_plane.graph.checkpointer import make_serializer
from agent_plane.graph.eva.eva_planner import build_search_plan
from agent_plane.graph.eva.evidence_agent import (
    DEFAULT_CONCURRENCY,
    CollectConfigError,
    CollectSettings,
    make_collect_step,
)
from agent_plane.graph.langgraph_flow import Step
from agent_plane.graph.run_case_graph import CaseRequest, build_adapters, run_case
from agent_plane.graph.state import CaseState
from agent_plane.tests.fake_adapters import FakeAdapter, RunCounter
from common.aio import run_async
from common.evidence import AssertionStatus, DataGroup, EvidenceBundle, SourceId
from common.search_plan import CaseType, SearchPlan, SourceTask, TaskOrigin, task_id_for
from common.states import AgentCaseState
from common.validation_report import ValidationReport
from data_plane.seed.load_seed import SUPPLEMENT_PATH, load_active_rules, rule_versions
from data_plane.stores.directory_store import get_gold_record
from data_plane.stores.report_store import CaseOutcome, SaveResult

TESTS = Path(__file__).parent
TRUST = TESTS / "fixtures" / "rules_planner" / "trust.csv"
CAQH_MINI = TESTS / "fixtures" / "caqh_mini"
GOLD_MINI = TESTS.parents[1] / "data_plane" / "tests" / "fixtures" / "gold_mini"
NPI = "1000000101"
CAQH, NPPES, WEBSITE = SourceId.CAQH, SourceId.NPPES, SourceId.PROVIDER_WEBSITE
_ID, _LOC = DataGroup.IDENTITY, DataGroup.LOCATION
VAR = "PANDA_EVIDENCE_CONCURRENCY"


def _versions() -> dict[str, str]:
    return rule_versions(TRUST, SUPPLEMENT_PATH)


def _planned(fields: tuple[str, ...] = ("degree", "provider_name", "phone")) -> CaseState:
    """A PLANNED state with the real planner's plan (tasks caqh:identity, nppes:identity,
    caqh:location for the default fields)."""
    versions = _versions()
    state = CaseState(
        case_id="case-collect",
        npi=NPI,
        case_type=CaseType.TARGETED,
        gold_version="gold-sha256-000000000000",
        requested_fields=fields,
        trust_matrix_version=versions["trust_matrix_version"],
        supplement_version=versions["supplement_version"],
    )
    plan = build_search_plan(
        state,
        load_active_rules(TRUST, SUPPLEMENT_PATH),
        frozenset({CAQH, NPPES}),
        get_gold_record(NPI, seed_dir=GOLD_MINI),
    )
    return _with_plan(state, plan)


def _with_plan(state: CaseState, plan: SearchPlan | None) -> CaseState:
    values = state.model_dump()
    values.update(status=AgentCaseState.PLANNED, search_plan=plan)
    return CaseState.model_validate(values)


def _six_task_plan(state: CaseState) -> SearchPlan:
    tasks = []
    for group, field in ((_ID, "degree"), (_LOC, "phone")):
        for source in (CAQH, NPPES, WEBSITE):
            tasks.append(
                SourceTask(
                    task_id=task_id_for(source, group),
                    source_id=source,
                    data_group=group,
                    fields=(field,),
                    trust_weights={field: 0.5},
                    search_params={"npi": NPI},
                    origin=TaskOrigin.TRUST_MATRIX,
                )
            )
    return SearchPlan(
        case_id=state.case_id,
        npi=state.npi,
        case_type=state.case_type,
        gold_version=state.gold_version,
        trust_matrix_version=state.trust_matrix_version,
        supplement_version=state.supplement_version,
        plan_version="test",
        requested_fields=state.requested_fields,
        tasks=tuple(tasks),
    )


async def _call(step: Step, state: CaseState) -> dict[str, Any]:
    return await step(state)


def _collect(
    state: CaseState, adapters: Mapping[SourceId, SourceAdapter], concurrency: int = 4
) -> dict[str, Any]:
    return run_async(_call(make_collect_step(InProcessTransport(adapters), concurrency), state))


def _keys(bundles: tuple[EvidenceBundle, ...]) -> list[tuple[SourceId, DataGroup]]:
    return [(b.source_id, b.data_group) for b in bundles]


class _Store:
    def __init__(self) -> None:
        self.staged: dict[str, tuple[dict[str, Any], ...]] = {}

    async def save(
        self, report: ValidationReport, outcome: CaseOutcome | None = None
    ) -> SaveResult:
        return SaveResult.SAVED

    async def save_staged_actions(self, case_id: str, actions: Sequence[Mapping[str, Any]]) -> None:
        self.staged[case_id] = tuple(dict(a) for a in actions)


# --- D1-D3: the step ---


def test_d1_bundles_come_back_in_plan_order() -> None:
    state = _planned()
    finished: list[str] = []
    delays = {"caqh:identity": 0.06, "nppes:identity": 0.03, "caqh:location": 0.0}
    adapters: dict[SourceId, SourceAdapter] = {
        CAQH: FakeAdapter(CAQH, delays=delays, finished=finished),
        NPPES: FakeAdapter(NPPES, delays=delays, finished=finished),
    }

    result = _collect(state, adapters)

    assert finished == ["caqh:location", "nppes:identity", "caqh:identity"]
    assert result["status"] is AgentCaseState.RETRIEVING
    assert _keys(result["evidence_bundles"]) == [(CAQH, _ID), (NPPES, _ID), (CAQH, _LOC)]
    assert [b.correlation_id for b in result["evidence_bundles"]] == [
        "case-collect:caqh:identity",
        "case-collect:nppes:identity",
        "case-collect:caqh:location",
    ]


def test_d2_never_more_than_the_concurrency_at_once() -> None:
    base = _planned(("degree", "phone"))
    state = _with_plan(base, _six_task_plan(base))
    counter = RunCounter()
    delays = {task.task_id: 0.02 for task in _six_task_plan(base).tasks}
    adapters: dict[SourceId, SourceAdapter] = {
        source: FakeAdapter(source, delays=delays, counter=counter)
        for source in (CAQH, NPPES, WEBSITE)
    }

    result = _collect(state, adapters, concurrency=2)

    assert len(result["evidence_bundles"]) == 6
    assert counter.peak == 2


def test_d3_a_source_failure_gives_unavailable_and_the_case_goes_on() -> None:
    adapters: dict[SourceId, SourceAdapter] = {
        CAQH: FakeAdapter(CAQH),
        NPPES: FakeAdapter(NPPES, error=SourceUnavailable("NPPES: timeout")),
    }

    result = _collect(_planned(), adapters)

    caqh_id, nppes_id, caqh_loc = result["evidence_bundles"]
    assert {a.status for a in nppes_id.assertions} == {AssertionStatus.UNAVAILABLE}
    assert {a.status_detail for a in nppes_id.assertions} == {"NPPES: timeout"}
    assert {a.url_or_identifier for a in nppes_id.assertions} == {"nppes:unavailable"}
    assert {a.adapter_version for a in nppes_id.assertions} == {"fake-v1"}
    assert [a.field_name for a in nppes_id.assertions] == ["degree", "provider_name"]
    assert {a.status for a in caqh_id.assertions + caqh_loc.assertions} == {
        AssertionStatus.NO_VALUE
    }
    assert result["status"] is AgentCaseState.RETRIEVING


# --- D4, D9: through run_case ---


def _run(
    adapters: Mapping[SourceId, SourceAdapter], saver: InMemorySaver, case_id: str
) -> CaseState:
    return run_async(
        run_case(
            CaseRequest(npi=NPI, case_id=case_id),
            saver=saver,
            store=_Store(),
            representation="HPHC",
            enabled_sources=frozenset({CAQH, NPPES}),
            adapters=adapters,
            seed_dir=GOLD_MINI,
            trust_path=TRUST,
            supplement_path=SUPPLEMENT_PATH,
        )
    )


def _saved(saver: InMemorySaver, case_id: str) -> dict[str, Any]:
    saved = saver.get_tuple({"configurable": {"thread_id": case_id}})
    assert saved is not None
    values: dict[str, Any] = saved.checkpoint["channel_values"]
    return values


def test_d4_a_bug_in_an_adapter_stops_the_case_resumably() -> None:
    saver = InMemorySaver(serde=make_serializer())
    adapters: dict[SourceId, SourceAdapter] = {
        CAQH: FakeAdapter(CAQH),
        NPPES: FakeAdapter(NPPES, error=KeyError("made-up bug")),
    }

    with pytest.raises(KeyError):
        _run(adapters, saver, "case-d4")
    assert _saved(saver, "case-d4")["status"] == AgentCaseState.PLANNED


def test_d9_real_planner_and_caqh_fake_nppes() -> None:
    saver = InMemorySaver(serde=make_serializer())
    adapters: dict[SourceId, SourceAdapter] = {
        CAQH: CaqhAdapter(CAQH_MINI),
        NPPES: FakeAdapter(NPPES),
    }

    final = _run(adapters, saver, "case-d9")

    assert final.status is AgentCaseState.HITL_PENDING
    assert final.search_plan is not None
    tasks = final.search_plan.tasks
    assert _keys(final.evidence_bundles) == [(t.source_id, t.data_group) for t in tasks]
    saved = _saved(saver, "case-d9")["evidence_bundles"]
    assert _keys(tuple(saved)) == _keys(final.evidence_bundles)
    caqh_found = [
        a
        for b in final.evidence_bundles
        if b.source_id is CAQH
        for a in b.assertions
        if a.status is AssertionStatus.FOUND
    ]
    assert caqh_found


# --- D5-D7: refused ---


def test_d5_no_search_plan() -> None:
    state = _with_plan(_planned(), None)

    with pytest.raises(ValueError) as err:
        _collect(state, {CAQH: FakeAdapter(CAQH), NPPES: FakeAdapter(NPPES)})
    assert str(err.value) == "COLLECT_EVIDENCE needs a search plan"


def test_d6_a_task_source_without_adapter() -> None:
    caqh = FakeAdapter(CAQH)

    with pytest.raises(ValueError) as err:
        _collect(_planned(), {CAQH: caqh})
    assert str(err.value) == "no adapter for source nppes"
    assert caqh.requests == []  # checked before any source is asked


@pytest.mark.parametrize(
    ("change", "name"),
    [
        ({"correlation_id": "case-collect:other"}, "correlation_id"),
        ({"case_id": "case-other"}, "case_id"),
        ({"source_id": SourceId.GOOGLE_SEARCH}, "source_id"),
        ({"data_group": DataGroup.ATTESTATION}, "data_group"),
    ],
)
def test_d7_d11_a_bundle_for_another_request_is_refused(change: dict[str, Any], name: str) -> None:
    adapters: dict[SourceId, SourceAdapter] = {
        CAQH: FakeAdapter(CAQH),
        NPPES: FakeAdapter(NPPES, change=change),
    }

    with pytest.raises(ValueError) as err:
        _collect(_planned(), adapters)
    assert str(err.value) == f"nppes adapter returned a bundle with a different {name}"


def test_d11_retrieve_passes_a_good_bundle_through() -> None:
    state = _planned()
    assert state.search_plan is not None
    task = state.search_plan.tasks[0]
    request = EvidenceRequest(
        case_id=state.case_id,
        npi=state.npi,
        gold_version=state.gold_version,
        trust_matrix_version=state.trust_matrix_version,
        supplement_version=state.supplement_version,
        correlation_id="case-collect:caqh:identity",
        task=task,
    )

    bundle = run_async(retrieve(FakeAdapter(CAQH), request))

    assert bundle.correlation_id == request.correlation_id


# --- D8: settings ---


@pytest.mark.parametrize(("env", "expected"), [({}, 4), ({VAR: ""}, 4), ({VAR: " 3 "}, 3)])
def test_d8_concurrency_setting(env: dict[str, str], expected: int) -> None:
    assert CollectSettings.from_env(env).concurrency == expected
    assert DEFAULT_CONCURRENCY == 4


@pytest.mark.parametrize("raw", ["0", "x", "-1", "1.5"])
def test_d8_bad_concurrency_is_refused(raw: str) -> None:
    with pytest.raises(CollectConfigError) as err:
        CollectSettings.from_env({VAR: raw})
    assert str(err.value) == f"{VAR} must be a whole number of 1 or more, got {raw!r}"


def test_d8_the_step_refuses_concurrency_below_1() -> None:
    with pytest.raises(ValueError) as err:
        make_collect_step(InProcessTransport({CAQH: FakeAdapter(CAQH)}), 0)
    assert str(err.value) == "concurrency must be 1 or more"


# --- D10: the command's adapters ---


def test_d10_build_adapters(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as err:
        build_adapters(
            frozenset({CAQH, SourceId.GOOGLE_SEARCH}), CAQH_MINI, NppesSettings(cache_dir=tmp_path)
        )
    assert str(err.value) == "enabled web sources need web settings: ['google_search']"

    adapters = build_adapters(
        frozenset({CAQH, NPPES}), CAQH_MINI, NppesSettings(cache_dir=tmp_path)
    )
    assert isinstance(adapters[CAQH], CaqhAdapter)
    nppes = adapters[NPPES]
    assert isinstance(nppes, NppesAdapter)
    run_async(nppes.aclose())
