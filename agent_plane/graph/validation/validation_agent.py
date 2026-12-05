"""Node 3, validate: compare Gold with the evidence, one finding per field (spec 04 Part D).

Plain deterministic Python: no I/O, no LLM, no network. Offices are matched
first (Part C), then every planned field is compared row by row (Part B).
The best-ranked source with a usable value wins (decision 8); confidence stays
unscored until spec 05.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from agent_plane.graph.langgraph_flow import Step
from agent_plane.graph.skeleton_steps import (
    ACTION_PLACEHOLDER,
    DATA_GROUP_BY_LEVEL,
    PENDING_RATIONALE,
    gold_value,
    office_values,
    ordered_fields,
)
from agent_plane.graph.state import CaseState, move_to
from agent_plane.graph.tracing import record_numbers
from agent_plane.graph.validation.comparators import Comparison, ComparisonOutcome, compare
from agent_plane.graph.validation.normalizers import (
    json_leaves,
    parse_week_hours,
    parse_weekend_hours,
)
from agent_plane.graph.validation.office_audit import (
    OfficeGroup,
    OfficeMap,
    OfficeStatus,
    match_offices,
    office_id_of,
)
from common.evidence import AssertionStatus, EvidenceAssertion, SourceId
from common.field_catalog import ComparisonMode, Coverage, FieldLevel, FieldSpec
from common.finding_key import PROVIDER_SCOPE, REPORTED_ONLY_PREFIX
from common.search_plan import SearchPlan
from common.states import AgentCaseState
from common.validation_report import (
    ComparisonType,
    Confidence,
    EvidenceLocationRef,
    ReasonCode,
    SourceSummary,
    ValidationEntry,
    ValidationReport,
    ValidationRow,
    ValidationStatus,
)
from data_plane.stores.directory_store import GoldRecord
from data_plane.stores.report_store import report_id_for

__all__ = [
    "RankedSource",
    "build_report",
    "make_validate_step",
    "ranked_sources",
    "usable",
    "worst_status",
]

_V, _R, _T, _O = ValidationStatus, ReasonCode, ComparisonType, ComparisonOutcome
_WORST_FIRST = (_V.FATAL_FLAW, _V.DISCREPANCY, _V.CANNOT_BE_VERIFIED, _V.CONFIRMED)
_COUNT_ORDER = (_V.CONFIRMED, _V.DISCREPANCY, _V.CANNOT_BE_VERIFIED, _V.FATAL_FLAW)
_HOURS = {"office_hours": parse_week_hours, "weekend_hours": parse_weekend_hours}
_MATCHES = {_O.MATCH: True, _O.MISMATCH: False, _O.GOLD_MISSING_PART: False}
_NOT_REQUESTED = "Not checked: not requested in this case."

# One fixed sentence per outcome (default D6); never a Gold or evidence value.
_WITH_WINNER: Mapping[ReasonCode, str] = {
    _R.VALUE_MATCH: "{source} (rank {rank}) matches the directory.",
    _R.VALUE_MISMATCH: "{source} (rank {rank}) differs from the directory.",
    _R.MISSING_DIRECTORY_VALUE: "{source} (rank {rank}) has a value the directory lacks.",
    _R.NEW_EVIDENCE_VALUE: "{source} (rank {rank}) reports an office the directory lacks.",
}
_WITHOUT_WINNER: Mapping[ReasonCode, str] = {
    _R.NOT_COMPARABLE: "The sources' wording can't be compared with the directory's.",
    _R.AMBIGUOUS_MATCH: "A source's value can't be tied to one office.",
    _R.NOT_REPORTED_FOR_LOCATION: "No source reported this office.",
    _R.MISSING_EVIDENCE_VALUE: "No source gave a usable value.",
    _R.NO_VALUE: "Neither the directory nor any source has a value.",
}


@dataclass(frozen=True)
class RankedSource:
    """A planned source for one field: its trust weight and rank (1 = best)."""

    source: SourceId
    rank: int


@dataclass(frozen=True)
class _Case:
    gold: GoldRecord
    plan: SearchPlan
    assertions: tuple[EvidenceAssertion, ...]
    offices: OfficeMap
    representation: str


@dataclass(frozen=True)
class _Outcome:
    """A row's verdict before it becomes a ValidationRow."""

    status: ValidationStatus
    reason: ReasonCode
    comparison: ComparisonType
    evidence_value: str | None = None
    recommended: str | None = None
    sources: tuple[SourceId, ...] = ()
    winner: SourceId | None = None


