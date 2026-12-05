"""Tests for the scoring engine (spec 05-scoring Part B).

Rules are made up in the shape of the real trust rows (text values, parsed
weights and actions). Cases are built with the spec 04 Part D test builders.
"""

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from agent_plane.evs.adapters.base import EvidenceRequest, unavailable_bundle
from agent_plane.evs.adapters.caqh import CaqhAdapter
from agent_plane.graph.eva.eva_planner import build_search_plan
from agent_plane.graph.scoring.acl_engine import (
    POLICY_PATH,
    ConfidencePolicy,
    FieldSettings,
    action_for,
    case_score_for,
    field_settings,
    load_policy,
    score_report,
    score_row,
)
from agent_plane.graph.state import CaseState, ScoreBand
from agent_plane.graph.validation.comparators import ComparisonOutcome
from agent_plane.graph.validation.validation_agent import build_report
from agent_plane.tests.test_validation import (
    GOLD_VERSION,
    LOCATION_WEIGHTS,
    NOW,
    _a,
    _entry,
    _gold,
    _gold_office,
    _office,
    _only_row,
    _plan,
    _row_at,
    _state,
    _task,
)
from common.aio import run_async
from common.evidence import (
    AssertionStatus,
    EvidenceAssertion,
    QualityLabel,
    SourceId,
)
from common.field_catalog import get_field
from common.search_plan import CaseType
from common.states import AgentCaseState
from common.validation_report import (
    Confidence,
    ValidationReport,
    ValidationRow,
    ValidationStatus,
)
from data_plane.seed.load_seed import (
    CAQH_FILE,
    GOLD_FILE,
    SEED_DIR,
    load_active_rules,
    load_gold,
    rule_versions,
)
from data_plane.stores.directory_store import GoldRecord

CAQH, NPPES = SourceId.CAQH, SourceId.NPPES
WEBSITE, GOOGLE = SourceId.PROVIDER_WEBSITE, SourceId.GOOGLE_SEARCH
V, O = ValidationStatus, ComparisonOutcome
REPRESENTATION = "HPHC"
WEIGHTS = {
    "authority": 0.2,
    "recency": 0.2,
    "quality": 0.25,
    "reliability": 0.2,
    "corroboration": 0.15,
}
ALL_ACTIONS = ["AUTO_CLOSE", "RECOMMEND_UPDATE", "HITL", "PROVIDER_OUTREACH", "EXPERT"]
VALIDATED_AT = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
TODAY = VALIDATED_AT.date()


def _rule(
    name: str,
    source: SourceId = CAQH,
    *,
    trust: str = "0.85",
    claims: str = "Medium",
    fresh: str = "30",
    tier: str = "tier_1",
    review: str = "false",
    weights: Mapping[str, float] = WEIGHTS,
    actions: Sequence[str] = ALL_ACTIONS,
) -> dict[str, Any]:
    """One active trust row, as load_active_rules returns it (text values)."""
    return {
        "canonical_field_name": name,
        "source_system": source.trust_matrix_name,
        "trust_score": trust,
        "claims_support": claims,
        "freshness_days": fresh,
        "acl_sensitivity_tier": tier,
        "human_review_required": review,
        "acl_effective_weights": dict(weights),
        "acl_allowed_actions": list(actions),
        "is_active": "true",
    }


def _policy() -> ConfidencePolicy:
    return load_policy()


def _found(
    source: SourceId,
    field: str,
    raw: str,
    age_days: int | None = 0,
    quality: QualityLabel = QualityLabel.STATED,
) -> EvidenceAssertion:
    item = _a(source, field, raw)
    updated = None if age_days is None else TODAY - timedelta(days=age_days)
    return item.model_copy(update={"source_last_update": updated, "quality_label": quality})


def _row(status: ValidationStatus = V.CONFIRMED) -> ValidationRow:
    reason = {V.CONFIRMED: "VALUE_MATCH", V.DISCREPANCY: "VALUE_MISMATCH"}[status]
    return ValidationRow.model_validate(
        {
            "validation_row_id": "degree:provider",
            "comparison_type": "MATCHED" if status is V.CONFIRMED else "VALUE_MISMATCH",
            "validation_status": status.value,
            "reason_code": reason,
            "recommended_value": None if status is V.CONFIRMED else "MD",
            "confidence": {"scored": False, "action": "HITL"},
        }
    )


