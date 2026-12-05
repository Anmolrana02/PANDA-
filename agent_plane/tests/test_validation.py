"""Tests for the validation step (spec 04-validation Part D).

D1 and D12 use gold_mini, caqh_mini, the real planner and a fake NPPES (as the
spec says). D2-D11 and the extra tests build a small case by hand, so each
situation is exact (plan default 10). Names and values are made up.
"""

import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from agent_plane.evs.adapters.base import EvidenceRequest, SourceAdapter, unavailable_bundle
from agent_plane.evs.adapters.caqh import CaqhAdapter
from agent_plane.graph.checkpointer import make_serializer
from agent_plane.graph.eva.eva_planner import build_search_plan
from agent_plane.graph.run_case_graph import CaseRequest, run_case
from agent_plane.graph.state import CaseState
from agent_plane.graph.validation.validation_agent import build_report, make_validate_step
from agent_plane.tests.fake_adapters import FakeAdapter
from common.aio import run_async
from common.evidence import (
    AssertionStatus,
    DataGroup,
    EvidenceAssertion,
    EvidenceBundle,
    LocationRef,
    QualityLabel,
    SourceId,
)
from common.field_catalog import Coverage, FieldLevel, all_fields, get_field
from common.search_plan import (
    CaseType,
    SearchPlan,
    SourceTask,
    TaskOrigin,
    UnplannedField,
    UnplannedReason,
    task_id_for,
)
from common.states import AgentCaseState
from common.validation_report import (
    ALLOWED_REASONS,
    ComparisonType,
    ReasonCode,
    ValidationEntry,
    ValidationReport,
    ValidationRow,
    ValidationStatus,
)
from data_plane.seed.load_seed import (
    CAQH_FILE,
    GOLD_FILE,
    SEED_DIR,
    SUPPLEMENT_PATH,
    load_active_rules,
    load_gold,
    rule_versions,
)
from data_plane.stores.directory_store import (
    CATALOG_COLUMNS,
    LOCATION_COLUMNS,
    GoldRecord,
    get_gold_record,
)
from data_plane.stores.report_store import CaseOutcome, SaveResult

FIXTURES = Path(__file__).parent / "fixtures"
GOLD_MINI = Path(__file__).parents[2] / "data_plane" / "tests" / "fixtures" / "gold_mini"
CAQH_MINI = FIXTURES / "caqh_mini"
TRUST = FIXTURES / "rules_planner" / "trust.csv"
TWO_LOCATIONS = "1000000101"
REPRESENTATION = "HPHC"

NPI = "1000000004"
CASE = "case-v"
GOLD_VERSION = "gold-sha256-000000000000"
NOW = datetime(2026, 12, 5, tzinfo=UTC)
CAQH, NPPES = SourceId.CAQH, SourceId.NPPES
V, R, T = ValidationStatus, ReasonCode, ComparisonType
FOUND, NO_VALUE, UNAVAILABLE, AMBIGUOUS = (
    AssertionStatus.FOUND,
    AssertionStatus.NO_VALUE,
    AssertionStatus.UNAVAILABLE,
    AssertionStatus.AMBIGUOUS,
)


# --- builders ---


def _gold(provider: Mapping[str, Any] | None = None, *offices: Mapping[str, Any]) -> GoldRecord:
    """A Gold record: provider values, then offices (id, line1, zip, name, phone...)."""
    values: dict[str, Any] = dict.fromkeys(CATALOG_COLUMNS - LOCATION_COLUMNS)
    values.update({column: [] for column in LOCATION_COLUMNS})
    values.update({"npi": NPI, **(provider or {})})
    # Gold needs at least one office; provider-only tests get a plain one.
    for office in offices or (_gold_office("PL-1", "1 Hoppin St", "02903"),):
        full = {"provider_city": "Providence", "provider_state": "RI", **office}
        for column in LOCATION_COLUMNS:
            values[column].append(full.get(column))
    return GoldRecord(npi=NPI, gold_version=GOLD_VERSION, values=values)


def _gold_office(office_id: str, line1: str, zip_code: str, **more: Any) -> dict[str, Any]:
    return {
        "practice_location_id": office_id,
        "provider_address_line_1": line1,
        "provider_zip": zip_code,
        **more,
    }


def _group(field: str) -> DataGroup:
    level = get_field(field).level
    return DataGroup.LOCATION if level is FieldLevel.LOCATION else DataGroup.IDENTITY


