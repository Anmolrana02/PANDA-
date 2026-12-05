"""Tests that every contract validates good examples and rejects bad ones, including a sample report."""

import copy
import json
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from common.evidence import (
    AssertionStatus,
    DataGroup,
    EvidenceAssertion,
    EvidenceBundle,
    LocationRef,
    QualityLabel,
    SourceId,
)
from common.field_catalog import (
    IGNORED_TRUST_FIELDS,
    ComparisonMode,
    Coverage,
    FieldLevel,
    FieldSpec,
    UnknownField,
    all_fields,
    covered_fields,
    first_build_fields,
    get_field,
    location_fields,
    pending_fields,
    provider_fields,
)
from common.finding_key import PROVIDER_SCOPE, FindingKey
from common.search_plan import (
    CaseType,
    SearchPlan,
    SkippedSource,
    SkipReason,
    SourceTask,
    TaskOrigin,
    UnplannedField,
    UnplannedReason,
)
from common.states import (
    AGENT_CASE_MOVES,
    DISPATCH_MOVES,
    PORTAL_BATCH_MOVES,
    AgentCaseState,
    DispatchState,
    InvalidTransition,
    PortalBatchState,
    allowed_moves,
    can_transition,
    is_final,
    require_transition,
)
from common.validation_report import (
    ALLOWED_REASONS,
    ConflictRef,
    ReasonCode,
    ValidationEntry,
    ValidationReport,
    ValidationStatus,
)

# --- Part 1: states (docs/specs/01-contracts.md) ---

A = AgentCaseState
D = DispatchState
P = PortalBatchState

AGENT_FINALS = {A.CLOSED, A.HITL_PENDING, A.CANCELLED}


# Acceptance cases 1-8: agent case moves


def test_01_agent_created_to_planned_allowed() -> None:
    assert can_transition(A.CREATED, A.PLANNED)


def test_02_agent_created_to_scoring_refused() -> None:
    assert not can_transition(A.CREATED, A.SCORING)


@pytest.mark.parametrize("target", [A.CLOSED, A.HITL_PENDING])
def test_03_agent_routing_to_closed_or_hitl_allowed(target: AgentCaseState) -> None:
    assert can_transition(A.ROUTING, target)


def test_04_agent_validating_to_cancelled_allowed() -> None:
    assert can_transition(A.VALIDATING, A.CANCELLED)


@pytest.mark.parametrize("target", list(AgentCaseState))
def test_05_agent_closed_to_anything_refused(target: AgentCaseState) -> None:
    assert not can_transition(A.CLOSED, target)


def test_06_agent_cancelled_to_cancelled_refused() -> None:
    assert not can_transition(A.CANCELLED, A.CANCELLED)


def test_07_agent_same_status_refused() -> None:
    assert not can_transition(A.SCORING, A.SCORING)


def test_08_agent_no_going_back() -> None:
    assert not can_transition(A.SCORING, A.PLANNED)


# Acceptance case 9: final statuses


@pytest.mark.parametrize("state", list(AgentCaseState))
def test_09_agent_is_final(state: AgentCaseState) -> None:
    assert is_final(state) == (state in AGENT_FINALS)


# Acceptance cases 10-12: dispatch job


def test_10_dispatch_retry_allowed() -> None:
    assert can_transition(D.DISPATCHING, D.PENDING)


def test_11_dispatch_exhausted_is_final() -> None:
    assert not can_transition(D.EXHAUSTED, D.PENDING)


def test_12_dispatch_must_dispatch_first() -> None:
    assert not can_transition(D.PENDING, D.DONE)


# Acceptance cases 13-14: portal batch


@pytest.mark.parametrize("target", [P.EXPERT_REVIEW, P.CLOSED])
def test_13_portal_reviewer_decided_moves(target: PortalBatchState) -> None:
    assert can_transition(P.REVIEWER_DECIDED, target)


def test_14_portal_in_progress_to_closed_refused() -> None:
    assert not can_transition(P.IN_PROGRESS, P.CLOSED)


# Acceptance case 15: error names both statuses


def test_15_require_transition_raises_with_both_statuses() -> None:
    with pytest.raises(
        InvalidTransition, match="^Cannot move agent case from CREATED to SCORING$"
    ) as excinfo:
        require_transition(A.CREATED, A.SCORING)
    assert excinfo.value.current is A.CREATED
    assert excinfo.value.proposed is A.SCORING


def test_15b_require_transition_allowed_does_not_raise() -> None:
    require_transition(A.CREATED, A.PLANNED)  # no exception


# Acceptance case 16: statuses save as plain text


def test_16_state_serializes_as_plain_text() -> None:
    assert json.dumps(A.SCORING) == '"SCORING"'
    assert str(A.SCORING) == "SCORING"


@pytest.mark.parametrize("state", [*AgentCaseState, *DispatchState, *PortalBatchState])
def test_16b_every_value_is_its_upper_case_name(state: str) -> None:
    assert isinstance(state, AgentCaseState | DispatchState | PortalBatchState)
    assert state.value == state.name


# Acceptance case 17: every status has a table entry


@pytest.mark.parametrize(
    ("enum", "table"),
    [
        (AgentCaseState, AGENT_CASE_MOVES),
        (DispatchState, DISPATCH_MOVES),
        (PortalBatchState, PORTAL_BATCH_MOVES),
    ],
)
def test_17_every_status_has_an_entry(enum: type, table: object) -> None:
    assert set(table) == set(enum)  # type: ignore[call-overload]


# Extra rule tests (rules 3-7)


@pytest.mark.parametrize(
    ("enum", "table"),
    [
        (AgentCaseState, AGENT_CASE_MOVES),
        (DispatchState, DISPATCH_MOVES),
        (PortalBatchState, PORTAL_BATCH_MOVES),
    ],
)
def test_table_targets_belong_to_same_machine(enum: type, table: object) -> None:
    for targets in table.values():  # type: ignore[attr-defined]
        for target in targets:
            assert type(target) is enum


@pytest.mark.parametrize("state", list(AgentCaseState))
def test_rule4_cancelled_reachable_only_from_non_final(state: AgentCaseState) -> None:
    assert can_transition(state, A.CANCELLED) == (state not in AGENT_FINALS)


@pytest.mark.parametrize("state", [*AgentCaseState, *DispatchState, *PortalBatchState])
def test_rule2_same_status_always_refused(state: AgentCaseState) -> None:
    assert not can_transition(state, state)


@pytest.mark.parametrize(
    ("state", "final"),
    [
        (D.PENDING, False),
        (D.DISPATCHING, False),
        (D.DONE, True),
        (D.EXHAUSTED, True),
        (P.EXPERT_REVIEW, False),
        (P.CLOSED, True),
    ],
)
def test_rule3_dispatch_and_portal_finals(state: AgentCaseState, final: bool) -> None:
    assert is_final(state) == final
    if final:
        assert allowed_moves(state) == frozenset()


def test_rule5_machines_cannot_be_mixed() -> None:
    # StrEnum members equal plain strings, so A.CLOSED == P.CLOSED is True.
    # The check must still refuse a cross-machine move.
    with pytest.raises(TypeError):
        can_transition(A.ROUTING, P.CLOSED)  # type: ignore[type-var]
    with pytest.raises(TypeError):
        require_transition(D.PENDING, A.PLANNED)  # type: ignore[type-var]


def test_rule5_plain_strings_rejected() -> None:
    with pytest.raises(TypeError):
        can_transition("CREATED", "PLANNED")  # type: ignore[type-var]


@pytest.mark.parametrize(
    ("current", "proposed", "message"),
    [
        (D.PENDING, D.DONE, "Cannot move dispatch job from PENDING to DONE"),
        (P.IN_PROGRESS, P.CLOSED, "Cannot move portal batch from IN_PROGRESS to CLOSED"),
    ],
)
def test_rule7_error_labels(
    current: AgentCaseState, proposed: AgentCaseState, message: str
) -> None:
    with pytest.raises(InvalidTransition, match=f"^{message}$"):
        require_transition(current, proposed)


def test_rule6_tables_are_read_only() -> None:
    with pytest.raises(TypeError):
        AGENT_CASE_MOVES[A.CREATED] = frozenset()  # type: ignore[index]


# --- Part 2: field catalog (docs/specs/01-contracts.md, updated by 01c Part A) ---

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures"
NO_GOLD_COLUMN = {"network_participation", "license_status", "license_number", "expiration_date"}
PENDING = {
    "accreditation_status",
    "network_participation",
    "license_status",
    "license_number",
    "expiration_date",
}
FIRST_BUILD = [
    "npi_type",
    "provider_name",
    "provider_suffix",
    "gender",
    "degree",
    "specialty",
    "role",
    "practice_address",
    "practice_locations",
    "location_name",
    "phone",
    "website",
    "accepting_new_patients",
]


