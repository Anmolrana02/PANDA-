"""Reads the Gold record. Read-only: nothing here writes to Gold (spec 02d-1 Part A).

`gold_version` is a fingerprint of the Gold file's bytes, so it changes
whenever the file changes. Gold is read on every call: no cache, no hidden
global state. Reading the trust rules through this file comes in Phase 3.
"""

import hashlib
import re
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, field_serializer, field_validator, model_validator

from common.evidence import NonEmptyStr, Npi
from common.field_catalog import FieldLevel, all_fields
from data_plane.seed.load_seed import GOLD_FILE, SEED_DIR, load_gold

__all__ = [
    "GoldRecord",
    "ProviderNotInDirectory",
    "get_gold_record",
    "gold_fingerprint",
]

FINGERPRINT_PREFIX = "gold-sha256-"
_FINGERPRINT_LENGTH = 12
_LOCATION_ID = "practice_location_id"
_NPI_FORMAT = re.compile(r"^\d{10}$")

# Gold columns the field catalog names, and the ones that hold one value per location.
CATALOG_COLUMNS: frozenset[str] = frozenset(
    {column for spec in all_fields() for column in spec.gold_columns} | {_LOCATION_ID}
)
LOCATION_COLUMNS: frozenset[str] = frozenset(
    {
        column
        for spec in all_fields()
        if spec.level is FieldLevel.LOCATION
        for column in spec.gold_columns
    }
    | {_LOCATION_ID}
)


class ProviderNotInDirectory(LookupError):
    """The NPI is not in the Gold file. The message shows only its last four digits."""


def gold_fingerprint(path: Path) -> str:
    """'gold-sha256-' plus the first 12 hex characters of the SHA-256 of the file's bytes."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return FINGERPRINT_PREFIX + digest[:_FINGERPRINT_LENGTH]


class GoldRecord(BaseModel):
    """One provider's published record, with the version of the Gold file it came from."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    npi: Npi
    gold_version: NonEmptyStr
    values: Mapping[str, Any]

    @field_validator("values")
    @classmethod
    def _freeze(cls, value: Mapping[str, Any]) -> Mapping[str, Any]:
        return MappingProxyType(dict(value))

    @field_serializer("values")
    def _as_dict(self, value: Mapping[str, Any]) -> dict[str, Any]:
        return dict(value)

    @model_validator(mode="after")
    def _check_row(self) -> Self:
        if self.values.get("npi") != self.npi:
            raise ValueError("values['npi'] does not match npi")
        missing = sorted(CATALOG_COLUMNS - set(self.values))
        if missing:
            raise ValueError(f"Gold columns missing: {missing}")
        self._check_locations()
        return self

    def _check_locations(self) -> None:
        lengths = set()
        for column in sorted(LOCATION_COLUMNS):
            cell = self.values[column]
            if not isinstance(cell, list):
                # ValueError, not TypeError: Pydantic turns only ValueError into ValidationError.
                raise ValueError(f"location column {column!r} must be a list")  # noqa: TRY004
            lengths.add(len(cell))
        if len(lengths) > 1:
            raise ValueError("location columns have different lengths")
        ids = self.values[_LOCATION_ID]
        if not ids:
            raise ValueError("the provider has no locations")
        if any(not isinstance(item, str) or not item for item in ids):
            raise ValueError("a location id is empty")
        if len(set(ids)) != len(ids):
            raise ValueError("a location id is repeated")

    @property
    def location_ids(self) -> tuple[str, ...]:
        """The practice_location_id values, in Gold order."""
        return tuple(self.values[_LOCATION_ID])


def get_gold_record(npi: str, seed_dir: Path = SEED_DIR) -> GoldRecord:
    """One provider's Gold record. The NPI format is checked before any file is read."""
    if not _NPI_FORMAT.match(npi):
        raise ValueError("npi must be exactly 10 digits")
    for row in load_gold(seed_dir):
        if row.get("npi") == npi:
            version = gold_fingerprint(seed_dir / GOLD_FILE)
            return GoldRecord(npi=npi, gold_version=version, values=row)
    raise ProviderNotInDirectory(f"provider ...{npi[-4:]} is not in the directory")
