"""Saves and reads validation reports (spec 02d-1 Part B).

Reports live in the `validation_reports` table of the portal's `panda`
database, defined in `sql/validation_reports.sql` (the teammate's migration
owns it; this file never creates it). One row per case, under the id
"report-<case_id>", so saving twice never makes a duplicate. Nothing here logs
report contents, full NPIs or the database URL.
"""

import os
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from enum import StrEnum
from typing import Annotated, Any, Self

from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from common.evidence import NonEmptyStr
from common.validation_report import ValidationReport

__all__ = [
    "CaseOutcome",
    "ReportConflictError",
    "ReportStore",
    "ReportStoreConfigError",
    "ReportStoreSettings",
    "SaveResult",
    "open_report_store",
    "report_id_for",
]

POOL_MAX_SIZE = 5
POOL_OPEN_TIMEOUT_SECONDS = 10.0
_URL_VAR = "DATABASE_URL"
_REPORT_ID_PREFIX = "report-"

_INSERT = """
INSERT INTO validation_reports (
    report_id, case_id, practitioner_npi, gold_version, trust_matrix_version,
    supplement_version, total_validations, total_conflicts, validations, conflicts,
    validated_at, route, case_score, coverage
) VALUES (
    %(report_id)s, %(case_id)s, %(practitioner_npi)s, %(gold_version)s,
    %(trust_matrix_version)s, %(supplement_version)s, %(total_validations)s,
    %(total_conflicts)s, %(validations)s, %(conflicts)s, %(validated_at)s,
    %(route)s, %(case_score)s, %(coverage)s
)
ON CONFLICT (report_id) DO NOTHING
RETURNING report_id
"""

_SELECT = """
SELECT report_id, case_id, practitioner_npi, gold_version, trust_matrix_version,
       supplement_version, total_validations, total_conflicts, validations, conflicts,
       validated_at
FROM validation_reports
"""
_BY_CASE = _SELECT + "WHERE case_id = %s"
_CASE_IDS = "SELECT case_id FROM validation_reports ORDER BY validated_at, case_id"
_BY_REPORT = _SELECT + "WHERE report_id = %s"
_OUTCOME_BY_CASE = "SELECT route, case_score, coverage FROM validation_reports WHERE case_id = %s"
_OUTCOME_BY_REPORT = (
    "SELECT route, case_score, coverage FROM validation_reports WHERE report_id = %s"
)
_STAGED_BY_CASE = "SELECT staged_actions FROM validation_reports WHERE case_id = %s"
_SET_STAGED = """
UPDATE validation_reports SET staged_actions = %(actions)s WHERE case_id = %(case_id)s
RETURNING report_id
"""


class ReportStoreConfigError(ValueError):
    """The report store settings are missing. Never contains the database URL."""


class ReportConflictError(Exception):
    """A different report is already saved under this case's report id. Nothing was changed."""


class SaveResult(StrEnum):
    """What `ReportStore.save` did."""

    SAVED = "SAVED"
    ALREADY_SAVED = "ALREADY_SAVED"


