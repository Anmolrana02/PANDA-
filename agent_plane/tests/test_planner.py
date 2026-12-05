"""Tests for the planner (spec 03-evidence Part A): trust rules -> Search Plan."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from agent_plane.graph.checkpointer import make_serializer
from agent_plane.graph.eva.eva_planner import (
    PLANNER_VERSION,
    SEARCH_INPUT_SOURCES,
    PlannerConfigError,
    PlannerSettings,
    RuleVersionMismatch,
    build_search_plan,
    make_plan_step,
)
from agent_plane.graph.langgraph_flow import Step
from agent_plane.graph.run_case_graph import CaseRequest, run_case
from agent_plane.graph.state import CaseState
from agent_plane.tests.fake_adapters import fake_adapters
from common.aio import run_async
from common.evidence import DataGroup, SourceId
from common.field_catalog import all_fields
from common.search_plan import CaseType, SearchPlan, SkipReason, UnplannedReason
from common.states import AgentCaseState
from common.validation_report import ValidationReport
from data_plane.seed.load_seed import (
    SEED_DIR,
    SUPPLEMENT_PATH,
    TRUST_FILE,
    TRUST_PATH,
    load_active_rules,
    rule_versions,
)
from data_plane.stores.directory_store import LOCATION_COLUMNS, GoldRecord, get_gold_record
from data_plane.stores.report_store import CaseOutcome, SaveResult

FIXTURE_TRUST = Path(__file__).parent / "fixtures" / "rules_planner" / "trust.csv"
GOLD_MINI = Path(__file__).parents[2] / "data_plane" / "tests" / "fixtures" / "gold_mini"
NPI = "1000000101"
CAQH_NPPES = frozenset({SourceId.CAQH, SourceId.NPPES})
ALL_SOURCES = frozenset(SourceId)
WEBSITE, GOOGLE = SourceId.PROVIDER_WEBSITE, SourceId.GOOGLE_SEARCH
VAR = "PANDA_ENABLED_SOURCES"

_ID = DataGroup.IDENTITY
_LOC = DataGroup.LOCATION


def _state(
    fields: tuple[str, ...] | None = None,
    trust_path: Path = FIXTURE_TRUST,
    **changes: Any,
) -> CaseState:
    versions = rule_versions(trust_path, SUPPLEMENT_PATH)
    values: dict[str, Any] = {
        "case_id": "case-planner",
        "npi": NPI,
        "case_type": CaseType.TARGETED,
        "gold_version": "gold-sha256-000000000000",
        **versions,
        **changes,
    }
    if fields is not None:
        values["requested_fields"] = fields
    return CaseState(**values)


def _rules() -> list[dict[str, Any]]:
    return load_active_rules(FIXTURE_TRUST, SUPPLEMENT_PATH)


def _gold(*, web: Sequence[str | None] | None = None, **changes: Any) -> GoldRecord:
    """gold_mini's first provider. `changes` replaces columns (a location column gets the
    value at every office); `web` gives one web address per office."""
    record = get_gold_record(NPI, seed_dir=GOLD_MINI)
    values = dict(record.values)
    if web is not None:
        for column in LOCATION_COLUMNS:
            values[column] = [values[column][0]] * len(web)
        values["practice_location_id"] = [f"PL-{i}" for i in range(len(web))]
        values["web_address"] = list(web)
    offices = len(values["practice_location_id"])
    for column, value in changes.items():
        values[column] = [value] * offices if column in LOCATION_COLUMNS else value
    return GoldRecord(npi=NPI, gold_version=record.gold_version, values=values)


def _plan(
    fields: tuple[str, ...],
    enabled: frozenset[SourceId] = CAQH_NPPES,
    gold: GoldRecord | None = None,
) -> SearchPlan:
    return build_search_plan(_state(fields), _rules(), enabled, gold or _gold())


async def _call(step: Step, state: CaseState) -> dict[str, Any]:
    return await step(state)


def _unplanned(plan: SearchPlan) -> dict[str, UnplannedReason]:
    return {entry.field_name: entry.reason for entry in plan.unplanned_fields}


# --- A1-A3: settings ---


@pytest.mark.parametrize("env", [{}, {VAR: ""}, {VAR: "  "}])
def test_a1_enabled_sources_must_be_set(env: dict[str, str]) -> None:
    with pytest.raises(PlannerConfigError, match=VAR):
        PlannerSettings.from_env(env)


def test_a2_names_are_read_with_spaces_ignored() -> None:
    settings = PlannerSettings.from_env({VAR: "caqh, nppes"})
    assert settings.enabled_sources == CAQH_NPPES
    assert SEARCH_INPUT_SOURCES == ALL_SOURCES


def test_a3_unknown_name_lists_the_valid_values() -> None:
    with pytest.raises(PlannerConfigError) as err:
        PlannerSettings.from_env({VAR: "caqh,banana"})
    assert str(err.value) == (
        f"{VAR}: unknown source 'banana'; valid: caqh, nppes, provider_website, google_search"
    )


def test_a3_repeated_name_is_refused() -> None:
    with pytest.raises(PlannerConfigError) as err:
        PlannerSettings.from_env({VAR: "caqh,caqh"})
    assert str(err.value) == f"{VAR}: source listed more than once: caqh"


def test_a3_all_four_sources_may_be_enabled() -> None:
    settings = PlannerSettings.from_env({VAR: "caqh,nppes,provider_website,google_search"})
    assert settings.enabled_sources == ALL_SOURCES


# --- A4-A10: build_search_plan ---


def test_a4_tasks_fields_order_and_weights() -> None:
    plan = _plan(("degree", "provider_name", "phone"))

    assert [task.task_id for task in plan.tasks] == [
        "caqh:identity",
        "nppes:identity",
        "caqh:location",
    ]
    caqh_id, nppes_id, caqh_loc = plan.tasks
    assert caqh_id.fields == ("degree", "provider_name")
    assert dict(caqh_id.trust_weights) == {"degree": 0.85, "provider_name": 0.85}
    assert nppes_id.fields == ("degree", "provider_name")
    assert dict(nppes_id.trust_weights) == {"degree": 0.30, "provider_name": 0.30}
    assert caqh_loc.fields == ("phone",)
    assert dict(caqh_loc.trust_weights) == {"phone": 0.85}
    assert all(task.origin == "TRUST_MATRIX" for task in plan.tasks)
    assert plan.unplanned_fields == ()


def test_a5_rule_sources_not_enabled_are_skipped_once_per_group() -> None:
    plan = _plan(("degree", "provider_name", "phone"))

    skipped = [(s.source_id, s.data_group, s.reason) for s in plan.skipped_sources]
    assert skipped == [
        (SourceId.PROVIDER_WEBSITE, _ID, SkipReason.NOT_ALLOWED),
        (SourceId.GOOGLE_SEARCH, _LOC, SkipReason.NOT_ALLOWED),
    ]


def test_a6_unplanned_reasons() -> None:
    plan = _plan(("license_number", "practice_organization", "gender"))

    assert plan.tasks == ()
    assert _unplanned(plan) == {
        "license_number": UnplannedReason.PENDING_MENTOR,
        "practice_organization": UnplannedReason.NO_ALLOWED_SOURCE,
        "gender": UnplannedReason.NO_TRUST_ROWS,
    }


def test_a7_inactive_client_row_lets_the_supplement_rule() -> None:
    plan = _plan(("npi_type",))

    assert dict(plan.task(SourceId.CAQH, _ID).trust_weights) == {"npi_type": 0.60}
    assert dict(plan.task(SourceId.NPPES, _ID).trust_weights) == {"npi_type": 0.85}


def test_a8_search_params_are_exactly_the_npi() -> None:
    plan = _plan(("degree", "provider_name", "phone", "npi_type"))

    assert plan.tasks
    for task in plan.tasks:
        assert dict(task.search_params) == {"npi": NPI}


def test_a9_same_inputs_give_an_equal_plan() -> None:
    fields = ("phone", "degree", "npi_type", "gender", "license_number")
    first, second = _plan(fields), _plan(fields)

    assert first == second
    assert first.plan_version == PLANNER_VERSION == "planner-v2"
    state = _state(fields)
    assert first.requested_fields == fields
    assert (first.case_id, first.npi, first.case_type) == (state.case_id, NPI, state.case_type)
    assert first.trust_matrix_version == state.trust_matrix_version
    assert first.supplement_version == state.supplement_version
    assert first.gold_version == state.gold_version


def test_a10_different_scores_for_one_field_are_refused() -> None:
    rules = [
        {**row, "trust_score": "0.60"}
        if row["canonical_field_name"] == "last_name" and row["source_system"] == "CAQH"
        else row
        for row in _rules()
    ]

    with pytest.raises(ValueError) as err:
        build_search_plan(_state(("provider_name",)), rules, CAQH_NPPES, _gold())
    assert str(err.value) == "provider_name: caqh gives different trust scores for its trust names"


def test_a10_unknown_source_system_is_refused() -> None:
    degree = next(row for row in _rules() if row["canonical_field_name"] == "degree")
    rules = [*_rules(), {**degree, "source_system": "Fax"}]

    with pytest.raises(ValueError) as err:
        build_search_plan(_state(("degree",)), rules, CAQH_NPPES, _gold())
    assert str(err.value) == "unknown source_system in trust rules: 'Fax'"


def test_a10_missing_trust_score_is_refused() -> None:
    rules = [
        {**row, "trust_score": None} if row["canonical_field_name"] == "degree" else row
        for row in _rules()
    ]

    with pytest.raises(ValueError) as err:
        build_search_plan(_state(("degree",)), rules, CAQH_NPPES, _gold())
    assert str(err.value) == "degree: caqh trust_score is not a number: None"


# --- A11-A12: the step ---


def test_a11_the_step_plans_the_case() -> None:
    state = _state(("degree", "provider_name", "phone"))
    step = make_plan_step(CAQH_NPPES, FIXTURE_TRUST, SUPPLEMENT_PATH, _gold())

    result = run_async(_call(step, state))

    assert result["status"] is AgentCaseState.PLANNED
    assert result["search_plan"] == build_search_plan(state, _rules(), CAQH_NPPES, _gold())


def test_a12_a_changed_rule_version_is_refused() -> None:
    state = _state(("degree",), trust_matrix_version="client-some-other-version")
    step = make_plan_step(CAQH_NPPES, FIXTURE_TRUST, SUPPLEMENT_PATH, _gold())

    with pytest.raises(RuleVersionMismatch) as err:
        run_async(_call(step, state))
    assert str(err.value) == (
        "trust_matrix_version: the case pinned 'client-some-other-version' "
        "but the rule files have 'client-planner-test-v1'"
    )


# --- A13: the real rules ---


@pytest.mark.seed
@pytest.mark.skipif(not (SEED_DIR / TRUST_FILE).is_file(), reason=f"seed CSV absent: {TRUST_FILE}")
def test_a13_real_rules_all_29_fields() -> None:
    fields = tuple(spec.name for spec in all_fields())
    state = _state(fields, trust_path=TRUST_PATH)

    plan = build_search_plan(
        state, load_active_rules(TRUST_PATH, SUPPLEMENT_PATH), CAQH_NPPES, _gold()
    )

    sizes = [(task.task_id, len(task.fields)) for task in plan.tasks]
    assert sizes == [("caqh:identity", 10), ("nppes:identity", 5), ("caqh:location", 13)]
    pending = (
        "accreditation_status",
        "network_participation",
        "license_status",
        "license_number",
        "expiration_date",
    )
    expected = dict.fromkeys(pending, UnplannedReason.PENDING_MENTOR)
    expected["practice_organization"] = UnplannedReason.NO_ALLOWED_SOURCE
    assert _unplanned(plan) == expected
    skipped = [(s.source_id, s.data_group) for s in plan.skipped_sources]
    assert skipped == [
        (SourceId.PROVIDER_WEBSITE, _ID),
        (SourceId.GOOGLE_SEARCH, _ID),
        (SourceId.PROVIDER_WEBSITE, _LOC),
        (SourceId.GOOGLE_SEARCH, _LOC),
    ]


# --- A14 (beyond the spec): run_case uses the planner ---


class _Store:
    def __init__(self) -> None:
        self.staged: dict[str, tuple[dict[str, Any], ...]] = {}

    async def save(
        self, report: ValidationReport, outcome: CaseOutcome | None = None
    ) -> SaveResult:
        return SaveResult.SAVED

    async def save_staged_actions(self, case_id: str, actions: Sequence[Mapping[str, Any]]) -> None:
        self.staged[case_id] = tuple(dict(a) for a in actions)


def test_a14_run_case_saves_the_planners_plan() -> None:
    final = run_async(
        run_case(
            CaseRequest(npi=NPI, case_id="case-a14"),
            saver=InMemorySaver(serde=make_serializer()),
            store=_Store(),
            representation="HPHC",
            seed_dir=GOLD_MINI,
            trust_path=FIXTURE_TRUST,
            supplement_path=SUPPLEMENT_PATH,
            enabled_sources=CAQH_NPPES,
            adapters=fake_adapters(),
        )
    )

    assert final.status is AgentCaseState.HITL_PENDING
    assert final.search_plan == build_search_plan(final, _rules(), CAQH_NPPES, _gold())
    assert final.search_plan.tasks


# --- spec 06 Part A: search inputs for the web sources ---


def _params(plan: SearchPlan, source: SourceId, group: DataGroup) -> dict[str, str]:
    return dict(plan.task(source, group).search_params)


def _skips(plan: SearchPlan, source: SourceId) -> list[tuple[DataGroup, SkipReason]]:
    return [(s.data_group, s.reason) for s in plan.skipped_sources if s.source_id is source]


def test_06a1_website_params_come_from_gold() -> None:
    plan = _plan(("degree",), ALL_SOURCES)

    assert _params(plan, WEBSITE, _ID) == {
        "urls": '["https://clinic.example.org"]',
        "provider_name": "Jamie Example",
        "last_name": "Example",
    }


def test_06a2_urls_are_cleaned_deduplicated_and_at_most_three() -> None:
    gold = _gold(
        web=[
            " WWW.Clinic.Example.org/ ",
            "https://www.clinic.example.org",
            "not a url",
            "nodot",
            "ftp://files.example.org",
            None,
            "http://Other.Example.org/Team/",
            "third.example.org",
            "fourth.example.org",
        ]
    )

    plan = _plan(("degree",), ALL_SOURCES, gold)

    assert json.loads(_params(plan, WEBSITE, _ID)["urls"]) == [
        "https://www.clinic.example.org",
        "http://other.example.org/Team",
        "https://third.example.org",
    ]


def test_06a3_no_web_address_skips_the_website_once_per_group() -> None:
    plan = _plan(("degree", "practice_organization"), ALL_SOURCES, _gold(web_address=None))

    assert _skips(plan, WEBSITE) == [
        (_ID, SkipReason.NO_SEARCH_INPUT),
        (_LOC, SkipReason.NO_SEARCH_INPUT),
    ]
    assert all(task.source_id is not WEBSITE for task in plan.tasks)
    assert plan.unplanned_fields == ()  # CAQH and Google still serve them


def test_06a3_a_field_left_with_no_source_is_unplanned() -> None:
    plan = _plan(("practice_organization",), frozenset({WEBSITE}), _gold(web_address=None))

    assert plan.tasks == ()
    assert _unplanned(plan) == {"practice_organization": UnplannedReason.NO_ALLOWED_SOURCE}
    assert (_LOC, SkipReason.NO_SEARCH_INPUT) in _skips(plan, WEBSITE)


def test_06a3_no_last_name_skips_the_website() -> None:
    plan = _plan(("degree",), ALL_SOURCES, _gold(last_name=None))

    assert _skips(plan, WEBSITE) == [(_ID, SkipReason.NO_SEARCH_INPUT)]


def test_06a4_google_params_come_from_gold() -> None:
    plan = _plan(("phone",), ALL_SOURCES)

    assert _params(plan, GOOGLE, _LOC) == {
        "query": "Jamie Example MD Springfield MA",
        "provider_name": "Jamie Example",
        "last_name": "Example",
        "zips": '["01103"]',
        "cities": '["Springfield"]',
    }


def test_06a4_a_missing_degree_or_state_is_left_out_of_the_query() -> None:
    plan = _plan(("phone",), ALL_SOURCES, _gold(degree=None, provider_state=None))

    assert _params(plan, GOOGLE, _LOC)["query"] == "Jamie Example Springfield"


@pytest.mark.parametrize("column", ["first_name", "last_name", "provider_city"])
def test_06a4_google_needs_first_name_last_name_and_city(column: str) -> None:
    plan = _plan(("phone",), ALL_SOURCES, _gold(**{column: None}))

    assert _skips(plan, GOOGLE) == [(_LOC, SkipReason.NO_SEARCH_INPUT)]
    assert all(task.source_id is not GOOGLE for task in plan.tasks)


def test_06a5_caqh_and_nppes_params_are_still_only_the_npi() -> None:
    plan = _plan(("degree", "phone"), ALL_SOURCES)

    for task in plan.tasks:
        if task.source_id in CAQH_NPPES:
            assert dict(task.search_params) == {"npi": NPI}


@pytest.mark.seed
@pytest.mark.skipif(not (SEED_DIR / TRUST_FILE).is_file(), reason=f"seed CSV absent: {TRUST_FILE}")
def test_06a6_real_rules_with_all_four_sources_make_seven_tasks() -> None:
    fields = tuple(spec.name for spec in all_fields())
    state = _state(fields, trust_path=TRUST_PATH)
    rules = load_active_rules(TRUST_PATH, SUPPLEMENT_PATH)

    plan = build_search_plan(state, rules, ALL_SOURCES, _gold())

    assert [task.task_id for task in plan.tasks] == [
        "caqh:identity",
        "nppes:identity",
        "provider_website:identity",
        "google_search:identity",
        "caqh:location",
        "provider_website:location",
        "google_search:location",
    ]
    assert "practice_organization" not in _unplanned(plan)
    assert plan.tasks_for_field("practice_organization")
