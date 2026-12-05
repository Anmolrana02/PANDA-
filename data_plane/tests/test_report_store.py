"""Tests for the report store (spec 02d-1 Part B): settings, save, get, the shared table.

Tests marked `postgres` need PANDA_TEST_POSTGRES_URL. Not set: skipped.
Set but unreachable: they fail, so CI cannot pass by accident.
"""

import json
import os
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg import errors
from psycopg_pool import AsyncConnectionPool

from common.aio import run_async
from common.validation_report import ValidationReport
from data_plane.stores.report_store import (
    CaseOutcome,
    ReportConflictError,
    ReportStore,
    ReportStoreConfigError,
    ReportStoreSettings,
    SaveResult,
    open_report_store,
    report_id_for,
)

SAMPLE_REPORT = Path(__file__).parents[2] / "common" / "tests" / "fixtures" / "sample_report.json"
TABLE_SQL = Path(__file__).parents[1] / "stores" / "sql" / "validation_reports.sql"
SECRET = "S3cretPW"
TEST_PG_URL = os.environ.get("PANDA_TEST_POSTGRES_URL", "")


def needs_postgres[F: Callable[..., Any]](test: F) -> F:
    """Mark a test as needing a real Postgres; skip it when no test URL is set."""
    skip = pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set")
    marked: F = pytest.mark.postgres(skip(test))
    return marked


# --- helpers ---


def _new_case_id() -> str:
    return f"case-{uuid4().hex}"


def _report(case_id: str, **overrides: Any) -> ValidationReport:
    """The sample report, moved to `case_id` (with the matching report id)."""
    data: dict[str, Any] = json.loads(SAMPLE_REPORT.read_text(encoding="utf-8"))
    data.update(case_id=case_id, report_id=report_id_for(case_id))
    data.update(overrides)
    return ValidationReport.model_validate(data)


def _settings(url: str = TEST_PG_URL) -> ReportStoreSettings:
    return ReportStoreSettings.from_env({"DATABASE_URL": url})


async def _execute(sql: str, *params: Any) -> list[dict[str, Any]]:
    """Run one statement on the test database and return its rows (if any)."""
    conn = await psycopg.AsyncConnection.connect(
        TEST_PG_URL, autocommit=True, row_factory=psycopg.rows.dict_row
    )
    async with conn:
        cursor = await conn.execute(sql.encode(), params or None)
        return await cursor.fetchall() if cursor.description else []


def _ensure_table() -> None:
    run_async(_execute(TABLE_SQL.read_text(encoding="utf-8")))


def _count(case_id: str) -> int:
    rows = run_async(
        _execute("SELECT count(*) AS n FROM validation_reports WHERE case_id = %s", case_id)
    )
    return int(rows[0]["n"])


async def _save(report: ValidationReport) -> SaveResult:
    async with open_report_store(_settings()) as store:
        return await store.save(report)


async def _get(case_id: str) -> ValidationReport | None:
    async with open_report_store(_settings()) as store:
        return await store.get(case_id)


# --- B1-B4: settings, report id, refused before writing ---


@pytest.mark.parametrize("env", [{}, {"DATABASE_URL": ""}])
def test_b1_database_url_must_be_set(env: dict[str, str]) -> None:
    with pytest.raises(ReportStoreConfigError, match="DATABASE_URL"):
        ReportStoreSettings.from_env(env)


def test_b2_the_password_never_shows() -> None:
    settings = _settings(f"postgresql://panda:{SECRET}@localhost:5432/panda")
    assert SECRET not in repr(settings)
    assert SECRET not in str(settings)


def test_b3_report_id_comes_from_the_case_id() -> None:
    assert report_id_for("case-7") == "report-case-7"
    with pytest.raises(ValueError):
        report_id_for("")


def test_b4_wrong_report_id_is_refused_before_writing() -> None:
    report = _report(_new_case_id(), report_id="report-something-else")

    async def body() -> None:
        pool: Any = AsyncConnectionPool("postgresql://nobody@localhost:1/x", open=False)
        await ReportStore(pool).save(report)

    with pytest.raises(ValueError, match="report_id"):
        run_async(body())


