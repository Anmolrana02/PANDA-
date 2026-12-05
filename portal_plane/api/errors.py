"""Error answers of the portal API (spec P1 Part A7).

Every error is JSON `{"code": ..., "message": ...}` (plus extra items for some
codes, e.g. `missing` for BATCH_INCOMPLETE). Messages never hold secrets, full
NPIs or report contents: validation errors name the field and the kind of
problem only, never the value that was sent.
"""

import logging
from collections.abc import Mapping
from enum import StrEnum
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

__all__ = ["ApiError", "ErrorCode", "install_error_handlers", "store_unavailable"]

_log = logging.getLogger(__name__)


class ErrorCode(StrEnum):
    """The stable error codes; the HTTP status of each is in `STATUS`."""

    NOT_FOUND = "NOT_FOUND"
    BATCH_NOT_TAKEN = "BATCH_NOT_TAKEN"
    BATCH_READ_ONLY = "BATCH_READ_ONLY"
    BATCH_INCOMPLETE = "BATCH_INCOMPLETE"
    INVALID_STATE = "INVALID_STATE"
    REPORT_NOT_READY = "REPORT_NOT_READY"
    NOT_RETRYABLE = "NOT_RETRYABLE"
    INVALID_INPUT = "INVALID_INPUT"
    DECISION_NOT_ALLOWED = "DECISION_NOT_ALLOWED"
    NOT_IN_DIRECTORY = "NOT_IN_DIRECTORY"
    STORE_UNAVAILABLE = "STORE_UNAVAILABLE"


STATUS: Mapping[ErrorCode, int] = {
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.BATCH_NOT_TAKEN: 409,
    ErrorCode.BATCH_READ_ONLY: 409,
    ErrorCode.BATCH_INCOMPLETE: 409,
    ErrorCode.INVALID_STATE: 409,
    ErrorCode.REPORT_NOT_READY: 409,
    ErrorCode.NOT_RETRYABLE: 409,
    ErrorCode.INVALID_INPUT: 422,
    ErrorCode.DECISION_NOT_ALLOWED: 422,
    ErrorCode.NOT_IN_DIRECTORY: 422,
    ErrorCode.STORE_UNAVAILABLE: 503,
}


class ApiError(Exception):
    """An error answer. `extra` items are added to the JSON body next to code and message."""

    def __init__(
        self, code: ErrorCode, message: str, extra: Mapping[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = dict(extra or {})

    @property
    def status(self) -> int:
        return STATUS[self.code]


def store_unavailable(what: str = "the database") -> ApiError:
    """The 503 answer when Postgres or the case opener cannot be reached."""
    return ApiError(ErrorCode.STORE_UNAVAILABLE, f"{what} cannot be reached; try again")


def _answer(error: ApiError) -> JSONResponse:
    body = {"code": error.code.value, "message": error.message, **error.extra}
    return JSONResponse(status_code=error.status, content=body)


def _validation_message(error: RequestValidationError) -> str:
    """Where and what kind of problem, e.g. 'body.count: int_parsing'. Never the value."""
    parts = []
    for item in error.errors():
        where = ".".join(str(piece) for piece in item.get("loc", ()))
        parts.append(f"{where}: {item.get('type', 'invalid')}")
    return "invalid input: " + "; ".join(parts) if parts else "invalid input"


async def _on_api_error(_request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, ApiError)
    return _answer(error)


async def _on_validation(_request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)
    return _answer(ApiError(ErrorCode.INVALID_INPUT, _validation_message(error)))


async def _on_http(_request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, StarletteHTTPException)
    if error.status_code == 404:
        return _answer(ApiError(ErrorCode.NOT_FOUND, "not found"))
    code = "METHOD_NOT_ALLOWED" if error.status_code == 405 else "HTTP_ERROR"
    return JSONResponse(
        status_code=error.status_code, content={"code": code, "message": "request refused"}
    )


async def _on_store_error(_request: Request, error: Exception) -> JSONResponse:
    _log.warning("database error: %s", type(error).__name__)  # never the message: it may hold data
    return _answer(store_unavailable())


def install_error_handlers(app: FastAPI) -> None:
    """Make every error answer `{code, message}`."""
    app.add_exception_handler(ApiError, _on_api_error)
    app.add_exception_handler(RequestValidationError, _on_validation)
    app.add_exception_handler(StarletteHTTPException, _on_http)
    for kind in (OperationalError, DBAPIError, psycopg.OperationalError, OSError, TimeoutError):
        app.add_exception_handler(kind, _on_store_error)
