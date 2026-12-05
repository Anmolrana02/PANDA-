"""Node 1, plan evidence: reads the trust rules and builds the Search Plan for the case.

Spec: docs/specs/03-evidence.md Part A, docs/specs/06-web.md Part A. Every
choice (which source, which field, which trust weight) comes from the rule
files: the client's trust.csv plus our supplement, merged by load_active_rules.
build_search_plan is pure; only the step reads files. CAQH and NPPES tasks
carry only the NPI. The web tasks also carry the few Gold values their adapters
need to search and to check they have the right person (spec 06 D12).
"""

import json
import os
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any, Self
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict

from agent_plane.graph.langgraph_flow import Step
from agent_plane.graph.state import CaseState, move_to
from agent_plane.graph.validation.normalizers import zip5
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
from data_plane.stores.directory_store import GoldRecord

__all__ = [
    "ENABLED_SOURCES_VAR",
    "MAX_WEBSITE_URLS",
    "PLANNER_VERSION",
    "SEARCH_INPUT_SOURCES",
    "PlannerConfigError",
    "PlannerSettings",
    "RuleVersionMismatch",
    "build_search_plan",
    "check_rule_versions",
    "make_plan_step",
]

PLANNER_VERSION = "planner-v2"
"""Written into every plan. Raise it by hand when the planning rules change."""

SEARCH_INPUT_SOURCES: frozenset[SourceId] = frozenset(SourceId)
"""Sources the planner can give search inputs to."""

MAX_WEBSITE_URLS = 3
"""Spec 06 D5: at most this many of the provider's web addresses per case."""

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
_Params = Mapping[SourceId, Mapping[str, str] | None]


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
    """Turn the names into SourceIds: known and not repeated."""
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
    return [SourceId(name) for name in names]


# --- search inputs (spec 06 Part A) ---


def _search_params(npi: str, gold: GoldRecord) -> _Params:
    """Each source's search params; None when Gold lacks what the source needs."""
    return {
        SourceId.CAQH: {"npi": npi},
        SourceId.NPPES: {"npi": npi},
        SourceId.PROVIDER_WEBSITE: _website_params(gold),
        SourceId.GOOGLE_SEARCH: _google_params(gold),
    }


def _website_params(gold: GoldRecord) -> dict[str, str] | None:
    """The cleaned web addresses and the name; None without a URL or a last name (D11)."""
    urls = _website_urls(gold.values["web_address"])
    last = _value(gold.values["last_name"])
    if not urls or not last:
        return None
    return {"urls": json.dumps(urls), **_name_params(gold, last)}


def _google_params(gold: GoldRecord) -> dict[str, str] | None:
    """The query (D6) and the right-person facts (D11); None without name or city."""
    first, last = _value(gold.values["first_name"]), _value(gold.values["last_name"])
    cities = gold.values["provider_city"]
    city = _value(cities[0])
    if not (first and last and city):
        return None
    degree, state = _value(gold.values["degree"]), _value(gold.values["provider_state"][0])
    zips = (zip5(_value(code)) for code in gold.values["provider_zip"])
    return {
        "query": " ".join(part for part in (first, last, degree, city, state) if part),
        **_name_params(gold, last),
        "zips": json.dumps(_unique(code for code in zips if code)),
        "cities": json.dumps(_unique(_value(item) for item in cities)),
    }


def _name_params(gold: GoldRecord, last: str) -> dict[str, str]:
    first = _value(gold.values["first_name"])
    return {"provider_name": " ".join(p for p in (first, last) if p), "last_name": last}


def _website_urls(addresses: Iterable[Any]) -> list[str]:
    """The usable, different web addresses in Gold order, at most MAX_WEBSITE_URLS."""
    urls = _unique(_clean_url(_value(address)) or "" for address in addresses)
    return urls[:MAX_WEBSITE_URLS]


