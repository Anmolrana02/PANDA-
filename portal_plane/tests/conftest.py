"""Shared test helpers for the portal API (spec P1).

Tests marked `postgres` need PANDA_TEST_POSTGRES_URL. Not set: skipped. Each one
works in its own throwaway schema, so it never touches real tables.
"""

import os
from collections.abc import Callable, Generator
from typing import Any
from uuid import uuid4

import psycopg
import pytest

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
