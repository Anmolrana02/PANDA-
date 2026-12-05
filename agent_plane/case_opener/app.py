"""The case opener's HTTP API (spec 07-infra Part B).

`POST /api/v1/cases`, `GET /api/v1/cases/{id}` and `GET /health`. Every `/api`
call needs the shared `X-Panda-Key`. Errors are `CaseOpenerError` bodies that
never repeat what was sent; an unexpected error logs only its type.
"""

import hmac
import logging
import os
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Self

import psycopg
from fastapi import APIRouter, Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.telemetry import TelemetryConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import BaseModel, ConfigDict, SecretStr

from agent_plane.case_opener.dispatcher import DispatcherHost
from agent_plane.case_opener.service import CaseOpenerFailure, CaseOpenerService
from agent_plane.graph.checkpointer import (
    CheckpointConfigError,
    CheckpointSettings,
    open_checkpointer,
)
from agent_plane.graph.run_case_graph import read_case_status
from common.case_opener_contract import (
    CaseOpenerError,
    CaseOpenerErrorCode,
    CaseProgress,
    OpenCaseRequest,
    OpenCaseResponse,
)
from common.states import AgentCaseState
from data_plane.seed.load_seed import SUPPLEMENT_PATH, TRUST_FILE, seed_dir_from_env
from data_plane.stores.case_registry import (
    CaseRegistry,
    PostgresCaseRegistry,
    open_case_registry,
)

__all__ = [
    "CaseOpenerConfigError",
    "CaseOpenerSettings",
    "create_app",
    "open_services",
]

logger = logging.getLogger(__name__)

MIN_KEY_LENGTH = 16
_KEY_VAR = "CASE_OPENER_API_KEY"
_URL_VAR = "CHECKPOINT_POSTGRES_URL"
_Code = CaseOpenerErrorCode
_HTTP_STATUS: Mapping[CaseOpenerErrorCode, int] = {
    _Code.UNAUTHORIZED: 401,
    _Code.NOT_IN_DIRECTORY: 404,
    _Code.NOT_FOUND: 404,
    _Code.GOLD_VERSION_CHANGED: 409,
    _Code.REQUEST_ID_REUSED: 409,
    _Code.INVALID_INPUT: 422,
    _Code.TRY_AGAIN: 503,
}
# FastAPI's own telemetry stays off: we trace with LangSmith only, and its
# "logs" would record exception messages, which can hold provider data.
_NO_TELEMETRY: TelemetryConfig = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}


class CaseOpenerConfigError(ValueError):
    """A setting is missing or wrong. Never contains the key or the database URL."""


class CaseOpenerSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    api_key: SecretStr
    database_url: SecretStr
    checkpoint: CheckpointSettings
    seed_dir: Path
    trust_path: Path
    supplement_path: Path = SUPPLEMENT_PATH

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Read the settings. A missing or wrong one is named."""
        key = environ.get(_KEY_VAR, "")
        if len(key) < MIN_KEY_LENGTH:
            raise CaseOpenerConfigError(f"set {_KEY_VAR} to at least {MIN_KEY_LENGTH} characters")
        url = environ.get(_URL_VAR, "")
        if not url:
            raise CaseOpenerConfigError(f"set {_URL_VAR} to the agent's Postgres database")
        try:
            checkpoint = CheckpointSettings.from_env(environ)
        except CheckpointConfigError as error:
            raise CaseOpenerConfigError(str(error)) from None
        seed_dir = seed_dir_from_env(environ)
        return cls(
            api_key=SecretStr(key),
            database_url=SecretStr(url),
            checkpoint=checkpoint,
            seed_dir=seed_dir,
            trust_path=seed_dir / TRUST_FILE,
        )


@asynccontextmanager
async def open_services(
    settings: CaseOpenerSettings,
) -> AsyncGenerator[tuple[PostgresCaseRegistry, BaseCheckpointSaver[Any]]]:
    """The case registry and the checkpointer the app needs; closed on exit."""
    async with (
        open_case_registry(settings.database_url) as registry,
        open_checkpointer(settings.checkpoint) as saver,
    ):
        yield registry, saver


def _error(code: CaseOpenerErrorCode, message: str, status: int | None = None) -> JSONResponse:
    body = CaseOpenerError(code=code, message=message)
    return JSONResponse(body.model_dump(mode="json"), status_code=status or _HTTP_STATUS[code])


def create_app(
    settings: CaseOpenerSettings,
    *,
    registry: CaseRegistry,
    saver: BaseCheckpointSaver[Any],
    dispatcher: DispatcherHost | None = None,
) -> FastAPI:
    """The app on an open registry and checkpointer (see `open_services`).

    A dispatcher, when given, runs for as long as the app does.
    """

    async def read_status(case_id: str) -> AgentCaseState | None:
        return await read_case_status(saver, case_id)

    service = CaseOpenerService(
        registry, settings.seed_dir, settings.trust_path, settings.supplement_path, read_status
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        if dispatcher is not None:
            await dispatcher.start()
        try:
            yield
        finally:
            if dispatcher is not None:
                await dispatcher.stop()

    app = FastAPI(title="PANDA case opener", telemetry=_NO_TELEMETRY, lifespan=lifespan)
    _add_error_handling(app)
    app.include_router(_case_routes(service, settings.api_key))

    @app.get("/health")
    async def health() -> dict[str, str]:
        await registry.get("health-check")  # a down database answers 503
        return {"status": "ok", "dispatcher": dispatcher.state if dispatcher else "off"}

    return app


def _case_routes(service: CaseOpenerService, api_key: SecretStr) -> APIRouter:
    expected = api_key.get_secret_value().encode()

    def check_key(x_panda_key: Annotated[str, Header()] = "") -> None:
        if not hmac.compare_digest(x_panda_key.encode(), expected):
            raise CaseOpenerFailure(_Code.UNAUTHORIZED, "missing or wrong X-Panda-Key")

    router = APIRouter(prefix="/api/v1/cases", dependencies=[Depends(check_key)])

    @router.post("", status_code=201, response_model=OpenCaseResponse)
    async def open_case(body: OpenCaseRequest, response: Response) -> OpenCaseResponse:
        opened = await service.open(body)
        if not opened.created:
            response.status_code = 200
        return opened

    @router.get("/{agent_case_id}", response_model=CaseProgress)
    async def progress(agent_case_id: str) -> CaseProgress:
        return await service.progress(agent_case_id)

    return router


def _add_error_handling(app: FastAPI) -> None:
    @app.exception_handler(CaseOpenerFailure)
    async def refused(request: Request, error: CaseOpenerFailure) -> JSONResponse:
        return _error(error.code, str(error))

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        # Field names only: the values may hold an NPI.
        fields = sorted({str(item["loc"][-1]) for item in error.errors()})
        return _error(_Code.INVALID_INPUT, f"invalid input: {', '.join(fields)}")

    @app.middleware("http")
    async def hide_failures(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        try:
            return await call_next(request)
        except psycopg.OperationalError as error:
            logger.warning("case opener: database unavailable (%s)", type(error).__name__)
            return _error(_Code.TRY_AGAIN, "the database is unavailable; try again")
        except Exception as error:  # noqa: BLE001 - log the type only, never the message
            logger.error("case opener failed: %s", type(error).__name__)
            return _error(_Code.TRY_AGAIN, "unexpected error", status=500)
