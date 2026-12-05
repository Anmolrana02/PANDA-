"""Tests for the case state (spec 02a): CaseState, move_to, NodeError, checkpoint allow-list."""

import importlib
import inspect
import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from agent_plane.graph.state import (
    CHECKPOINT_ALLOWED_TYPES,
    CaseScore,
    CaseState,
    NodeError,
    NodeName,
    ScoreBand,
    StagedAction,
    StagedActionKind,
    move_to,
)
from common.evidence import (
    AssertionStatus,
    DataGroup,
    EvidenceAssertion,
    EvidenceBundle,
    QualityLabel,
    SourceId,
)
from common.field_catalog import all_fields
from common.search_plan import (
    CaseType,
    SearchPlan,
    SourceTask,
    TaskOrigin,
    UnplannedField,
    UnplannedReason,
)
from common.states import AgentCaseState, InvalidTransition
from common.validation_report import ReasonCode, ValidationReport

SAMPLE_REPORT = Path(__file__).parents[2] / "common" / "tests" / "fixtures" / "sample_report.json"
RETRIEVED = datetime(2026, 11, 9, 22, 35, 7, tzinfo=UTC)
NOW = datetime(2026, 12, 5, 10, 0, 0, tzinfo=UTC)
PLAN_FIELDS = ("npi_type", "provider_name", "gender", "license_number")
VERSION_KEYS = ("gold_version", "trust_matrix_version", "supplement_version")
COMMON_MODULES = (
    "common.states",
    "common.evidence",
    "common.search_plan",
    "common.field_catalog",
    "common.validation_report",
    "common.finding_key",
)


# --- helpers ---


def _report(**overrides: Any) -> ValidationReport:
    """The hand-checked sample report, with any top-level field replaced."""
    data: dict[str, Any] = json.loads(SAMPLE_REPORT.read_text(encoding="utf-8"))
    data.update(overrides)
    return ValidationReport.model_validate(data)


def _ids() -> dict[str, Any]:
    """Case id, NPI and the three versions, read from the sample report (never retyped)."""
    report = _report()
    return {
        "case_id": report.case_id,
        "npi": report.practitioner_npi,
        "gold_version": report.gold_version,
        "trust_matrix_version": report.trust_matrix_version,
        "supplement_version": report.supplement_version,
    }


def _start(**overrides: Any) -> dict[str, Any]:
    """The required starting values, with any field replaced or added."""
    data: dict[str, Any] = {**_ids(), "case_type": CaseType.TARGETED}
    data.update(overrides)
    return data


def _state(**overrides: Any) -> CaseState:
    return CaseState(**_start(**overrides))


def _assertion(**overrides: Any) -> EvidenceAssertion:
    """An NPPES degree assertion for the sample case."""
    ids = _ids()
    data: dict[str, Any] = {
        "case_id": ids["case_id"],
        "npi": ids["npi"],
        "field_name": "degree",
        "data_group": DataGroup.IDENTITY,
        "source_id": SourceId.NPPES,
        "raw_value": "LMHC",
        "normalized_value": None,
        "status": AssertionStatus.FOUND,
        "status_detail": None,
        "url_or_identifier": "https://npiregistry.cms.hhs.gov/api/?version=2.1",
        "retrieved_at": RETRIEVED,
        "source_last_update": None,
        "quality_label": QualityLabel.STATED,
        "adapter_version": "nppes-0.1",
        "location_ref": None,
    }
    data.update(overrides)
    return EvidenceAssertion.model_validate(data)


def _bundle(**overrides: Any) -> EvidenceBundle:
    """A one-assertion NPPES bundle for the sample case, with any field replaced."""
    data: dict[str, Any] = {
        **_ids(),
        "source_id": SourceId.NPPES,
        "data_group": DataGroup.IDENTITY,
        "correlation_id": "corr-1",
        "created_at": RETRIEVED,
    }
    data.update(overrides)
    data.setdefault("assertions", (_assertion(case_id=data["case_id"], npi=data["npi"]),))
    return EvidenceBundle.model_validate(data)


def _task() -> SourceTask:
    return SourceTask.model_validate(
        {
            "task_id": "nppes:identity",
            "source_id": SourceId.NPPES,
            "data_group": DataGroup.IDENTITY,
            "fields": ("npi_type", "provider_name", "gender"),
            "trust_weights": {"npi_type": 0.85, "provider_name": 0.30, "gender": 0.30},
            "search_params": {"npi": _ids()["npi"]},
            "origin": TaskOrigin.TRUST_MATRIX,
        }
    )


