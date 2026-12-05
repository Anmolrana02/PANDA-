"""What the web adapters share (spec 06-web Parts C and D).

Settings, the page cache (D7), the Firecrawl call with retries, and the one
table that turns grounded ProviderFacts into evidence assertions (C4).
"""

import asyncio
import hashlib
import os
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any, Self

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr, ValidationError

from agent_plane.evs.adapters.base import EvidenceRequest, field_text
from agent_plane.evs.llm_extract import (
    ExtractSettings,
    OfficeFacts,
    ProviderFacts,
    Quoted,
    ValueKind,
    appears,
)
from common.evidence import (
    MAX_RAW_VALUE_LENGTH,
    AssertionStatus,
    EvidenceAssertion,
    LocationRef,
    NonEmptyStr,
    QualityLabel,
    SourceId,
)
from common.field_catalog import FieldLevel, get_field

__all__ = [
    "DEFAULT_CACHE_DAYS",
    "DEFAULT_CACHE_DIR",
    "FIRECRAWL_SCRAPE_URL",
    "FIRECRAWL_TIMEOUT_SECONDS",
    "NOT_NAMED_DETAIL",
    "FetchedPage",
    "FirecrawlError",
    "PageCache",
    "Wait",
    "WebConfigError",
    "WebSettings",
    "facts_to_assertions",
    "firecrawl_post",
    "unfound_assertions",
]

FIRECRAWL_SCRAPE_URL = "https://api.firecrawl.dev/v2/scrape"
FIRECRAWL_TIMEOUT_SECONDS = 60.0
RETRY_WAITS: tuple[float, ...] = (1.0, 3.0)
"""Seconds to wait before the second and third attempt (the NPPES rule)."""
DEFAULT_CACHE_DAYS = 7
DEFAULT_CACHE_DIR = Path(".cache/panda")

NOT_NAMED_DETAIL = "provider not named on page"
NO_MAPPING_DETAIL = "web adapter has no mapping for this field"
TOO_LONG_DETAIL = "value too long"

_KEY_VAR = "FIRECRAWL_API_KEY"
_CACHE_VAR = "PANDA_CACHE_DIR"
_DAYS_VAR = "PANDA_WEB_CACHE_DAYS"
_S = AssertionStatus

Wait = Callable[[float], Awaitable[None]]


class WebConfigError(ValueError):
    """The web source settings are missing or wrong. Never contains a key."""


class WebSettings(BaseModel):
    """What the web adapters need. Read only when a web source is enabled."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    firecrawl_api_key: SecretStr
    cache_dir: Path = DEFAULT_CACHE_DIR
    cache_days: int = Field(default=DEFAULT_CACHE_DAYS, ge=0)
    extract: ExtractSettings

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Read the Firecrawl, cache and Gemini settings."""
        key = environ.get(_KEY_VAR, "").strip()
        if not key:
            raise WebConfigError(f"set {_KEY_VAR} to use a web source")
        raw = environ.get(_DAYS_VAR, "").strip()
        if raw and not re.fullmatch(r"[0-9]+", raw):
            raise WebConfigError(f"{_DAYS_VAR} must be a whole number of 0 or more, got {raw!r}")
        return cls(
            firecrawl_api_key=SecretStr(key),
            cache_dir=Path(environ.get(_CACHE_VAR, "") or DEFAULT_CACHE_DIR),
            cache_days=int(raw) if raw else DEFAULT_CACHE_DAYS,
            extract=ExtractSettings.from_env(environ),
        )


# --- pages and their cache (D7) ---


class FetchedPage(BaseModel):
    """One page's markdown and when it was fetched."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    url: NonEmptyStr
    markdown: NonEmptyStr
    fetched_at: AwareDatetime


class PageCache:
    """`<cache_dir>/web/<sha256 of the key>.json`, reused for `days` days."""

    def __init__(self, cache_dir: Path, days: int) -> None:
        self._folder = cache_dir / "web"
        self._keep = timedelta(days=days)

    def _path(self, key: str) -> Path:
        return self._folder / f"{hashlib.sha256(key.encode()).hexdigest()}.json"

    def get(self, url: str) -> FetchedPage | None:
        """The saved page, or None when there is none, it is old or it can't be read."""
        try:
            page = FetchedPage.model_validate_json(self._path(url).read_text(encoding="utf-8"))
        except (OSError, ValidationError):
            return None
        return page if datetime.now(UTC) - page.fetched_at < self._keep else None

    def put(self, page: FetchedPage) -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        self._path(page.url).write_text(page.model_dump_json(), encoding="utf-8")


