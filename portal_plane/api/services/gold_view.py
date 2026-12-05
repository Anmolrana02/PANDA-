"""Small read-only views of Gold rows for the screen: display name, type, locations."""

from pathlib import Path
from typing import Any

from data_plane.seed.load_seed import load_gold

__all__ = ["gold_by_npi", "location_count", "provider_name", "text_or_none"]


def text_or_none(value: Any) -> str | None:
    """The text, trimmed; None for anything empty or the literal "null"."""
    return value.strip() if isinstance(value, str) and value.strip() not in ("", "null") else None


def provider_name(row: dict[str, Any]) -> str:
    """'first middle last', leaving out empty parts."""
    parts = (text_or_none(row.get(column)) for column in ("first_name", "middle_name", "last_name"))
    return " ".join(part for part in parts if part)


def location_count(row: dict[str, Any]) -> int:
    locations = row.get("practice_location_id")
    return len(locations) if isinstance(locations, list) else 0


def gold_by_npi(seed_dir: Path) -> dict[str, dict[str, Any]]:
    """Every Gold row by NPI (read now: no cache)."""
    return {str(row["npi"]): row for row in load_gold(seed_dir) if row.get("npi")}