def _plan(**overrides: Any) -> SearchPlan:
    """A small plan for the sample case over PLAN_FIELDS, with any field replaced."""
    data: dict[str, Any] = {
        **_ids(),
        "case_type": CaseType.TARGETED,
        "plan_version": "planner-0.1",
        "requested_fields": PLAN_FIELDS,
        "tasks": (_task(),),
        "skipped_sources": (),
        "unplanned_fields": (
            UnplannedField(field_name="license_number", reason=UnplannedReason.PENDING_MENTOR),
        ),
    }
    data.update(overrides)
    return SearchPlan.model_validate(data)


def _node_error(**overrides: Any) -> NodeError:
    data: dict[str, Any] = {
        "node": NodeName.COLLECT_EVIDENCE,
        "error_type": "TimeoutError",
        "message": "NPI ...0004 not found",
        "at": NOW,
    }
    data.update(overrides)
    return NodeError.model_validate(data)


def _full_state() -> CaseState:
    """A finished case: plan, one bundle, the sample report, one error and a route."""
    return _state(
        requested_fields=PLAN_FIELDS,
        status=AgentCaseState.HITL_PENDING,
        search_plan=_plan(),
        evidence_bundles=(_bundle(),),
        report=_report(),
        route="needs_review",
        report_saved=True,
        errors=(_node_error(),),
    )


# --- 1-8: starting values ---


def test_01_required_values_only_give_the_starting_state() -> None:
    state = _state()
    assert state.status is AgentCaseState.CREATED
    assert state.requested_fields == tuple(spec.name for spec in all_fields())
    assert len(state.requested_fields) == 29
    assert state.evidence_bundles == ()
    assert state.errors == ()
    assert state.report_saved is False
    assert state.search_plan is None
    assert state.report is None
    assert state.route is None


def test_02_requested_fields_are_kept_in_order() -> None:
    assert _state(requested_fields=("degree", "phone")).requested_fields == ("degree", "phone")


def test_03_unknown_field_is_refused_and_named() -> None:
    with pytest.raises(ValidationError, match="not_a_field"):
        _state(requested_fields=("not_a_field",))


def test_04_repeated_field_is_refused() -> None:
    with pytest.raises(ValidationError, match="repeated"):
        _state(requested_fields=("degree", "degree"))


def test_05_empty_requested_fields_are_refused() -> None:
    with pytest.raises(ValidationError):
        _state(requested_fields=())


@pytest.mark.parametrize("npi", ["12345", "12345678ab"])
def test_06_bad_npi_is_refused(npi: str) -> None:
    with pytest.raises(ValidationError):
        _state(npi=npi)


def test_07_leading_zeros_in_npi_are_kept() -> None:
    assert _state(npi="0000000012").npi == "0000000012"