# --- B5-B12: real Postgres ---


@needs_postgres
def test_b5_a_new_report_is_saved_once() -> None:
    _ensure_table()
    report = _report(_new_case_id())

    assert run_async(_save(report)) is SaveResult.SAVED

    assert _count(report.case_id) == 1
    rows = run_async(
        _execute(
            "SELECT total_validations, total_conflicts FROM validation_reports WHERE case_id = %s",
            report.case_id,
        )
    )
    assert rows[0]["total_validations"] == report.total_validations
    assert rows[0]["total_conflicts"] == report.total_conflicts


@needs_postgres
def test_b6_saving_the_same_report_again_is_harmless() -> None:
    _ensure_table()
    report = _report(_new_case_id())
    run_async(_save(report))

    assert run_async(_save(report)) is SaveResult.ALREADY_SAVED
    assert _count(report.case_id) == 1


@needs_postgres
def test_b7_get_returns_an_equal_report() -> None:
    _ensure_table()
    report = _report(_new_case_id())
    run_async(_save(report))

    assert run_async(_get(report.case_id)) == report


@needs_postgres
def test_b8_get_without_a_report_is_none() -> None:
    _ensure_table()
    assert run_async(_get(_new_case_id())) is None


@needs_postgres
def test_b9_a_different_report_for_the_same_case_is_refused() -> None:
    _ensure_table()
    first = _report(_new_case_id())
    run_async(_save(first))
    second = _report(first.case_id, validated_at=first.validated_at + timedelta(hours=1))

    with pytest.raises(ReportConflictError):
        run_async(_save(second))
    assert run_async(_get(first.case_id)) == first
    assert _count(first.case_id) == 1


@needs_postgres
def test_b10_plain_sql_can_read_the_entries() -> None:
    _ensure_table()
    report = _report(_new_case_id())
    run_async(_save(report))

    rows = run_async(
        _execute(
            "SELECT validations->0->>'field' AS first_field, "
            "jsonb_array_length(validations) AS entries "
            "FROM validation_reports WHERE case_id = %s",
            report.case_id,
        )
    )
    assert rows[0]["first_field"] == report.validations[0].field
    assert rows[0]["entries"] == len(report.validations)


@needs_postgres
def test_b11_a_missing_table_reaches_the_caller() -> None:
    schema = f"empty_{uuid4().hex}"
    run_async(_execute(f"CREATE SCHEMA {schema}"))
    try:
        separator = "&" if "?" in TEST_PG_URL else "?"
        url = f"{TEST_PG_URL}{separator}options=-csearch_path%3D{schema}"

        async def body() -> None:
            async with open_report_store(_settings(url)) as store:
                await store.save(_report(_new_case_id()))

        with pytest.raises(errors.UndefinedTable):
            run_async(body())
    finally:
        run_async(_execute(f"DROP SCHEMA {schema} CASCADE"))


@needs_postgres
def test_b12_pool_is_closed_when_the_body_raises() -> None:
    class Sentinel(Exception):
        pass

    holder: list[ReportStore] = []

    async def body() -> None:
        async with open_report_store(_settings()) as store:
            holder.append(store)
            raise Sentinel

    with pytest.raises(Sentinel):
        run_async(body())
    assert holder[0].closed is True


# --- spec 05 Part A: outcome and staged actions ---

OUTCOME = CaseOutcome(route="needs_review", case_score=0.72, coverage=0.6)
ACTIONS = (
    {
        "finding_key": "phone|HPHC|PL-0001",
        "field": "phone",
        "location_key": "PL-0001",
        "kind": "REVIEW",
        "reason": "VALUE_MISMATCH",
    },
)


@pytest.mark.parametrize(
    "overrides",
    [{"route": ""}, {"case_score": 1.2}, {"coverage": -0.5}, {"extra": "x"}],
)
def test_05a_case_outcome_checks_its_values(overrides: dict[str, Any]) -> None:
    data: dict[str, Any] = {**OUTCOME.model_dump(), **overrides}
    with pytest.raises(ValueError):
        CaseOutcome(**data)


