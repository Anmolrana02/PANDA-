"""Node 4, score: the fixed confidence formula (spec 05-scoring Part B).

Plain deterministic Python: no I/O apart from reading the policy file, no LLM.
Weights, trust scores, claims support, freshness, tiers and allowed actions
come from the trust rules; the bands and deductions come from
`confidence_policy.json`. Nothing is guessed: a value that can't be read
raises `ValueError` naming the field.
"""

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from agent_plane.graph.state import CaseScore, CaseState, ScoreBand
from agent_plane.graph.validation.comparators import ComparisonOutcome, compare
from agent_plane.graph.validation.office_audit import office_id_of
from agent_plane.graph.validation.validation_agent import (
    ranked_sources,
    usable,
    worst_status,
)
from common.evidence import EvidenceAssertion, QualityLabel
from common.field_catalog import ComparisonMode, Coverage, FieldLevel, FieldSpec, get_field
from common.search_plan import SearchPlan
from common.validation_report import (
    Confidence,
    ValidationEntry,
    ValidationReport,
    ValidationRow,
    ValidationStatus,
)

__all__ = [
    "FACTORS",
    "POLICY_PATH",
    "ConfidencePolicy",
    "FieldSettings",
    "action_for",
    "case_score_for",
    "field_settings",
    "load_policy",
    "score_report",
    "score_row",
]

POLICY_PATH = Path(__file__).with_name("confidence_policy.json")
FACTORS = ("authority", "recency", "quality", "reliability", "corroboration")
TIERS = ("tier_1", "tier_2", "tier_3", "tier_3_fatal")  # weakest to strictest
HITL = "HITL"
_V = ValidationStatus
_SCORED = frozenset({_V.CONFIRMED, _V.DISCREPANCY, _V.FATAL_FLAW})
_TOTAL_KEYS = {"total_validations", "total_conflicts", "conflicts"}

Fraction = Annotated[float, Field(ge=0.0, le=1.0)]


# --- the policy file ---


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class _Bands(_Strict):
    high: Fraction
    medium: Fraction


class _Recency(_Strict):
    no_date: Fraction
    floor: Fraction


class _Deductions(_Strict):
    sensitive_without_primary: Fraction


class ConfidencePolicy(_Strict):
    """confidence_policy.json: bands and deductions only, never weights or trust scores."""

    policy_version: Annotated[str, Field(min_length=1)]
    bands: _Bands
    auto_confirm_min_coverage: Fraction
    action_min_score: Fraction
    recency: _Recency
    quality: Mapping[QualityLabel, Fraction]
    reliability: Mapping[str, Fraction]
    corroboration_single_source: Fraction
    deductions: _Deductions
    sensitive_tiers: frozenset[str]
    fatal_tiers: frozenset[str]


def load_policy(path: Path = POLICY_PATH) -> ConfidencePolicy:
    """Read and check the policy file."""
    return ConfidencePolicy.model_validate(json.loads(path.read_text(encoding="utf-8")))


# --- field-level settings (D5) ---


class FieldSettings(_Strict):
    """One field's settings from all its trust names: the strictest of each."""

    tier: str
    freshness_days: int
    allowed_actions: frozenset[str]
    human_review_required: bool


def field_settings(field: str, rules: Sequence[Mapping[str, Any]]) -> FieldSettings:
    """D5: smallest freshness, highest tier, review if any name asks, actions all allow."""
    found = _field_rules(get_field(field), rules)
    if not found:
        raise ValueError(f"{field}: no active trust rule")
    allowed = frozenset(str(a) for a in _actions(field, found[0]))
    for rule in found[1:]:
        allowed &= frozenset(str(a) for a in _actions(field, rule))
    return FieldSettings(
        tier=max((_tier(field, r) for r in found), key=TIERS.index),
        freshness_days=min(_whole_number(field, r.get("freshness_days")) for r in found),
        allowed_actions=allowed,
        human_review_required=any(_yes_no(field, r.get("human_review_required")) for r in found),
    )


