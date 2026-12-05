"""Tests for the skeleton steps (spec 02d-2 Part A): the 29-field report from Gold, the 7 steps."""

import json
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from agent_plane.graph.checkpointer import make_serializer
from agent_plane.graph.langgraph_flow import build_case_graph
from agent_plane.graph.skeleton_steps import (
    DATA_GROUP_BY_LEVEL,
    build_skeleton_report,
    make_skeleton_steps,
)
from agent_plane.graph.state import CaseState
from common.aio import run_async
from common.evidence import DataGroup
from common.field_catalog import ComparisonMode, Coverage, FieldLevel, all_fields, get_field
from common.search_plan import CaseType
from common.states import AgentCaseState
from common.validation_report import (
    ComparisonType,
    ReasonCode,
    ValidationEntry,
    ValidationReport,
    ValidationStatus,
)
from data_plane.seed.load_seed import GOLD_FILE, SEED_DIR, load_gold
from data_plane.stores.directory_store import GoldRecord, get_gold_record, gold_fingerprint
from data_plane.stores.report_store import SaveResult, report_id_for

GOLD_MINI = Path(__file__).parents[2] / "data_plane" / "tests" / "fixtures" / "gold_mini"
TWO_LOCATIONS = "1000000101"
NO_ADDRESS = "1000000303"
REPRESENTATION = "HPHC"
PENDING_RATIONALE = "No source rule yet (waiting for the mentor)."
REAL_GOLD = SEED_DIR / GOLD_FILE


# --- helpers ---


def _gold(npi: str = TWO_LOCATIONS) -> GoldRecord:
    return get_gold_record(npi, seed_dir=GOLD_MINI)


def _state(gold: GoldRecord, case_id: str = "case-skeleton") -> CaseState:
    return CaseState(
        case_id=case_id,
        npi=gold.npi,
        case_type=CaseType.TARGETED,
        gold_version=gold.gold_version,
        trust_matrix_version="trust-test-v1",
        supplement_version="supplement-test-v1",
    )


def _report(npi: str = TWO_LOCATIONS) -> ValidationReport:
    gold = _gold(npi)
    return build_skeleton_report(gold, _state(gold), REPRESENTATION)


def _entry(report: ValidationReport, field: str) -> ValidationEntry:
    return next(entry for entry in report.validations if entry.field == field)


def _expected_order() -> list[str]:
    provider = [f.name for f in all_fields() if f.level is FieldLevel.PROVIDER]
    location = [
        f.name
        for f in all_fields()
        if f.level is FieldLevel.LOCATION and f.mode is not ComparisonMode.SET
    ]
    return [*provider, "practice_locations", *location]


class FakeStore:
    """A ReportSaver that remembers every report it was given."""

    def __init__(self) -> None:
        self.saved: list[ValidationReport] = []

    async def save(self, report: ValidationReport) -> SaveResult:
        self.saved.append(report)
        return SaveResult.SAVED


# --- A1-A12: the report ---


def test_a1_a_valid_29_field_report_with_nothing_verified() -> None:
    report = _report()
    assert len(report.validations) == 29
    assert report.total_conflicts == 0
    assert report.report_id == report_id_for("case-skeleton")
    for entry in report.validations:
        assert entry.status is ValidationStatus.CANNOT_BE_VERIFIED
        assert entry.sources == ()
        for row in entry.validation_rows:
            assert row.validation_status is ValidationStatus.CANNOT_BE_VERIFIED


def test_a2_entry_order() -> None:
    assert [entry.field for entry in _report().validations] == _expected_order()


def test_a3_one_row_per_location_with_shared_context() -> None:
    gold = _gold()
    report = _report()
    ids = list(gold.location_ids)
    contexts: list[Any] = []
    for entry in report.validations:
        if get_field(entry.field).level is not FieldLevel.LOCATION:
            continue
        rows = entry.validation_rows
        assert [row.validation_row_id for row in rows] == [f"{entry.field}:{i}" for i in ids]
        assert [row.location_group_id for row in rows] == ids
        assert [row.directory_location_id for row in rows] == ids
        contexts.append(tuple(row.location_context for row in rows))
    assert len(set(contexts)) == 1


def test_a4_pending_fields_have_no_source_rule() -> None:
    report = _report()
    pending = [f.name for f in all_fields() if f.coverage is Coverage.PENDING_MENTOR]
    assert len(pending) == 5
    for name in pending:
        entry = _entry(report, name)
        assert entry.rationale == PENDING_RATIONALE
        for row in entry.validation_rows:
            assert row.reason_code is ReasonCode.NO_SOURCE_RULE


