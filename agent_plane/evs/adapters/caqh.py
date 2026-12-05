"""Adapter for trust-matrix source "CAQH": reads caqh_.csv (spec 03-evidence Part B).

Returns raw values exactly as CAQH has them (no parsing, no mapping to Gold's
words: Phase 4). A field's CAQH columns are its catalog trust_fields, matched
to CAQH's column names ignoring case; nothing is typed in per field. Offices
are reported as CAQH sees them, with CAQH's own ids (matching them to Gold
offices is Phase 4).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from agent_plane.evs.adapters.base import (
    EvidenceRequest,
    SourceUnavailable,
    field_text,
    make_bundle,
)
from common.evidence import (
    MAX_RAW_VALUE_LENGTH,
    AssertionStatus,
    EvidenceAssertion,
    EvidenceBundle,
    LocationRef,
    QualityLabel,
    SourceId,
)
from common.field_catalog import FieldLevel, FieldSpec, get_field
from data_plane.seed.load_seed import SEED_DIR, Row, load_caqh

__all__ = [
    "AMBIGUOUS_DETAIL",
    "NO_COLUMN_DETAIL",
    "NO_OFFICES_DETAIL",
    "CaqhAdapter",
]

NO_COLUMN_DETAIL = "CAQH has no column for this field"
AMBIGUOUS_DETAIL = "CAQH does not list this field per office"
NO_OFFICES_DETAIL = "CAQH lists no offices"

_NOT_FOUND_ID = "caqh:not-found"
_DATE_COLUMN = "attenstation_date"  # CAQH's spelling
_ATTESTATION_COLUMN = "attestation_number"
_OFFICE_ID = "practice_location_id"
_OFFICE_NAME = "location_name"
_STREET = ("provider_address_line_1", "provider_address_line_2")
_PLACE = ("provider_city", "provider_state", "provider_zip")
_S = AssertionStatus


@dataclass(frozen=True)
class _Stamp:
    """What every assertion of one fetch shares: case, source id, source date, time."""

    request: EvidenceRequest
    url: str
    source_date: date | None
    now: datetime

    def make(
        self,
        field_name: str,
        status: AssertionStatus,
        raw_value: str | None = None,
        detail: str | None = None,
        location: LocationRef | None = None,
    ) -> EvidenceAssertion:
        if raw_value is not None and len(raw_value) > MAX_RAW_VALUE_LENGTH:
            raise SourceUnavailable(
                f"CAQH: value for {field_name} is longer than {MAX_RAW_VALUE_LENGTH} characters"
            )
        return EvidenceAssertion(
            case_id=self.request.case_id,
            npi=self.request.npi,
            field_name=field_name,
            data_group=self.request.task.data_group,
            source_id=SourceId.CAQH,
            raw_value=raw_value,
            status=status,
            status_detail=detail,
            url_or_identifier=self.url,
            retrieved_at=self.now,
            source_last_update=self.source_date,
            quality_label=QualityLabel.STATED,
            adapter_version=CaqhAdapter.adapter_version,
            location_ref=location,
        )


class CaqhAdapter:
    """Reads the CAQH extract once, when created, and answers tasks from it."""

    source_id = SourceId.CAQH
    adapter_version = "caqh-v1"

    def __init__(self, seed_dir: Path = SEED_DIR) -> None:
        try:
            rows: list[Row] | None = load_caqh(seed_dir)
        except FileNotFoundError:
            rows = None  # fetch reports the source as unavailable
        self._by_npi: dict[str, list[Row]] | None = None if rows is None else _index(rows)
        self._columns: dict[str, str] = {name.lower(): name for name in rows[0]} if rows else {}

    async def fetch(self, request: EvidenceRequest) -> EvidenceBundle:
        """One bundle for the request's task: assertions in task-field order."""
        if self._by_npi is None:
            raise SourceUnavailable("CAQH: source file not found")
        now = datetime.now(UTC)
        rows = self._by_npi.get(request.npi, [])
        if len(rows) > 1:
            raise SourceUnavailable("CAQH: more than one row for this NPI")
        if not rows:
            stamp = _Stamp(request, _NOT_FOUND_ID, None, now)
            assertions = [stamp.make(name, _S.NOT_FOUND) for name in request.task.fields]
        else:
            row = rows[0]
            stamp = _Stamp(request, _identifier(row), _source_date(row), now)
            assertions = [
                item
                for name in request.task.fields
                for item in self._field_assertions(stamp, row, get_field(name))
            ]
        return make_bundle(request, SourceId.CAQH, assertions, now)

    def _field_assertions(
        self, stamp: _Stamp, row: Row, spec: FieldSpec
    ) -> list[EvidenceAssertion]:
        columns = [self._columns.get(name.lower()) for name in spec.trust_fields]
        if None in columns:
            return [stamp.make(spec.name, _S.UNAVAILABLE, detail=NO_COLUMN_DETAIL)]
        values = [row[column] for column in columns if column is not None]
        if spec.level is FieldLevel.PROVIDER:
            return [_found_or_empty(stamp, spec, values)]
        return self._office_assertions(stamp, row, spec, values)

    def _office_assertions(
        self, stamp: _Stamp, row: Row, spec: FieldSpec, values: Sequence[Any]
    ) -> list[EvidenceAssertion]:
        office_ids = row[self._column(_OFFICE_ID)]
        if not office_ids:
            return [stamp.make(spec.name, _S.NO_VALUE, detail=NO_OFFICES_DETAIL)]
        count = len(office_ids)
        per_office = all(isinstance(value, list) and len(value) == count for value in values)
        assertions = []
        for index in range(count):
            location = self._location_ref(row, index)
            if not per_office:
                assertions.append(
                    stamp.make(spec.name, _S.AMBIGUOUS, detail=AMBIGUOUS_DETAIL, location=location)
                )
                continue
            at_office = [value[index] for value in values]
            assertions.append(_found_or_empty(stamp, spec, at_office, location))
        return assertions

    def _column(self, name: str) -> str:
        return self._columns[name.lower()]

    def _location_ref(self, row: Row, index: int) -> LocationRef:
        office = {
            name: _item(row[self._column(name)], index)
            for name in (_OFFICE_ID, _OFFICE_NAME, *_STREET, *_PLACE)
        }
        name = _text(office[_OFFICE_NAME])
        office_id = _text(office[_OFFICE_ID])
        return LocationRef(
            display_address=_display_address(office),
            location_name=name or None,
            practice_location_id=office_id or None,
        )


