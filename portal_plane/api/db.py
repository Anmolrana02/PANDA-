"""Database access for the portal API (spec P1 Part A3, A5).

One async engine and session maker per app, made at startup and closed at
shutdown. The report store (F3: reports are read only through `report_store`)
opens on first use, so the API starts, and `/health` answers 503, while
Postgres is down. `upgrade_head` runs the Alembic migrations.
"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from data_plane.stores.report_store import ReportStore, ReportStoreSettings, open_report_store
from portal_plane.api.settings import PortalSettings

__all__ = [
    "ALEMBIC_INI",
    "Database",
    "LazyReportStore",
    "get_report_store",
    "get_session",
    "upgrade_head",
]

ALEMBIC_INI = Path(__file__).parent / "alembic.ini"
CONNECT_TIMEOUT_SECONDS = 5


def upgrade_head(database_url: str) -> None:
    """Migrate the database to the newest revision. Safe to run again."""
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = database_url  # not set_main_option: '%' in URLs
    command.upgrade(config, "head")


class LazyReportStore:
    """Opens the report store on first `get()`, closes it on `close()`."""

    def __init__(self, settings: ReportStoreSettings) -> None:
        self._settings = settings
        self._stack = AsyncExitStack()
        self._store: ReportStore | None = None
        self._lock = asyncio.Lock()

    async def get(self) -> ReportStore:
        async with self._lock:
            if self._store is None:
                self._store = await self._stack.enter_async_context(
                    open_report_store(self._settings)
                )
            return self._store

    async def close(self) -> None:
        await self._stack.aclose()
        self._store = None


class Database:
    """The app's engine, session maker and report store."""

    def __init__(self, settings: PortalSettings) -> None:
        self.engine: AsyncEngine = create_async_engine(
            settings.sqlalchemy_url(),
            pool_pre_ping=True,
            connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.reports = LazyReportStore(ReportStoreSettings(database_url=settings.database_url))

    async def ping(self) -> None:
        """`SELECT 1`; raises a database error when Postgres cannot be reached."""
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def close(self) -> None:
        await self.reports.close()
        await self.engine.dispose()


def _database(request: Request) -> Database:
    database = request.app.state.database
    assert isinstance(database, Database)
    return database


async def get_session(request: Request) -> AsyncGenerator[AsyncSession]:
    """FastAPI dependency: one session per request."""
    async with _database(request).sessions() as session:
        yield session


async def get_report_store(request: Request) -> ReportStore:
    """FastAPI dependency: the app's report store (opened on first use)."""
    return await _database(request).reports.get()