def _score_one(
    rules: Sequence[Mapping[str, Any]],
    winner: EvidenceAssertion,
    others: Sequence[tuple[EvidenceAssertion, ComparisonOutcome]] = (),
    field: str = "degree",
    row: ValidationRow | None = None,
    rank: int = 1,
) -> Confidence:
    return score_row(field, row or _row(), winner, others, rules, _policy(), VALIDATED_AT, rank)


def _settings(**overrides: Any) -> FieldSettings:
    data: dict[str, Any] = {
        "tier": "tier_1",
        "freshness_days": 30,
        "allowed_actions": frozenset(ALL_ACTIONS),
        "human_review_required": False,
    }
    data.update(overrides)
    return FieldSettings(**data)


def _scored_case(
    gold: GoldRecord, state: CaseState, rules: Sequence[Mapping[str, Any]]
) -> tuple[ValidationReport, Any]:
    report = build_report(state, gold, REPRESENTATION)
    return score_report(report, state, rules, _policy())


# --- B1-B12: the spec's table ---


def test_b1_score_is_the_weighted_sum_of_the_factors() -> None:
    confidence = _score_one([_rule("degree", claims="Medium")], _found(CAQH, "degree", "MD"))

    assert confidence.scored is True
    assert dict(confidence.factors or {}) == {
        "authority": 0.85,
        "recency": 1.0,
        "quality": 1.0,
        "reliability": 0.7,
        "corroboration": 0.5,
    }
    assert confidence.score == 0.835
    assert dict(confidence.penalties or {}) == {}


@pytest.mark.parametrize(
    ("age", "expected"),
    [(20, 1.0), (30, 1.0), (45, 0.75), (60, 0.5), (400, 0.5), (None, 0.5)],
)
def test_b2_recency_falls_to_the_floor(age: int | None, expected: float) -> None:
    confidence = _score_one(
        [_rule("degree", fresh="30")], _found(CAQH, "degree", "MD", age_days=age)
    )

    assert (confidence.factors or {})["recency"] == pytest.approx(expected)


def test_b3_sensitive_field_without_rank_one_winner_is_deducted() -> None:
    rules = [_rule("gender", NPPES, tier="tier_3")]

    confidence = _score_one(rules, _found(NPPES, "gender", "F"), field="gender", rank=2)

    assert dict(confidence.penalties or {}) == {"sensitive_without_primary": 0.10}
    assert confidence.score == pytest.approx(0.835 - 0.10)


def _npi_type_case() -> tuple[GoldRecord, CaseState, list[dict[str, Any]]]:
    gold = _gold({"npi_type": "INDIVIDUAL"})
    plan = _plan([_task(NPPES, {"npi_type": 0.85})])
    state = _state(plan, [_found(NPPES, "npi_type", "NPI-2")])
    rules = [_rule("npi_type", NPPES, tier="tier_3_fatal", actions=["HITL", "EXPERT"])]
    return gold, state, rules


def test_b4_npi_type_discrepancy_becomes_fatal_flaw_with_expert() -> None:
    scored, _ = _scored_case(*_npi_type_case())

    row = _only_row(scored, "npi_type")
    assert row.validation_status is V.FATAL_FLAW
    assert row.reason_code.value == "VALUE_MISMATCH"
    assert row.confidence.action == "EXPERT"
    assert _entry(scored, "npi_type").status is V.FATAL_FLAW
    assert [c.field for c in scored.conflicts] == ["npi_type"]


def test_b5_confident_confirmed_row_auto_closes() -> None:
    assert action_for(V.CONFIRMED, 0.9, _settings(), _policy()) == "AUTO_CLOSE"


def test_b6_discrepancy_needing_human_review_goes_to_outreach() -> None:
    settings = _settings(tier="tier_2", human_review_required=True)

    assert action_for(V.DISCREPANCY, 0.7, settings, _policy()) == "PROVIDER_OUTREACH"