def _task(source: SourceId, weights: Mapping[str, float]) -> SourceTask:
    group = _group(next(iter(weights)))
    return SourceTask(
        task_id=task_id_for(source, group),
        source_id=source,
        data_group=group,
        fields=tuple(weights),
        trust_weights=dict(weights),
        search_params={"npi": NPI},
        origin=TaskOrigin.TRUST_MATRIX,
    )


def _plan(
    tasks: Iterable[SourceTask],
    unplanned: Mapping[str, UnplannedReason] | None = None,
    requested: tuple[str, ...] | None = None,
) -> SearchPlan:
    """A plan: the tasks; every other requested field unplanned (NO_TRUST_ROWS unless given)."""
    tasks = tuple(tasks)
    requested = requested or tuple(f.name for f in all_fields())
    tasked = {name for task in tasks for name in task.fields}
    reasons = dict(unplanned or {})
    entries = []
    for name in requested:
        if name in tasked:
            continue
        if get_field(name).coverage is Coverage.PENDING_MENTOR:
            reason = UnplannedReason.PENDING_MENTOR
        else:
            reason = reasons.get(name, UnplannedReason.NO_TRUST_ROWS)
        entries.append(UnplannedField(field_name=name, reason=reason))
    return SearchPlan(
        case_id=CASE,
        npi=NPI,
        case_type=CaseType.TARGETED,
        gold_version=GOLD_VERSION,
        trust_matrix_version="client-test-v1",
        supplement_version="panda-test-v1",
        plan_version="planner-v1",
        requested_fields=requested,
        tasks=tasks,
        unplanned_fields=tuple(entries),
    )


def _a(
    source: SourceId,
    field: str,
    raw: str | None,
    status: AssertionStatus = FOUND,
    office: LocationRef | None = None,
    detail: str | None = None,
) -> EvidenceAssertion:
    return EvidenceAssertion(
        case_id=CASE,
        npi=NPI,
        field_name=field,
        data_group=_group(field),
        source_id=source,
        raw_value=raw,
        status=status,
        status_detail=detail,
        url_or_identifier=f"{source.value}:test",
        retrieved_at=NOW,
        quality_label=QualityLabel.STATED,
        adapter_version="test-v1",
        location_ref=office,
    )


def _bundles(assertions: Iterable[EvidenceAssertion]) -> tuple[EvidenceBundle, ...]:
    grouped: dict[tuple[SourceId, DataGroup], list[EvidenceAssertion]] = {}
    for item in assertions:
        grouped.setdefault((item.source_id, item.data_group), []).append(item)
    return tuple(
        EvidenceBundle(
            case_id=CASE,
            npi=NPI,
            source_id=source,
            data_group=group,
            gold_version=GOLD_VERSION,
            trust_matrix_version="client-test-v1",
            supplement_version="panda-test-v1",
            correlation_id=f"{CASE}:{task_id_for(source, group)}",
            created_at=NOW,
            assertions=tuple(items),
        )
        for (source, group), items in grouped.items()
    )


def _state(
    plan: SearchPlan,
    assertions: Iterable[EvidenceAssertion] = (),
    status: AgentCaseState = AgentCaseState.RETRIEVING,
) -> CaseState:
    return CaseState(
        case_id=CASE,
        npi=NPI,
        case_type=CaseType.TARGETED,
        requested_fields=plan.requested_fields,
        gold_version=GOLD_VERSION,
        trust_matrix_version="client-test-v1",
        supplement_version="panda-test-v1",
        status=status,
        search_plan=plan,
        evidence_bundles=_bundles(assertions),
    )


def _ref(office_id: str, line1: str, zip_code: str, name: str | None = None) -> LocationRef:
    return LocationRef(
        display_address=f"{line1}, Providence RI {zip_code}",
        location_name=name,
        practice_location_id=office_id,
    )


def _address(line1: str, zip_code: str) -> str:
    return json.dumps(
        {
            "provider_address_line_1": line1,
            "provider_address_line_2": None,
            "provider_city": "Providence",
            "provider_state": "RI",
            "provider_zip": zip_code,
        }
    )