def _lines(path: Path) -> list[str]:
    """Non-blank, stripped lines of a text file."""
    return [
        line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()
    ]


def _trust_names(*coverages: Coverage) -> set[str]:
    """Trust names of every catalog field whose coverage is one of `coverages`."""
    return {
        name for spec in all_fields() if spec.coverage in coverages for name in spec.trust_fields
    }


def _client_trust_names() -> set[str]:
    """Catalog trust names that are client trust.csv names: CLIENT_RULE fields plus npi_type."""
    return _trust_names(Coverage.CLIENT_RULE) | set(get_field("npi_type").trust_fields)


def test_c01_catalog_has_29_fields() -> None:
    assert len(all_fields()) == 29


def test_c02_names_and_order_match_audit_fields_txt() -> None:
    expected = _lines(REPO_ROOT / "data_plane" / "seed" / "Audit Fields.txt")
    assert [spec.name for spec in all_fields()] == expected


def test_c03_covered_fields_have_client_or_team_rules() -> None:
    assert all(
        spec.coverage in (Coverage.CLIENT_RULE, Coverage.TEAM_RULE) for spec in covered_fields()
    )


def test_c04_only_practice_locations_uses_set() -> None:
    assert [s.name for s in all_fields() if s.mode is ComparisonMode.SET] == ["practice_locations"]


def test_c05_phone() -> None:
    spec = get_field("phone")
    assert spec.level is FieldLevel.LOCATION
    assert spec.mode is ComparisonMode.BY_LOCATION
    assert spec.gold_columns == ("phone_number",)
    assert spec.coverage is Coverage.CLIENT_RULE


def test_c06_specialty_trust_names_use_trust_spelling() -> None:
    assert get_field("specialty").trust_fields == (
        "primary_speciality",
        "additional_specialities",
    )


def test_c07_accreditation_status_pending_mentor() -> None:
    # office_hours used to be the example here; it now has a TEAM_RULE (see A2).
    spec = get_field("accreditation_status")
    assert spec.trust_fields == ()
    assert spec.coverage is Coverage.PENDING_MENTOR


def test_c08_license_number_has_no_gold_column() -> None:
    assert get_field("license_number").gold_columns == ()


def test_c09_unknown_field_names_it() -> None:
    with pytest.raises(UnknownField, match="'fax'"):
        get_field("fax")


def test_c10_every_gold_column_is_real() -> None:
    real = set(_lines(FIXTURES / "gold_columns.txt"))
    used = {col for spec in all_fields() for col in spec.gold_columns}
    assert used - real == set()


def test_c11_every_client_rule_trust_name_is_real() -> None:
    real = set(_lines(FIXTURES / "trust_field_names.txt"))
    assert _trust_names(Coverage.CLIENT_RULE) - real == set()


def test_c12_field_spec_is_frozen() -> None:
    spec = get_field("phone")
    with pytest.raises(ValidationError):
        spec.level = FieldLevel.PROVIDER


def test_c13_provider_and_location_fields_partition_catalog() -> None:
    provider = {s.name for s in provider_fields()}
    location = {s.name for s in location_fields()}
    assert provider & location == set()
    assert provider | location == {s.name for s in all_fields()}
    assert len(provider) + len(location) == 29


@pytest.mark.parametrize("spec", all_fields(), ids=lambda s: s.name)
def test_c14_coverage_matches_trust_fields(spec: FieldSpec) -> None:
    # CLIENT_RULE and TEAM_RULE fields have trust names; PENDING_MENTOR fields have none.
    assert (spec.coverage is Coverage.PENDING_MENTOR) == (not spec.trust_fields)


def test_c15_ignored_plus_catalog_cover_all_client_trust_names() -> None:
    real = set(_lines(FIXTURES / "trust_field_names.txt"))
    assert len(real) == 21
    assert IGNORED_TRUST_FIELDS.isdisjoint(_client_trust_names())
    assert IGNORED_TRUST_FIELDS | _client_trust_names() == real


# Acceptance cases A1-A8 (docs/specs/01c-contract-updates.md Part A)


def test_a01_count_by_coverage() -> None:
    counts = {c: sum(1 for s in all_fields() if s.coverage is c) for c in Coverage}
    assert counts == {Coverage.CLIENT_RULE: 12, Coverage.TEAM_RULE: 12, Coverage.PENDING_MENTOR: 5}


def test_a02_office_hours_team_rule() -> None:
    spec = get_field("office_hours")
    assert spec.coverage is Coverage.TEAM_RULE
    assert spec.trust_fields == ("office_hours",)


def test_a03_npi_type_team_rule() -> None:
    assert get_field("npi_type").coverage is Coverage.TEAM_RULE


def test_a04_license_number_pending_mentor() -> None:
    spec = get_field("license_number")
    assert spec.coverage is Coverage.PENDING_MENTOR
    assert spec.trust_fields == ()
    assert spec.gold_columns == ()


def test_a05_every_team_rule_trust_name_is_in_supplement() -> None:
    supplement = set(_lines(FIXTURES / "supplement_field_names.txt"))
    assert _trust_names(Coverage.TEAM_RULE) - supplement == set()


def test_a05b_supplement_fixture_has_12_names_all_used_by_team_rule_fields() -> None:
    supplement = set(_lines(FIXTURES / "supplement_field_names.txt"))
    assert len(supplement) == 12
    assert _trust_names(Coverage.TEAM_RULE) == supplement


def test_a06_first_build_fields() -> None:
    fields = first_build_fields()
    assert [s.name for s in fields] == FIRST_BUILD
    team = [s.name for s in fields if s.coverage is Coverage.TEAM_RULE]
    assert team == ["npi_type"]


def test_a06b_first_build_fields_keep_catalog_order() -> None:
    order = [s.name for s in all_fields()]
    names = [s.name for s in first_build_fields()]
    assert names == sorted(names, key=order.index)


def test_a07_covered_fields_are_24() -> None:
    names = [s.name for s in covered_fields()]
    assert len(names) == 24
    assert set(names) == {s.name for s in all_fields()} - PENDING


def test_a08_pending_fields() -> None:
    fields = pending_fields()
    assert {s.name for s in fields} == PENDING
    assert len(fields) == 5
    assert all(s.coverage is Coverage.PENDING_MENTOR for s in fields)


# Extra rule tests (rules 2, 5, 8, 9)


def test_rule2_names_unique() -> None:
    names = [s.name for s in all_fields()]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("spec", all_fields(), ids=lambda s: s.name)
def test_rule5_mode_follows_level(spec: FieldSpec) -> None:
    if spec.level is FieldLevel.PROVIDER:
        assert spec.mode is ComparisonMode.ONE_TO_ONE
    elif spec.name != "practice_locations":
        assert spec.mode is ComparisonMode.BY_LOCATION


def test_rule9_only_four_fields_lack_gold_columns() -> None:
    assert {s.name for s in all_fields() if not s.gold_columns} == NO_GOLD_COLUMN


@pytest.mark.parametrize(
    ("trust_fields", "coverage"),
    [
        (("phone_number",), Coverage.PENDING_MENTOR),
        ((), Coverage.CLIENT_RULE),
        ((), Coverage.TEAM_RULE),
    ],
)
def test_rule8_model_rejects_wrong_coverage(
    trust_fields: tuple[str, ...], coverage: Coverage
) -> None:
    with pytest.raises(ValidationError):
        FieldSpec(
            name="x",
            level=FieldLevel.LOCATION,
            mode=ComparisonMode.BY_LOCATION,
            gold_columns=("x",),
            trust_fields=trust_fields,
            coverage=coverage,
        )


def test_field_spec_rejects_unknown_keys() -> None:
    with pytest.raises(ValidationError):
        FieldSpec.model_validate(
            {
                "name": "x",
                "level": "PROVIDER",
                "mode": "ONE_TO_ONE",
                "gold_columns": [],
                "trust_fields": [],
                "coverage": "PENDING_MENTOR",
                "extra": 1,
            }
        )


# --- Part 3: finding key (docs/specs/01-contracts.md) ---

K = FindingKey
ADDR_KEY = "addr:145 s st|boston ma 02111"


def test_k01_provider_key() -> None:
    key = K.for_provider("degree", "HPHC")
    assert key.location_key == PROVIDER_SCOPE == "provider"
    assert key.row_id() == "degree:provider"


