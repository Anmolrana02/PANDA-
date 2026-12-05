"""Alembic environment for the portal database (spec P1 Part A5).

The URL comes from `config.attributes["database_url"]` (set by `db.upgrade_head`)
or from DATABASE_URL. Migrations use a plain (sync) psycopg connection, so they
need no event loop and work on Windows. The URL is never logged.
"""

import os

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from portal_plane.api.models import Base
from portal_plane.api.settings import PortalConfigError, to_sqlalchemy_url


def _database_url() -> str:
    given = context.config.attributes.get("database_url")
    url = given if isinstance(given, str) and given else os.environ.get("DATABASE_URL", "")
    if not url.strip():
        raise PortalConfigError("set DATABASE_URL")
    return to_sqlalchemy_url(url.strip())


def _run_offline() -> None:
    context.configure(url=_database_url(), target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def _run_online() -> None:
    engine = create_engine(_database_url(), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=Base.metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    _run_offline()
else:
    _run_online()