def _office(
    source: SourceId, office_id: str, line1: str, zip_code: str, **fields: str | None
) -> list[EvidenceAssertion]:
    """One source office: practice_locations, practice_address, then the given fields."""
    ref = _ref(office_id, line1, zip_code)
    raw = _address(line1, zip_code)
    items = [
        _a(source, "practice_locations", raw, office=ref),
        _a(source, "practice_address", raw, office=ref),
    ]
    for field, value in fields.items():
        status = FOUND if value is not None else NO_VALUE
        items.append(_a(source, field, value, status, office=ref))
    return items


LOCATION_WEIGHTS = {"practice_locations": 0.85, "practice_address": 0.85, "phone": 0.85}


def _report(gold: GoldRecord, state: CaseState) -> ValidationReport:
    return build_report(state, gold, REPRESENTATION)


def _entry(report: ValidationReport, field: str) -> ValidationEntry:
    return next(e for e in report.validations if e.field == field)


def _only_row(report: ValidationReport, field: str) -> ValidationRow:
    (row,) = _entry(report, field).validation_rows
    return row


def _row_at(report: ValidationReport, field: str, group: str) -> ValidationRow:
    return next(r for r in _entry(report, field).validation_rows if r.location_group_id == group)


def _name(first: str, middle: str | None, last: str) -> str:
    return json.dumps({"first_name": first, "middle_name": middle, "last_name": last})


NAME_GOLD = {"first_name": "JANE", "middle_name": None, "last_name": "ROE"}


# --- D1: a full case from the mini fixtures ---


def _mini_case() -> tuple[GoldRecord, CaseState]:
    gold = get_gold_record(TWO_LOCATIONS, seed_dir=GOLD_MINI)
    versions = rule_versions(TRUST, SUPPLEMENT_PATH)
    state = CaseState(
        case_id="case-d1",
        npi=TWO_LOCATIONS,
        case_type=CaseType.TARGETED,
        gold_version=gold.gold_version,
        trust_matrix_version=versions["trust_matrix_version"],
        supplement_version=versions["supplement_version"],
        status=AgentCaseState.RETRIEVING,
    )
    plan = build_search_plan(
        state, load_active_rules(TRUST, SUPPLEMENT_PATH), frozenset({CAQH, NPPES}), gold
    )
    adapters: dict[SourceId, SourceAdapter] = {
        CAQH: CaqhAdapter(CAQH_MINI),
        NPPES: FakeAdapter(NPPES),
    }
    bundles = []
    for task in plan.tasks:
        request = EvidenceRequest(
            case_id=state.case_id,
            npi=state.npi,
            gold_version=state.gold_version,
            trust_matrix_version=state.trust_matrix_version,
            supplement_version=state.supplement_version,
            correlation_id=f"case-d1:{task.task_id}",
            task=task,
        )
        bundles.append(run_async(adapters[task.source_id].fetch(request)))
    return gold, state.model_copy(update={"search_plan": plan, "evidence_bundles": tuple(bundles)})


def test_d1_full_case_gives_a_valid_report_with_29_entries() -> None:
    gold, state = _mini_case()

    report = build_report(state, gold, REPRESENTATION)

    assert len(report.validations) == 29
    assert {e.representation for e in report.validations} == {REPRESENTATION}
    for entry in report.validations:
        for row in entry.validation_rows:
            assert row.reason_code in ALLOWED_REASONS[row.validation_status]
            assert row.confidence.scored is False
            assert row.confidence.action == "needs_review"
    # Real evidence was used: CAQH's degree (MD) confirms Gold's.
    assert _only_row(report, "degree").validation_status is V.CONFIRMED
    assert ValidationReport.model_validate(report.model_dump()) == report


# --- D2-D11: hand-built cases ---


def test_d2_provider_field_confirmed_by_caqh() -> None:
    gold = _gold({"degree": "MD"})
    plan = _plan([_task(CAQH, {"degree": 0.85})])

    report = _report(gold, _state(plan, [_a(CAQH, "degree", "M.D.")]))

    row = _only_row(report, "degree")
    assert (row.validation_status, row.reason_code, row.comparison_type) == (
        V.CONFIRMED,
        R.VALUE_MATCH,
        T.MATCHED,
    )
    assert row.gold_value == "MD"
    assert row.evidence_value == "M.D."
    assert row.recommended_value is None
    assert row.evidence_sources == (CAQH,)
    (summary,) = _entry(report, "degree").sources
    assert (summary.source_id, summary.value, summary.matches_directory) == (CAQH, "M.D.", True)
    assert _entry(report, "degree").status is V.CONFIRMED


