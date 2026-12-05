"""Tests for the portal API setup (spec P1 Part A, with spec 09 corrections).

Tests marked `postgres` need PANDA_TEST_POSTGRES_URL (see conftest.py).
"""

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi import FastAPI
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from common.aio import run_async
from common.validation_report import ValidationReport
from data_plane.stores.report_store import (
    ReportStoreSettings,
    SaveResult,
    open_report_store,
    report_id_for,
)
from portal_plane.api.db import upgrade_head
from portal_plane.api.main import create_app
from portal_plane.api.models import Base
from portal_plane.api.settings import PortalConfigError, PortalSettings
from portal_plane.tests.conftest import TEST_PG_URL, needs_postgres

API_DIR = Path(__file__).parents[1] / "api"
SAMPLE_REPORT = Path(__file__).parents[2] / "common" / "tests" / "fixtures" / "sample_report.json"
PORTAL_TABLES = {
    "audits",
    "audit_batches",
    "audit_cases",
    "audit_actions",
    "expert_review_findings",
}
ALL_TABLES = PORTAL_TABLES | {"validation_reports"}
UNREACHABLE_URL = "postgresql://panda:panda@127.0.0.1:1/panda"


def _env(**overrides: str) -> dict[str, str]:
    env = {
        "DATABASE_URL": "postgresql://panda:S3cretPW@localhost:5432/panda",
        "PANDA_REPRESENTATION": "HPHC",
        "PANDA_DEMO_REVIEWER": "tester",
        "CASE_OPENER_URL": "http://127.0.0.1:1",
        "CASE_OPENER_API_KEY": "test-key-0123456789",
    }
    env.update(overrides)
    return env


def _settings(url: str) -> PortalSettings:
    return PortalSettings.from_env(_env(DATABASE_URL=url))


async def _request(
    app: FastAPI, method: str, path: str, body: Mapping[str, Any] | None = None
) -> httpx.Response:
    """Call the app with its lifespan running (by hand: TestClient uses Windows' Proactor loop)."""
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, path, json=body)


def _call(app: FastAPI, method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:
    return run_async(_request(app, method, path, body))


def _tables(schema: str) -> set[str]:
    with psycopg.connect(TEST_PG_URL) as conn:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
            (schema,),
        ).fetchall()
    return {row[0] for row in rows}


# --- settings ---


@pytest.mark.parametrize("value", [None, "", "   "])
def test_a1_reviewer_is_required(value: str | None) -> None:
    env = _env()
    if value is None:
        del env["PANDA_DEMO_REVIEWER"]
    else:
        env["PANDA_DEMO_REVIEWER"] = value
    with pytest.raises(PortalConfigError, match="PANDA_DEMO_REVIEWER"):
        PortalSettings.from_env(env)


@pytest.mark.parametrize("name", ["DATABASE_URL", "PANDA_REPRESENTATION"])
def test_other_required_settings(name: str) -> None:
    env = _env()
    del env[name]
    with pytest.raises(PortalConfigError, match=name):
        PortalSettings.from_env(env)


def test_a2_password_never_shown() -> None:
    settings = PortalSettings.from_env(_env())
    assert "S3cretPW" not in repr(settings)
    assert "S3cretPW" not in str(settings)


def test_a3_sqlalchemy_url() -> None:
    settings = _settings("postgresql://u:p@h/db")
    assert settings.sqlalchemy_url() == "postgresql+psycopg://u:p@h/db"
    assert _settings("postgres://u:p@h/db").sqlalchemy_url() == "postgresql+psycopg://u:p@h/db"
    same = "postgresql+psycopg://u:p@h/db"
    assert _settings(same).sqlalchemy_url() == same


def test_grace_seconds_default_and_checks() -> None:
    assert PortalSettings.from_env(_env()).report_grace_seconds == 300
    assert PortalSettings.from_env(_env(PANDA_REPORT_GRACE_SECONDS="60")).report_grace_seconds == 60
    for bad in ("abc", "-1", "1.5"):
        with pytest.raises(PortalConfigError, match="PANDA_REPORT_GRACE_SECONDS"):
            PortalSettings.from_env(_env(PANDA_REPORT_GRACE_SECONDS=bad))


