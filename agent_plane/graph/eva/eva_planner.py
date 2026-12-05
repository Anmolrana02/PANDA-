"""Node 1, plan evidence: reads the trust rules and builds the Search Plan for the case.

Spec: docs/specs/03-evidence.md Part A. Every choice (which source, which
field, which trust weight) comes from the rule files: the client's trust.csv
plus our supplement, merged by load_active_rules. build_search_plan is pure;
only the step reads files. The plan holds no Gold values.
"""

import os
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any, Self

from pydantic import BaseModel, ConfigDict

from agent_plane.graph.langgraph_flow import Step
from agent_plane.graph.state import CaseState, move_to
from common.evidence import DataGroup, SourceId
from common.field_catalog import Coverage, FieldLevel, FieldSpec, get_field
from common.search_plan import (
    SearchPlan,
    SkippedSource,
    SkipReason,
    SourceTask,
    TaskOrigin,
    UnplannedField,
    UnplannedReason,
    task_id_for,
)
from common.states import AgentCaseState
from data_plane.seed.load_seed import load_active_rules, rule_versions

__all__ = [
    "ENABLED_SOURCES_VAR",
    "PLANNER_VERSION",
    "SEARCH_INPUT_SOURCES",
    "PlannerConfigError",
    "PlannerSettings",
    "RuleVersionMismatch",
    "build_search_plan",
    "check_rule_versions",
    "make_plan_step",
]

PLANNER_VERSION = "planner-v1"
"""Written into every plan. Raise it by hand when the planning rules change."""

SEARCH_INPUT_SOURCES: frozenset[SourceId] = frozenset({SourceId.CAQH, SourceId.NPPES})
"""Sources the planner can give search inputs to (the NPI). Website and Google: Phase 6."""

ENABLED_SOURCES_VAR = "PANDA_ENABLED_SOURCES"

_GROUP_BY_LEVEL: Mapping[FieldLevel, DataGroup] = MappingProxyType(
    {FieldLevel.PROVIDER: DataGroup.IDENTITY, FieldLevel.LOCATION: DataGroup.LOCATION}
)
_GROUP_ORDER: tuple[DataGroup, ...] = (DataGroup.IDENTITY, DataGroup.LOCATION)
_SOURCE_ORDER: tuple[SourceId, ...] = (
    SourceId.CAQH,
    SourceId.NPPES,
    SourceId.PROVIDER_WEBSITE,
    SourceId.GOOGLE_SEARCH,
)
_SOURCE_BY_TRUST_NAME: Mapping[str, SourceId] = MappingProxyType(
    {source.trust_matrix_name: source for source in SourceId}
)
_VERSION_KEYS = ("trust_matrix_version", "supplement_version")

_Pair = tuple[SourceId, DataGroup]
Rule = Mapping[str, Any]


class PlannerConfigError(ValueError):
    """PANDA_ENABLED_SOURCES is missing or wrong."""


class RuleVersionMismatch(Exception):
    """The rule files on disk are not the versions the case pinned."""


class PlannerSettings(BaseModel):
    """Which sources the planner may plan tasks for."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled_sources: frozenset[SourceId]

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Read PANDA_ENABLED_SOURCES, a comma-separated list such as "caqh,nppes"."""
        raw = environ.get(ENABLED_SOURCES_VAR, "").strip()
        if not raw:
            raise PlannerConfigError(
                f"set {ENABLED_SOURCES_VAR} (comma-separated sources, e.g. caqh,nppes)"
            )
        names = [name.strip() for name in raw.split(",")]
        return cls(enabled_sources=frozenset(_parse_sources(names)))


def _parse_sources(names: list[str]) -> list[SourceId]:
    """Turn the names into SourceIds: known, not repeated, and with search inputs."""
    valid = [source.value for source in SourceId]
    for name in names:
        if name not in valid:
            raise PlannerConfigError(
                f"{ENABLED_SOURCES_VAR}: unknown source {name!r}; valid: {', '.join(valid)}"
            )
    repeated = [name for name, count in Counter(names).items() if count > 1]
    if repeated:
        raise PlannerConfigError(
            f"{ENABLED_SOURCES_VAR}: source listed more than once: {', '.join(repeated)}"
        )
    sources = [SourceId(name) for name in names]
    for source in sources:
        if source not in SEARCH_INPUT_SOURCES:
            raise PlannerConfigError(
                f"{ENABLED_SOURCES_VAR}: {source.value} has no search inputs yet "
                "(they come in Phase 6)"
            )
    return sources


# --- the plan ---