def test_d3_best_rank_wins_and_the_other_source_is_listed() -> None:
    gold = _gold(NAME_GOLD)
    plan = _plan([_task(NPPES, {"provider_name": 0.30}), _task(CAQH, {"provider_name": 0.85})])
    assertions = [
        _a(NPPES, "provider_name", _name("Joan", None, "Roe")),
        _a(CAQH, "provider_name", _name("Jane", None, "Roe")),
    ]

    report = _report(gold, _state(plan, assertions))

    row = _only_row(report, "provider_name")
    assert row.validation_status is V.CONFIRMED
    assert row.evidence_value == _name("Jane", None, "Roe")
    assert row.evidence_sources == (CAQH, NPPES)
    entry = _entry(report, "provider_name")
    assert [(s.source_id, s.matches_directory) for s in entry.sources] == [
        (CAQH, True),
        (NPPES, False),
    ]
    assert entry.rationale == "CAQH (rank 1) matches the directory."


def test_d4_gold_missing_middle_name_is_missing_directory_value() -> None:
    gold = _gold(NAME_GOLD)
    plan = _plan([_task(CAQH, {"provider_name": 0.85})])
    caqh = _name("Jane", "Ryan", "Roe")

    report = _report(gold, _state(plan, [_a(CAQH, "provider_name", caqh)]))

    row = _only_row(report, "provider_name")
    assert (row.validation_status, row.reason_code, row.comparison_type) == (
        V.DISCREPANCY,
        R.MISSING_DIRECTORY_VALUE,
        T.VALUE_MISMATCH,
    )
    assert row.recommended_value == caqh
    assert _entry(report, "provider_name").sources[0].matches_directory is False


def test_d5_licence_against_degree_is_not_comparable() -> None:
    gold = _gold({"degree": "LICSW"})
    plan = _plan([_task(CAQH, {"degree": 0.85})])

    report = _report(gold, _state(plan, [_a(CAQH, "degree", "MSW")]))

    row = _only_row(report, "degree")
    assert (row.validation_status, row.reason_code, row.comparison_type) == (
        V.CANNOT_BE_VERIFIED,
        R.NOT_COMPARABLE,
        T.VALUE_MISMATCH,
    )
    assert row.recommended_value is None
    assert row.evidence_value is None
    assert _entry(report, "degree").sources[0].matches_directory is None


def _two_offices() -> GoldRecord:
    return _gold(
        None,
        _gold_office("PL-1", "1 Hoppin St", "02903", phone_number="4014321000"),
        _gold_office("PL-2", "9 Oak St", "02904", phone_number="4015550000"),
    )


def test_d6_gold_office_nobody_reports() -> None:
    plan = _plan([_task(CAQH, LOCATION_WEIGHTS)])
    caqh = _office(CAQH, "C-1", "1 Hoppin St", "02903", phone="(401) 432-1000")

    report = _report(_two_offices(), _state(plan, caqh))

    for field in ("phone", "practice_locations"):
        row = _row_at(report, field, "PL-2")
        assert (row.validation_status, row.reason_code, row.comparison_type) == (
            V.CANNOT_BE_VERIFIED,
            R.NOT_REPORTED_FOR_LOCATION,
            T.ONLY_IN_GOLD,
        )
    assert _row_at(report, "phone", "PL-1").validation_status is V.CONFIRMED
    assert _row_at(report, "practice_locations", "PL-1").validation_status is V.CONFIRMED


def test_d7_caqh_only_office_is_a_reported_only_group() -> None:
    gold = _gold(None, _gold_office("PL-1", "1 Hoppin St", "02903", phone_number="4014321000"))
    plan = _plan([_task(CAQH, LOCATION_WEIGHTS)])
    caqh = [
        *_office(CAQH, "C-1", "1 Hoppin St", "02903", phone="4014321000"),
        *_office(CAQH, "C-9", "22 Elm Street", "01103", phone="4135550199"),
    ]

    report = _report(gold, _state(plan, caqh))

    new = "addr:22 ELM ST|01103"
    groups = [r.location_group_id for r in _entry(report, "practice_locations").validation_rows]
    assert groups == ["PL-1", new]
    locations = _row_at(report, "practice_locations", new)
    assert (locations.validation_status, locations.reason_code, locations.comparison_type) == (
        V.DISCREPANCY,
        R.NEW_EVIDENCE_VALUE,
        T.ONLY_IN_EVIDENCE,
    )
    assert locations.recommended_value == "22 Elm Street, Providence RI 01103"
    assert locations.gold_value is None
    assert locations.directory_location_id is None
    phone = _row_at(report, "phone", new)
    assert (phone.validation_status, phone.reason_code) == (V.DISCREPANCY, R.NEW_EVIDENCE_VALUE)
    assert phone.recommended_value == "4135550199"
    assert [(ref.source_id, ref.source_location_id) for ref in phone.evidence_location_refs] == [
        (CAQH, "C-9")
    ]


