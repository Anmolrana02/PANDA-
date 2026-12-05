"""Tests for office matching (spec 04-validation Part C).

Gold records and CAQH-shaped assertions are made up; C7 alone reads the real seed files.
"""

import json
from collections import Counter
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from agent_plane.evs.adapters.base import EvidenceRequest
from agent_plane.evs.adapters.caqh import CaqhAdapter
from agent_plane.graph.eva.eva_planner import build_search_plan
from agent_plane.graph.state import CaseState
from agent_plane.graph.validation.office_audit import (
    OfficeMap,
    OfficeStatus,
    match_offices,
)
from common.aio import run_async
from common.evidence import (
    AssertionStatus,
    DataGroup,
    EvidenceAssertion,
    LocationRef,
    QualityLabel,
    SourceId,
)
from common.field_catalog import FieldLevel, all_fields
from common.search_plan import CaseType
from data_plane.seed.load_seed import (
    CAQH_FILE,
    GOLD_FILE,
    SEED_DIR,
    load_active_rules,
    load_gold,
    rule_versions,
)
from data_plane.stores.directory_store import CATALOG_COLUMNS, LOCATION_COLUMNS, GoldRecord

NPI = "1000000004"
S = OfficeStatus
CAQH, NPPES = SourceId.CAQH, SourceId.NPPES
NOW = datetime(2026, 12, 5, tzinfo=UTC)


def _gold(*offices: dict[str, Any]) -> GoldRecord:
    """A Gold record with the given offices (id, line1, zip, name; city Providence, RI)."""
    values: dict[str, Any] = dict.fromkeys(CATALOG_COLUMNS - LOCATION_COLUMNS)
    values.update({column: [] for column in LOCATION_COLUMNS})
    values["npi"] = NPI
    for office in offices:
        full = {
            "provider_address_line_2": None,
            "provider_city": "Providence",
            "provider_state": "RI",
            "location_name": None,
            **office,
        }
        for column in LOCATION_COLUMNS:
            values[column].append(full.get(column))
    return GoldRecord(npi=NPI, gold_version="gold-sha256-000000000000", values=values)


def _gold_office(
    office_id: str, line1: str | None, zip_code: str | None, name: str | None = None
) -> dict[str, Any]:
    return {
        "practice_location_id": office_id,
        "provider_address_line_1": line1,
        "provider_zip": zip_code,
        "location_name": name,
    }


def _assertion(
    field: str,
    raw: str | None,
    location: LocationRef | None,
    source: SourceId = CAQH,
    status: AssertionStatus = AssertionStatus.FOUND,
) -> EvidenceAssertion:
    return EvidenceAssertion(
        case_id="case-c",
        npi=NPI,
        field_name=field,
        data_group=DataGroup.LOCATION,
        source_id=source,
        raw_value=raw,
        status=status,
        url_or_identifier=f"{source.value}:test",
        retrieved_at=NOW,
        quality_label=QualityLabel.STATED,
        adapter_version="test-v1",
        location_ref=location,
    )


def _ref(office_id: str | None, display: str, name: str | None = None) -> LocationRef:
    return LocationRef(display_address=display, location_name=name, practice_location_id=office_id)


def _office(
    office_id: str | None,
    line1: str | None,
    zip_code: str | None,
    name: str | None = None,
    source: SourceId = CAQH,
) -> list[EvidenceAssertion]:
    """One source office: its practice_address assertion and a phone assertion."""
    display = f"{line1 or ''}, Providence RI {zip_code or ''}".strip(", ")
    ref = _ref(office_id, display or "somewhere", name)
    address = None
    if line1 is not None or zip_code is not None:
        address = json.dumps(
            {
                "provider_address_line_1": line1,
                "provider_address_line_2": None,
                "provider_city": "Providence",
                "provider_state": "RI",
                "provider_zip": zip_code,
            }
        )
    status = AssertionStatus.FOUND if address else AssertionStatus.NO_VALUE
    return [
        _assertion("practice_address", address, ref, source, status),
        _assertion("phone", "4014321000", ref, source),
    ]


def _statuses(result: OfficeMap) -> dict[str, OfficeStatus]:
    return {group.group_id: group.status for group in result.groups}