def test_k02_location_key_row_id() -> None:
    assert K.for_location("phone", "HPHC", "3038479374").row_id() == "phone:3038479374"


def test_k03_addr_key_is_reported_only() -> None:
    assert K.for_location("practice_locations", "HPHC", ADDR_KEY).is_reported_only() is True


def test_k04_location_field_at_provider_scope_refused() -> None:
    with pytest.raises(ValidationError, match="phone is a location field"):
        K.for_provider("phone", "HPHC")


def test_k05_provider_field_at_location_refused() -> None:
    with pytest.raises(ValidationError, match="degree is a provider field"):
        K.for_location("degree", "HPHC", "3038479374")


def test_k06_location_field_with_provider_key_refused() -> None:
    with pytest.raises(ValidationError):
        K.for_location("phone", "HPHC", "provider")


def test_k07_empty_address_refused() -> None:
    with pytest.raises(ValidationError, match="empty address"):
        K.for_location("phone", "HPHC", "addr:")


def test_k08_unknown_field_refused() -> None:
    with pytest.raises(ValidationError, match="unknown field"):
        K.for_location("fax", "HPHC", "3038479374")


def test_k09_empty_representation_refused() -> None:
    with pytest.raises(ValidationError):
        K.for_provider("degree", "")


def test_k10_different_locations_not_equal() -> None:
    assert K.for_location("phone", "HPHC", "loc1") != K.for_location("phone", "HPHC", "loc2")


def test_k11_different_representations_not_equal() -> None:
    assert K.for_location("phone", "HPHC", "loc1") != K.for_location("phone", "REP_B", "loc1")


def test_k12_equal_keys_collapse_in_a_set() -> None:
    keys = {K.for_location("phone", "HPHC", "loc1"), K.for_location("phone", "HPHC", "loc1")}
    assert len(keys) == 1


def test_k13_key_is_frozen() -> None:
    key = K.for_location("phone", "HPHC", "loc1")
    with pytest.raises(ValidationError):
        key.location_key = "loc2"


def test_k14_round_trip_addr_key() -> None:
    key = K.for_location("practice_locations", "HPHC", ADDR_KEY)
    assert K.from_str(key.to_str()) == key


def test_k15_from_str_refuses_junk() -> None:
    with pytest.raises(ValueError):
        K.from_str("not a key")


def test_k16_representation_kept_exactly() -> None:
    key = K.for_provider("degree", " HPHC")
    assert key.representation == " HPHC"
    assert key != K.for_provider("degree", "HPHC")


# Extra tests for Part 3 rules that no numbered case covers


def test_key_rule2_provider_field_with_addr_key_refused() -> None:
    with pytest.raises(ValidationError, match="degree is a provider field"):
        K.for_location("degree", "HPHC", ADDR_KEY)


def test_key_rule4_empty_location_key_refused() -> None:
    with pytest.raises(ValidationError):
        K.for_location("phone", "HPHC", "")


def test_key_rule4_non_string_part_not_coerced() -> None:
    with pytest.raises(ValidationError):
        K.model_validate(
            {"field_name": "phone", "representation": "HPHC", "location_key": 3038479374}
        )


def test_key_rule4_location_key_case_kept() -> None:
    assert K.for_location("phone", "HPHC", "ADDR:X").location_key == "ADDR:X"


def test_key_rule6_equal_keys_hash_equal_and_work_as_dict_keys() -> None:
    a = K.for_location("phone", "HPHC", "loc1")
    b = K.for_location("phone", "HPHC", "loc1")
    assert a == b
    assert hash(a) == hash(b)
    assert {a: "decision"}[b] == "decision"


def test_key_rule8_round_trip_awkward_characters() -> None:
    key = K.for_location("phone", "A:B|C", 'addr:1 "x" st: unit|2, \\ é')
    text = key.to_str()
    assert json.loads(text) == [key.field_name, key.representation, key.location_key]
    assert K.from_str(text) == key


@pytest.mark.parametrize(
    "text",
    [
        "",
        '["phone","HPHC"]',
        '["phone","HPHC","loc1","extra"]',
        '["phone","HPHC",1]',
        '{"field_name":"phone","representation":"HPHC","location_key":"loc1"}',
        '"phone:loc1"',
        '["fax","HPHC","loc1"]',
        '["phone","HPHC","provider"]',
    ],
)
def test_key_rule9_from_str_never_guesses(text: str) -> None:
    with pytest.raises(ValueError):
        K.from_str(text)


def test_key_is_provider_scope() -> None:
    assert K.for_provider("degree", "HPHC").is_provider_scope() is True
    assert K.for_location("phone", "HPHC", "loc1").is_provider_scope() is False


def test_key_gold_location_is_not_reported_only() -> None:
    assert K.for_location("phone", "HPHC", "3038479374").is_reported_only() is False


def test_key_positional_form_from_spec() -> None:
    assert K("degree", "HPHC", "provider") == K.for_provider("degree", "HPHC")
    assert K("phone", "HPHC", "3038479374") == K.for_location("phone", "HPHC", "3038479374")


def test_key_rule10_display_text_refused() -> None:
    with pytest.raises(ValidationError):
        K.model_validate(
            {
                "field_name": "phone",
                "representation": "HPHC",
                "location_key": "loc1",
                "address": "145 S St, Boston MA",
            }
        )


# --- Part 4: evidence (docs/specs/01-contracts-02.md) ---

NPPES_URL = "https://npiregistry.cms.hhs.gov/api/?number=1013489194&version=2.1"
RETRIEVED = datetime(2026, 11, 9, 22, 35, 7, tzinfo=UTC)
IST = timezone(timedelta(hours=5, minutes=30))
OFFICE = LocationRef(display_address="145 S St, Boston MA 02111", location_name="Main office")


def _assertion(**overrides: Any) -> EvidenceAssertion:
    """The spec's NPPES degree example, with any field replaced."""
    data: dict[str, Any] = {
        "case_id": "CASE-637551BD11B2",
        "npi": "1013489194",
        "field_name": "degree",
        "data_group": DataGroup.IDENTITY,
        "source_id": SourceId.NPPES,
        "raw_value": "LMHC",
        "normalized_value": None,
        "status": AssertionStatus.FOUND,
        "status_detail": None,
        "url_or_identifier": NPPES_URL,
        "retrieved_at": RETRIEVED,
        "source_last_update": date(2024, 3, 4),
        "quality_label": QualityLabel.STATED,
        "adapter_version": "nppes-0.1",
        "location_ref": None,
    }
    data.update(overrides)
    return EvidenceAssertion.model_validate(data)


def _not_found(**overrides: Any) -> EvidenceAssertion:
    """A NOT_FOUND version of the example."""
    data: dict[str, Any] = {"status": AssertionStatus.NOT_FOUND, "raw_value": None}
    data.update(overrides)
    return _assertion(**data)


def _bundle(*assertions: EvidenceAssertion, **overrides: Any) -> EvidenceBundle:
    """A bundle matching the example's case, NPI, source and data group."""
    data: dict[str, Any] = {
        "case_id": "CASE-637551BD11B2",
        "npi": "1013489194",
        "source_id": SourceId.NPPES,
        "data_group": DataGroup.IDENTITY,
        "gold_version": "gold-2026-11-01",
        "trust_matrix_version": "trust-v1",
        "supplement_version": "supplement-v1",
        "correlation_id": "corr-1",
        "created_at": RETRIEVED,
        "assertions": assertions or (_assertion(),),
    }
    data.update(overrides)
    return EvidenceBundle.model_validate(data)


def test_e01_nppes_degree_example_valid() -> None:
    a = _assertion()
    assert a.raw_value == "LMHC"
    assert a.retrieved_at == RETRIEVED


def test_e02_found_needs_raw_value() -> None:
    with pytest.raises(ValidationError):
        _assertion(raw_value="")


def test_e03_not_found_allows_no_value() -> None:
    with pytest.raises(ValidationError, match="no value allowed"):
        _assertion(status=AssertionStatus.NOT_FOUND, raw_value="LMHC")


def test_e04_not_found_with_status_detail_valid() -> None:
    assert _not_found(status_detail="NOT_IN_EXTRACT").status_detail == "NOT_IN_EXTRACT"


def test_e05_short_npi_refused() -> None:
    with pytest.raises(ValidationError):
        _assertion(npi="12345")


def test_e06_leading_zero_npi_kept() -> None:
    assert _assertion(npi="0123456789").npi == "0123456789"


def test_e07_unknown_field_refused() -> None:
    with pytest.raises(ValidationError, match="unknown field"):
        _assertion(field_name="fax")


