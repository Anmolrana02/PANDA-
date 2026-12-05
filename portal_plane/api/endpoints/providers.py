"""Provider search in Gold (spec P1 Part B1). Gold is read on every call (no cache)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from data_plane.seed.load_seed import load_gold
from portal_plane.api.deps import get_settings
from portal_plane.api.schemas import ProviderItem
from portal_plane.api.services.gold_view import location_count, provider_name, text_or_none
from portal_plane.api.settings import PortalSettings

__all__ = ["router"]

router = APIRouter()

DEFAULT_LIMIT = 25
MAX_LIMIT = 100


def _item(row: dict[str, Any]) -> ProviderItem:
    return ProviderItem(
        npi=str(row["npi"]),
        name=provider_name(row),
        npi_type=text_or_none(row.get("npi_type")),
        location_count=location_count(row),
    )


def _matches(row: dict[str, Any], q: str) -> bool:
    if q.isdigit():
        return str(row["npi"]).startswith(q)
    return q.casefold() in provider_name(row).casefold()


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