def test_d8_ambiguous_office_languages_is_ambiguous_match() -> None:
    gold = _gold(None, _gold_office("PL-1", "1 Hoppin St", "02903", office_languages="English"))
    plan = _plan([_task(CAQH, {**LOCATION_WEIGHTS, "office_languages": 0.85})])
    ref = _ref("C-1", "1 Hoppin St", "02903")
    caqh = [
        *_office(CAQH, "C-1", "1 Hoppin St", "02903"),
        _a(CAQH, "office_languages", None, AMBIGUOUS, office=ref, detail="not per office"),
    ]

    report = _report(gold, _state(plan, caqh))

    row = _row_at(report, "office_languages", "PL-1")
    assert (row.validation_status, row.reason_code, row.comparison_type) == (
        V.CANNOT_BE_VERIFIED,
        R.AMBIGUOUS_MATCH,
        T.ONLY_IN_GOLD,
    )
    assert row.recommended_value is None


def test_d9_role_without_a_usable_value_cannot_be_verified() -> None:
    gold = _gold({"role": ["PCP"]})
    plan = _plan([_task(CAQH, {"role": 0.85})])
    assertion = _a(CAQH, "role", None, UNAVAILABLE, detail="CAQH has no column for this field")

    report = _report(gold, _state(plan, [assertion]))

    row = _only_row(report, "role")
    assert (row.validation_status, row.reason_code, row.comparison_type) == (
        V.CANNOT_BE_VERIFIED,
        R.MISSING_EVIDENCE_VALUE,
        T.ONLY_IN_GOLD,
    )
    assert row.recommended_value is None
    assert row.evidence_sources == ()


def test_d10_unplanned_field_names_the_plan_reason() -> None:
    gold = _gold(None, _gold_office("PL-1", "1 Hoppin St", "02903", org_name="River Health"))
    plan = _plan(
        [_task(CAQH, LOCATION_WEIGHTS)],
        {"practice_organization": UnplannedReason.NO_ALLOWED_SOURCE},
    )

    report = _report(gold, _state(plan, _office(CAQH, "C-1", "1 Hoppin St", "02903")))

    entry = _entry(report, "practice_organization")
    assert entry.sources == ()
    assert "NO_ALLOWED_SOURCE" in entry.rationale
    row = _row_at(report, "practice_organization", "PL-1")
    assert (row.validation_status, row.reason_code) == (
        V.CANNOT_BE_VERIFIED,
        R.MISSING_EVIDENCE_VALUE,
    )


def test_d11_entry_status_is_the_worst_row_status() -> None:
    plan = _plan([_task(CAQH, LOCATION_WEIGHTS)])
    caqh = _office(CAQH, "C-1", "1 Hoppin St", "02903", phone="4014321000")

    report = _report(_two_offices(), _state(plan, caqh))

    statuses = [r.validation_status for r in _entry(report, "phone").validation_rows]
    assert statuses == [V.CONFIRMED, V.CANNOT_BE_VERIFIED]
    assert _entry(report, "phone").status is V.CANNOT_BE_VERIFIED


def test_d11_discrepancy_beats_cannot_be_verified() -> None:
    plan = _plan([_task(CAQH, LOCATION_WEIGHTS)])
    caqh = _office(CAQH, "C-1", "1 Hoppin St", "02903", phone="4019999999")

    report = _report(_two_offices(), _state(plan, caqh))

    assert _entry(report, "phone").status is V.DISCREPANCY
    assert report.total_conflicts >= 1


# --- D12: run_case end to end ---


class _Store:
    def __init__(self) -> None:
        self.reports: dict[str, ValidationReport] = {}
        self.staged: dict[str, tuple[dict[str, Any], ...]] = {}

    async def save(
        self, report: ValidationReport, outcome: CaseOutcome | None = None
    ) -> SaveResult:
        self.reports[report.report_id] = report
        return SaveResult.SAVED

    async def save_staged_actions(self, case_id: str, actions: Sequence[Mapping[str, Any]]) -> None:
        self.staged[case_id] = tuple(dict(a) for a in actions)


