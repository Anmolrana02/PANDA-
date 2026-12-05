"""The evaluation numbers: hand labels against the agent's findings (spec 08-eval Part B).

Pure: no file or network access, and the same input gives the same result.
Only ids, field names, statuses and counts come in or go out, apart from
`recommended_match`, which Part C calls on this machine so that values never
leave it.
"""

import math
from collections.abc import Iterable, Sequence

from pydantic import BaseModel, ConfigDict

from agent_plane.eval.labels import Label, Truth
from agent_plane.graph.routing.router import Route
from agent_plane.graph.validation.comparators import ComparisonOutcome, compare
from common.field_catalog import all_fields
from common.finding_key import FindingKey
from common.validation_report import ValidationStatus

__all__ = [
    "EvalResult",
    "Finding",
    "Numbers",
    "Provider",
    "Rate",
    "Slice",
    "evaluate",
    "recommended_match",
    "wilson",
]

FIRST_GROUP = 10  # "the first 10" (D1)
_Z = 1.959964  # 95%
_FLAGGED = (ValidationStatus.DISCREPANCY, ValidationStatus.FATAL_FLAW)
_NO_COMPARATOR = frozenset({"practice_locations"})  # compared by office matching
_FIXED = (ComparisonOutcome.MATCH, ComparisonOutcome.GOLD_MISSING_PART)


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Finding(_Frozen):
    """What the agent said about one finding."""

    status: ValidationStatus
    score: float | None = None
    recommended_match: bool | None = None


class Provider(_Frozen):
    """One checked provider: the labels and the agent's answers, by finding key."""

    eval_id: str
    labels: dict[str, Label]
    findings: dict[str, Finding]
    route: Route


class Rate(_Frozen):
    """`count` out of `total`. With nothing to count it is "n/a", never 0."""

    count: int
    total: int

    @property
    def value(self) -> float | None:
        return self.count / self.total if self.total else None

    @property
    def text(self) -> str:
        return f"{self.count} of {self.total}" if self.total else "n/a"


class Numbers(_Frozen):
    """The B2 numbers over one set of labelled findings."""

    labelled: int  # RIGHT or WRONG
    unknown: int
    answered: Rate
    accuracy: Rate
    accuracy_interval: tuple[float, float] | None
    confirm_precision: Rate
    catch_rate: Rate
    flag_precision: Rate
    fix_accuracy: Rate
    unsafe_auto_confirms: int
    score_gap: float | None


class Slice(_Frozen):
    overall: Numbers
    by_field: dict[str, Numbers]


class EvalResult(_Frozen):
    providers: int
    first10_providers: int
    everyone: Slice
    first10: Slice


class _Row(_Frozen):
    """One label next to the agent's answer."""

    eval_id: str
    field: str
    truth: Truth
    finding: Finding | None  # None only for UNKNOWN
    route: Route


def recommended_match(field: str, recommended: str | None, right_value: str | None) -> bool | None:
    """Does the recommended value fix Gold? None when there is nothing to compare with."""
    if right_value is None or field in _NO_COMPARATOR:
        return None
    if recommended is None:
        return False
    return compare(field, right_value, recommended).outcome in _FIXED


def wilson(count: int, total: int) -> tuple[float, float] | None:
    """The 95% Wilson interval for count/total; None when total is 0."""
    if not total:
        return None
    share = count / total
    spread = _Z * _Z / total
    centre = share + spread / 2
    half = _Z * math.sqrt(share * (1 - share) / total + spread / (4 * total))
    return (
        max(0.0, (centre - half) / (1 + spread)),
        min(1.0, (centre + half) / (1 + spread)),
    )


def evaluate(providers: Sequence[Provider]) -> EvalResult:
    """Every number, for everyone and for the first 10."""
    ordered = sorted(providers, key=lambda p: p.eval_id)
    ids = [p.eval_id for p in ordered]
    twice = next((i for i in ids if ids.count(i) > 1), None)
    if twice is not None:
        raise ValueError(f"{twice} is listed twice")
    rows = [row for provider in ordered for row in _rows(provider)]
    first = [i for i in ids if _number(i) <= FIRST_GROUP]
    return EvalResult(
        providers=len(ids),
        first10_providers=len(first),
        everyone=_slice(rows),
        first10=_slice([row for row in rows if row.eval_id in first]),
    )


def _number(eval_id: str) -> int:
    return int(eval_id.rsplit("-", 1)[1])


def _rows(provider: Provider) -> Iterable[_Row]:
    for key, label in sorted(provider.labels.items()):
        field = FindingKey.from_str(key).field_name
        finding = provider.findings.get(key)
        if finding is None and label.truth is not Truth.UNKNOWN:
            # A wrong representation or a changed Gold file, not silence.
            raise ValueError(f"{provider.eval_id}: no finding for a labelled field: {field}")
        yield _Row(
            eval_id=provider.eval_id,
            field=field,
            truth=label.truth,
            finding=finding,
            route=provider.route,
        )


def _slice(rows: Sequence[_Row]) -> Slice:
    present = {row.field for row in rows}
    return Slice(
        overall=_numbers(rows),
        by_field={
            spec.name: _numbers([row for row in rows if row.field == spec.name])
            for spec in all_fields()
            if spec.name in present
        },
    )


def _numbers(rows: Sequence[_Row]) -> Numbers:
    known = [(r, r.finding) for r in rows if r.truth is not Truth.UNKNOWN and r.finding]
    answered = [(r, f) for r, f in known if f.status is not ValidationStatus.CANNOT_BE_VERIFIED]
    confirmed = [r for r, f in answered if f.status is ValidationStatus.CONFIRMED]
    flagged = [(r, f) for r, f in answered if f.status in _FLAGGED]
    right = [(r, f) for r, f in answered if _is_right(r, f)]
    wrong = [(r, f) for r, f in answered if not _is_right(r, f)]
    caught = [f for r, f in flagged if r.truth is Truth.WRONG]
    fixes = [f.recommended_match for f in caught if f.recommended_match is not None]
    return Numbers(
        labelled=len(known),
        unknown=sum(r.truth is Truth.UNKNOWN for r in rows),
        answered=Rate(count=len(answered), total=len(known)),
        accuracy=Rate(count=len(right), total=len(answered)),
        accuracy_interval=wilson(len(right), len(answered)),
        confirm_precision=Rate(
            count=sum(r.truth is Truth.RIGHT for r in confirmed), total=len(confirmed)
        ),
        catch_rate=Rate(count=len(caught), total=sum(r.truth is Truth.WRONG for r, _f in known)),
        flag_precision=Rate(count=len(caught), total=len(flagged)),
        fix_accuracy=Rate(count=sum(fixes), total=len(fixes)),
        unsafe_auto_confirms=len(
            {
                r.eval_id
                for r, _f in known
                if r.truth is Truth.WRONG and r.route is Route.AUTO_CONFIRM
            }
        ),
        score_gap=_gap(right, wrong),
    )


def _is_right(row: _Row, finding: Finding) -> bool:
    """CONFIRMED on a right value, or a flag on a wrong one (D5)."""
    said_right = finding.status is ValidationStatus.CONFIRMED
    return said_right == (row.truth is Truth.RIGHT)


def _gap(
    right: Sequence[tuple[_Row, Finding]], wrong: Sequence[tuple[_Row, Finding]]
) -> float | None:
    """Average score of right answers minus that of wrong answers."""
    means = []
    for group in (right, wrong):
        scores = [f.score for _r, f in group if f.score is not None]
        if not scores:
            return None
        means.append(sum(scores) / len(scores))
    return means[0] - means[1]