# --- C1-C6: the spec's table ---


def test_c1_same_street_and_zip_matched() -> None:
    gold = _gold(_gold_office("PL-1", "1 HOPPIN ST STE 204", "02903"))

    result = match_offices(gold, _office("CAQH-1", "1 Hoppin St Ste 204", "029034141"))

    assert _statuses(result) == {"PL-1": S.MATCHED}
    assert result.group_of(CAQH, "CAQH-1") == "PL-1"


def _two_at_one_address() -> GoldRecord:
    return _gold(
        _gold_office("PL-1", "593 Eddy St", "02903", "Brown Health"),
        _gold_office("PL-2", "593 Eddy Street", "02903", "Lifespan"),
    )


def test_c2_several_candidates_and_no_equal_name_is_ambiguous() -> None:
    result = match_offices(
        _two_at_one_address(),
        _office("CAQH-1", "593 Eddy St", "02903", "Brown Health Medical Group"),
    )

    assert _statuses(result) == {"PL-1": S.AMBIGUOUS, "PL-2": S.AMBIGUOUS}
    assert result.group_of(CAQH, "CAQH-1") is None
    (assignment,) = result.assignments
    assert assignment.candidates == ("PL-1", "PL-2")


def test_c3_equal_name_breaks_the_tie() -> None:
    result = match_offices(
        _two_at_one_address(), _office("CAQH-1", "593 Eddy St", "02903", "Brown Health, Inc.")
    )

    assert _statuses(result) == {"PL-1": S.MATCHED, "PL-2": S.NOT_REPORTED}
    assert result.group_of(CAQH, "CAQH-1") == "PL-1"


def test_c4_new_street_is_reported_only_after_gold_groups() -> None:
    gold = _gold(_gold_office("PL-1", "1 Hoppin St", "02903"))

    result = match_offices(gold, _office("CAQH-9", "22 Elm Street Suite 3", "011034141", "Elm"))

    assert [g.group_id for g in result.groups] == ["PL-1", "addr:22 ELM ST|01103"]
    new = result.groups[1]
    assert new.status is S.REPORTED_ONLY
    assert new.context.practice_location_id is None
    assert new.context.location_name == "Elm"
    assert new.context.display_address == "22 Elm Street Suite 3, Providence RI 011034141"
    assert result.group_of(CAQH, "CAQH-9") == "addr:22 ELM ST|01103"


def test_c5_two_offices_at_one_new_address_share_a_group() -> None:
    gold = _gold(_gold_office("PL-1", "1 Hoppin St", "02903"))
    assertions = [
        *_office("CAQH-8", "22 Elm St", "01103"),
        *_office("CAQH-9", "22 Elm Street Ste 5", "01103"),
    ]

    result = match_offices(gold, assertions)

    assert [g.group_id for g in result.groups] == ["PL-1", "addr:22 ELM ST|01103"]
    assert result.group_of(CAQH, "CAQH-8") == result.group_of(CAQH, "CAQH-9")


def test_c6_gold_office_nobody_reports_is_not_reported() -> None:
    gold = _gold(
        _gold_office("PL-1", "1 Hoppin St", "02903"), _gold_office("PL-2", "9 Oak St", "02904")
    )

    result = match_offices(gold, _office("CAQH-1", "1 Hoppin St", "02903"))

    assert _statuses(result) == {"PL-1": S.MATCHED, "PL-2": S.NOT_REPORTED}


def test_gold_group_context_is_the_skeletons() -> None:
    gold = _gold(_gold_office("PL-1", "1 Hoppin St", "02903", "Hope Clinic"))

    (group,) = match_offices(gold, []).groups

    assert group.context.display_address == "1 Hoppin St, Providence RI 02903"
    assert group.context.location_name == "Hope Clinic"
    assert group.context.practice_location_id == "PL-1"
    assert group.status is S.NOT_REPORTED


# --- C7: real data ---