def build_report(state: CaseState, gold: GoldRecord, representation: str) -> ValidationReport:
    """The schema-7 report for one case, from its Search Plan and Evidence Bundles."""
    if state.search_plan is None:
        raise ValueError("VALIDATE needs a search plan")
    assertions = _assertions(state)
    offices = _offices(gold, assertions)
    case = _Case(
        gold=gold,
        plan=state.search_plan,
        # A dropped web office is left out of the rows and the sources (spec 06 C5).
        assertions=tuple(a for a in assertions if not _is_dropped(a, offices)),
        offices=offices,
        representation=representation,
    )
    return ValidationReport(
        report_id=report_id_for(state.case_id),
        case_id=state.case_id,
        practitioner_npi=state.npi,
        validated_at=datetime.now(UTC),
        gold_version=state.gold_version,
        trust_matrix_version=state.trust_matrix_version,
        supplement_version=state.supplement_version,
        validations=tuple(_entry(spec, case) for spec in ordered_fields()),
    )


def _assertions(state: CaseState) -> tuple[EvidenceAssertion, ...]:
    return tuple(a for bundle in state.evidence_bundles for a in bundle.assertions)


def _offices(gold: GoldRecord, assertions: Sequence[EvidenceAssertion]) -> OfficeMap:
    return match_offices(gold, [a for a in assertions if a.location_ref is not None])


def _is_dropped(item: EvidenceAssertion, offices: OfficeMap) -> bool:
    ref = item.location_ref
    return ref is not None and offices.is_dropped(item.source_id, office_id_of(ref))


def make_validate_step(gold: GoldRecord, representation: str) -> Step:
    """The VALIDATE step for build_case_graph."""

    async def validate(state: CaseState) -> dict[str, Any]:
        report = build_report(state, gold, representation)
        dropped = _offices(gold, _assertions(state)).dropped_counts()
        if dropped:
            counts = {f"offices_dropped_{source.value}": n for source, n in dropped.items()}
            await record_numbers("offices-dropped", counts)
        return {"status": move_to(state, AgentCaseState.VALIDATING), "report": report}

    return validate


# --- entries ---


def _entry(spec: FieldSpec, case: _Case) -> ValidationEntry:
    ranks = ranked_sources(case.plan, spec.name)
    if spec.coverage is Coverage.PENDING_MENTOR:
        rows, rationale = _unchecked_rows(spec, case), PENDING_RATIONALE
    elif not ranks:
        rows, rationale = _unchecked_rows(spec, case), _unplanned_rationale(spec, case.plan)
    else:
        return _checked_entry(spec, case, ranks)
    return _make_entry(spec, case, rows, (), rationale)


def _checked_entry(spec: FieldSpec, case: _Case, ranks: Sequence[RankedSource]) -> ValidationEntry:
    items = _field_assertions(spec.name, case.assertions, ranks)
    matches: dict[int, bool | None] = {}
    rows: tuple[ValidationRow, ...]
    if spec.mode is ComparisonMode.ONE_TO_ONE:
        gold_text = _present(spec.name, gold_value(spec.gold_columns, case.gold.values))
        outcome = _decide(spec.name, gold_text, items, ranks, matches)
        rows = (_provider_row(spec, gold_text, outcome),)
        rationale = _provider_rationale(outcome, ranks)
    else:
        rows = tuple(
            _location_row(spec, case, group, items, ranks, matches) for group in case.offices.groups
        )
        rationale = _location_rationale(rows)
    summaries = tuple(_summary(item, matches.get(id(item))) for item in items)
    return _make_entry(spec, case, rows, summaries, rationale)


def _make_entry(
    spec: FieldSpec,
    case: _Case,
    rows: tuple[ValidationRow, ...],
    sources: tuple[SourceSummary, ...],
    rationale: str,
) -> ValidationEntry:
    return ValidationEntry(
        field=spec.name,
        representation=case.representation,
        comparison_mode=spec.mode,
        data_group=DATA_GROUP_BY_LEVEL[spec.level],
        status=worst_status(row.validation_status for row in rows),
        rationale=rationale,
        sources=sources,
        validation_rows=rows,
    )