@pytest.mark.parametrize(
    "overrides",
    [
        {"case_id": ""},
        {"gold_version": ""},
        {"trust_matrix_version": ""},
        {"supplement_version": ""},
        {"extra_key": "x"},
    ],
)
def test_08_empty_ids_or_extra_key_are_refused(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _state(**overrides)


# --- 9-12: frozen state and moves ---


def test_09_state_is_frozen() -> None:
    state = _state()
    with pytest.raises(ValidationError):
        state.status = AgentCaseState.PLANNED


def test_10_allowed_move_returns_new_status() -> None:
    assert move_to(_state(), AgentCaseState.PLANNED) is AgentCaseState.PLANNED


def test_11_illegal_move_raises() -> None:
    state = _state(status=AgentCaseState.RETRIEVING)
    with pytest.raises(InvalidTransition):
        move_to(state, AgentCaseState.CLOSED)


def test_12_no_move_out_of_a_final_state() -> None:
    state = _state(status=AgentCaseState.CLOSED, report=_report(), report_saved=True)
    with pytest.raises(InvalidTransition):
        move_to(state, AgentCaseState.CANCELLED)


# --- 13-16: inside a LangGraph ---


def test_13_bundles_are_added_in_node_order() -> None:
    first, second = _bundle(correlation_id="corr-a"), _bundle(correlation_id="corr-b")

    def node_a(state: CaseState) -> dict[str, Any]:
        return {"evidence_bundles": (first,)}

    def node_b(state: CaseState) -> dict[str, Any]:
        return {"evidence_bundles": (second,)}

    builder = StateGraph(CaseState)
    builder.add_node("a", node_a)
    builder.add_node("b", node_b)
    builder.add_edge(START, "a")
    builder.add_edge("a", "b")
    builder.add_edge("b", END)
    result = builder.compile().invoke(_state())

    assert tuple(result["evidence_bundles"]) == (first, second)


def test_14_illegal_move_in_a_node_keeps_the_checkpoint_readable() -> None:
    def plan(state: CaseState) -> dict[str, Any]:
        return {"status": move_to(state, AgentCaseState.PLANNED)}

    def bad(state: CaseState) -> dict[str, Any]:
        return {"status": move_to(state, AgentCaseState.CLOSED)}

    def last(state: CaseState) -> dict[str, Any]:
        return {}

    builder = StateGraph(CaseState)
    builder.add_node("plan", plan)
    builder.add_node("bad", bad)
    builder.add_node("last", last)
    builder.add_edge(START, "plan")
    builder.add_edge("plan", "bad")
    builder.add_edge("bad", "last")
    builder.add_edge("last", END)
    graph = builder.compile(checkpointer=InMemorySaver())
    config: Any = {"configurable": {"thread_id": "case-14"}}

    with pytest.raises(InvalidTransition):
        graph.invoke(_state(), config)

    snapshot = graph.get_state(config)
    assert snapshot.values["status"] == AgentCaseState.PLANNED
    assert snapshot.next == ("bad",)


def test_15_a_broken_rule_is_caught_before_the_next_node() -> None:
    ran: list[str] = []

    def set_route(state: CaseState) -> dict[str, Any]:
        return {"route": "needs_review"}

    def second(state: CaseState) -> dict[str, Any]:
        ran.append("second")
        return {}

    builder = StateGraph(CaseState)
    builder.add_node("set_route", set_route)
    builder.add_node("second", second)
    builder.add_edge(START, "set_route")
    builder.add_edge("set_route", "second")
    builder.add_edge("second", END)

    with pytest.raises(ValidationError, match="state rule 7f"):
        builder.compile().invoke(_state())
    assert ran == []


def test_16_last_node_output_needs_model_validate() -> None:
    def junk(state: CaseState) -> dict[str, Any]:
        return {"evidence_bundles": (_bundle(case_id="CASE-OTHER"),)}

    builder = StateGraph(CaseState)
    builder.add_node("junk", junk)
    builder.add_edge(START, "junk")
    builder.add_edge("junk", END)
    result = builder.compile().invoke(_state())

    with pytest.raises(ValidationError, match="state rule 7b"):
        CaseState.model_validate(result)


# --- 17-20: NodeError ---


def test_17_full_npi_in_message_is_refused_without_echoing_it() -> None:
    with pytest.raises(ValidationError) as caught:
        _node_error(message="NPI 1000000004 not found")
    assert "1000000004" not in str(caught.value)


def test_18_last_four_digits_are_accepted() -> None:
    assert _node_error(message="NPI ...0004 not found").message == "NPI ...0004 not found"


@pytest.mark.parametrize("overrides", [{"message": "x" * 501}, {"extra_key": "x"}])
def test_19_long_message_or_extra_key_is_refused(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _node_error(**overrides)


def test_20_time_needs_a_zone_and_is_stored_in_utc() -> None:
    with pytest.raises(ValidationError):
        _node_error(at=datetime(2026, 12, 5, 10, 0, 0))
    india = timezone(timedelta(hours=5, minutes=30))
    error = _node_error(at=datetime(2026, 12, 5, 15, 30, 0, tzinfo=india))
    assert error.at == NOW
    assert error.at.utcoffset() == timedelta(0)


# --- 21-27: consistency rules ---


def test_21_plan_must_match_the_case() -> None:
    plan = _plan(supplement_version="another-supplement")
    with pytest.raises(ValidationError, match="state rule 7a"):
        _state(requested_fields=PLAN_FIELDS, search_plan=plan)


def test_22_bundle_must_match_the_case() -> None:
    with pytest.raises(ValidationError, match="state rule 7b"):
        _state(evidence_bundles=(_bundle(case_id="CASE-OTHER"),))


def test_23_report_must_match_the_case() -> None:
    report = _report(trust_matrix_version="another-matrix")
    with pytest.raises(ValidationError, match="state rule 7c"):
        _state(report=report)


def test_24_report_saved_needs_a_report() -> None:
    with pytest.raises(ValidationError, match="state rule 7d"):
        _state(report_saved=True)


@pytest.mark.parametrize("status", [AgentCaseState.HITL_PENDING, AgentCaseState.CLOSED])
def test_25_finished_case_needs_a_saved_report(status: AgentCaseState) -> None:
    with pytest.raises(ValidationError, match="state rule 7e"):
        _state(status=status, report=_report(), report_saved=False)


def test_25_cancelled_case_does_not_need_a_saved_report() -> None:
    assert _state(status=AgentCaseState.CANCELLED).report_saved is False


def test_26_route_only_from_routing_on() -> None:
    with pytest.raises(ValidationError, match="state rule 7f"):
        _state(status=AgentCaseState.VALIDATING, route="needs_review")


def test_27_empty_route_is_refused() -> None:
    with pytest.raises(ValidationError):
        _state(status=AgentCaseState.ROUTING, route="")


# --- 28-30: checkpoint allow-list ---


def _classes_in(module_name: str) -> set[tuple[str, str]]:
    module = importlib.import_module(module_name)
    return {
        (module_name, name)
        for name, obj in inspect.getmembers(module, inspect.isclass)
        if obj.__module__ == module_name
    }


def test_28_allow_list_covers_every_contract_class() -> None:
    allowed = set(CHECKPOINT_ALLOWED_TYPES)
    assert {
        ("common.states", "AgentCaseState"),
        ("common.evidence", "EvidenceBundle"),
        ("common.validation_report", "ValidationReport"),
        ("common.search_plan", "SearchPlan"),
        ("agent_plane.graph.state", "CaseState"),
        ("agent_plane.graph.state", "NodeError"),
    } <= allowed
    for module_name in COMMON_MODULES:
        assert _classes_in(module_name) <= allowed, module_name


def test_29_checkpoint_round_trip_keeps_our_classes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "true")
    serde = JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_ALLOWED_TYPES)
    state = _full_state()

    loaded = serde.loads_typed(serde.dumps_typed(state))

    assert loaded == state
    assert type(loaded) is CaseState
    assert type(loaded.status) is AgentCaseState
    assert type(loaded.evidence_bundles[0]) is EvidenceBundle
    assert type(loaded.report) is ValidationReport