def test_05a_case_outcome_may_have_no_score() -> None:
    assert CaseOutcome(route="escalate", case_score=None, coverage=0.0).case_score is None


async def _save_with(report: ValidationReport, outcome: CaseOutcome | None) -> SaveResult:
    async with open_report_store(_settings()) as store:
        return await store.save(report, outcome)


async def _outcome(case_id: str) -> CaseOutcome | None:
    async with open_report_store(_settings()) as store:
        return await store.get_outcome(case_id)


async def _stage(case_id: str, actions: Any) -> None:
    async with open_report_store(_settings()) as store:
        await store.save_staged_actions(case_id, actions)


async def _staged(case_id: str) -> tuple[dict[str, Any], ...]:
    async with open_report_store(_settings()) as store:
        return await store.get_staged_actions(case_id)


@needs_postgres
def test_05a_report_and_outcome_are_saved_together() -> None:
    _ensure_table()
    report = _report(_new_case_id())

    assert run_async(_save_with(report, OUTCOME)) is SaveResult.SAVED
    assert run_async(_save_with(report, OUTCOME)) is SaveResult.ALREADY_SAVED

    assert run_async(_outcome(report.case_id)) == OUTCOME
    assert run_async(_get(report.case_id)) == report
    assert _count(report.case_id) == 1


@needs_postgres
def test_05a_a_different_outcome_is_refused_and_nothing_changes() -> None:
    _ensure_table()
    report = _report(_new_case_id())
    run_async(_save_with(report, OUTCOME))
    other = OUTCOME.model_copy(update={"route": "escalate"})

    with pytest.raises(ReportConflictError):
        run_async(_save_with(report, other))

    assert run_async(_outcome(report.case_id)) == OUTCOME


@needs_postgres
def test_05a_staged_actions_are_replaced_not_added() -> None:
    _ensure_table()
    report = _report(_new_case_id())
    run_async(_save_with(report, OUTCOME))

    run_async(_stage(report.case_id, ACTIONS * 2))
    run_async(_stage(report.case_id, ACTIONS))

    assert run_async(_staged(report.case_id)) == ACTIONS
    assert run_async(_get(report.case_id)) == report


@needs_postgres
def test_05a_staged_actions_need_a_saved_report() -> None:
    _ensure_table()
    case_id = _new_case_id()

    with pytest.raises(LookupError):
        run_async(_stage(case_id, ACTIONS))

    assert _count(case_id) == 0


@needs_postgres
def test_05a_table_file_can_run_twice() -> None:
    _ensure_table()
    _ensure_table()
    rows = run_async(
        _execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'validation_reports'"
        )
    )
    assert {"route", "case_score", "coverage", "staged_actions"} <= {
        row["column_name"] for row in rows
    }


@needs_postgres
def test_05a_old_row_without_outcome_is_still_readable() -> None:
    _ensure_table()
    report = _report(_new_case_id())
    run_async(_save(report))  # saved the old way: no outcome

    assert run_async(_get(report.case_id)) == report
    assert run_async(_outcome(report.case_id)) is None
    assert run_async(_staged(report.case_id)) == ()


@needs_postgres
def test_05a_unknown_case_has_no_outcome_and_no_actions() -> None:
    _ensure_table()
    case_id = _new_case_id()

    assert run_async(_outcome(case_id)) is None
    assert run_async(_staged(case_id)) == ()


@needs_postgres
def test_06e_case_ids_are_listed_oldest_first() -> None:
    _ensure_table()
    newer, older = _new_case_id(), _new_case_id()
    run_async(_save(_report(newer, validated_at="2026-11-21T10:00:00Z")))
    run_async(_save(_report(older, validated_at="2026-11-19T10:00:00Z")))

    async def read() -> list[str]:
        async with open_report_store(_settings()) as store:
            return await store.list_case_ids()

    ids = run_async(read())

    assert ids.index(older) < ids.index(newer)