def worst_status(statuses: Any) -> ValidationStatus:
    """Decision 13: FATAL_FLAW > DISCREPANCY > CANNOT_BE_VERIFIED > CONFIRMED."""
    seen = set(statuses)
    return next(status for status in _WORST_FIRST if status in seen)


# --- ranking and usable values ---


def ranked_sources(plan: SearchPlan, field: str) -> list[RankedSource]:
    """V2: higher trust weight = better rank; ties keep plan task order (default 1)."""
    weights: dict[SourceId, tuple[float, int]] = {}
    for order, task in enumerate(plan.tasks):
        if field in task.fields and task.source_id not in weights:
            weights[task.source_id] = (task.trust_weights[field], order)
    ordered = sorted(weights, key=lambda source: (-weights[source][0], weights[source][1]))
    return [RankedSource(source, rank) for rank, source in enumerate(ordered, start=1)]


def _field_assertions(
    field: str, assertions: Sequence[EvidenceAssertion], ranks: Sequence[RankedSource]
) -> list[EvidenceAssertion]:
    """The field's assertions from planned sources, best rank first, then as they came (V7)."""
    order = {r.source: r.rank for r in ranks}
    chosen = [a for a in assertions if a.field_name == field and a.source_id in order]
    return sorted(chosen, key=lambda a: order[a.source_id])


def _present(field: str, text: str | None) -> str | None:
    """The text, or None when it means nothing (default D1, plan default 2)."""
    if text is None:
        return None
    parse = _HOURS.get(field)
    if parse is not None:
        return text if parse(text) else None
    return text if json_leaves(text) else None


def usable(field: str, item: EvidenceAssertion) -> bool:
    """V3: FOUND, with a value that means something."""
    return item.status is AssertionStatus.FOUND and _present(field, item.raw_value) is not None


# --- the decision table (V5) ---


def _decide(
    field: str,
    gold_text: str | None,
    items: Sequence[EvidenceAssertion],
    ranks: Sequence[RankedSource],
    matches: dict[int, bool | None],
    *,
    ambiguous_group: bool = False,
    group_status: OfficeStatus | None = None,
) -> _Outcome:
    found = [item for item in items if usable(field, item)]
    sources = tuple(dict.fromkeys(item.source_id for item in found))
    ambiguous = ambiguous_group or any(i.status is AssertionStatus.AMBIGUOUS for i in items)
    if not found:
        return _no_usable_value(gold_text, ambiguous, group_status)
    if gold_text is None:
        winner = found[0]
        reason = (
            _R.NEW_EVIDENCE_VALUE
            if group_status is OfficeStatus.REPORTED_ONLY
            else _R.MISSING_DIRECTORY_VALUE
        )
        return _Outcome(
            _V.DISCREPANCY,
            reason,
            _T.ONLY_IN_EVIDENCE,
            winner.raw_value,
            winner.raw_value,
            sources,
            winner.source_id,
        )
    compared = [(item, compare(field, gold_text, item.raw_value or "")) for item in found]
    for item, result in compared:
        matches[id(item)] = _MATCHES.get(result.outcome)
    return _compared_outcome(compared, sources)


def _no_usable_value(
    gold_text: str | None, ambiguous: bool, group_status: OfficeStatus | None
) -> _Outcome:
    if gold_text is None:
        reason = _R.AMBIGUOUS_MATCH if ambiguous else _R.NO_VALUE
        return _Outcome(_V.CANNOT_BE_VERIFIED, reason, _T.MISSING_VALUE)
    if ambiguous:
        reason = _R.AMBIGUOUS_MATCH
    elif group_status is OfficeStatus.NOT_REPORTED:
        reason = _R.NOT_REPORTED_FOR_LOCATION
    else:
        reason = _R.MISSING_EVIDENCE_VALUE
    return _Outcome(_V.CANNOT_BE_VERIFIED, reason, _T.ONLY_IN_GOLD)