def test_e08_raw_value_over_2000_refused() -> None:
    with pytest.raises(ValidationError):
        _assertion(raw_value="x" * 2001)


def test_e09_naive_retrieved_at_refused() -> None:
    with pytest.raises(ValidationError):
        _assertion(retrieved_at=datetime(2026, 11, 9, 22, 35, 7))


def test_e10_found_location_field_needs_office() -> None:
    with pytest.raises(ValidationError, match="location field needs an office"):
        _assertion(field_name="phone", data_group=DataGroup.LOCATION, raw_value="3038479374")


def test_e11_provider_field_has_no_office() -> None:
    with pytest.raises(ValidationError, match="provider field has no office"):
        _assertion(location_ref=OFFICE)


def test_e12_empty_url_or_identifier_refused() -> None:
    with pytest.raises(ValidationError):
        _assertion(url_or_identifier="")


def test_e13_google_search_trust_name() -> None:
    assert SourceId.GOOGLE_SEARCH.trust_matrix_name == "Google Searches"


def test_e14_every_source_is_in_trust_matrix() -> None:
    real = set(_lines(FIXTURES / "trust_source_systems.txt"))
    assert {s.trust_matrix_name for s in SourceId} <= real


def test_e15_mixed_sources_refused() -> None:
    caqh = _assertion(source_id=SourceId.CAQH, url_or_identifier="caqh:row-1")
    with pytest.raises(ValidationError, match="mixed sources"):
        _bundle(caqh, _assertion())


def test_e16_empty_bundle_refused() -> None:
    with pytest.raises(ValidationError):
        _bundle(assertions=())


def test_e17_bundle_keeps_order() -> None:
    items = (
        _assertion(field_name="degree"),
        _assertion(field_name="gender", raw_value="F"),
        _assertion(field_name="npi_type", raw_value="1"),
    )
    assert _bundle(*items).assertions == items


def test_e18_assertion_is_frozen() -> None:
    a = _assertion()
    with pytest.raises(ValidationError):
        a.raw_value = "MD"


def test_e19_bundle_json_round_trip() -> None:
    b = _bundle(_assertion(), _not_found(field_name="gender", status_detail="NO_MATCH"))
    assert EvidenceBundle.model_validate_json(b.model_dump_json()) == b


def test_e20_empty_gold_version_refused() -> None:
    with pytest.raises(ValidationError):
        _bundle(gold_version="")


# Acceptance cases C1-C2 (docs/specs/01c-contract-updates.md Part C)


def test_bc1_bundle_empty_supplement_version_refused() -> None:
    with pytest.raises(ValidationError) as caught:
        _bundle(supplement_version="")
    errors = caught.value.errors()
    assert [(e["loc"], e["type"]) for e in errors] == [
        (("supplement_version",), "string_too_short")
    ]


def test_bc2_bundle_with_both_versions_json_round_trip() -> None:
    b = _bundle(trust_matrix_version="client-v2", supplement_version="panda-supplement-v0.1")
    dumped = json.loads(b.model_dump_json())
    assert dumped["trust_matrix_version"] == "client-v2"
    assert dumped["supplement_version"] == "panda-supplement-v0.1"
    assert EvidenceBundle.model_validate_json(b.model_dump_json()) == b


# Extra tests for Part 4 rules that no numbered case covers


def test_ev_rule3_not_found_normalized_value_refused() -> None:
    with pytest.raises(ValidationError, match="no value allowed"):
        _not_found(normalized_value="lmhc")


def test_ev_rule3_found_without_normalized_value_valid() -> None:
    assert _assertion(normalized_value=None).normalized_value is None


@pytest.mark.parametrize(
    "status",
    [AssertionStatus.NO_VALUE, AssertionStatus.UNAVAILABLE, AssertionStatus.AMBIGUOUS],
)
def test_ev_rule3_other_statuses_refuse_values(status: AssertionStatus) -> None:
    with pytest.raises(ValidationError, match="no value allowed"):
        _assertion(status=status)


def test_ev_rule4_raw_value_kept_exactly() -> None:
    assert _assertion(raw_value="  lmhc ").raw_value == "  lmhc "


def test_ev_rule5_raw_value_of_2000_valid() -> None:
    assert _assertion(raw_value="x" * 2000).raw_value == "x" * 2000


def test_ev_rule7_retrieved_at_stored_in_utc() -> None:
    a = _assertion(retrieved_at=datetime(2026, 11, 10, 4, 5, 7, tzinfo=IST))
    assert a.retrieved_at == RETRIEVED
    assert a.retrieved_at.utcoffset() == timedelta(0)


def test_ev_rule7_source_last_update_optional() -> None:
    assert _assertion(source_last_update=None).source_last_update is None


def test_ev_rule7_bundle_created_at_stored_in_utc() -> None:
    b = _bundle(created_at=datetime(2026, 11, 10, 4, 5, 7, tzinfo=IST))
    assert b.created_at.utcoffset() == timedelta(0)


def test_ev_rule8_not_found_location_field_without_office_valid() -> None:
    assert _not_found(field_name="phone", data_group=DataGroup.LOCATION).location_ref is None


def test_ev_rule8_found_location_field_with_office_valid() -> None:
    a = _assertion(
        field_name="phone",
        data_group=DataGroup.LOCATION,
        raw_value="3038479374",
        location_ref=OFFICE,
    )
    assert a.location_ref == OFFICE


def test_ev_rule8_not_found_provider_field_with_office_refused() -> None:
    with pytest.raises(ValidationError, match="provider field has no office"):
        _not_found(location_ref=OFFICE)


def test_ev_rule10_conclusions_refused() -> None:
    with pytest.raises(ValidationError):
        _assertion(matches_directory=True)