def test_d12_run_case_saves_real_findings() -> None:
    store = _Store()
    final = run_async(
        run_case(
            CaseRequest(npi=TWO_LOCATIONS, case_id=f"case-{uuid4().hex[:12]}"),
            saver=InMemorySaver(serde=make_serializer()),
            store=store,
            representation=REPRESENTATION,
            enabled_sources=frozenset({CAQH, NPPES}),
            adapters={CAQH: CaqhAdapter(CAQH_MINI), NPPES: FakeAdapter(NPPES)},
            seed_dir=GOLD_MINI,
            trust_path=TRUST,
            supplement_path=SUPPLEMENT_PATH,
        )
    )

    assert final.status is AgentCaseState.HITL_PENDING
    (saved,) = store.reports.values()
    assert saved == final.report
    degree = _only_row(saved, "degree")
    assert degree.validation_status is V.CONFIRMED
    assert _entry(saved, "degree").sources[0].source_id is CAQH


# --- D13: every real provider ---


@pytest.mark.seed
@pytest.mark.skipif(
    not ((SEED_DIR / CAQH_FILE).is_file() and (SEED_DIR / GOLD_FILE).is_file()),
    reason="seed CSVs absent",
)
def test_d13_every_real_provider_gives_a_valid_report() -> None:
    rules = load_active_rules()
    versions = rule_versions()
    caqh = CaqhAdapter(SEED_DIR)
    counts: Counter[tuple[str, str, str]] = Counter()
    for row in load_gold():
        gold = GoldRecord(npi=row["npi"], gold_version=GOLD_VERSION, values=row)
        state = CaseState(
            case_id="case-d13",
            npi=row["npi"],
            case_type=CaseType.TARGETED,
            gold_version=GOLD_VERSION,
            trust_matrix_version=versions["trust_matrix_version"],
            supplement_version=versions["supplement_version"],
            status=AgentCaseState.RETRIEVING,
        )
        plan = build_search_plan(state, rules, frozenset({CAQH, NPPES}), gold)
        bundles = []
        for task in plan.tasks:
            request = EvidenceRequest(
                case_id=state.case_id,
                npi=state.npi,
                gold_version=state.gold_version,
                trust_matrix_version=state.trust_matrix_version,
                supplement_version=state.supplement_version,
                correlation_id=f"case-d13:{task.task_id}",
                task=task,
            )
            if task.source_id is NPPES:
                bundles.append(unavailable_bundle(request, NPPES, "fake-v1", "NPPES faked"))
            else:
                bundles.append(run_async(caqh.fetch(request)))
        full = state.model_copy(update={"search_plan": plan, "evidence_bundles": tuple(bundles)})
        report = build_report(full, gold, REPRESENTATION)
        assert len(report.validations) == 29
        for entry in report.validations:
            for item in entry.validation_rows:
                counts[(entry.field, item.validation_status.value, item.reason_code.value)] += 1
    for (field, status, reason), count in sorted(counts.items()):
        print(f"{field:26} {status:20} {reason:26} {count}")
    assert any(status == "CONFIRMED" for _, status, _ in counts)
    assert any(status == "DISCREPANCY" for _, status, _ in counts)


# --- the plan's defaults ---


def test_rank_tie_keeps_plan_task_order() -> None:
    gold = _gold({"degree": "MD"})
    plan = _plan([_task(NPPES, {"degree": 0.5}), _task(CAQH, {"degree": 0.5})])
    assertions = [_a(CAQH, "degree", "MD"), _a(NPPES, "degree", "MD")]

    report = _report(gold, _state(plan, assertions))

    assert _only_row(report, "degree").evidence_sources == (NPPES, CAQH)
    assert _entry(report, "degree").rationale == "NPPES (rank 1) matches the directory."


def test_not_comparable_is_passed_over_for_a_lower_rank_that_compares() -> None:
    gold = _gold({"degree": "LICSW"})
    plan = _plan([_task(CAQH, {"degree": 0.85}), _task(NPPES, {"degree": 0.30})])
    assertions = [_a(CAQH, "degree", "MSW"), _a(NPPES, "degree", "LICSW")]

    report = _report(gold, _state(plan, assertions))

    row = _only_row(report, "degree")
    assert (row.validation_status, row.evidence_value) == (V.CONFIRMED, "LICSW")
    assert row.evidence_sources == (CAQH, NPPES)
    assert _entry(report, "degree").rationale == "NPPES (rank 2) matches the directory."


