"""Shared test helpers for the portal API (spec P1).

Tests marked `postgres` need PANDA_TEST_POSTGRES_URL. Not set: skipped. Each one
works in its own throwaway schema, so it never touches real tables.
"""

import os
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import FastAPI

TEST_PG_URL = os.environ.get("PANDA_TEST_POSTGRES_URL", "")


def needs_postgres[F: Callable[..., Any]](test: F) -> F:
    """Mark a test as needing a real Postgres; skip it when no test URL is set."""
    skip = pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set")
    marked: F = pytest.mark.postgres(skip(test))
    return marked


@pytest.fixture
def pg_schema() -> Generator[tuple[str, str]]:
    """A throwaway schema: gives (schema name, URL whose search_path is that schema)."""
    schema = f"t_{uuid4().hex}"
    with psycopg.connect(TEST_PG_URL, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"'.encode())
    joiner = "&" if "?" in TEST_PG_URL else "?"
    try:
        yield schema, f"{TEST_PG_URL}{joiner}options=-csearch_path%3D{schema}"
    finally:
        with psycopg.connect(TEST_PG_URL, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE'.encode())


# --- shared by the API tests from Part B on ---

GOLD_MINI = Path(__file__).parents[2] / "data_plane" / "tests" / "fixtures" / "gold_mini"
TEST_KEY = "test-key-0123456789"
UNREACHABLE_URL = "postgresql://panda:panda@127.0.0.1:1/panda"


def portal_env(database_url: str = UNREACHABLE_URL, **overrides: str) -> dict[str, str]:
    """A complete portal environment for tests (made-up Gold, unreachable case opener)."""
    env = {
        "DATABASE_URL": database_url,
        "PANDA_REPRESENTATION": "HPHC",
        "PANDA_DEMO_REVIEWER": "tester",
        "CASE_OPENER_URL": "http://127.0.0.1:1",
        "CASE_OPENER_API_KEY": TEST_KEY,
        "PANDA_SEED_DIR": str(GOLD_MINI),
    }
    env.update(overrides)
    return env


@asynccontextmanager
async def running_app(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient]:
    """A client for the app with its lifespan running (TestClient would use Windows' Proactor loop)."""
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


def query(url: str, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    """Rows of one SQL statement on the test schema behind `url`."""
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params or None).fetchall()


@pytest.fixture
def migrated_url(pg_schema: tuple[str, str]) -> str:
    """A throwaway schema with every portal migration applied; gives its URL."""
    from portal_plane.api.db import upgrade_head

    _schema, url = pg_schema
    upgrade_head(url)
    return url
