"""Match each source office to a Gold office (spec 04-validation Part C).

Pure, no I/O. Offices match on the cleaned street (without the suite) plus
the first five zip digits (decision 5). Several Gold candidates are told apart
by an equal cleaned location name; offices no Gold office has become
reported-only groups `addr:<street>|<zip5>` (decisions 6 and 14). Web sources
never add offices: theirs that match no Gold office are dropped (spec 06 C5).
"""

import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict

from agent_plane.graph.skeleton_steps import location_context, office_values
from agent_plane.graph.validation.normalizers import (
    address_key,
    company_name,
    street_key,
    zip5,
)
from common.evidence import AssertionStatus, EvidenceAssertion, LocationRef, SourceId
from common.finding_key import REPORTED_ONLY_PREFIX
from common.validation_report import LocationContext
from data_plane.stores.directory_store import GoldRecord

__all__ = [
    "OFFICE_DROPPING_SOURCES",
    "REPORTED_ONLY_PREFIX",
    "OfficeAssignment",
    "OfficeGroup",
    "OfficeMap",
    "OfficeStatus",
    "match_offices",
    "office_id_of",
]

OFFICE_DROPPING_SOURCES = frozenset({SourceId.PROVIDER_WEBSITE, SourceId.GOOGLE_SEARCH})
"""Sources that only check Gold offices: a web page may list dozens (spec 06 D9)."""

_ADDRESS_FIELD = "practice_address"
_LINE1, _ZIP = "provider_address_line_1", "provider_zip"
_NAME = "location_name"


class OfficeStatus(StrEnum):
    MATCHED = "MATCHED"  # at least one source office was assigned to this Gold office
    AMBIGUOUS = "AMBIGUOUS"  # none was, but one could have been this office or another
    NOT_REPORTED = "NOT_REPORTED"  # no source reports this Gold office
    REPORTED_ONLY = "REPORTED_ONLY"  # a source office Gold doesn't have


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class OfficeGroup(_Frozen):
    """One location group of the report: a Gold office or a reported-only address."""

    group_id: str
    context: LocationContext
    status: OfficeStatus


class OfficeAssignment(_Frozen):
    """Where one source office went: a group, or None with the Gold offices it could be."""

    source_id: SourceId
    office_id: str
    group_id: str | None
    candidates: tuple[str, ...] = ()
    dropped: bool = False


class OfficeMap(_Frozen):
    """Gold groups in Gold order, then reported-only groups; assignments in first-seen order."""

    groups: tuple[OfficeGroup, ...]
    assignments: tuple[OfficeAssignment, ...]

    def group_of(self, source_id: SourceId, office_id: str) -> str | None:
        """The group a source office belongs to; None if it is ambiguous or unknown."""
        for assignment in self.assignments:
            if (assignment.source_id, assignment.office_id) == (source_id, office_id):
                return assignment.group_id
        return None

    def is_dropped(self, source_id: SourceId, office_id: str) -> bool:
        """True for a web office that matched no Gold office."""
        return any(
            a.dropped and (a.source_id, a.office_id) == (source_id, office_id)
            for a in self.assignments
        )

    def dropped_counts(self) -> dict[SourceId, int]:
        """How many offices were dropped, per source."""
        return dict(Counter(a.source_id for a in self.assignments if a.dropped))


@dataclass(frozen=True)
class _GoldOffice:
    group_id: str
    key: str | None
    name: str
    context: LocationContext


@dataclass
class _SourceOffice:
    source_id: SourceId
    office_id: str
    ref: LocationRef
    address: str | None = None


def match_offices(gold: GoldRecord, assertions: Sequence[EvidenceAssertion]) -> OfficeMap:
    """Assign every source office in the assertions to a location group (C1-C6)."""
    gold_offices = _gold_offices(gold)
    reported: dict[str, OfficeGroup] = {}
    assignments = [
        _assign(office, gold_offices, reported) for office in _source_offices(assertions)
    ]
    groups = [
        OfficeGroup(
            group_id=office.group_id,
            context=office.context,
            status=_gold_status(office.group_id, assignments),
        )
        for office in gold_offices
    ]
    return OfficeMap(groups=(*groups, *reported.values()), assignments=tuple(assignments))