@pytest.mark.seed
@pytest.mark.skipif(
    not ((SEED_DIR / CAQH_FILE).is_file() and (SEED_DIR / GOLD_FILE).is_file()),
    reason="seed CSVs absent",
)
def test_c7_real_providers_about_half_of_caqh_offices_match() -> None:
    rules = load_active_rules()
    versions = rule_versions()
    adapter = CaqhAdapter(SEED_DIR)
    counts: Counter[str] = Counter()
    for row in load_gold():
        gold = GoldRecord(npi=row["npi"], gold_version="gold-sha256-000000000000", values=row)
        state = CaseState(
            case_id="case-c7",
            npi=row["npi"],
            case_type=CaseType.TARGETED,
            gold_version=gold.gold_version,
            trust_matrix_version=versions["trust_matrix_version"],
            supplement_version=versions["supplement_version"],
        )
        plan = build_search_plan(state, rules, frozenset({CAQH}), gold)
        assertions: list[EvidenceAssertion] = []
        for task in plan.tasks:
            if task.data_group is not DataGroup.LOCATION:
                continue
            request = EvidenceRequest(
                case_id=state.case_id,
                npi=state.npi,
                gold_version=state.gold_version,
                trust_matrix_version=state.trust_matrix_version,
                supplement_version=state.supplement_version,
                correlation_id=f"case-c7:{task.task_id}",
                task=task,
            )
            assertions.extend(run_async(adapter.fetch(request)).assertions)
        result = match_offices(gold, assertions)
        for assignment in result.assignments:
            counts["offices"] += 1
            counts["matched"] += assignment.group_id is not None and not (
                assignment.group_id.startswith("addr:")
            )
    assert counts["offices"] > 2000
    assert 0.4 <= counts["matched"] / counts["offices"] <= 0.6


# --- the plan's defaults ---


def test_office_without_usable_address_is_ambiguous_and_marks_no_gold_group() -> None:
    gold = _gold(_gold_office("PL-1", "1 Hoppin St", "02903"))
    assertions = [
        *_office("CAQH-1", None, None),
        *_office("CAQH-2", "1 Hoppin St", None),
        *_office("CAQH-3", "Suite 4", "02903"),
    ]

    result = match_offices(gold, assertions)

    assert _statuses(result) == {"PL-1": S.NOT_REPORTED}
    assert [(a.office_id, a.group_id, a.candidates) for a in result.assignments] == [
        ("CAQH-1", None, ()),
        ("CAQH-2", None, ()),
        ("CAQH-3", None, ()),
    ]


def test_address_that_is_not_a_json_object_is_not_usable() -> None:
    gold = _gold(_gold_office("PL-1", "1 Hoppin St", "02903"))
    ref = _ref("CAQH-1", "1 Hoppin St")

    result = match_offices(gold, [_assertion("practice_address", "1 Hoppin St 02903", ref)])

    assert result.group_of(CAQH, "CAQH-1") is None
    assert _statuses(result) == {"PL-1": S.NOT_REPORTED}


def test_gold_office_without_address_is_never_a_candidate() -> None:
    gold = _gold(_gold_office("PL-1", None, None), _gold_office("PL-2", "1 Hoppin St", "02903"))

    result = match_offices(gold, _office("CAQH-1", "1 Hoppin St", "02903"))

    assert _statuses(result) == {"PL-1": S.NOT_REPORTED, "PL-2": S.MATCHED}


def test_office_without_id_is_known_by_its_display_address() -> None:
    gold = _gold(_gold_office("PL-1", "1 Hoppin St", "02903"))

    result = match_offices(gold, _office(None, "1 Hoppin St", "02903"))

    (assignment,) = result.assignments
    assert assignment.office_id == "1 Hoppin St, Providence RI 02903"
    assert result.group_of(CAQH, assignment.office_id) == "PL-1"


def test_two_sources_share_a_reported_only_group_and_the_first_gives_context() -> None:
    gold = _gold(_gold_office("PL-1", "1 Hoppin St", "02903"))
    assertions = [
        *_office("N-1", "22 Elm St", "01103", "From Nppes", source=NPPES),
        *_office("CAQH-1", "22 Elm Street", "01103", "From Caqh"),
    ]

    result = match_offices(gold, assertions)

    assert [g.group_id for g in result.groups] == ["PL-1", "addr:22 ELM ST|01103"]
    assert result.groups[1].context.location_name == "From Nppes"
    assert result.group_of(NPPES, "N-1") == result.group_of(CAQH, "CAQH-1")