def _index(rows: list[Row]) -> dict[str, list[Row]]:
    by_npi: dict[str, list[Row]] = {}
    for row in rows:
        by_npi.setdefault(str(row["npi"]), []).append(row)
    return by_npi


def _found_or_empty(
    stamp: _Stamp,
    spec: FieldSpec,
    values: Sequence[Any],
    location: LocationRef | None = None,
) -> EvidenceAssertion:
    raw = field_text(spec.trust_fields, values)
    status = _S.NO_VALUE if raw is None else _S.FOUND
    return stamp.make(spec.name, status, raw_value=raw, location=location)


def _identifier(row: Row) -> str:
    number = row.get(_ATTESTATION_COLUMN)
    if not isinstance(number, str) or not number:
        raise SourceUnavailable("CAQH: attestation number is missing")
    return f"caqh:{number}"


def _source_date(row: Row) -> date:
    """The date part of the attestation date/time, as written (its own offset kept)."""
    value = row.get(_DATE_COLUMN)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).date()
        except ValueError:
            pass
    raise SourceUnavailable("CAQH: attestation date is not a date")


def _item(values: Any, index: int) -> Any:
    if isinstance(values, list) and index < len(values):
        return values[index]
    return None


def _text(value: Any) -> str:
    return "" if value is None or value == "" or value == [] else str(value)


def _display_address(office: Mapping[str, Any]) -> str:
    """'line 1 line 2, city state zip', skipping empty parts; else the name or the id.

    The same rule as the skeleton report's office address (spec 02d-2).
    """
    street = " ".join(part for part in (_text(office[c]) for c in _STREET) if part)
    place = " ".join(part for part in (_text(office[c]) for c in _PLACE) if part)
    address = ", ".join(part for part in (street, place) if part)
    if address:
        return address
    return _text(office[_OFFICE_NAME]) or f"Location {_text(office[_OFFICE_ID])}"