class CaseOutcome(BaseModel):
    """The case result saved next to its report (spec 05 Part A)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    route: NonEmptyStr
    case_score: Annotated[float, Field(ge=0.0, le=1.0)] | None
    coverage: Annotated[float, Field(ge=0.0, le=1.0)]


class ReportStoreSettings(BaseModel):
    """Report store settings. The URL holds a password, so it is a SecretStr."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    database_url: SecretStr

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Read DATABASE_URL. Refuses it when missing or empty."""
        url = environ.get(_URL_VAR, "")
        if not url:
            raise ReportStoreConfigError(f"set {_URL_VAR} to the portal's Postgres database")
        return cls(database_url=SecretStr(url))


def report_id_for(case_id: str) -> str:
    """The report id for a case: 'report-' + case id."""
    if not case_id:
        raise ValueError("case_id must not be empty")
    return _REPORT_ID_PREFIX + case_id


def _row_for(report: ValidationReport, outcome: CaseOutcome | None) -> dict[str, Any]:
    """The table row: envelope columns, the entries as JSONB, the outcome (or NULLs)."""
    dumped = report.model_dump(mode="json")
    return {
        "report_id": report.report_id,
        "case_id": report.case_id,
        "practitioner_npi": report.practitioner_npi,
        "gold_version": report.gold_version,
        "trust_matrix_version": report.trust_matrix_version,
        "supplement_version": report.supplement_version,
        "total_validations": report.total_validations,
        "total_conflicts": report.total_conflicts,
        "validations": Jsonb(dumped["validations"]),
        "conflicts": Jsonb(dumped["conflicts"]),
        "validated_at": report.validated_at,
        "route": outcome.route if outcome else None,
        "case_score": outcome.case_score if outcome else None,
        "coverage": outcome.coverage if outcome else None,
    }


def _outcome_from(row: Mapping[str, Any] | None) -> CaseOutcome | None:
    """The outcome in a row, or None for no row or a row saved without one."""
    if row is None or row["route"] is None:
        return None
    return CaseOutcome(route=row["route"], case_score=row["case_score"], coverage=row["coverage"])


class ReportStore:
    """Save and read reports. Get one from `open_report_store`."""

    def __init__(self, pool: AsyncConnectionPool[AsyncConnection[DictRow]]) -> None:
        self._pool = pool

    @property
    def closed(self) -> bool:
        """True once the store's connections are closed."""
        return self._pool.closed

    async def save(
        self, report: ValidationReport, outcome: CaseOutcome | None = None
    ) -> SaveResult:
        """Save the report and its outcome once.

        The same report and outcome again is ALREADY_SAVED; anything different raises.
        `outcome` may be None until the scoring steps exist (spec 05 Part A default 1).
        """
        if report.report_id != report_id_for(report.case_id):
            raise ValueError("report_id must be 'report-' + case_id")
        async with self._pool.connection() as conn:
            inserted = await (await conn.execute(_INSERT, _row_for(report, outcome))).fetchone()
            if inserted is not None:
                return SaveResult.SAVED
            stored = await (await conn.execute(_BY_REPORT, (report.report_id,))).fetchone()
            stored_outcome = await (
                await conn.execute(_OUTCOME_BY_REPORT, (report.report_id,))
            ).fetchone()
        same_report = stored is not None and ValidationReport.model_validate(stored) == report
        if same_report and _outcome_from(stored_outcome) == outcome:
            return SaveResult.ALREADY_SAVED
        raise ReportConflictError(
            f"case {report.case_id}: a different report is already saved; nothing was changed"
        )

    async def get(self, case_id: str) -> ValidationReport | None:
        """The saved report for a case, checked against the contract, or None."""
        async with self._pool.connection() as conn:
            row = await (await conn.execute(_BY_CASE, (case_id,))).fetchone()
        return None if row is None else ValidationReport.model_validate(row)

    async def list_case_ids(self) -> list[str]:
        """Every saved case's id, oldest report first."""
        async with self._pool.connection() as conn:
            rows = await (await conn.execute(_CASE_IDS)).fetchall()
        return [row["case_id"] for row in rows]

    async def get_outcome(self, case_id: str) -> CaseOutcome | None:
        """The saved outcome for a case; None if there is no row or no outcome in it."""
        async with self._pool.connection() as conn:
            row = await (await conn.execute(_OUTCOME_BY_CASE, (case_id,))).fetchone()
        return _outcome_from(row)

    async def save_staged_actions(self, case_id: str, actions: Sequence[Mapping[str, Any]]) -> None:
        """Replace the case's staged actions. The report must be saved first."""
        params = {"case_id": case_id, "actions": Jsonb([dict(a) for a in actions])}
        async with self._pool.connection() as conn:
            updated = await (await conn.execute(_SET_STAGED, params)).fetchone()
        if updated is None:
            raise LookupError(f"case {case_id}: no saved report, so no actions were staged")

    async def get_staged_actions(self, case_id: str) -> tuple[dict[str, Any], ...]:
        """The case's staged actions, in order; () when there are none."""
        async with self._pool.connection() as conn:
            row = await (await conn.execute(_STAGED_BY_CASE, (case_id,))).fetchone()
        if row is None or row["staged_actions"] is None:
            return ()
        return tuple(row["staged_actions"])


@asynccontextmanager
async def open_report_store(
    settings: ReportStoreSettings | None = None,
) -> AsyncGenerator[ReportStore]:
    """Give a ReportStore on a connection pool; close it on exit, also after an error."""
    chosen = settings if settings is not None else ReportStoreSettings.from_env()
    pool: AsyncConnectionPool[AsyncConnection[DictRow]] = AsyncConnectionPool(
        chosen.database_url.get_secret_value(),
        min_size=1,
        max_size=POOL_MAX_SIZE,
        kwargs={"autocommit": True, "row_factory": dict_row},
        open=False,
    )
    try:
        await pool.open(wait=True, timeout=POOL_OPEN_TIMEOUT_SECONDS)
        yield ReportStore(pool)
    finally:
        await pool.close()