def test_two_offices_of_one_source_may_share_a_gold_group() -> None:
    gold = _gold(_gold_office("PL-1", "1 Hoppin St", "02903"))
    assertions = [
        *_office("CAQH-1", "1 Hoppin St", "02903"),
        *_office("CAQH-2", "1 Hoppin Street", "02903"),
    ]

    result = match_offices(gold, assertions)

    assert result.group_of(CAQH, "CAQH-1") == result.group_of(CAQH, "CAQH-2") == "PL-1"
    assert _statuses(result) == {"PL-1": S.MATCHED}


def test_same_office_seen_in_several_assertions_is_assigned_once() -> None:
    gold = _gold(_gold_office("PL-1", "1 Hoppin St", "02903"))

    result = match_offices(gold, _office("CAQH-1", "1 Hoppin St", "02903"))

    assert len(result.assignments) == 1


def test_assertions_without_location_are_ignored() -> None:
    gold = _gold(_gold_office("PL-1", "1 Hoppin St", "02903"))
    no_offices = _assertion("phone", None, None, status=AssertionStatus.NO_VALUE)

    result = match_offices(gold, [no_offices])

    assert result.assignments == ()
    assert _statuses(result) == {"PL-1": S.NOT_REPORTED}


def test_matched_wins_over_ambiguous_for_a_gold_group() -> None:
    assertions = [
        *_office("CAQH-1", "593 Eddy St", "02903", "Brown Health"),
        *_office("CAQH-2", "593 Eddy St", "02903", "Someone Else"),
    ]

    result = match_offices(_two_at_one_address(), assertions)

    assert _statuses(result) == {"PL-1": S.MATCHED, "PL-2": S.AMBIGUOUS}


def test_same_input_same_output_and_frozen() -> None:
    gold = _two_at_one_address()
    assertions = [
        *_office("CAQH-9", "22 Elm St", "01103"),
        *_office("CAQH-1", "593 Eddy St", "02903", "Lifespan"),
    ]

    first, second = match_offices(gold, assertions), match_offices(gold, assertions)

    assert first == second
    assert [a.office_id for a in first.assignments] == ["CAQH-9", "CAQH-1"]
    with pytest.raises(ValidationError):
        first.groups = ()


def test_location_level_catalog_has_practice_address() -> None:
    # Guard: matching reads offices from this field's assertions.
    spec = next(f for f in all_fields() if f.name == "practice_address")
    assert spec.level is FieldLevel.LOCATION


# --- spec 06 C5: web sources only check Gold offices ---


@pytest.mark.parametrize("source", [SourceId.PROVIDER_WEBSITE, SourceId.GOOGLE_SEARCH])
def test_06c5_an_unmatched_web_office_is_dropped(source: SourceId) -> None:
    gold = _gold(_gold_office("PL-1", "1 Hoppin St", "02903"))
    assertions = [
        *_office("web-1", "1 Hoppin St", "02903", source=source),
        *_office("web-2", "22 Elm St", "01103", source=source),
        *_office("web-3", None, "02903", source=source),
    ]

    result = match_offices(gold, assertions)

    assert [g.group_id for g in result.groups] == ["PL-1"]
    assert result.dropped_counts() == {source: 2}
    assert not result.is_dropped(source, "web-1")
    assert result.group_of(source, "web-1") == "PL-1"


def test_06c5_caqh_and_nppes_offices_are_never_dropped() -> None:
    gold = _gold(_gold_office("PL-1", "1 Hoppin St", "02903"))
    assertions = [
        *_office("CAQH-1", "22 Elm St", "01103"),
        *_office("N-1", "33 Oak St", "01103", source=NPPES),
    ]

    result = match_offices(gold, assertions)

    assert result.dropped_counts() == {}
    assert len(result.groups) == 3


def test_06c5_a_web_office_that_fits_two_gold_offices_stays_ambiguous() -> None:
    result = match_offices(
        _two_at_one_address(),
        _office("web-1", "593 Eddy St", "02903", source=SourceId.PROVIDER_WEBSITE),
    )

    assert result.dropped_counts() == {}
    assert result.assignments[0].candidates