@pytest.mark.parametrize(
    "override",
    [
        {"case_id": "CASE-OTHER"},
        {"npi": "0123456789"},
        {"data_group": DataGroup.ATTESTATION},
    ],
)
def test_ev_rule12_bundle_parts_must_match(override: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _bundle(_assertion(), _assertion(**override))


def test_ev_rule13_unavailable_only_bundle_valid() -> None:
    failed = _assertion(
        status=AssertionStatus.UNAVAILABLE, raw_value=None, status_detail="HTTP 503"
    )
    assert _bundle(failed).assertions[0].status is AssertionStatus.UNAVAILABLE


def test_ev_rule16_assertion_with_office_json_round_trip() -> None:
    a = _assertion(
        field_name="phone",
        data_group=DataGroup.LOCATION,
        raw_value="(303) 847-9374",
        location_ref=LocationRef(display_address="145 S St", practice_location_id="PL-1"),
    )
    assert EvidenceAssertion.model_validate_json(a.model_dump_json()) == a


def test_ev_location_ref_needs_display_address() -> None:
    with pytest.raises(ValidationError):
        LocationRef(display_address="")


# --- Part 5: search plan (docs/specs/01-contracts-02.md, updated by 01c Part B) ---
# Trust weights below are example data for the shape only, not trust-matrix values.

SUPPLEMENT_VERSION = "panda-supplement-v0.1-2026-12-04"


def _task(**overrides: Any) -> SourceTask:
    """The spec example's nppes:identity task, with any field replaced."""
    data: dict[str, Any] = {
        "task_id": "nppes:identity",
        "source_id": SourceId.NPPES,
        "data_group": DataGroup.IDENTITY,
        "fields": ("npi_type", "provider_name", "gender"),
        "trust_weights": {"npi_type": 0.85, "provider_name": 0.30, "gender": 0.30},
        "search_params": {"npi": "1013489194"},
        "origin": TaskOrigin.TRUST_MATRIX,
    }
    data.update(overrides)
    return SourceTask.model_validate(data)


def _plan(**overrides: Any) -> SearchPlan:
    """The spec's example plan, with any field replaced."""
    data: dict[str, Any] = {
        "case_id": "CASE-637551BD11B2",
        "npi": "1013489194",
        "case_type": CaseType.TARGETED,
        "gold_version": "gold-2026-11-01",
        "trust_matrix_version": "client-v2.0-caqh-nppes-web-google-2026-10-21",
        "supplement_version": SUPPLEMENT_VERSION,
        "plan_version": "planner-0.1",
        "requested_fields": ("npi_type", "provider_name", "gender", "license_number"),
        "tasks": (_task(),),
        "skipped_sources": (),
        "unplanned_fields": (
            UnplannedField(field_name="license_number", reason=UnplannedReason.PENDING_MENTOR),
        ),
    }
    data.update(overrides)
    return SearchPlan.model_validate(data)


def _three_task_plan() -> SearchPlan:
    tasks = (
        _task(),
        _task(
            task_id="caqh:attestation",
            source_id=SourceId.CAQH,
            data_group=DataGroup.ATTESTATION,
            fields=("degree", "specialty"),
            trust_weights={"degree": 0.9, "specialty": 0.8},
            search_params={"npi": "1013489194"},
        ),
        _task(
            task_id="provider_website:location",
            source_id=SourceId.PROVIDER_WEBSITE,
            data_group=DataGroup.LOCATION,
            fields=("phone", "website"),
            trust_weights={"phone": 0.6, "website": 0.7},
            search_params={"url": "https://example.org"},
        ),
    )
    return _plan(
        requested_fields=(
            "npi_type",
            "provider_name",
            "gender",
            "degree",
            "specialty",
            "phone",
            "website",
        ),
        tasks=tasks,
        unplanned_fields=(),
    )


def test_s01_example_plan_valid() -> None:
    plan = _plan()
    assert plan.tasks[0].task_id == "nppes:identity"


def test_s02_requested_field_not_accounted_for() -> None:
    task = _task(
        fields=("npi_type", "provider_name"), trust_weights={"npi_type": 0.85, "provider_name": 0.3}
    )
    with pytest.raises(ValidationError, match="not accounted for"):
        _plan(tasks=(task,))


def test_s03_field_in_task_and_unplanned_refused() -> None:
    with pytest.raises(ValidationError):
        _plan(
            requested_fields=("npi_type", "provider_name", "gender"),
            unplanned_fields=(
                UnplannedField(field_name="gender", reason=UnplannedReason.NO_ALLOWED_SOURCE),
            ),
        )


def test_s04_pending_mentor_field_in_task_refused() -> None:
    task = _task(
        fields=("npi_type", "provider_name", "gender", "license_number"),
        trust_weights={
            "npi_type": 0.85,
            "provider_name": 0.3,
            "gender": 0.3,
            "license_number": 0.5,
        },
    )
    with pytest.raises(ValidationError, match="no trust rows"):
        _plan(
            requested_fields=("npi_type", "provider_name", "gender", "license_number"),
            tasks=(task,),
            unplanned_fields=(),
        )


def test_s05_task_field_not_requested_refused() -> None:
    with pytest.raises(ValidationError):
        _plan(
            requested_fields=("npi_type", "provider_name", "license_number"),
        )


def test_s06_duplicate_task_refused() -> None:
    first = _task(fields=("npi_type",), trust_weights={"npi_type": 0.85})
    second = _task(
        fields=("provider_name", "gender"), trust_weights={"provider_name": 0.3, "gender": 0.3}
    )
    with pytest.raises(ValidationError, match="duplicate task"):
        _plan(tasks=(first, second))


def test_s07_task_id_format() -> None:
    with pytest.raises(ValidationError, match="must be 'nppes:identity'"):
        _task(task_id="nppes-identity")


def test_s08_missing_trust_weight_refused() -> None:
    with pytest.raises(ValidationError):
        _task(trust_weights={"npi_type": 0.85, "provider_name": 0.30})


@pytest.mark.parametrize("weight", [0, 1.2, -0.1])
def test_s09_weight_out_of_range_refused(weight: float) -> None:
    with pytest.raises(ValidationError):
        _task(trust_weights={"npi_type": weight, "provider_name": 0.3, "gender": 0.3})


def test_s10_secret_search_param_refused() -> None:
    with pytest.raises(ValidationError, match="secrets not allowed"):
        _task(search_params={"api_key": "x"})


def test_s11_empty_search_params_refused() -> None:
    with pytest.raises(ValidationError):
        _task(search_params={})


def test_s12_skipped_and_task_refused() -> None:
    skip = SkippedSource(
        source_id=SourceId.NPPES, data_group=DataGroup.IDENTITY, reason=SkipReason.NOT_ALLOWED
    )
    with pytest.raises(ValidationError):
        _plan(skipped_sources=(skip,))


def test_s13_empty_requested_fields_refused() -> None:
    with pytest.raises(ValidationError):
        _plan(requested_fields=(), tasks=(), unplanned_fields=())


def test_s14_tasks_for_field() -> None:
    plan = _plan()
    assert plan.tasks_for_field("gender") == (plan.tasks[0],)


def test_s15_task_order_kept() -> None:
    plan = _three_task_plan()
    assert [t.task_id for t in plan.tasks] == [
        "nppes:identity",
        "caqh:attestation",
        "provider_website:location",
    ]


def test_s16_plan_json_round_trip() -> None:
    plan = _plan()
    assert SearchPlan.model_validate_json(plan.model_dump_json()) == plan


def test_s17_plan_is_frozen() -> None:
    plan = _plan()
    with pytest.raises(ValidationError):
        plan.tasks[0].fields = ("gender",)


def test_s18_no_tasks_all_unplanned_valid() -> None:
    plan = _plan(
        requested_fields=("license_number", "gender"),
        tasks=(),
        unplanned_fields=(
            UnplannedField(field_name="license_number", reason=UnplannedReason.PENDING_MENTOR),
            UnplannedField(field_name="gender", reason=UnplannedReason.NO_ALLOWED_SOURCE),
        ),
    )
    assert plan.tasks == ()


# Acceptance cases B1-B7 (docs/specs/01c-contract-updates.md Part B)


def _office_hours_task() -> SourceTask:
    return _task(
        task_id="provider_website:location",
        source_id=SourceId.PROVIDER_WEBSITE,
        data_group=DataGroup.LOCATION,
        fields=("office_hours",),
        trust_weights={"office_hours": 0.5},
        search_params={"url": "https://example.org"},
    )


def test_b01_empty_supplement_version_refused() -> None:
    with pytest.raises(ValidationError) as caught:
        _plan(supplement_version="")
    errors = caught.value.errors()
    assert [(e["loc"], e["type"]) for e in errors] == [
        (("supplement_version",), "string_too_short")
    ]


def test_b02_team_rule_field_in_task_valid() -> None:
    plan = _plan(
        requested_fields=("npi_type", "provider_name", "gender", "office_hours"),
        tasks=(_task(), _office_hours_task()),
        unplanned_fields=(),
    )
    assert plan.tasks_for_field("office_hours") == (plan.tasks[1],)


def test_b03_pending_mentor_field_in_task_refused() -> None:
    task = _task(
        task_id="caqh:attestation",
        source_id=SourceId.CAQH,
        data_group=DataGroup.ATTESTATION,
        fields=("license_number",),
        trust_weights={"license_number": 0.5},
    )
    with pytest.raises(ValidationError, match="no trust rows"):
        _plan(tasks=(_task(), task), unplanned_fields=())


def test_b04_pending_mentor_field_unplanned_with_pending_mentor_valid() -> None:
    plan = _plan()
    assert plan.unplanned_fields == (
        UnplannedField(field_name="license_number", reason=UnplannedReason.PENDING_MENTOR),
    )


def test_b05_pending_mentor_field_with_other_reason_refused() -> None:
    entry = UnplannedField(field_name="license_number", reason=UnplannedReason.NO_TRUST_ROWS)
    with pytest.raises(ValidationError, match="must use reason PENDING_MENTOR"):
        _plan(unplanned_fields=(entry,))


def test_b06_team_rule_field_with_pending_mentor_reason_refused() -> None:
    entry = UnplannedField(field_name="office_hours", reason=UnplannedReason.PENDING_MENTOR)
    with pytest.raises(ValidationError, match="only for PENDING_MENTOR fields"):
        _plan(
            requested_fields=("npi_type", "provider_name", "gender", "office_hours"),
            unplanned_fields=(entry,),
        )


@pytest.mark.parametrize("reason", ["NO_TRUST_ROWS", "NO_ALLOWED_SOURCE"])
def test_b06b_team_rule_field_unplanned_with_old_reasons_valid(reason: str) -> None:
    # A TEAM_RULE field whose rules are inactive or not allowed at planning time.
    entry = UnplannedField(field_name="office_hours", reason=UnplannedReason(reason))
    plan = _plan(
        requested_fields=("npi_type", "provider_name", "gender", "office_hours"),
        unplanned_fields=(entry,),
    )
    assert plan.unplanned_fields == (entry,)


def test_b07_updated_example_json_round_trip() -> None:
    plan = _plan()
    assert plan.supplement_version == SUPPLEMENT_VERSION
    assert json.loads(plan.model_dump_json())["supplement_version"] == SUPPLEMENT_VERSION
    assert SearchPlan.model_validate_json(plan.model_dump_json()) == plan


# Extra tests for Part 5 rules that no numbered case covers


@pytest.mark.parametrize("override", [{"npi": "12345"}, {"plan_version": ""}, {"case_id": ""}])
def test_sp_rule1_plan_header(override: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _plan(**override)


def test_sp_rule2_unknown_requested_field_refused() -> None:
    with pytest.raises(ValidationError, match="unknown field"):
        _plan(requested_fields=("npi_type", "provider_name", "gender", "license_number", "fax"))


def test_sp_rule2_duplicate_requested_field_refused() -> None:
    with pytest.raises(ValidationError):
        _plan(requested_fields=("npi_type", "provider_name", "gender", "license_number", "gender"))


def test_sp_rule3_unplanned_field_not_requested_refused() -> None:
    with pytest.raises(ValidationError):
        _plan(
            unplanned_fields=(
                UnplannedField(field_name="license_number", reason=UnplannedReason.PENDING_MENTOR),
                UnplannedField(field_name="license_status", reason=UnplannedReason.PENDING_MENTOR),
            )
        )


def test_sp_rule3_unplanned_field_twice_refused() -> None:
    entry = UnplannedField(field_name="license_number", reason=UnplannedReason.PENDING_MENTOR)
    with pytest.raises(ValidationError):
        _plan(unplanned_fields=(entry, entry))


def test_sp_rule5_empty_task_fields_refused() -> None:
    with pytest.raises(ValidationError):
        _task(fields=(), trust_weights={})


def test_sp_rule5_repeated_task_field_refused() -> None:
    with pytest.raises(ValidationError):
        _task(fields=("npi_type", "npi_type"), trust_weights={"npi_type": 0.85})


def test_sp_rule7_extra_weight_refused() -> None:
    with pytest.raises(ValidationError):
        _task(trust_weights={"npi_type": 0.85, "provider_name": 0.3, "gender": 0.3, "degree": 0.5})


def test_sp_rule7_weight_of_one_valid() -> None:
    task = _task(trust_weights={"npi_type": 1, "provider_name": 0.3, "gender": 0.3})
    assert task.trust_weights["npi_type"] == 1


@pytest.mark.parametrize("params", [{"": "x"}, {"npi": ""}])
def test_sp_rule8_empty_param_key_or_value_refused(params: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        _task(search_params=params)


@pytest.mark.parametrize(
    "key", ["api_key", "API_KEY", "TOKEN", "auth_token", "client_secret", "db_password"]
)
def test_sp_rule9_secret_keys_refused_and_value_hidden(key: str) -> None:
    with pytest.raises(ValidationError, match="secrets not allowed") as caught:
        _task(search_params={"npi": "1013489194", key: "s3cr3t-VALUE"})
    assert "s3cr3t-VALUE" not in str(caught.value)


def test_sp_rule9_secret_value_hidden_in_plan_errors() -> None:
    with pytest.raises(ValidationError) as caught:
        SearchPlan.model_validate(
            {
                "case_id": "C",
                "npi": "1013489194",
                "case_type": "TARGETED",
                "gold_version": "g",
                "trust_matrix_version": "t",
                "supplement_version": "s",
                "plan_version": "p",
                "requested_fields": ["gender"],
                "tasks": [
                    {
                        "task_id": "nppes:identity",
                        "source_id": "nppes",
                        "data_group": "IDENTITY",
                        "fields": ["gender"],
                        "trust_weights": {"gender": 0.3},
                        "search_params": {"password": "s3cr3t-VALUE"},
                        "origin": "TRUST_MATRIX",
                    }
                ],
                "skipped_sources": [],
                "unplanned_fields": [],
            }
        )
    assert "s3cr3t-VALUE" not in str(caught.value)


def test_sp_mappings_are_read_only() -> None:
    task = _task()
    with pytest.raises(TypeError):
        task.trust_weights["gender"] = 1.0  # type: ignore[index]
    with pytest.raises(TypeError):
        task.search_params["npi"] = "x"  # type: ignore[index]


def test_sp_task_lookup() -> None:
    plan = _plan()
    assert plan.task(SourceId.NPPES, DataGroup.IDENTITY) is plan.tasks[0]
    with pytest.raises(KeyError):
        plan.task(SourceId.CAQH, DataGroup.IDENTITY)


def test_sp_tasks_for_unplanned_field_is_empty() -> None:
    assert _plan().tasks_for_field("license_number") == ()


def test_sp_discovery_task_and_skip_detail_valid() -> None:
    discovery = _task(
        task_id="google_search:location",
        source_id=SourceId.GOOGLE_SEARCH,
        data_group=DataGroup.LOCATION,
        fields=("website",),
        trust_weights={"website": 0.5},
        search_params={"query": "Jane Doe LMHC Boston"},
        origin=TaskOrigin.DISCOVERY,
    )
    skip = SkippedSource(
        source_id=SourceId.CAQH,
        data_group=DataGroup.IDENTITY,
        reason=SkipReason.OUT_OF_COVERAGE,
        detail="not in CAQH extract",
    )
    plan = _plan(
        case_type=CaseType.COVERAGE,
        requested_fields=("npi_type", "provider_name", "gender", "license_number", "website"),
        tasks=(_task(), discovery),
        skipped_sources=(skip,),
    )
    assert plan.tasks_for_field("website") == (discovery,)


def test_sp_extra_keys_refused() -> None:
    with pytest.raises(ValidationError):
        _task(score=0.9)
    with pytest.raises(ValidationError):
        _plan(route="HITL")


# --- Part 6: validation report (docs/specs/01-contracts-02.md, updated by 01c Part D) ---

SAMPLE_REPORT = FIXTURES / "sample_report.json"
ADDR = "addr:22 elm st|springfield ma 01103"


def _sample() -> dict[str, Any]:
    """A fresh copy of the hand-checked sample report."""
    data: dict[str, Any] = json.loads(SAMPLE_REPORT.read_text(encoding="utf-8"))
    return data


def _load(data: dict[str, Any]) -> ValidationReport:
    return ValidationReport.model_validate(data)


def _entry(data: dict[str, Any], index: int) -> dict[str, Any]:
    entry: dict[str, Any] = data["validations"][index]
    return entry


def _row(data: dict[str, Any], entry: int, row: int) -> dict[str, Any]:
    found: dict[str, Any] = _entry(data, entry)["validation_rows"][row]
    return found


DEGREE, LOCATIONS, PHONE, LICENSE = 0, 1, 2, 3


def test_r01_sample_is_valid() -> None:
    report = _load(_sample())
    assert [e.field for e in report.validations] == [
        "degree",
        "practice_locations",
        "phone",
        "license_number",
    ]


def test_r02_totals_come_from_entries() -> None:
    report = _load(_sample())
    assert report.total_validations == 4
    assert report.total_conflicts == 1


def test_r03_unknown_field_names_the_entry() -> None:
    data = _sample()
    _entry(data, DEGREE)["field"] = "fax"
    with pytest.raises(ValidationError, match="fax/HPHC"):
        _load(data)


def test_r04_duplicate_entry_refused() -> None:
    data = _sample()
    data["validations"].insert(1, copy.deepcopy(_entry(data, DEGREE)))
    with pytest.raises(ValidationError, match="duplicate entry"):
        _load(data)


def test_r05_degree_mode_must_be_one_to_one() -> None:
    data = _sample()
    _entry(data, DEGREE)["comparison_mode"] = "BY_LOCATION"
    with pytest.raises(ValidationError, match="mode must be ONE_TO_ONE"):
        _load(data)


def test_r06_only_practice_locations_may_be_set() -> None:
    data = _sample()
    _entry(data, PHONE)["comparison_mode"] = "SET"
    with pytest.raises(ValidationError, match="only practice_locations may be SET"):
        _load(data)


def test_r07_one_to_one_needs_exactly_one_row() -> None:
    data = _sample()
    extra = copy.deepcopy(_row(data, DEGREE, 0))
    extra["validation_row_id"] = "degree:provider-2"
    _entry(data, DEGREE)["validation_rows"].append(extra)
    with pytest.raises(ValidationError, match="ONE_TO_ONE needs exactly one row"):
        _load(data)


def test_r08_one_to_one_row_has_no_location_group() -> None:
    data = _sample()
    _row(data, DEGREE, 0)["location_group_id"] = "PL-0001"
    with pytest.raises(ValidationError):
        _load(data)


def test_r09_one_to_one_row_id_must_be_provider() -> None:
    data = _sample()
    _row(data, DEGREE, 0)["validation_row_id"] = "degree:3038479374"
    with pytest.raises(ValidationError, match="must be 'degree:provider'"):
        _load(data)


def test_r10_by_location_needs_set_entry() -> None:
    data = _sample()
    del data["validations"][LOCATIONS]
    with pytest.raises(ValidationError):
        _load(data)


def test_r11_set_entry_must_come_first() -> None:
    data = _sample()
    entries = data["validations"]
    entries[LOCATIONS], entries[PHONE] = entries[PHONE], entries[LOCATIONS]
    with pytest.raises(ValidationError, match="SET must come first"):
        _load(data)


def test_r12_by_location_group_must_be_in_set() -> None:
    data = _sample()
    row = _row(data, PHONE, 0)
    row.update(
        validation_row_id="phone:PL-0002",
        location_group_id="PL-0002",
        directory_location_id="PL-0002",
    )
    with pytest.raises(ValidationError):
        _load(data)


def test_r13_by_location_context_must_match_set() -> None:
    data = _sample()
    _row(data, PHONE, 0)["location_context"]["display_address"] = "100 MAIN STREET"
    with pytest.raises(ValidationError):
        _load(data)


def test_r14_addr_row_has_no_directory_location() -> None:
    data = _sample()
    _row(data, LOCATIONS, 1)["directory_location_id"] = "PL-0009"
    with pytest.raises(ValidationError):
        _load(data)


def test_r15_confirmed_row_reason_must_fit() -> None:
    data = _sample()
    _row(data, DEGREE, 0)["reason_code"] = "NO_VALUE"
    with pytest.raises(ValidationError):
        _load(data)


def test_r16_cannot_be_verified_has_no_recommendation() -> None:
    data = _sample()
    _row(data, PHONE, 1)["recommended_value"] = "(413) 555-0100"
    with pytest.raises(ValidationError):
        _load(data)


def test_r17_discrepancy_needs_recommendation() -> None:
    data = _sample()
    _row(data, PHONE, 0)["recommended_value"] = None
    with pytest.raises(ValidationError):
        _load(data)


def test_r18_score_above_one_refused() -> None:
    data = _sample()
    _row(data, DEGREE, 0)["confidence"]["score"] = 1.4
    with pytest.raises(ValidationError):
        _load(data)


def test_r19_unscored_with_score_refused() -> None:
    data = _sample()
    _row(data, LOCATIONS, 1)["confidence"]["score"] = 0.5
    with pytest.raises(ValidationError):
        _load(data)


def test_r20_factors_missing_recency_refused() -> None:
    data = _sample()
    del _row(data, DEGREE, 0)["confidence"]["factors"]["recency"]
    with pytest.raises(ValidationError):
        _load(data)


def test_r21_row_source_must_be_in_entry_sources() -> None:
    data = _sample()
    _row(data, LOCATIONS, 0)["evidence_sources"].append("nppes")
    with pytest.raises(ValidationError):
        _load(data)


def test_r22_finding_keys_one_per_row_in_order() -> None:
    report = _load(_sample())
    keys = report.finding_keys()
    row_ids = [row.validation_row_id for e in report.validations for row in e.validation_rows]
    assert len(keys) == 6
    assert [k.row_id() for k in keys] == row_ids
    assert keys[0] == FindingKey.for_provider("degree", "HPHC")
    assert keys[2].is_reported_only()


def test_r23_json_round_trip() -> None:
    report = _load(_sample())
    assert ValidationReport.model_validate_json(report.model_dump_json()) == report


def test_r24_report_is_frozen() -> None:
    row = _load(_sample()).validations[0].validation_rows[0]
    with pytest.raises(ValidationError):
        row.gold_value = "MD"


def test_r25_typed_in_totals_must_match() -> None:
    data = _sample()
    data["total_conflicts"] = 9
    with pytest.raises(ValidationError):
        _load(data)
    good = _sample()
    good.update(
        total_validations=4,
        total_conflicts=1,
        conflicts=[{"field": "phone", "representation": "HPHC"}],
    )
    assert _load(good).total_conflicts == 1


# Acceptance cases D1-D9 (docs/specs/01c-contract-updates.md Part D)


def _office_hours_entry(data: dict[str, Any]) -> dict[str, Any]:
    """The phone entry, renamed to office_hours (a TEAM_RULE BY_LOCATION field)."""
    entry = copy.deepcopy(_entry(data, PHONE))
    entry["field"] = "office_hours"
    for row in entry["validation_rows"]:
        row["validation_row_id"] = f"office_hours:{row['location_group_id']}"
    return entry


def test_d01_updated_sample_is_valid() -> None:
    report = _load(_sample())
    assert report.supplement_version == "panda-supplement-sample-v1"
    license_entry = report.validations[LICENSE]
    assert license_entry.sources == ()
    row = license_entry.validation_rows[0]
    assert row.validation_status is ValidationStatus.CANNOT_BE_VERIFIED
    assert row.reason_code is ReasonCode.NO_SOURCE_RULE


def test_d02_empty_supplement_version_refused() -> None:
    data = _sample()
    data["supplement_version"] = ""
    with pytest.raises(ValidationError) as caught:
        _load(data)
    errors = caught.value.errors()
    assert [(e["loc"], e["type"]) for e in errors] == [
        (("supplement_version",), "string_too_short")
    ]


def test_d03_confirmed_with_no_source_rule_refused() -> None:
    data = _sample()
    _row(data, LICENSE, 0)["validation_status"] = "CONFIRMED"
    with pytest.raises(ValidationError, match="reason NO_SOURCE_RULE is not allowed for CONFIRMED"):
        _load(data)


def test_d04_fatal_flaw_with_no_source_rule_refused() -> None:
    data = _sample()
    _row(data, LICENSE, 0)["validation_status"] = "FATAL_FLAW"
    with pytest.raises(
        ValidationError, match="reason NO_SOURCE_RULE is not allowed for FATAL_FLAW"
    ):
        _load(data)


def test_d05_client_rule_field_with_no_source_rule_refused() -> None:
    data = _sample()
    _row(data, DEGREE, 0).update(
        validation_status="CANNOT_BE_VERIFIED",
        reason_code="NO_SOURCE_RULE",
        recommended_value=None,
    )
    with pytest.raises(ValidationError, match="NO_SOURCE_RULE is only for PENDING_MENTOR fields"):
        _load(data)


def test_d06_pending_mentor_field_must_use_no_source_rule() -> None:
    data = _sample()
    _row(data, LICENSE, 0)["reason_code"] = "NO_VALUE"
    with pytest.raises(
        ValidationError, match="PENDING_MENTOR field must be CANNOT_BE_VERIFIED with NO_SOURCE_RULE"
    ):
        _load(data)


def test_d07_rule_origin_read_from_catalog() -> None:
    data = _sample()
    report = _load(data)
    assert report.validations[LICENSE].rule_origin is Coverage.PENDING_MENTOR
    assert report.validations[DEGREE].rule_origin is Coverage.CLIENT_RULE
    office_hours = ValidationEntry.model_validate(_office_hours_entry(data))
    assert office_hours.rule_origin is Coverage.TEAM_RULE


def test_d07b_rule_origin_is_written_to_json() -> None:
    dumped = json.loads(_load(_sample()).model_dump_json())
    origins = [(e["field"], e["rule_origin"]) for e in dumped["validations"]]
    assert origins == [
        ("degree", "CLIENT_RULE"),
        ("practice_locations", "CLIENT_RULE"),
        ("phone", "CLIENT_RULE"),
        ("license_number", "PENDING_MENTOR"),
    ]


def test_d08_typed_in_rule_origin_must_match_catalog() -> None:
    # Same behaviour as typed-in totals (test_r25): a wrong value is refused,
    # a matching one is accepted.
    data = _sample()
    _entry(data, DEGREE)["rule_origin"] = "TEAM_RULE"
    with pytest.raises(ValidationError, match="rule_origin is worked out from the field catalog"):
        _load(data)
    good = _sample()
    _entry(good, DEGREE)["rule_origin"] = "CLIENT_RULE"
    _entry(good, LICENSE)["rule_origin"] = "PENDING_MENTOR"
    assert _load(good).validations[DEGREE].rule_origin is Coverage.CLIENT_RULE


def test_d08b_report_json_with_rule_origin_round_trips() -> None:
    report = _load(_sample())
    assert ValidationReport.model_validate_json(report.model_dump_json()) == report


def _degree_without_sources(data: dict[str, Any]) -> dict[str, Any]:
    """Empty the degree entry's sources (and its row's citations, or rule 7 fires first)."""
    _entry(data, DEGREE)["sources"] = []
    row = _row(data, DEGREE, 0)
    row["evidence_sources"] = []
    return row


def test_d09_empty_sources_with_confirmed_row_refused() -> None:
    data = _sample()
    assert _degree_without_sources(data)["validation_status"] == "CONFIRMED"
    with pytest.raises(
        ValidationError, match="sources are empty, so every row must be CANNOT_BE_VERIFIED"
    ):
        _load(data)


def test_d10_empty_sources_with_cannot_be_verified_rows_valid() -> None:
    data = _sample()
    _degree_without_sources(data).update(
        validation_status="CANNOT_BE_VERIFIED",
        reason_code="NOT_CORROBORATED",
        recommended_value=None,
    )
    entry = _load(data).validations[DEGREE]
    assert entry.sources == ()
    assert entry.rule_origin is Coverage.CLIENT_RULE


# Extra tests for Part 6 rules that no numbered case covers


@pytest.mark.parametrize(
    "override",
    [
        {"practitioner_npi": "12345"},
        {"trust_matrix_version": ""},
        {"report_id": ""},
        {"validated_at": "2026-11-20T15:00:00"},
    ],
)
def test_rp_rule1_report_header(override: dict[str, Any]) -> None:
    data = _sample()
    data.update(override)
    with pytest.raises(ValidationError):
        _load(data)


def test_rp_rule1_validated_at_stored_in_utc() -> None:
    data = _sample()
    data["validated_at"] = "2026-11-20T20:30:00+05:30"
    validated_at = _load(data).validated_at
    assert validated_at == datetime(2026, 11, 20, 15, 0, tzinfo=UTC)
    assert validated_at.utcoffset() == timedelta(0)


def test_rp_rule3_conflicts_list() -> None:
    assert _load(_sample()).conflicts == (ConflictRef(field="phone", representation="HPHC"),)


def test_rp_rule3_fatal_flaw_is_a_conflict() -> None:
    data = _sample()
    _entry(data, DEGREE)["status"] = "FATAL_FLAW"
    report = _load(data)
    assert report.total_conflicts == 2
    assert report.conflicts[0] == ConflictRef(field="degree", representation="HPHC")


def test_rp_rule4_schema_must_be_7() -> None:
    data = _sample()
    _entry(data, DEGREE)["schema"] = 6
    with pytest.raises(ValidationError):
        _load(data)


def test_rp_rule4_json_key_is_schema() -> None:
    dumped = json.loads(_load(_sample()).model_dump_json())
    assert dumped["validations"][0]["schema"] == 7
    assert "schema_version" not in dumped["validations"][0]


def test_rp_rule4_empty_representation_refused() -> None:
    data = _sample()
    _entry(data, DEGREE)["representation"] = ""
    with pytest.raises(ValidationError):
        _load(data)


def test_rp_rule6_entry_needs_a_row() -> None:
    data = _sample()
    _entry(data, PHONE)["validation_rows"] = []
    with pytest.raises(ValidationError):
        _load(data)


def test_rp_rule6_row_ids_unique() -> None:
    data = _sample()
    rows = _entry(data, LOCATIONS)["validation_rows"]
    rows.append(copy.deepcopy(rows[0]))
    with pytest.raises(ValidationError, match="rule 6"):
        _load(data)


def test_rp_rule11_set_row_id_must_match_group() -> None:
    data = _sample()
    _row(data, LOCATIONS, 0)["validation_row_id"] = "practice_locations:PL-9999"
    with pytest.raises(ValidationError, match="rule 11"):
        _load(data)


def test_rp_rule12_directory_id_must_equal_group() -> None:
    data = _sample()
    _row(data, LOCATIONS, 0)["directory_location_id"] = "PL-0002"
    with pytest.raises(ValidationError, match="rule 12"):
        _load(data)


def test_rp_rule13_fatal_flaw_accepts_any_other_reason() -> None:
    # Any reason except NO_SOURCE_RULE (see D4).
    data = _sample()
    row = _row(data, DEGREE, 0)
    row["validation_status"] = "FATAL_FLAW"
    row["reason_code"] = "NO_VALUE"
    assert _load(data).validations[0].validation_rows[0].reason_code is ReasonCode.NO_VALUE


def test_rp_rule15_scored_needs_a_score() -> None:
    data = _sample()
    _row(data, DEGREE, 0)["confidence"]["score"] = None
    with pytest.raises(ValidationError):
        _load(data)


@pytest.mark.parametrize(
    "change",
    [{"quality": 1.2}, {"luck": 0.5}, {"recency": -0.1}],
)
def test_rp_rule16_bad_factors_refused(change: dict[str, float]) -> None:
    data = _sample()
    _row(data, DEGREE, 0)["confidence"]["factors"].update(change)
    with pytest.raises(ValidationError):
        _load(data)


def test_rp_rule9_applies_per_representation() -> None:
    data = _sample()
    rep_b = copy.deepcopy(_entry(data, DEGREE))
    rep_b["representation"] = "REP_B"
    data["validations"].append(rep_b)
    report = _load(data)
    assert report.total_validations == 5
    assert report.finding_keys()[-1] == FindingKey.for_provider("degree", "REP_B")


def test_rp_location_group_provider_refused() -> None:
    data = _sample()
    _row(data, LOCATIONS, 0).update(
        validation_row_id="practice_locations:provider",
        location_group_id="provider",
        directory_location_id="provider",
    )
    with pytest.raises(ValidationError):
        _load(data)


def test_rp_location_group_empty_addr_refused() -> None:
    data = _sample()
    _row(data, LOCATIONS, 1).update(
        validation_row_id="practice_locations:addr:", location_group_id="addr:"
    )
    with pytest.raises(ValidationError):
        _load(data)


def test_rp_location_row_needs_a_group() -> None:
    data = _sample()
    _row(data, LOCATIONS, 0).update(location_group_id=None, directory_location_id=None)
    with pytest.raises(ValidationError):
        _load(data)


def test_rp_old_sample_fields_refused() -> None:
    data = _sample()
    _entry(data, DEGREE)["conflict_flag"] = False
    with pytest.raises(ValidationError):
        _load(data)


def test_rp_rule19_error_names_entry_and_rule() -> None:
    data = _sample()
    _row(data, DEGREE, 0)["reason_code"] = "NO_VALUE"
    with pytest.raises(ValidationError) as caught:
        _load(data)
    text = str(caught.value)
    assert "degree/HPHC" in text
    assert "rule 13" in text
    assert caught.value.error_count() == 1


def test_rp_sample_fixture_is_made_up() -> None:
    # Guard: the fixture must stay hand-made, never a copy of seed data.
    assert _sample()["practitioner_npi"] == "1000000004"
    assert ADDR in {
        row.location_group_id for row in _load(_sample()).validations[2].validation_rows
    }


# --- spec 04 Part A: NOT_COMPARABLE and AMBIGUOUS_MATCH ---

_ADDR_ROW = 1  # the sample's practice_locations addr: row, CANNOT_BE_VERIFIED


@pytest.mark.parametrize("reason", ["NOT_COMPARABLE", "AMBIGUOUS_MATCH"])
def test_04a_new_reasons_valid_with_cannot_be_verified(reason: str) -> None:
    data = _sample()
    row = _row(data, LOCATIONS, _ADDR_ROW)
    assert row["validation_status"] == "CANNOT_BE_VERIFIED"
    row["reason_code"] = reason

    report = _load(data)

    assert report.validations[LOCATIONS].validation_rows[_ADDR_ROW].reason_code == reason


def test_04b_confirmed_with_not_comparable_refused() -> None:
    data = _sample()
    _row(data, DEGREE, 0)["reason_code"] = "NOT_COMPARABLE"
    with pytest.raises(ValidationError, match="reason NOT_COMPARABLE is not allowed for CONFIRMED"):
        _load(data)


def test_04c_discrepancy_with_ambiguous_match_refused() -> None:
    data = _sample()
    assert _row(data, PHONE, 0)["validation_status"] == "DISCREPANCY"
    _row(data, PHONE, 0)["reason_code"] = "AMBIGUOUS_MATCH"
    with pytest.raises(
        ValidationError, match="reason AMBIGUOUS_MATCH is not allowed for DISCREPANCY"
    ):
        _load(data)


def test_04d_new_reasons_only_with_cannot_be_verified() -> None:
    new = {ReasonCode("NOT_COMPARABLE"), ReasonCode("AMBIGUOUS_MATCH")}
    assert new <= ALLOWED_REASONS[ValidationStatus.CANNOT_BE_VERIFIED]
    assert not new & ALLOWED_REASONS[ValidationStatus.CONFIRMED]
    assert not new & ALLOWED_REASONS[ValidationStatus.DISCREPANCY]