def test_a5_a_gold_value_is_missing_evidence() -> None:
    gold = _gold()
    row = _entry(_report(), "phone").validation_rows[0]
    assert row.validation_row_id == f"phone:{gold.location_ids[0]}"
    assert row.reason_code is ReasonCode.MISSING_EVIDENCE_VALUE
    assert row.comparison_type is ComparisonType.ONLY_IN_GOLD
    assert row.gold_value == gold.values["phone_number"][0]


def test_a6_an_empty_gold_value_is_no_value() -> None:
    assert _gold().values["suffix"] is None
    row = _entry(_report(), "provider_suffix").validation_rows[0]
    assert row.reason_code is ReasonCode.NO_VALUE
    assert row.comparison_type is ComparisonType.MISSING_VALUE
    assert row.gold_value is None


def test_a7_several_columns_become_json_in_catalog_order() -> None:
    row = _entry(_report(), "provider_name").validation_rows[0]
    assert row.gold_value is not None
    assert list(json.loads(row.gold_value)) == ["first_name", "middle_name", "last_name"]


def test_a8_every_row_is_unscored_needs_review() -> None:
    for entry in _report().validations:
        for row in entry.validation_rows:
            assert row.confidence.scored is False
            assert row.confidence.score is None
            assert row.confidence.action == "needs_review"


def test_a9_an_office_without_an_address_shows_its_name_or_id() -> None:
    gold = _gold(NO_ADDRESS)
    rows = _entry(_report(NO_ADDRESS), "phone").validation_rows
    named, unnamed = (row.location_context for row in rows)
    assert named is not None and unnamed is not None
    assert named.display_address == "Example Annex"
    assert unnamed.display_address == f"Location {gold.location_ids[1]}"
    assert unnamed.location_name is None
    assert unnamed.practice_location_id == gold.location_ids[1]


def test_a10_an_office_address_is_formatted_like_the_sample() -> None:
    values = _gold().values
    context = _entry(_report(), "phone").validation_rows[0].location_context
    assert context is not None
    expected = (
        f"{values['provider_address_line_1'][0]}, {values['provider_city'][0]} "
        f"{values['provider_state'][0]} {values['provider_zip'][0]}"
    )
    assert context.display_address == expected


def test_a11_data_groups_follow_the_field_level() -> None:
    assert DATA_GROUP_BY_LEVEL[FieldLevel.PROVIDER] is DataGroup.IDENTITY
    assert DATA_GROUP_BY_LEVEL[FieldLevel.LOCATION] is DataGroup.LOCATION
    for entry in _report().validations:
        level = get_field(entry.field).level
        expected = DataGroup.IDENTITY if level is FieldLevel.PROVIDER else DataGroup.LOCATION
        assert entry.data_group is expected


def test_a12_representation_and_finding_keys() -> None:
    report = _report()
    assert {entry.representation for entry in report.validations} == {REPRESENTATION}
    keys = report.finding_keys()
    assert len(keys) == sum(len(entry.validation_rows) for entry in report.validations)


# --- A13: the 7 steps in the 02b graph ---


def test_a13_the_seven_steps_run_and_save_once() -> None:
    gold = _gold()
    store = FakeStore()
    graph = build_case_graph(make_skeleton_steps(gold, REPRESENTATION, store)).compile(
        checkpointer=InMemorySaver(serde=make_serializer())
    )
    config: Any = {"configurable": {"thread_id": "case-a13"}}

    result = run_async(graph.ainvoke(_state(gold, "case-a13"), config))

    final = CaseState.model_validate(result)
    assert final.status is AgentCaseState.HITL_PENDING
    assert final.route == "needs_review"
    assert final.report_saved is True
    assert store.saved == [final.report]


# --- A14: every real Gold provider ---


@pytest.mark.seed
@pytest.mark.skipif(not REAL_GOLD.is_file(), reason=f"seed CSV absent: {GOLD_FILE}")
def test_a14_every_real_provider_gives_a_valid_report() -> None:
    version = gold_fingerprint(REAL_GOLD)
    rows = load_gold()
    built = 0
    for row in rows:
        gold = GoldRecord(npi=row["npi"], gold_version=version, values=row)
        report = build_skeleton_report(gold, _state(gold), REPRESENTATION)
        assert len(report.validations) == 29
        built += 1
    assert built == len(rows) > 0