def _compared_outcome(
    compared: Sequence[tuple[EvidenceAssertion, Comparison]], sources: tuple[SourceId, ...]
) -> _Outcome:
    """Winner: the first comparable value; within its source a disagreement wins (default 3)."""
    comparable = [(i, c) for i, c in compared if c.outcome is not _O.NOT_COMPARABLE]
    if not comparable:
        return _Outcome(
            _V.CANNOT_BE_VERIFIED, _R.NOT_COMPARABLE, _T.VALUE_MISMATCH, sources=sources
        )
    top_source = comparable[0][0].source_id
    same_source = [(i, c) for i, c in comparable if i.source_id is top_source]
    disagreeing = [(i, c) for i, c in same_source if c.outcome is not _O.MATCH]
    winner, result = (disagreeing or same_source)[0]
    if result.outcome is _O.MATCH:
        return _Outcome(
            _V.CONFIRMED,
            _R.VALUE_MATCH,
            _T.MATCHED,
            winner.raw_value,
            sources=sources,
            winner=winner.source_id,
        )
    reason = (
        _R.MISSING_DIRECTORY_VALUE
        if result.outcome is _O.GOLD_MISSING_PART
        else (_R.VALUE_MISMATCH)
    )
    return _Outcome(
        _V.DISCREPANCY,
        reason,
        _T.VALUE_MISMATCH,
        winner.raw_value,
        winner.raw_value,
        sources,
        winner.source_id,
    )


# --- rows ---


def _unscored() -> Confidence:
    return Confidence(scored=False, action=ACTION_PLACEHOLDER)


def _provider_row(spec: FieldSpec, gold_text: str | None, outcome: _Outcome) -> ValidationRow:
    return ValidationRow(
        validation_row_id=f"{spec.name}:{PROVIDER_SCOPE}",
        comparison_type=outcome.comparison,
        gold_value=gold_text,
        evidence_value=outcome.evidence_value,
        recommended_value=outcome.recommended,
        validation_status=outcome.status,
        reason_code=outcome.reason,
        evidence_sources=outcome.sources,
        confidence=_unscored(),
    )


def _location_fields(group: OfficeGroup) -> dict[str, Any]:
    reported_only = group.group_id.startswith(REPORTED_ONLY_PREFIX)
    return {
        "location_group_id": group.group_id,
        "directory_location_id": None if reported_only else group.group_id,
        "location_context": group.context,
    }


def _gold_office_text(spec: FieldSpec, case: _Case, group: OfficeGroup) -> str | None:
    if group.status is OfficeStatus.REPORTED_ONLY:
        return None
    index = case.gold.location_ids.index(group.group_id)
    return gold_value(spec.gold_columns, office_values(case.gold, index))


def _in_group(case: _Case, group_id: str, item: EvidenceAssertion) -> bool:
    ref = item.location_ref
    return ref is not None and case.offices.group_of(item.source_id, office_id_of(ref)) == group_id


def _location_row(
    spec: FieldSpec,
    case: _Case,
    group: OfficeGroup,
    items: Sequence[EvidenceAssertion],
    ranks: Sequence[RankedSource],
    matches: dict[int, bool | None],
) -> ValidationRow:
    in_group = [item for item in items if _in_group(case, group.group_id, item)]
    gold_text = _present(spec.name, _gold_office_text(spec, case, group))
    if spec.mode is ComparisonMode.SET:
        outcome = _set_outcome(spec.name, group, in_group)
    else:
        outcome = _decide(
            spec.name,
            gold_text,
            in_group,
            ranks,
            matches,
            ambiguous_group=group.status is OfficeStatus.AMBIGUOUS,
            group_status=group.status,
        )
    planned = {r.source for r in ranks}
    refs = tuple(
        EvidenceLocationRef(source_id=a.source_id, source_location_id=a.office_id)
        for a in case.offices.assignments
        if a.group_id == group.group_id and a.source_id in planned
    )
    return ValidationRow(
        validation_row_id=f"{spec.name}:{group.group_id}",
        evidence_location_refs=refs,
        comparison_type=outcome.comparison,
        gold_value=gold_text,
        evidence_value=outcome.evidence_value,
        recommended_value=outcome.recommended,
        validation_status=outcome.status,
        reason_code=outcome.reason,
        evidence_sources=outcome.sources,
        confidence=_unscored(),
        **_location_fields(group),
    )