def _field_rules(spec: FieldSpec, rules: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [r for r in rules if r.get("canonical_field_name") in spec.trust_fields]


def _tier(field: str, rule: Mapping[str, Any]) -> str:
    tier = rule.get("acl_sensitivity_tier")
    if tier not in TIERS:
        raise ValueError(f"{field}: unknown acl_sensitivity_tier {tier!r}")
    return str(tier)


def _actions(field: str, rule: Mapping[str, Any]) -> Sequence[object]:
    actions = rule.get("acl_allowed_actions")
    if not isinstance(actions, list | tuple):
        raise ValueError(f"{field}: acl_allowed_actions is not a list")  # noqa: TRY004
    return actions


def _yes_no(field: str, value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
        return value.strip().lower() == "true"
    raise ValueError(f"{field}: human_review_required is not true/false: {value!r}")


def _whole_number(field: str, value: object) -> int:
    try:
        number = int(str(value).strip())
    except ValueError:
        raise ValueError(f"{field}: freshness_days is not a whole number: {value!r}") from None
    if number <= 0:
        raise ValueError(f"{field}: freshness_days must be positive: {value!r}")
    return number


def _number(field: str, name: str, value: object) -> float:
    try:
        return float(str(value).strip())
    except ValueError:
        raise ValueError(f"{field}: {name} is not a number: {value!r}") from None


# --- one row (D2, D3) ---


@dataclass(frozen=True)
class _WinnerRule:
    """What the winner's rule gives the formula, read once and checked."""

    weights: Mapping[str, float]
    authority: float
    claims_support: str


def _winner_rule(
    field: str, winner: EvidenceAssertion, rules: Sequence[Mapping[str, Any]]
) -> _WinnerRule:
    """The winner's rule for the field; its trust names must agree (B2)."""
    name = winner.source_id.trust_matrix_name
    found = [r for r in _field_rules(get_field(field), rules) if r.get("source_system") == name]
    if not found:
        raise ValueError(f"{field}: no trust rule for the winning source {name}")
    readings = {_read_winner_rule(field, r) for r in found}
    if len(readings) > 1:
        raise ValueError(f"{field}: {name}'s trust names disagree on weights or inputs")
    weights, authority, claims = readings.pop()
    return _WinnerRule(dict(weights), authority, claims)


def _read_winner_rule(
    field: str, rule: Mapping[str, Any]
) -> tuple[tuple[tuple[str, float], ...], float, str]:
    weights = rule.get("acl_effective_weights")
    if not isinstance(weights, Mapping) or set(weights) != set(FACTORS):
        raise ValueError(f"{field}: acl_effective_weights must have exactly {FACTORS}")
    read = tuple((key, _number(field, f"weight {key}", weights[key])) for key in FACTORS)
    authority = _number(field, "trust_score", rule.get("trust_score"))
    return read, authority, str(rule.get("claims_support"))


def _recency(source_date: date | None, today: date, days: int, policy: ConfidencePolicy) -> float:
    """1.0 within `days`, a straight line down to the floor at twice that, then the floor."""
    if source_date is None:
        return policy.recency.no_date
    age = (today - source_date).days
    floor = policy.recency.floor
    if age <= days:
        return 1.0
    if age >= 2 * days:
        return floor
    return 1.0 - (1.0 - floor) * (age - days) / days


def _corroboration(
    others: Sequence[tuple[EvidenceAssertion, ComparisonOutcome]], policy: ConfidencePolicy
) -> float:
    if not others:
        return policy.corroboration_single_source
    agreeing = sum(1 for _, outcome in others if outcome is ComparisonOutcome.MATCH)
    return agreeing / len(others)


def _factors(
    field: str,
    winner: EvidenceAssertion,
    others: Sequence[tuple[EvidenceAssertion, ComparisonOutcome]],
    rule: _WinnerRule,
    settings: FieldSettings,
    policy: ConfidencePolicy,
    validated_at: datetime,
) -> dict[str, float]:
    if rule.claims_support not in policy.reliability:
        raise ValueError(f"{field}: claims_support {rule.claims_support!r} is not in the policy")
    if winner.quality_label not in policy.quality:
        raise ValueError(f"{field}: quality {winner.quality_label} is not in the policy")
    return {
        "authority": rule.authority,
        "recency": _recency(
            winner.source_last_update, validated_at.date(), settings.freshness_days, policy
        ),
        "quality": policy.quality[winner.quality_label],
        "reliability": policy.reliability[rule.claims_support],
        "corroboration": _corroboration(others, policy),
    }


def score_row(
    field: str,
    row: ValidationRow,
    winner: EvidenceAssertion,
    others: Sequence[tuple[EvidenceAssertion, ComparisonOutcome]],
    rules: Sequence[Mapping[str, Any]],
    policy: ConfidencePolicy,
    validated_at: datetime,
    winner_rank: int,
) -> Confidence:
    """B2: the weighted factors of the winner's evidence, less deductions, clamped to 0-1."""
    settings = field_settings(field, rules)
    rule = _winner_rule(field, winner, rules)
    factors = _factors(field, winner, others, rule, settings, policy, validated_at)
    penalties: dict[str, float] = {}
    if settings.tier in policy.sensitive_tiers and winner_rank != 1:
        penalties["sensitive_without_primary"] = policy.deductions.sensitive_without_primary
    acl = sum(rule.weights[key] * factors[key] for key in FACTORS)
    final = round(min(1.0, max(0.0, acl - sum(penalties.values()))), 4)
    return Confidence(
        scored=True,
        score=final,
        action=action_for(row.validation_status, final, settings, policy),
        factors=factors,
        penalties=penalties,
    )


# --- the action word (D6) ---


def action_for(
    status: ValidationStatus,
    score: float | None,
    settings: FieldSettings,
    policy: ConfidencePolicy,
) -> str:
    """D6, first match wins; an action the field doesn't allow becomes HITL."""
    confident = score is not None and score >= policy.action_min_score
    review = settings.human_review_required
    if status is _V.FATAL_FLAW:
        action = "EXPERT"
    elif status is _V.CONFIRMED and confident and not review:
        action = "AUTO_CLOSE"
    elif status is _V.DISCREPANCY and confident and not review:
        action = "RECOMMEND_UPDATE"
    elif status is _V.DISCREPANCY and review:
        action = "PROVIDER_OUTREACH"
    else:
        action = HITL
    return action if action in settings.allowed_actions else HITL


# --- the whole report (B5, D4, D7) ---


def score_report(
    report: ValidationReport,
    state: CaseState,
    rules: Sequence[Mapping[str, Any]],
    policy: ConfidencePolicy,
) -> tuple[ValidationReport, CaseScore]:
    """Score every row with a winner, flag fatal discrepancies, and score the case."""
    if state.search_plan is None:
        raise ValueError("SCORE needs a search plan")
    plan = state.search_plan
    assertions = tuple(a for bundle in state.evidence_bundles for a in bundle.assertions)
    entries = tuple(
        _scored_entry(entry, plan, assertions, rules, policy, report.validated_at)
        for entry in report.validations
    )
    data = report.model_dump(exclude=_TOTAL_KEYS)
    data["validations"] = entries
    scored = ValidationReport.model_validate(data)
    return scored, case_score_for(scored, plan, policy)


def _scored_entry(
    entry: ValidationEntry,
    plan: SearchPlan,
    assertions: Sequence[EvidenceAssertion],
    rules: Sequence[Mapping[str, Any]],
    policy: ConfidencePolicy,
    validated_at: datetime,
) -> ValidationEntry:
    rows = tuple(
        _scored_row(entry.field, row, plan, assertions, rules, policy, validated_at)
        for row in entry.validation_rows
    )
    status = worst_status(row.validation_status for row in rows)
    return entry.model_copy(update={"validation_rows": rows, "status": status})


def _scored_row(
    field: str,
    row: ValidationRow,
    plan: SearchPlan,
    assertions: Sequence[EvidenceAssertion],
    rules: Sequence[Mapping[str, Any]],
    policy: ConfidencePolicy,
    validated_at: datetime,
) -> ValidationRow:
    if row.validation_status not in _SCORED:
        return row.model_copy(update={"confidence": Confidence(scored=False, action=HITL)})
    fatal_tier = field_settings(field, rules).tier in policy.fatal_tiers
    if row.validation_status is _V.DISCREPANCY and fatal_tier:  # D4
        row = row.model_copy(update={"validation_status": _V.FATAL_FLAW})
    winner, rank, others = _winner_and_others(field, row, plan, assertions)
    confidence = score_row(field, row, winner, others, rules, policy, validated_at, rank)
    return row.model_copy(update={"confidence": confidence})


def _winner_and_others(
    field: str,
    row: ValidationRow,
    plan: SearchPlan,
    assertions: Sequence[EvidenceAssertion],
) -> tuple[EvidenceAssertion, int, list[tuple[EvidenceAssertion, ComparisonOutcome]]]:
    """B5 / plan default 2: the row's winner by rank, sources and value; the rest compared."""
    rank_of = {r.source: r.rank for r in ranked_sources(plan, field)}
    candidates = sorted(
        (a for a in assertions if _in_row(field, row, a, rank_of)),
        key=lambda a: rank_of[a.source_id],
    )
    winner = next((a for a in candidates if a.raw_value == row.evidence_value), None)
    if winner is None:
        raise ValueError(f"{field}: row {row.validation_row_id} has no matching winning evidence")
    target = row.gold_value if row.validation_status is _V.CONFIRMED else winner.raw_value
    others = [(a, _agreement(field, target, a)) for a in candidates if a is not winner]
    return winner, rank_of[winner.source_id], others


def _agreement(field: str, target: str | None, item: EvidenceAssertion) -> ComparisonOutcome:
    """B3: CONFIRMED rows compare with Gold, the rest with the winner's value.

    A SET field (practice_locations) has no comparator: office matching put every
    source in this row's group, so they agree (plan default 8).
    """
    if get_field(field).mode is ComparisonMode.SET:
        return ComparisonOutcome.MATCH
    return compare(field, target or "", item.raw_value or "").outcome


def _in_row(
    field: str, row: ValidationRow, item: EvidenceAssertion, rank_of: Mapping[Any, int]
) -> bool:
    """A usable assertion from one of the row's sources (and, for an office, its office)."""
    if item.field_name != field or item.source_id not in rank_of:
        return False
    if item.source_id not in row.evidence_sources or not usable(field, item):
        return False
    if get_field(field).level is FieldLevel.PROVIDER:
        return True
    if item.location_ref is None:
        return False
    office = (item.source_id, office_id_of(item.location_ref))
    return office in {(r.source_id, r.source_location_id) for r in row.evidence_location_refs}


def case_score_for(
    report: ValidationReport, plan: SearchPlan, policy: ConfidencePolicy
) -> CaseScore:
    """D7: average of scored rows; coverage = scored rows / rows of planned fields."""
    planned_rows = [
        row
        for entry in report.validations
        if _planned(get_field(entry.field), plan)
        for row in entry.validation_rows
    ]
    scores = [
        row.confidence.score
        for row in planned_rows
        if row.confidence.scored and row.confidence.score is not None
    ]
    coverage = round(len(scores) / len(planned_rows), 4) if planned_rows else 0.0
    if not scores:
        return CaseScore(score=None, coverage=coverage, band=None)
    score = round(sum(scores) / len(scores), 4)
    return CaseScore(score=score, coverage=coverage, band=_band(score, policy))


def _planned(spec: FieldSpec, plan: SearchPlan) -> bool:
    """Planned and requested; pending-mentor and unplanned fields don't count (D7)."""
    if spec.coverage is Coverage.PENDING_MENTOR or spec.name not in plan.requested_fields:
        return False
    return bool(ranked_sources(plan, spec.name))


def _band(score: float, policy: ConfidencePolicy) -> ScoreBand:
    if score >= policy.bands.high:
        return ScoreBand.HIGH
    if score >= policy.bands.medium:
        return ScoreBand.MEDIUM
    return ScoreBand.LOW