def test_30_without_the_allow_list_our_classes_are_lost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "true")
    serde = JsonPlusSerializer(allowed_msgpack_modules=())
    state = _full_state()

    loaded = serde.loads_typed(serde.dumps_typed(state))

    assert not isinstance(loaded, CaseState)


# --- spec 05 Part A: case score, staged actions, rules 7g and 7h ---


def _score(**overrides: Any) -> CaseScore:
    data: dict[str, Any] = {"score": 0.72, "coverage": 0.6, "band": ScoreBand.MEDIUM}
    data.update(overrides)
    return CaseScore(**data)


def _staged(**overrides: Any) -> StagedAction:
    data: dict[str, Any] = {
        "finding_key": "phone|HPHC|PL-0001",
        "field": "phone",
        "location_key": "PL-0001",
        "kind": StagedActionKind.REVIEW,
        "reason": ReasonCode.VALUE_MISMATCH,
    }
    data.update(overrides)
    return StagedAction(**data)


def test_05a_case_score_before_scoring_is_refused() -> None:
    with pytest.raises(ValidationError, match="state rule 7g"):
        _state(status=AgentCaseState.VALIDATING, case_score=_score())


@pytest.mark.parametrize(
    "status", [AgentCaseState.SCORING, AgentCaseState.ROUTING, AgentCaseState.CANCELLED]
)
def test_05a_case_score_from_scoring_on_is_allowed(status: AgentCaseState) -> None:
    assert _state(status=status, case_score=_score()).case_score == _score()


def test_05a_staged_actions_before_the_end_are_refused() -> None:
    with pytest.raises(ValidationError, match="state rule 7h"):
        _state(status=AgentCaseState.ROUTING, route="needs_review", staged_actions=(_staged(),))


def test_05a_staged_actions_on_a_finished_case_are_allowed() -> None:
    state = _full_state().model_copy(update={"staged_actions": (_staged(),)})

    assert CaseState.model_validate(state.model_dump()).staged_actions == (_staged(),)


@pytest.mark.parametrize(
    "overrides",
    [
        {"score": None, "band": ScoreBand.HIGH},
        {"score": 0.9, "band": None},
        {"score": 1.5, "band": ScoreBand.HIGH},
        {"coverage": -0.1},
        {"coverage": 1.01},
    ],
)
def test_05a_case_score_checks_its_numbers(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _score(**overrides)


def test_05a_case_score_without_a_score_has_no_band() -> None:
    assert _score(score=None, band=None).band is None


def test_05a_staged_action_refuses_unknown_kind_and_extra_keys() -> None:
    with pytest.raises(ValidationError):
        _staged(kind="CALL")
    with pytest.raises(ValidationError):
        _staged(extra="x")


def test_05a_allow_list_has_the_new_classes() -> None:
    names = {
        name for module, name in CHECKPOINT_ALLOWED_TYPES if module == "agent_plane.graph.state"
    }
    assert {"CaseScore", "ScoreBand", "StagedAction", "StagedActionKind"} <= names


def test_05a_checkpoint_round_trip_keeps_score_and_actions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "true")
    serde = JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_ALLOWED_TYPES)
    state = _full_state().model_copy(
        update={"case_score": _score(), "staged_actions": (_staged(),)}
    )

    loaded = serde.loads_typed(serde.dumps_typed(state))

    assert loaded == state
    assert type(loaded.case_score) is CaseScore
    assert type(loaded.case_score.band) is ScoreBand
    assert type(loaded.staged_actions[0]) is StagedAction
    assert type(loaded.staged_actions[0].kind) is StagedActionKind
