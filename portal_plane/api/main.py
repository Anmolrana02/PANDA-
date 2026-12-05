"""FastAPI app: creates the app and registers the endpoints (spec P1 Part A6).

    uv run python -m portal_plane.api          # Windows and everywhere (see __main__.py)
    uv run uvicorn portal_plane.api.main:app   # Mac, Linux, containers

Settings are read when the app starts, not when this module is imported, so
`app` below can be imported without any environment.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from sqlalchemy.exc import SQLAlchemyError

from portal_plane.api.db import Database
from portal_plane.api.endpoints import audits, batches, cases, providers
from portal_plane.api.errors import install_error_handlers, store_unavailable
from portal_plane.api.services.case_opener_client import CaseOpener, HttpCaseOpener
from portal_plane.api.settings import PortalSettings

__all__ = ["API_PREFIX", "app", "create_app"]

API_PREFIX = "/api/v1"


def _health_router() -> APIRouter:
    router = APIRouter()

    @router.get("/health")
    async def health(request: Request) -> dict[str, str]:
        database = request.app.state.database
        assert isinstance(database, Database)
        try:
            await database.ping()
        except (SQLAlchemyError, OSError, TimeoutError) as error:
            raise store_unavailable() from error
        return {"status": "ok"}

    return router


def create_app(
    settings: PortalSettings | None = None, case_opener: CaseOpener | None = None
) -> FastAPI:
    """Build the API. `settings=None` reads the env at startup.

    `case_opener=None` builds the real HTTP client from the settings (and closes it at
    shutdown); tests pass a fake, which the app uses as it is.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        chosen = settings if settings is not None else PortalSettings.from_env()
        database = Database(chosen)
        owned = (
            HttpCaseOpener(chosen.case_opener_url, chosen.case_opener_api_key)
            if case_opener is None
            else None
        )
        app.state.settings = chosen
        app.state.database = database
        app.state.case_opener = owned if owned is not None else case_opener
        try:
            yield
        finally:
            if owned is not None:
                await owned.aclose()
            await database.close()

    app = FastAPI(title="PANDA portal API", lifespan=lifespan)
    install_error_handlers(app)
    app.include_router(_health_router(), prefix=API_PREFIX)
    app.include_router(providers.router, prefix=API_PREFIX)
    app.include_router(audits.router, prefix=API_PREFIX)
    app.include_router(batches.router, prefix=API_PREFIX)
    app.include_router(cases.router, prefix=API_PREFIX)
    return app


app = create_app()