def _clean_url(text: str) -> str | None:
    """An http(s) URL: https added when no scheme, host lower-cased, no trailing slash.

    None for text that is not a web address (spaces, no dot in the host, other scheme).
    """
    if not text or any(char.isspace() for char in text):
        return None
    try:
        parts = urlsplit(text if "://" in text else f"https://{text}")
    except ValueError:
        return None
    host = parts.netloc.lower()
    if parts.scheme.lower() not in ("http", "https") or "." not in host:
        return None
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), host, path, parts.query, ""))


def _value(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _unique(items: Iterable[str]) -> list[str]:
    """The non-empty items, first appearance only, in order."""
    return list(dict.fromkeys(item for item in items if item))


# --- the plan ---


def build_search_plan(
    state: CaseState,
    rules: Sequence[Rule],
    enabled_sources: frozenset[SourceId],
    gold: GoldRecord,
) -> SearchPlan:
    """The Search Plan for one case. Pure: no file, network or database access."""
    if gold.npi != state.npi:
        raise ValueError("the Gold record is for a different npi")
    params = _search_params(state.npi, gold)
    usable = frozenset(s for s in enabled_sources if params[s] is not None)
    weights: dict[_Pair, dict[str, float]] = {}
    skipped: dict[_Pair, SkipReason] = {}
    unplanned: list[UnplannedField] = []
    for name in state.requested_fields:
        spec = get_field(name)
        reason = _plan_field(spec, rules, enabled_sources, usable, weights, skipped)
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
        tasks=tuple(_task(pair, weights[pair], params) for pair in _ordered(weights)),
        skipped_sources=tuple(
            SkippedSource(source_id=source, data_group=group, reason=skipped[(source, group)])
            for source, group in _ordered(skipped)
        ),
        unplanned_fields=tuple(unplanned),
    )


def _plan_field(
    spec: FieldSpec,
    rules: Sequence[Rule],
    enabled_sources: frozenset[SourceId],
    usable: frozenset[SourceId],
    weights: dict[_Pair, dict[str, float]],
    skipped: dict[_Pair, SkipReason],
) -> UnplannedReason | None:
    """Add one field to its tasks (or skipped sources). Returns why it is unplanned, if so."""
    if spec.coverage is Coverage.PENDING_MENTOR:
        return UnplannedReason.PENDING_MENTOR
    scores = _scores_by_source(spec, rules)
    if not scores:
        return UnplannedReason.NO_TRUST_ROWS
    group = _GROUP_BY_LEVEL[spec.level]
    for source, score in scores.items():
        if source in usable:
            weights.setdefault((source, group), {})[spec.name] = score
        elif source in enabled_sources:
            skipped[(source, group)] = SkipReason.NO_SEARCH_INPUT
        else:
            skipped[(source, group)] = SkipReason.NOT_ALLOWED
    if not usable & scores.keys():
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


def _ordered(pairs: Mapping[_Pair, object]) -> list[_Pair]:
    """Group first (IDENTITY, LOCATION), then source (CAQH, NPPES, Website, Google)."""
    return sorted(
        pairs, key=lambda pair: (_GROUP_ORDER.index(pair[1]), _SOURCE_ORDER.index(pair[0]))
    )


def _task(pair: _Pair, weights: dict[str, float], params: _Params) -> SourceTask:
    source, group = pair
    search_params = params[source]
    if search_params is None:
        raise ValueError(f"{source.value}: a task without search inputs")
    return SourceTask(
        task_id=task_id_for(source, group),
        source_id=source,
        data_group=group,
        fields=tuple(weights),
        trust_weights=weights,
        search_params=search_params,
        origin=TaskOrigin.TRUST_MATRIX,
    )


# --- the step ---


def make_plan_step(
    enabled_sources: frozenset[SourceId],
    trust_path: Path,
    supplement_path: Path,
    gold: GoldRecord,
) -> Step:
    """The async PLAN_EVIDENCE step: check the pinned rule versions, then build the plan."""

    async def plan_evidence(state: CaseState) -> dict[str, Any]:
        check_rule_versions(state, rule_versions(trust_path, supplement_path))
        rules = load_active_rules(trust_path, supplement_path)
        plan = build_search_plan(state, rules, enabled_sources, gold)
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
