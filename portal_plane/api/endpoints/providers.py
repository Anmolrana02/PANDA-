"""Provider search in Gold (spec P1 Part B1). Gold is read on every call (no cache)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from data_plane.seed.load_seed import load_gold
from portal_plane.api.deps import get_settings
from portal_plane.api.schemas import ProviderItem
from portal_plane.api.settings import PortalSettings

__all__ = ["router"]

router = APIRouter()

DEFAULT_LIMIT = 25
MAX_LIMIT = 100


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() not in ("", "null") else None


def _name(row: dict[str, Any]) -> str:
    parts = (_text(row.get(column)) for column in ("first_name", "middle_name", "last_name"))
    return " ".join(part for part in parts if part)


def _item(row: dict[str, Any]) -> ProviderItem:
    locations = row.get("practice_location_id")
    return ProviderItem(
        npi=str(row["npi"]),
        name=_name(row),
        npi_type=_text(row.get("npi_type")),
        location_count=len(locations) if isinstance(locations, list) else 0,
    )


def _matches(row: dict[str, Any], q: str) -> bool:
    if q.isdigit():
        return str(row["npi"]).startswith(q)
    return q.casefold() in _name(row).casefold()


@router.get("/providers")
def search_providers(
    settings: Annotated[PortalSettings, Depends(get_settings)],
    q: str = "",
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> list[ProviderItem]:
    """NPI prefix (digits) or part of the name; empty `q` gives the first providers."""
    wanted = q.strip()
    found: list[ProviderItem] = []
    for row in load_gold(settings.seed_dir):
        if row.get("npi") and (not wanted or _matches(row, wanted)):
            found.append(_item(row))
            if len(found) == limit:
                break
    return found