def test_config_error_never_holds_the_value() -> None:
    with pytest.raises(PortalConfigError) as caught:
        PortalSettings.from_env(_env(PANDA_REPORT_GRACE_SECONDS="S3cretPW"))
    assert "S3cretPW" not in str(caught.value)


def test_app_imports_without_settings() -> None:
    """`uvicorn portal_plane.api.main:app` needs an importable app; env is read at startup."""
    from portal_plane.api import main

    assert isinstance(main.app, FastAPI)


# --- migrations ---


@needs_postgres
def test_a4_upgrade_head_twice(pg_schema: tuple[str, str]) -> None:
    schema, url = pg_schema
    upgrade_head(url)
    first = _tables(schema)
    assert ALL_TABLES <= first
    upgrade_head(url)
    assert _tables(schema) == first
    assert first - ALL_TABLES == {"alembic_version"}


@needs_postgres
def test_a5_report_store_uses_the_migrated_table(pg_schema: tuple[str, str]) -> None:
    _schema, url = pg_schema
    upgrade_head(url)
    data: dict[str, Any] = json.loads(SAMPLE_REPORT.read_text(encoding="utf-8"))
    data.update(case_id="case-a5", report_id=report_id_for("case-a5"))
    report = ValidationReport.model_validate(data)

    async def save_and_read() -> tuple[SaveResult, ValidationReport | None]:
        settings = ReportStoreSettings.from_env({"DATABASE_URL": url})
        async with open_report_store(settings) as store:
            return await store.save(report), await store.get("case-a5")

    result, read_back = run_async(save_and_read())
    assert result == SaveResult.SAVED
    assert read_back == report


@needs_postgres
def test_models_match_the_migration(pg_schema: tuple[str, str]) -> None:
    _schema, url = pg_schema
    upgrade_head(url)
    engine = create_engine(_settings(url).sqlalchemy_url(), poolclass=NullPool)
    try:
        with engine.connect() as conn:
            context = MigrationContext.configure(
                conn,
                opts={
                    "include_name": lambda name, kind, _p: kind != "table" or name in PORTAL_TABLES
                },
            )
            assert compare_metadata(context, Base.metadata) == []
    finally:
        engine.dispose()


# --- app ---


@needs_postgres
def test_a6_health_ok(pg_schema: tuple[str, str]) -> None:
    _schema, url = pg_schema
    upgrade_head(url)
    response = _call(create_app(_settings(url)), "GET", "/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_a7_health_database_unreachable() -> None:
    response = _call(create_app(_settings(UNREACHABLE_URL)), "GET", "/api/v1/health")
    assert response.status_code == 503
    assert response.json()["code"] == "STORE_UNAVAILABLE"
    assert "panda:panda" not in response.text


class _Body(BaseModel):
    npi: str
    count: int


def test_a8_bad_body_gives_code_and_message() -> None:
    app = create_app(_settings(UNREACHABLE_URL))

    @app.post("/api/v1/test-echo")
    async def echo(body: _Body) -> dict[str, str]:
        return {"npi": body.npi}

    response = _call(app, "POST", "/api/v1/test-echo", {"npi": "1234567890", "count": "many"})
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "INVALID_INPUT"
    assert body["message"]
    assert set(body) == {"code", "message"}
    assert "many" not in response.text
    assert "1234567890" not in response.text


def test_unknown_route_is_not_found() -> None:
    response = _call(create_app(_settings(UNREACHABLE_URL)), "GET", "/api/v1/nothing-here")
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


_FORBIDDEN = re.compile(
    r"(update|delete)\(\s*AuditAction\b|UPDATE\s+audit_actions|DELETE\s+FROM\s+audit_actions",
    re.IGNORECASE,
)


def test_a9_no_update_or_delete_on_audit_actions() -> None:
    sources = list(API_DIR.rglob("*.py"))
    assert sources
    hits = [str(path) for path in sources if _FORBIDDEN.search(path.read_text(encoding="utf-8"))]
    assert hits == []