def test_b7_cannot_be_verified_row_stays_unscored_with_hitl() -> None:
    gold = _gold({"degree": "MD"})
    state = _state(
        _plan([_task(CAQH, {"degree": 0.85})]), [_a(CAQH, "degree", None, AssertionStatus.NO_VALUE)]
    )

    scored, _ = _scored_case(gold, state, [_rule("degree")])

    row = _only_row(scored, "degree")
    assert row.validation_status is V.CANNOT_BE_VERIFIED
    assert row.confidence == Confidence(scored=False, score=None, action="HITL")


def test_b8_corroboration_is_the_share_of_agreeing_sources() -> None:
    others = [
        (_found(NPPES, "degree", "MD"), O.MATCH),
        (_found(WEBSITE, "degree", "MD"), O.MATCH),
        (_found(GOOGLE, "degree", "DO"), O.MISMATCH),
    ]

    confidence = _score_one([_rule("degree")], _found(CAQH, "degree", "MD"), others)

    assert (confidence.factors or {})["corroboration"] == pytest.approx(2 / 3)


def _with_scores(report: ValidationReport, scores: Mapping[str, float | None]) -> ValidationReport:
    entries = []
    for entry in report.validations:
        if entry.field in scores:
            value = scores[entry.field]
            confidence = (
                Confidence(scored=True, score=value, action="HITL")
                if value is not None
                else Confidence(scored=False, action="HITL")
            )
            row = entry.validation_rows[0].model_copy(update={"confidence": confidence})
            entry = entry.model_copy(update={"validation_rows": (row,)})
        entries.append(entry)
    return report.model_copy(update={"validations": tuple(entries)})


def test_b9_case_score_coverage_and_band() -> None:
    scores = {
        "degree": 0.9,
        "gender": 0.8,
        "npi_type": 0.7,
        "provider_suffix": 0.6,
        "languages": None,
        "medical_school": None,
    }
    plan = _plan([_task(CAQH, dict.fromkeys(scores, 0.85))])
    report = _with_scores(build_report(_state(plan), _gold(), REPRESENTATION), scores)

    result = case_score_for(report, plan, _policy())

    assert (result.score, result.coverage, result.band) == (0.75, 0.6667, ScoreBand.MEDIUM)


def _policy_data() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    return data


@pytest.mark.parametrize("change", ["extra key", "no floor", "too big"])
def test_b10_bad_policy_is_refused(change: str) -> None:
    data = _policy_data()
    if change == "extra key":
        data["surprise"] = 1
    elif change == "no floor":
        del data["recency"]["floor"]
    else:
        data["bands"]["high"] = 1.5
    with pytest.raises(ValidationError):
        ConfidencePolicy.model_validate(data)


_SEEDED = pytest.mark.skipif(
    not ((SEED_DIR / CAQH_FILE).is_file() and (SEED_DIR / GOLD_FILE).is_file()),
    reason="seed CSVs absent",
)


@pytest.mark.seed
@_SEEDED
def test_b11_provider_name_settings_on_the_real_rules() -> None:
    settings = field_settings("provider_name", load_active_rules())

    assert (settings.freshness_days, settings.tier) == (90, "tier_1")


@pytest.mark.seed
@_SEEDED
def test_b12_every_real_provider_scores_validly() -> None:
    rules = load_active_rules()
    versions = rule_versions()
    policy = _policy()
    caqh = CaqhAdapter(SEED_DIR)
    bands: Counter[str] = Counter()
    for row in load_gold():
        gold = GoldRecord(npi=row["npi"], gold_version=GOLD_VERSION, values=row)
        state = CaseState(
            case_id="case-b12",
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
                correlation_id=f"case-b12:{task.task_id}",
                task=task,
            )
            if task.source_id is NPPES:
                bundles.append(unavailable_bundle(request, NPPES, "fake-v1", "NPPES faked"))
            else:
                bundles.append(run_async(caqh.fetch(request)))
        full = state.model_copy(update={"search_plan": plan, "evidence_bundles": tuple(bundles)})
        scored, case_score = score_report(
            build_report(full, gold, REPRESENTATION), full, rules, policy
        )
        for entry in scored.validations:
            for item in entry.validation_rows:
                if item.confidence.scored:
                    assert item.confidence.score is not None
                    assert 0 <= item.confidence.score <= 1
        bands[case_score.band.value if case_score.band else "NONE"] += 1
    print("case bands:", dict(bands))
    assert sum(bands.values()) == len(load_gold())


