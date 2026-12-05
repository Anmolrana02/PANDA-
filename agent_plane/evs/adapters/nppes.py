"""Adapter for trust-matrix source "NPPES": queries the public NPPES registry (spec 03 Part C).

One GET per task: `<base_url>?version=2.1&number=<npi>`, 10-second timeout. A
timeout, a connection error, a 5xx or a 429 is retried twice (after 1 s, then
3 s); after that the source is unavailable. Every 200 reply is saved, as
received, to `<cache_dir>/nppes/<npi>.json` for later phases (never read back
in Phase 3). Evidence covers only the task's fields, provider-level, raw values
only. NPPES's names differ from ours, so this file holds the one per-field
table of Phase 3 (rule C5).
"""

import asyncio
import json
import os
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Self

import httpx
from pydantic import BaseModel, ConfigDict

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
    NonEmptyStr,
    QualityLabel,
    SourceId,
)

__all__ = [
    "DEFAULT_CACHE_DIR",
    "NO_MAPPING_DETAIL",
    "NPPES_API_VERSION",
    "NPPES_DEFAULT_URL",
    "NPPES_TIMEOUT_SECONDS",
    "RETRY_WAITS",
    "NppesAdapter",
    "NppesSettings",
]

NPPES_DEFAULT_URL = "https://npiregistry.cms.hhs.gov/api/"
NPPES_API_VERSION = "2.1"
NPPES_TIMEOUT_SECONDS = 10.0
RETRY_WAITS: tuple[float, ...] = (1.0, 3.0)
"""Seconds to wait before the second and third attempt (decision 14)."""
DEFAULT_CACHE_DIR = Path(".cache/panda")
NO_MAPPING_DETAIL = "NPPES adapter has no mapping for this field"

_URL_VAR = "NPPES_API_URL"
_CACHE_VAR = "PANDA_CACHE_DIR"
_RETRY_STATUS = frozenset({429})
_S = AssertionStatus

# Field -> where its values are in one NPPES result. The last key of each path
# is the column name used by field_text (decision 9).
_FIELD_PATHS: Mapping[str, tuple[tuple[str, ...], ...]] = MappingProxyType(
    {
        "npi_type": (("enumeration_type",),),
        "provider_name": (
            ("basic", "first_name"),
            ("basic", "middle_name"),
            ("basic", "last_name"),
        ),
        "provider_suffix": (("basic", "name_suffix"),),
        "gender": (("basic", "sex"),),
        "degree": (("basic", "credential"),),
    }
)

Wait = Callable[[float], Awaitable[None]]


class NppesSettings(BaseModel):
    """Where NPPES is and where its replies are cached."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    base_url: NonEmptyStr = NPPES_DEFAULT_URL
    cache_dir: Path = DEFAULT_CACHE_DIR

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Read NPPES_API_URL (empty means the default) and PANDA_CACHE_DIR."""
        return cls(
            base_url=environ.get(_URL_VAR, "") or NPPES_DEFAULT_URL,
            cache_dir=Path(environ.get(_CACHE_VAR, "") or DEFAULT_CACHE_DIR),
        )