def build_search_plan(
    state: CaseState, rules: Sequence[Rule], enabled_sources: frozenset[SourceId]
) -> SearchPlan:
    """The Search Plan for one case. Pure: no file, network or database access."""
    no_inputs = sorted(source.value for source in enabled_sources - SEARCH_INPUT_SOURCES)
    if no_inputs:
        raise ValueError(f"no search inputs yet for enabled sources: {no_inputs}")
    weights: dict[_Pair, dict[str, float]] = {}
    skipped: set[_Pair] = set()
    unplanned: list[UnplannedField] = []
    for name in state.requested_fields:
        spec = get_field(name)
        reason = _plan_field(spec, rules, enabled_sources, weights, skipped)
        if reason is not None:
            unplanned.append(UnplannedField(field_name=name, reason=reason))
    return SearchPlan(
        case_id=state.case_id,
        npi=state.npi,
        case_type=state.case_type,
        gold_version=state.gold_version,
        trust_matrix_version=state.trust_matrix_version,
        supplement_version=state.supplement_version,
        plan_version=PLANNER_VERSION,
        requested_fields=state.requested_fields,
        tasks=tuple(_task(pair, weights[pair], state.npi) for pair in _ordered(weights)),
        skipped_sources=tuple(
            SkippedSource(source_id=source, data_group=group, reason=SkipReason.NOT_ALLOWED)
            for source, group in _ordered(skipped)
        ),
        unplanned_fields=tuple(unplanned),
    )


def _plan_field(
    spec: FieldSpec,
    rules: Sequence[Rule],
    enabled_sources: frozenset[SourceId],
    weights: dict[_Pair, dict[str, float]],
    skipped: set[_Pair],
) -> UnplannedReason | None:
    """Add one field to its tasks (or skipped sources). Returns why it is unplanned, if so."""
    if spec.coverage is Coverage.PENDING_MENTOR:
        return UnplannedReason.PENDING_MENTOR
    scores = _scores_by_source(spec, rules)
    if not scores:
        return UnplannedReason.NO_TRUST_ROWS
    group = _GROUP_BY_LEVEL[spec.level]
    for source, score in scores.items():
        if source in enabled_sources:
            weights.setdefault((source, group), {})[spec.name] = score
        else:
            skipped.add((source, group))
    if not enabled_sources & scores.keys():
        return UnplannedReason.NO_ALLOWED_SOURCE
    return None


def _scores_by_source(spec: FieldSpec, rules: Sequence[Rule]) -> dict[SourceId, float]:
    """The trust score each rule source gives the field; one score per source, or ValueError."""
    found: dict[SourceId, set[float]] = {}
    for rule in rules:
        if rule.get("canonical_field_name") not in spec.trust_fields:
            continue
        source = _source_for(rule.get("source_system"))
        found.setdefault(source, set()).add(_score(spec.name, source, rule.get("trust_score")))
    scores: dict[SourceId, float] = {}
    for source, values in found.items():
        if len(values) > 1:
            raise ValueError(
                f"{spec.name}: {source.value} gives different trust scores for its trust names"
            )
        (scores[source],) = values
    return scores


def _source_for(source_system: object) -> SourceId:
    """The SourceId whose trust-matrix name is `source_system`, or ValueError."""
    if isinstance(source_system, str) and source_system in _SOURCE_BY_TRUST_NAME:
        return _SOURCE_BY_TRUST_NAME[source_system]
    raise ValueError(f"unknown source_system in trust rules: {source_system!r}")


def _score(field_name: str, source: SourceId, value: object) -> float:
    """A rule's trust_score as a number, or ValueError. Never a default."""
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            pass
    elif isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    raise ValueError(f"{field_name}: {source.value} trust_score is not a number: {value!r}")


def _ordered(pairs: Mapping[_Pair, object] | set[_Pair]) -> list[_Pair]:
    """Group first (IDENTITY, LOCATION), then source (CAQH, NPPES, Website, Google)."""
    return sorted(
        pairs, key=lambda pair: (_GROUP_ORDER.index(pair[1]), _SOURCE_ORDER.index(pair[0]))
    )


def _task(pair: _Pair, weights: dict[str, float], npi: str) -> SourceTask:
    source, group = pair
    return SourceTask(
        task_id=task_id_for(source, group),
        source_id=source,
        data_group=group,
        fields=tuple(weights),
        trust_weights=weights,
        search_params={"npi": npi},
        origin=TaskOrigin.TRUST_MATRIX,
    )


# --- the step ---


def make_plan_step(
    enabled_sources: frozenset[SourceId], trust_path: Path, supplement_path: Path
) -> Step:
    """The async PLAN_EVIDENCE step: check the pinned rule versions, then build the plan."""

    async def plan_evidence(state: CaseState) -> dict[str, Any]:
        check_rule_versions(state, rule_versions(trust_path, supplement_path))
        rules = load_active_rules(trust_path, supplement_path)
        plan = build_search_plan(state, rules, enabled_sources)
        return {"status": move_to(state, AgentCaseState.PLANNED), "search_plan": plan}

    return plan_evidence


def check_rule_versions(state: CaseState, current: Mapping[str, str]) -> None:
    """RuleVersionMismatch unless the rule files are the versions the case pinned."""
    for key in _VERSION_KEYS:
        pinned = getattr(state, key)
        if pinned != current[key]:
            raise RuleVersionMismatch(
                f"{key}: the case pinned {pinned!r} but the rule files have {current[key]!r}"
            )