def test_values_that_mean_nothing_count_as_no_value() -> None:
    gold = _gold(
        None,
        _gold_office("PL-1", "1 Hoppin St", "02903", weekend_hours="0000;0000;0000;0000"),
        _gold_office("PL-2", "9 Oak St", "02904", weekend_hours="0900;1300;0000;0000"),
    )
    plan = _plan([_task(CAQH, {**LOCATION_WEIGHTS, "weekend_hours": 0.85})])
    nothing = "Sat: None-None, Sun: None-None"
    caqh = [
        *_office(CAQH, "C-1", "1 Hoppin St", "02903", weekend_hours=nothing),
        *_office(CAQH, "C-2", "9 Oak St", "02904", weekend_hours=nothing),
    ]

    report = _report(gold, _state(plan, caqh))

    first = _row_at(report, "weekend_hours", "PL-1")
    assert (first.validation_status, first.reason_code, first.comparison_type) == (
        V.CANNOT_BE_VERIFIED,
        R.NO_VALUE,
        T.MISSING_VALUE,
    )
    second = _row_at(report, "weekend_hours", "PL-2")
    assert (second.reason_code, second.comparison_type) == (
        R.MISSING_EVIDENCE_VALUE,
        T.ONLY_IN_GOLD,
    )


def test_gold_json_of_nulls_counts_as_no_gold_value() -> None:
    gold = _gold({"role": [None, None]})
    plan = _plan([_task(CAQH, {"role": 0.85})])

    report = _report(gold, _state(plan, [_a(CAQH, "role", "Specialist")]))

    row = _only_row(report, "role")
    assert (row.validation_status, row.reason_code) == (V.DISCREPANCY, R.MISSING_DIRECTORY_VALUE)
    assert row.recommended_value == "Specialist"


def test_one_sources_offices_disagreeing_in_one_group_is_a_discrepancy() -> None:
    gold = _gold(None, _gold_office("PL-1", "1 Hoppin St", "02903", phone_number="4014321000"))
    plan = _plan([_task(CAQH, LOCATION_WEIGHTS)])
    caqh = [
        *_office(CAQH, "C-1", "1 Hoppin St", "02903", phone="4014321000"),
        *_office(CAQH, "C-2", "1 Hoppin Street", "02903", phone="4019999999"),
    ]

    report = _report(gold, _state(plan, caqh))

    row = _row_at(report, "phone", "PL-1")
    assert (row.validation_status, row.reason_code) == (V.DISCREPANCY, R.VALUE_MISMATCH)
    assert row.recommended_value == "4019999999"
    assert [ref.source_location_id for ref in row.evidence_location_refs] == ["C-1", "C-2"]


def test_sources_list_no_value_and_unavailable_with_their_detail() -> None:
    gold = _gold({"degree": "MD", "gender": "female"})
    plan = _plan([_task(CAQH, {"degree": 0.85, "gender": 0.85})])
    assertions = [
        _a(CAQH, "degree", None, NO_VALUE),
        _a(CAQH, "gender", None, UNAVAILABLE, detail="CAQH: source file not found"),
    ]

    report = _report(gold, _state(plan, assertions))

    degree = _entry(report, "degree")
    assert [(s.source_id, s.value, s.matches_directory) for s in degree.sources] == [
        (CAQH, None, None)
    ]
    assert _entry(report, "gender").sources[0].status_detail == "CAQH: source file not found"
    assert _only_row(report, "degree").reason_code is R.MISSING_EVIDENCE_VALUE


def test_reported_only_group_in_a_field_nobody_filled() -> None:
    gold = _gold(None, _gold_office("PL-1", "1 Hoppin St", "02903"))
    plan = _plan([_task(CAQH, {**LOCATION_WEIGHTS, "website": 0.85})])
    caqh = _office(CAQH, "C-9", "22 Elm St", "01103", website=None)

    report = _report(gold, _state(plan, caqh))

    for field in ("website", "location_name"):  # planned with no value, and unplanned
        row = _row_at(report, field, "addr:22 ELM ST|01103")
        assert (row.validation_status, row.reason_code, row.comparison_type) == (
            V.CANNOT_BE_VERIFIED,
            R.NO_VALUE,
            T.MISSING_VALUE,
        )
        assert row.directory_location_id is None