# --- Firecrawl ---


class FirecrawlError(Exception):
    """A Firecrawl call or page failed. The message is a short reason."""


async def firecrawl_post(
    client: httpx.AsyncClient,
    endpoint: str,
    api_key: SecretStr,
    body: Mapping[str, Any],
    wait: Wait = asyncio.sleep,
) -> dict[str, Any]:
    """The JSON of a successful reply, after up to 3 attempts; else FirecrawlError."""
    headers = {"Authorization": f"Bearer {api_key.get_secret_value()}"}
    reason = "no attempt made"
    for pause in (None, *RETRY_WAITS):
        if pause is not None:
            await wait(pause)
        try:
            response = await client.post(
                endpoint, json=dict(body), headers=headers, timeout=FIRECRAWL_TIMEOUT_SECONDS
            )
        except httpx.TimeoutException:
            reason = "timeout"
            continue
        except httpx.TransportError:
            reason = "connection error"
            continue
        if response.status_code == httpx.codes.OK:
            return _reply(response)
        reason = f"HTTP {response.status_code}"
        if not (response.status_code >= 500 or response.status_code == 429):
            break
    raise FirecrawlError(reason)


def _reply(response: httpx.Response) -> dict[str, Any]:
    try:
        reply = response.json()
    except ValueError:
        raise FirecrawlError("reply is not JSON") from None
    if not isinstance(reply, dict) or reply.get("success") is not True:
        raise FirecrawlError("scrape failed")
    return reply


# --- facts to evidence (C4) ---

# Field -> the ProviderFacts attributes that fill its Gold columns, in column order.
_PROVIDER_SLOTS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "provider_name": ("first_name", "middle_name", "last_name"),
        "provider_suffix": ("suffix",),
        "gender": ("gender",),
        "degree": ("degree",),
        "board_certifications": ("board_certifications",),
        "medical_school": ("medical_school",),
        "specialty": ("specialties",),
        "role": ("role",),
        "languages": ("languages",),
    }
)
_ADDRESS = ("address_line_1", "address_line_2", "city", "state", "zip")
_OFFICE_SLOTS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "practice_address": _ADDRESS,
        "practice_locations": _ADDRESS,
        "location_name": ("name",),
        "phone": ("phone",),
        "website": ("website",),
        "office_hours": ("office_hours",),
        "weekend_hours": ("weekend_hours",),
        "accepting_new_patients": ("accepting_new_patients",),
        "patient_age_restrictions": ("patient_age_restrictions",),
        "office_languages": ("languages",),
        "accommodations": ("ada_accessible",),
        "interpreter_services": ("interpreter_services",),
        "telehealth": ("telehealth",),
        "practice_organization": ("organization",),
    }
)
_KINDS: Mapping[str, ValueKind] = MappingProxyType(
    {"phone": ValueKind.PHONE, "website": ValueKind.WEBSITE}
)

Probe = tuple[str, ValueKind]
"""Something to look for on the pages, to say where a value came from."""


class _Stamp:
    """What every assertion of one fetch shares."""

    def __init__(
        self,
        request: EvidenceRequest,
        source_id: SourceId,
        adapter_version: str,
        pages: Sequence[FetchedPage],
        note: str | None,
    ) -> None:
        self.request = request
        self.source_id = source_id
        self.adapter_version = adapter_version
        self.pages = pages
        self.note = note

    def _page_of(self, probes: Sequence[Probe]) -> FetchedPage:
        """The first page holding the first findable probe; else the first page."""
        for text, kind in probes:
            for page in self.pages:
                if appears(text, page.markdown, kind):
                    return page
        return self.pages[0]

    def make(
        self,
        field: str,
        raw_value: str | None,
        probes: Sequence[Probe] = (),
        location: LocationRef | None = None,
    ) -> EvidenceAssertion:
        detail = self.note if raw_value is None else None
        if raw_value is not None and len(raw_value) > MAX_RAW_VALUE_LENGTH:
            raw_value, detail = None, TOO_LONG_DETAIL
        page = self._page_of(probes)
        return EvidenceAssertion(
            case_id=self.request.case_id,
            npi=self.request.npi,
            field_name=field,
            data_group=self.request.task.data_group,
            source_id=self.source_id,
            raw_value=raw_value,
            status=_S.NO_VALUE if raw_value is None else _S.FOUND,
            status_detail=detail,
            url_or_identifier=page.url,
            retrieved_at=page.fetched_at,
            quality_label=QualityLabel.TRANSFORMED,
            adapter_version=self.adapter_version,
            location_ref=location,
        )