# --- the plan's defaults and other rules ---


def test_field_settings_take_the_strictest_values() -> None:
    rules = [
        _rule("first_name", fresh="365", tier="tier_1", actions=["AUTO_CLOSE", "HITL", "EXPERT"]),
        _rule("middle_name", fresh="90", tier="tier_3", review="TRUE", actions=["HITL", "EXPERT"]),
        _rule("last_name", NPPES, fresh="180", tier="tier_2"),
    ]

    settings = field_settings("provider_name", rules)

    assert settings == FieldSettings(
        tier="tier_3",
        freshness_days=90,
        allowed_actions=frozenset({"HITL", "EXPERT"}),
        human_review_required=True,
    )


def test_field_settings_without_a_rule_raises() -> None:
    with pytest.raises(ValueError, match="degree"):
        field_settings("degree", [_rule("gender")])


@pytest.mark.parametrize(
    "bad",
    [
        {"review": "maybe"},
        {"fresh": "soon"},
        {"tier": "tier_9"},
        {"claims": "Huge"},
        {"weights": {"authority": 1.0}},
    ],
)
def test_unreadable_rule_values_raise(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="degree"):
        _score_one([_rule("degree", **bad)], _found(CAQH, "degree", "MD"))


def test_trust_names_disagreeing_on_weights_raise() -> None:
    other = {**WEIGHTS, "authority": 0.3, "quality": 0.15}
    rules = [_rule("first_name"), _rule("last_name", weights=other), _rule("middle_name")]
    winner = _found(CAQH, "provider_name", json.dumps({"first_name": "A", "last_name": "B"}))

    with pytest.raises(ValueError, match="provider_name"):
        _score_one(rules, winner, field="provider_name")


def test_transformed_quality_is_lower() -> None:
    winner = _found(CAQH, "degree", "MD", quality=QualityLabel.TRANSFORMED)

    assert (_score_one([_rule("degree")], winner).factors or {})["quality"] == 0.8


def test_score_is_clamped_at_zero() -> None:
    only_authority = dict.fromkeys(WEIGHTS, 0.0) | {"authority": 1.0}
    rules = [_rule("gender", NPPES, trust="0.05", tier="tier_3", weights=only_authority)]

    confidence = _score_one(rules, _found(NPPES, "gender", "F"), field="gender", rank=2)

    assert confidence.score == 0.0


def test_discrepancy_corroboration_compares_with_the_winner() -> None:
    gold = _gold({"gender": "female"})
    plan = _plan([_task(CAQH, {"gender": 0.85}), _task(WEBSITE, {"gender": 0.60})])
    state = _state(plan, [_found(CAQH, "gender", "Male"), _found(WEBSITE, "gender", "M")])
    rules = [
        _rule("gender", CAQH, tier="tier_3"),
        _rule("gender", WEBSITE, trust="0.6", tier="tier_3"),
    ]

    scored, _ = _scored_case(gold, state, rules)

    row = _only_row(scored, "gender")
    assert row.validation_status is V.DISCREPANCY
    assert (row.confidence.factors or {})["corroboration"] == 1.0