def _set_outcome(field: str, group: OfficeGroup, items: Sequence[EvidenceAssertion]) -> _Outcome:
    """V6: practice_locations follows the office matching."""
    found = [item for item in items if usable(field, item)]
    sources = tuple(dict.fromkeys(item.source_id for item in found))
    first = found[0] if found else None
    if group.status is OfficeStatus.REPORTED_ONLY and first is not None:
        return _Outcome(
            _V.DISCREPANCY,
            _R.NEW_EVIDENCE_VALUE,
            _T.ONLY_IN_EVIDENCE,
            first.raw_value,
            group.context.display_address,
            sources,
            first.source_id,
        )
    if group.status is OfficeStatus.MATCHED and first is not None:
        return _Outcome(
            _V.CONFIRMED,
            _R.VALUE_MATCH,
            _T.MATCHED,
            first.raw_value,
            sources=sources,
            winner=first.source_id,
        )
    if group.status is OfficeStatus.AMBIGUOUS:
        return _Outcome(_V.CANNOT_BE_VERIFIED, _R.AMBIGUOUS_MATCH, _T.ONLY_IN_GOLD)
    if group.status is OfficeStatus.REPORTED_ONLY:
        return _Outcome(_V.CANNOT_BE_VERIFIED, _R.NO_VALUE, _T.MISSING_VALUE)
    if group.status is OfficeStatus.NOT_REPORTED:
        return _Outcome(_V.CANNOT_BE_VERIFIED, _R.NOT_REPORTED_FOR_LOCATION, _T.ONLY_IN_GOLD)
    return _Outcome(_V.CANNOT_BE_VERIFIED, _R.MISSING_EVIDENCE_VALUE, _T.ONLY_IN_GOLD)


def _unchecked_rows(spec: FieldSpec, case: _Case) -> tuple[ValidationRow, ...]:
    """V4: PENDING_MENTOR, unplanned or not requested: CANNOT_BE_VERIFIED rows, no sources."""
    pending = spec.coverage is Coverage.PENDING_MENTOR
    if spec.level is FieldLevel.PROVIDER:
        gold_text = _present(spec.name, gold_value(spec.gold_columns, case.gold.values))
        return (_provider_row(spec, gold_text, _unchecked(gold_text, pending)),)
    rows = []
    for group in case.offices.groups:
        gold_text = _present(spec.name, _gold_office_text(spec, case, group))
        outcome = _unchecked(gold_text, pending)
        rows.append(
            ValidationRow(
                validation_row_id=f"{spec.name}:{group.group_id}",
                comparison_type=outcome.comparison,
                gold_value=gold_text,
                validation_status=outcome.status,
                reason_code=outcome.reason,
                confidence=_unscored(),
                **_location_fields(group),
            )
        )
    return tuple(rows)


def _unchecked(gold_text: str | None, pending: bool) -> _Outcome:
    comparison = _T.ONLY_IN_GOLD if gold_text is not None else _T.MISSING_VALUE
    if pending:
        reason = _R.NO_SOURCE_RULE
    elif gold_text is not None:
        reason = _R.MISSING_EVIDENCE_VALUE
    else:
        reason = _R.NO_VALUE
    return _Outcome(_V.CANNOT_BE_VERIFIED, reason, comparison)


# --- sources and rationales ---


def _summary(item: EvidenceAssertion, matches: bool | None) -> SourceSummary:
    return SourceSummary(
        source_id=item.source_id,
        value=item.raw_value,
        url=item.url_or_identifier,
        data_group=item.data_group,
        quality_label=item.quality_label,
        source_last_update=item.source_last_update,
        retrieved_at=item.retrieved_at,
        matches_directory=matches,
        status_detail=item.status_detail,
    )


def _unplanned_rationale(spec: FieldSpec, plan: SearchPlan) -> str:
    if spec.name not in plan.requested_fields:
        return _NOT_REQUESTED
    reason = next(
        (u.reason.value for u in plan.unplanned_fields if u.field_name == spec.name), "NO_TASK"
    )
    return f"Not checked: no source is planned for this field ({reason})."


def _provider_rationale(outcome: _Outcome, ranks: Sequence[RankedSource]) -> str:
    if outcome.winner is not None and outcome.reason in _WITH_WINNER:
        rank = next(r.rank for r in ranks if r.source is outcome.winner)
        return _WITH_WINNER[outcome.reason].format(source=outcome.winner.value.upper(), rank=rank)
    return _WITHOUT_WINNER[outcome.reason]


def _location_rationale(rows: Sequence[ValidationRow]) -> str:
    counts = Counter(row.validation_status for row in rows)
    noun = "office" if len(rows) == 1 else "offices"
    parts = ", ".join(f"{counts[s]} {s.value}" for s in _COUNT_ORDER if counts[s])
    return f"{len(rows)} {noun}: {parts}."