class NppesAdapter:
    """Asks the NPPES registry about one NPI per task."""

    source_id = SourceId.NPPES
    adapter_version = "nppes-v1"

    def __init__(
        self,
        base_url: str = NPPES_DEFAULT_URL,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        client: httpx.AsyncClient | None = None,
        wait: Wait = asyncio.sleep,
    ) -> None:
        self._base_url = base_url
        self._cache_dir = cache_dir
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=NPPES_TIMEOUT_SECONDS)
        self._wait = wait

    async def aclose(self) -> None:
        """Close the HTTP client, only if this adapter created it."""
        if self._owns_client:
            await self._client.aclose()

    async def fetch(self, request: EvidenceRequest) -> EvidenceBundle:
        """One bundle for the request's task: assertions in task-field order."""
        response = await self._get(request.npi)
        now = datetime.now(UTC)
        self._save(request.npi, response.text)
        result = _only_result(_parse(response.text))
        url = str(response.request.url)
        if result is None:
            assertions = [
                _assertion(request, name, _S.NOT_FOUND, url, None, now)
                for name in request.task.fields
            ]
        else:
            source_date = _last_updated(result)
            assertions = [
                _field_assertion(request, name, result, url, source_date, now)
                for name in request.task.fields
            ]
        return make_bundle(request, SourceId.NPPES, assertions, now)

    async def _get(self, npi: str) -> httpx.Response:
        """The 200 reply, after up to 3 attempts; otherwise SourceUnavailable."""
        reason = "no attempt made"
        for wait in (None, *RETRY_WAITS):
            if wait is not None:
                await self._wait(wait)
            try:
                response = await self._client.get(
                    self._base_url,
                    params={"version": NPPES_API_VERSION, "number": npi},
                    timeout=NPPES_TIMEOUT_SECONDS,
                )
            except httpx.TimeoutException:
                reason = "timeout"
                continue
            except httpx.TransportError:
                reason = "connection error"
                continue
            if response.status_code == httpx.codes.OK:
                return response
            reason = f"HTTP {response.status_code}"
            if not _retryable(response.status_code):
                break
        raise SourceUnavailable(f"NPPES: {reason}")

    def _save(self, npi: str, text: str) -> None:
        folder = self._cache_dir / "nppes"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{npi}.json").write_text(text, encoding="utf-8")


def _retryable(status: int) -> bool:
    return status >= httpx.codes.INTERNAL_SERVER_ERROR or status in _RETRY_STATUS


def _parse(text: str) -> dict[str, Any]:
    try:
        reply = json.loads(text)
    except ValueError:
        raise SourceUnavailable("NPPES: reply is not JSON") from None
    if not isinstance(reply, dict) or "Errors" in reply:
        raise SourceUnavailable("NPPES: error reply")
    return reply


def _only_result(reply: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The one result, or None when NPPES has no record for the NPI."""
    results = reply.get("results") or []
    if reply.get("result_count") == 0 or not results:
        return None
    if len(results) > 1:
        raise SourceUnavailable("NPPES: more than one result")
    result: Mapping[str, Any] = results[0]
    return result


def _last_updated(result: Mapping[str, Any]) -> date | None:
    value = (result.get("basic") or {}).get("last_updated")
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise SourceUnavailable("NPPES: last_updated is not a date") from None


def _value_at(result: Mapping[str, Any], path: tuple[str, ...]) -> Any:
    value: Any = result
    for key in path:
        value = value.get(key) if isinstance(value, Mapping) else None
    return value


def _field_assertion(
    request: EvidenceRequest,
    name: str,
    result: Mapping[str, Any],
    url: str,
    source_date: date | None,
    now: datetime,
) -> EvidenceAssertion:
    paths = _FIELD_PATHS.get(name)
    if paths is None:
        return _assertion(request, name, _S.UNAVAILABLE, url, source_date, now, NO_MAPPING_DETAIL)
    raw = field_text([path[-1] for path in paths], [_value_at(result, p) for p in paths])
    if raw is not None and len(raw) > MAX_RAW_VALUE_LENGTH:
        raise SourceUnavailable(
            f"NPPES: value for {name} is longer than {MAX_RAW_VALUE_LENGTH} characters"
        )
    status = _S.NO_VALUE if raw is None else _S.FOUND
    return _assertion(request, name, status, url, source_date, now, raw_value=raw)


def _assertion(
    request: EvidenceRequest,
    name: str,
    status: AssertionStatus,
    url: str,
    source_date: date | None,
    now: datetime,
    detail: str | None = None,
    raw_value: str | None = None,
) -> EvidenceAssertion:
    return EvidenceAssertion(
        case_id=request.case_id,
        npi=request.npi,
        field_name=name,
        data_group=request.task.data_group,
        source_id=SourceId.NPPES,
        raw_value=raw_value,
        status=status,
        status_detail=detail,
        url_or_identifier=url,
        retrieved_at=now,
        source_last_update=source_date,
        quality_label=QualityLabel.STATED,
        adapter_version=NppesAdapter.adapter_version,
    )