def facts_to_assertions(
    request: EvidenceRequest,
    source_id: SourceId,
    adapter_version: str,
    facts: ProviderFacts,
    pages: Sequence[FetchedPage],
    note: str | None = None,
) -> list[EvidenceAssertion]:
    """Assertions for the task's fields: one per provider field, one per office for
    location fields. `note` (failed pages) goes on the NO_VALUE ones."""
    stamp = _Stamp(request, source_id, adapter_version, pages, note)
    found: list[EvidenceAssertion] = []
    for field in request.task.fields:
        if get_field(field).level is FieldLevel.PROVIDER and field in _PROVIDER_SLOTS:
            raw, probes = _provider_value(field, facts)
            found.append(stamp.make(field, raw, probes))
        elif field in _OFFICE_SLOTS:
            found.extend(_office_assertions(stamp, field, facts.offices))
        else:
            found.append(
                stamp.make(field, None).model_copy(
                    update={"status": _S.UNAVAILABLE, "status_detail": NO_MAPPING_DETAIL}
                )
            )
    return found


def unfound_assertions(
    request: EvidenceRequest,
    source_id: SourceId,
    adapter_version: str,
    url: str,
    detail: str,
) -> list[EvidenceAssertion]:
    """One NOT_FOUND assertion per task field."""
    now = datetime.now(UTC)
    return [
        EvidenceAssertion(
            case_id=request.case_id,
            npi=request.npi,
            field_name=field,
            data_group=request.task.data_group,
            source_id=source_id,
            raw_value=None,
            status=_S.NOT_FOUND,
            status_detail=detail,
            url_or_identifier=url,
            retrieved_at=now,
            quality_label=QualityLabel.TRANSFORMED,
            adapter_version=adapter_version,
        )
        for field in request.task.fields
    ]


def _plain(value: Any) -> Any:
    """A fact as field_text takes it: the quoted value, or a list for a tuple."""
    if isinstance(value, Quoted):
        return value.value
    return list(value) if isinstance(value, tuple) else value


def _probes(facts: ProviderFacts | OfficeFacts, attributes: Sequence[str]) -> list[Probe]:
    probes: list[Probe] = []
    for name in attributes:
        value = getattr(facts, name)
        if isinstance(value, Quoted):
            probes.append((value.quote, ValueKind.TEXT))
        elif isinstance(value, tuple):
            probes.extend((item, ValueKind.TEXT) for item in value)
        elif value is not None:
            probes.append((value, _KINDS.get(name, ValueKind.TEXT)))
    return probes


def _provider_value(field: str, facts: ProviderFacts) -> tuple[str | None, list[Probe]]:
    attributes = _PROVIDER_SLOTS[field]
    columns = get_field(field).gold_columns
    values = [_plain(getattr(facts, name)) for name in attributes]
    if field == "specialty":  # the first is primary, the rest additional
        (specialties,) = values
        values = [specialties[0], specialties[1:]] if specialties else [None, None]
    if field == "provider_name" and not (facts.first_name and facts.last_name):
        return None, []  # a lone last name would read as a different person
    return field_text(columns, values), _probes(facts, attributes)


def _office_assertions(
    stamp: _Stamp, field: str, offices: Sequence[OfficeFacts]
) -> list[EvidenceAssertion]:
    """One assertion per office, "web-<n>" in reply order (D9)."""
    if not offices:
        return [stamp.make(field, None)]
    attributes = _OFFICE_SLOTS[field]
    columns = (
        get_field("practice_address").gold_columns
        if attributes == _ADDRESS
        else get_field(field).gold_columns
    )
    found = []
    for number, office in enumerate(offices, start=1):
        raw = field_text(columns, [_plain(getattr(office, name)) for name in attributes])
        ref = _location_ref(office, f"web-{number}")
        found.append(stamp.make(field, raw, _probes(office, attributes), ref))
    return found


def _location_ref(office: OfficeFacts, office_id: str) -> LocationRef:
    """'line 1 line 2, city state zip' (the CAQH rule), else the name or the id."""
    street = " ".join(p for p in (office.address_line_1, office.address_line_2) if p)
    place = " ".join(p for p in (office.city, office.state, office.zip) if p)
    display = ", ".join(p for p in (street, place) if p)
    return LocationRef(
        display_address=display or office.name or office_id,
        location_name=office.name,
        practice_location_id=office_id,
    )