def _gold_offices(gold: GoldRecord) -> list[_GoldOffice]:
    offices = []
    for index, group_id in enumerate(gold.location_ids):
        values = office_values(gold, index)
        offices.append(
            _GoldOffice(
                group_id=group_id,
                key=_usable_key(values.get(_LINE1), values.get(_ZIP)),
                name=company_name(_text(values.get(_NAME))),
                context=location_context(values),
            )
        )
    return offices


def office_id_of(ref: LocationRef) -> str:
    """A source office's id: the source's own, else its display address (Part C default 2)."""
    return ref.practice_location_id or ref.display_address


def _source_offices(assertions: Iterable[EvidenceAssertion]) -> list[_SourceOffice]:
    """Each source office once, in first-seen order, with its FOUND practice_address (C1)."""
    offices: dict[tuple[SourceId, str], _SourceOffice] = {}
    for assertion in assertions:
        ref = assertion.location_ref
        if ref is None:
            continue
        office_id = office_id_of(ref)
        office = offices.setdefault(
            (assertion.source_id, office_id), _SourceOffice(assertion.source_id, office_id, ref)
        )
        found = assertion.status is AssertionStatus.FOUND
        if assertion.field_name == _ADDRESS_FIELD and found and office.address is None:
            office.address = assertion.raw_value
    return list(offices.values())


def _assign(
    office: _SourceOffice, gold_offices: Sequence[_GoldOffice], reported: dict[str, OfficeGroup]
) -> OfficeAssignment:
    drops = office.source_id in OFFICE_DROPPING_SOURCES
    key = _source_key(office.address)
    if key is None:  # no usable address: ambiguous, between no particular offices
        return _assignment(office, None, dropped=drops)
    candidates = [g for g in gold_offices if g.key == key]
    if not candidates:
        if drops:
            return _assignment(office, None, dropped=True)
        return _assignment(office, _reported_only(key, office.ref, reported))
    picked = _pick(candidates, company_name(office.ref.location_name or ""))
    if picked is not None:
        return _assignment(office, picked)
    return _assignment(office, None, tuple(g.group_id for g in candidates))


def _pick(candidates: Sequence[_GoldOffice], name: str) -> str | None:
    """The one candidate, or the one whose cleaned name equals the source's (C2)."""
    if len(candidates) == 1:
        return candidates[0].group_id
    named = [g for g in candidates if name and g.name == name]
    return named[0].group_id if len(named) == 1 else None


def _reported_only(key: str, ref: LocationRef, reported: dict[str, OfficeGroup]) -> str:
    """The reported-only group for this address; the first office seen gives its context (C3)."""
    group_id = REPORTED_ONLY_PREFIX + key
    if group_id not in reported:
        reported[group_id] = OfficeGroup(
            group_id=group_id,
            context=LocationContext(
                display_address=ref.display_address,
                location_name=ref.location_name,
                practice_location_id=None,
            ),
            status=OfficeStatus.REPORTED_ONLY,
        )
    return group_id


def _gold_status(group_id: str, assignments: Sequence[OfficeAssignment]) -> OfficeStatus:
    """C4: MATCHED beats AMBIGUOUS beats NOT_REPORTED."""
    if any(a.group_id == group_id for a in assignments):
        return OfficeStatus.MATCHED
    if any(group_id in a.candidates for a in assignments):
        return OfficeStatus.AMBIGUOUS
    return OfficeStatus.NOT_REPORTED


def _assignment(
    office: _SourceOffice,
    group_id: str | None,
    candidates: tuple[str, ...] = (),
    *,
    dropped: bool = False,
) -> OfficeAssignment:
    return OfficeAssignment(
        source_id=office.source_id,
        office_id=office.office_id,
        group_id=group_id,
        candidates=candidates,
        dropped=dropped,
    )


def _source_key(address: str | None) -> str | None:
    """The address key of a source office's practice_address JSON, or None (plan default 3)."""
    if address is None:
        return None
    try:
        parsed = json.loads(address)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, Mapping):
        return None
    return _usable_key(parsed.get(_LINE1), parsed.get(_ZIP))


def _usable_key(line1: Any, zip_code: Any) -> str | None:
    """'<street>|<zip5>' when both parts are there; else None (plan defaults 3 and 4)."""
    line, code = _text(line1), _text(zip_code)
    if not street_key(line) or zip5(code) is None:
        return None
    return address_key(line, code)


def _text(value: Any) -> str:
    return "" if value is None else str(value)