@pytest.mark.parametrize(
    ("status", "score", "overrides", "expected"),
    [
        (V.FATAL_FLAW, 0.95, {}, "EXPERT"),
        (V.FATAL_FLAW, 0.95, {"allowed_actions": frozenset({"HITL"})}, "HITL"),
        (V.CONFIRMED, 0.79, {}, "HITL"),
        (V.CONFIRMED, 0.9, {"human_review_required": True}, "HITL"),
        (V.CONFIRMED, 0.9, {"allowed_actions": frozenset({"HITL", "EXPERT"})}, "HITL"),
        (V.DISCREPANCY, 0.85, {}, "RECOMMEND_UPDATE"),
        (V.DISCREPANCY, 0.6, {}, "HITL"),
        (
            V.DISCREPANCY,
            0.6,
            {"human_review_required": True, "allowed_actions": frozenset({"HITL"})},
            "HITL",
        ),
        (V.CANNOT_BE_VERIFIED, None, {}, "HITL"),
    ],
)
def test_action_for_each_line(
    status: ValidationStatus, score: float | None, overrides: dict[str, Any], expected: str
) -> None:
    assert action_for(status, score, _settings(**overrides), _policy()) == expected


def test_scored_row_without_its_winner_raises() -> None:
    gold = _gold({"degree": "MD"})
    state = _state(_plan([_task(CAQH, {"degree": 0.85})]), [_found(CAQH, "degree", "MD")])
    report = build_report(state, gold, REPRESENTATION)
    entries = []
    for entry in report.validations:
        if entry.field == "degree":
            row = entry.validation_rows[0].model_copy(update={"evidence_value": "PhD"})
            entry = entry.model_copy(update={"validation_rows": (row,)})
        entries.append(entry)
    broken = report.model_copy(update={"validations": tuple(entries)})

    with pytest.raises(ValueError, match="degree"):
        score_report(broken, state, [_rule("degree")], _policy())


def test_confirmed_case_is_scored_end_to_end() -> None:
    gold = _gold({"degree": "MD"})
    state = _state(_plan([_task(CAQH, {"degree": 0.85})]), [_found(CAQH, "degree", "MD")])

    scored, case_score = _scored_case(gold, state, [_rule("degree", claims="Medium")])

    row = _only_row(scored, "degree")
    assert row.confidence.score == 0.835
    assert row.confidence.action == "AUTO_CLOSE"
    assert case_score.score == 0.835
    assert case_score.coverage == 1.0
    assert case_score.band is ScoreBand.HIGH
    assert ValidationReport.model_validate(scored.model_dump()) == scored


def test_case_without_scored_rows_has_no_score() -> None:
    gold = _gold({"degree": "MD"})
    state = _state(
        _plan([_task(CAQH, {"degree": 0.85})]), [_a(CAQH, "degree", None, AssertionStatus.NO_VALUE)]
    )

    _, case_score = _scored_case(gold, state, [_rule("degree")])

    assert (case_score.score, case_score.coverage, case_score.band) == (None, 0.0, None)


def test_the_committed_policy_file_loads() -> None:
    policy = load_policy()

    assert policy.policy_version == "policy-v1"
    assert policy.bands.high == 0.80
    assert policy.recency.floor == 0.5


def test_today_constants_agree() -> None:
    # Guard: the validation builders stamp NOW; scoring dates count from VALIDATED_AT.
    assert NOW.date() == date(2026, 12, 5) == TODAY


def test_offices_in_one_group_corroborate_practice_locations() -> None:
    # Plan default 8: practice_locations has no comparator; office matching decides.
    gold = _gold(None, _gold_office("PL-1", "1 Hoppin St", "02903"))
    plan = _plan(
        [_task(CAQH, LOCATION_WEIGHTS), _task(WEBSITE, dict.fromkeys(LOCATION_WEIGHTS, 0.6))]
    )
    evidence = _office(CAQH, "C-1", "1 Hoppin St", "02903") + _office(
        WEBSITE, "W-1", "1 Hoppin St", "02903"
    )
    rules = [
        _rule(name, source, trust=trust, tier="tier_2")
        for field in LOCATION_WEIGHTS
        for name in get_field(field).trust_fields
        for source, trust in ((CAQH, "0.85"), (WEBSITE, "0.6"))
    ]

    scored, _ = _scored_case(gold, _state(plan, evidence), rules)

    row = _row_at(scored, "practice_locations", "PL-1")
    assert row.validation_status is V.CONFIRMED
    assert (row.confidence.factors or {})["corroboration"] == 1.0