def test_ambiguous_gold_group_in_practice_locations() -> None:
    gold = _gold(
        None,
        _gold_office("PL-1", "593 Eddy St", "02903", location_name="Brown Health"),
        _gold_office("PL-2", "593 Eddy St", "02903", location_name="Lifespan"),
    )
    plan = _plan([_task(CAQH, LOCATION_WEIGHTS)])

    report = _report(gold, _state(plan, _office(CAQH, "C-1", "593 Eddy St", "02903")))

    for group in ("PL-1", "PL-2"):
        row = _row_at(report, "practice_locations", group)
        assert (row.validation_status, row.reason_code) == (
            V.CANNOT_BE_VERIFIED,
            R.AMBIGUOUS_MATCH,
        )


def test_field_not_requested_is_not_checked() -> None:
    gold = _gold({"degree": "MD", "gender": "female"})
    plan = _plan([_task(CAQH, {"degree": 0.85})], requested=("degree",))

    report = _report(gold, _state(plan, [_a(CAQH, "degree", "MD")]))

    assert len(report.validations) == 29
    entry = _entry(report, "gender")
    assert entry.sources == ()
    assert "not requested" in entry.rationale
    assert _only_row(report, "gender").reason_code is R.MISSING_EVIDENCE_VALUE


def test_pending_mentor_fields_keep_no_source_rule() -> None:
    report = _report(_gold({"degree": "MD"}), _state(_plan([_task(CAQH, {"degree": 0.85})])))

    row = _only_row(report, "license_number")
    assert (row.validation_status, row.reason_code) == (V.CANNOT_BE_VERIFIED, R.NO_SOURCE_RULE)


def test_rationales_hold_no_gold_or_evidence_value() -> None:
    gold = _gold(
        {**NAME_GOLD, "degree": "LICSW"},
        _gold_office("PL-1", "1 Hoppin St", "02903", phone_number="4014321000"),
    )
    plan = _plan(
        [
            _task(CAQH, {"provider_name": 0.85, "degree": 0.85}),
            _task(CAQH, LOCATION_WEIGHTS),
        ]
    )
    assertions = [
        _a(CAQH, "provider_name", _name("Jane", "Ryan", "Roe")),
        _a(CAQH, "degree", "MSW"),
        *_office(CAQH, "C-1", "1 Hoppin St", "02903", phone="4019999999"),
        *_office(CAQH, "C-9", "22 Elm St", "01103", phone="4135550199"),
    ]

    report = _report(gold, _state(plan, assertions))

    secrets = ["JANE", "Jane", "Ryan", "ROE", "LICSW", "MSW", "Hoppin", "Elm", "401", "413"]
    for entry in report.validations:
        assert entry.rationale
        assert not [word for word in secrets if word in entry.rationale], entry.rationale


def test_location_rationale_counts_rows_by_status() -> None:
    plan = _plan([_task(CAQH, LOCATION_WEIGHTS)])
    caqh = _office(CAQH, "C-1", "1 Hoppin St", "02903", phone="4014321000")

    report = _report(_two_offices(), _state(plan, caqh))

    assert _entry(report, "phone").rationale == "2 offices: 1 CONFIRMED, 1 CANNOT_BE_VERIFIED."


def test_validate_step_moves_to_validating_with_the_report() -> None:
    gold = _gold({"degree": "MD"})
    state = _state(_plan([_task(CAQH, {"degree": 0.85})]), [_a(CAQH, "degree", "MD")])

    step = make_validate_step(gold, REPRESENTATION)

    async def _call() -> dict[str, Any]:
        return await step(state)

    update = run_async(_call())

    assert update["status"] is AgentCaseState.VALIDATING
    assert isinstance(update["report"], ValidationReport)


def test_validate_needs_a_search_plan() -> None:
    gold = _gold({"degree": "MD"})
    state = CaseState(
        case_id=CASE,
        npi=NPI,
        case_type=CaseType.TARGETED,
        gold_version=GOLD_VERSION,
        trust_matrix_version="client-test-v1",
        supplement_version="panda-test-v1",
    )
    with pytest.raises(ValueError, match="search plan"):
        build_report(state, gold, REPRESENTATION)
