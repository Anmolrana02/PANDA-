"""Saves a checkpoint after every node, so a case can resume after a crash (spec 02c).

The store is chosen by CHECKPOINT_BACKEND (decision 004): `memory` for tests,
`postgres` now, `cosmos` later. Nothing outside this file knows which one is in
use. Every backend uses the same serializer, built from CHECKPOINT_ALLOWED_TYPES.

Values read straight from a checkpoint (`aget_state().values`) are not trusted
as typed: with Postgres, `status` comes back as plain text. Readers use
`CaseState.model_validate(...)`.
"""

import os
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from enum import StrEnum
from typing import Any, Self

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from agent_plane.graph.state import CHECKPOINT_ALLOWED_TYPES

__all__ = [
    "CheckpointBackend",
    "CheckpointConfigError",
    "CheckpointSettings",
    "make_serializer",
    "open_checkpointer",
]

DEFAULT_POOL_MAX_SIZE = 5
POOL_OPEN_TIMEOUT_SECONDS = 10.0
_BACKEND_VAR = "CHECKPOINT_BACKEND"
_URL_VAR = "CHECKPOINT_POSTGRES_URL"
_POOL_VAR = "CHECKPOINT_POOL_MAX_SIZE"


class CheckpointBackend(StrEnum):
    """Where checkpoints are kept. Lower case, because people type them in .env files."""

    MEMORY = "memory"
    POSTGRES = "postgres"
    COSMOS = "cosmos"


_CHOICES = "memory, postgres or cosmos"


class CheckpointConfigError(ValueError):
    """The checkpoint settings are missing or wrong. Never contains the Postgres URL."""


class CheckpointSettings(BaseModel):
    """Checkpoint settings. The Postgres URL holds a password, so it is a SecretStr."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    backend: CheckpointBackend
    postgres_url: SecretStr | None = None
    pool_max_size: int = Field(default=DEFAULT_POOL_MAX_SIZE, ge=1)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Read the settings from environment variables. Refuses missing or wrong values."""
        backend = _read_backend(environ.get(_BACKEND_VAR, ""))
        url = environ.get(_URL_VAR) or None
        if backend is CheckpointBackend.POSTGRES and url is None:
            raise CheckpointConfigError(f"set {_URL_VAR} when {_BACKEND_VAR} is postgres")
        pool_max_size = _read_pool_size(environ.get(_POOL_VAR))
        try:
            return cls(
                backend=backend,
                postgres_url=SecretStr(url) if url is not None else None,
                pool_max_size=pool_max_size,
            )
        except ValidationError as error:
            fields = sorted({str(item["loc"][0]) for item in error.errors() if item["loc"]})
            raise CheckpointConfigError(f"invalid checkpoint settings: {fields}") from None


def _read_backend(raw: str) -> CheckpointBackend:
    if not raw:
        raise CheckpointConfigError(f"set {_BACKEND_VAR} to {_CHOICES}")
    try:
        return CheckpointBackend(raw)
    except ValueError:
        raise CheckpointConfigError(
            f"{_BACKEND_VAR} must be one of {_CHOICES}, got {raw!r}"
        ) from None


def _read_pool_size(raw: str | None) -> int:
    if raw is None or raw == "":
        return DEFAULT_POOL_MAX_SIZE
    try:
        size = int(raw)
    except ValueError:
        raise CheckpointConfigError(f"{_POOL_VAR} must be a whole number of at least 1") from None
    if size < 1:
        raise CheckpointConfigError(f"{_POOL_VAR} must be a whole number of at least 1")
    return size


def make_serializer() -> JsonPlusSerializer:
    """The serializer every backend uses: it may load back only our contract classes."""
    return JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_ALLOWED_TYPES)


@asynccontextmanager
async def open_checkpointer(
    settings: CheckpointSettings | None = None,
) -> AsyncGenerator[BaseCheckpointSaver[Any]]:
    """Give a ready checkpointer; close its connections on exit, also after an error."""
    chosen = settings if settings is not None else CheckpointSettings.from_env()
    if chosen.backend is CheckpointBackend.MEMORY:
        yield InMemorySaver(serde=make_serializer())
    elif chosen.backend is CheckpointBackend.POSTGRES:
        async with _postgres_saver(chosen) as saver:
            yield saver
    else:
        raise CheckpointConfigError("checkpoint backend cosmos is not set up yet (decision 004)")


@asynccontextmanager
async def _postgres_saver(settings: CheckpointSettings) -> AsyncGenerator[AsyncPostgresSaver]:
    """An AsyncPostgresSaver on a connection pool, with its tables created if missing."""
    if settings.postgres_url is None:
        raise CheckpointConfigError(f"set {_URL_VAR} when {_BACKEND_VAR} is postgres")
    # The same connection options as LangGraph's own from_conn_string (spec 02c checked fact 4).
    pool: AsyncConnectionPool[AsyncConnection[DictRow]] = AsyncConnectionPool(
        settings.postgres_url.get_secret_value(),
        min_size=1,
        max_size=settings.pool_max_size,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=False,
    )
    try:
        await pool.open(wait=True, timeout=POOL_OPEN_TIMEOUT_SECONDS)
        saver = AsyncPostgresSaver(pool, serde=make_serializer())
        await saver.setup()
        yield saver
    finally:
        await pool.close()
