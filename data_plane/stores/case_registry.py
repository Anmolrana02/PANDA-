"""Records opened cases and who is working on each one (spec 07-infra Part A).

`PostgresCaseRegistry` keeps the `agent_cases` table (sql/agent_cases.sql) in
the agent's own database; `MemoryCaseRegistry` is for tests. Another store
(Cosmos DB) can take their place behind `CaseRegistry`.

A worker holds a case under a lease. After `claim`, every write needs that
lease's owner and a case that is still DISPATCHING; otherwise it returns False
and changes nothing, so a worker whose lease was taken over can't overwrite the
new owner's result. Nothing here logs full NPIs or the database URL.
"""

from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, LiteralString, Protocol

from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import AwareDatetime, BaseModel, ConfigDict, SecretStr

from common.case_opener_contract import FAILURE_REASON_MAX
from common.evidence import NonEmptyStr, Npi
from common.states import DispatchState, require_transition

__all__ = [
    "AgentCaseRow",
    "CaseRegistry",
    "MemoryCaseRegistry",
    "NewAgentCase",
    "PostgresCaseRegistry",
    "open_case_registry",
]

TABLE_SQL = Path(__file__).parent / "sql" / "agent_cases.sql"
POOL_MAX_SIZE = 5
POOL_OPEN_TIMEOUT_SECONDS = 10.0
_D = DispatchState


class NewAgentCase(BaseModel):
    """A case to record, with the versions pinned when it was opened."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    case_id: NonEmptyStr
    request_id: NonEmptyStr
    npi: Npi
    gold_version: NonEmptyStr
    trust_matrix_version: NonEmptyStr
    supplement_version: NonEmptyStr


class AgentCaseRow(NewAgentCase):
    """One recorded case."""

    dispatch_state: DispatchState
    attempts: int
    lease_owner: str | None
    lease_until: AwareDatetime | None
    next_try_at: AwareDatetime
    failure_reason: str | None
    created_at: AwareDatetime
    finished_at: AwareDatetime | None


class CaseRegistry(Protocol):
    async def create_or_get(self, case: NewAgentCase) -> tuple[AgentCaseRow, bool]:
        """Record the case once per request id: (row, True if this call created it)."""
        ...

    async def get(self, case_id: str) -> AgentCaseRow | None: ...

    async def get_by_request(self, request_id: str) -> AgentCaseRow | None: ...

    async def claim(self, owner: str, limit: int, lease_seconds: float) -> list[AgentCaseRow]:
        """Take up to `limit` due or abandoned cases, oldest first; adds one attempt each."""
        ...

    async def renew(self, case_id: str, owner: str, lease_seconds: float) -> bool: ...

    async def finish(self, case_id: str, owner: str, finished_at: datetime) -> bool: ...

    async def retry_later(
        self, case_id: str, owner: str, next_try_at: datetime, reason: str
    ) -> bool: ...

    async def exhaust(self, case_id: str, owner: str, reason: str) -> bool: ...


def _check_reason(reason: str) -> None:
    if not 0 < len(reason) <= FAILURE_REASON_MAX:
        raise ValueError(f"failure reason must be 1 to {FAILURE_REASON_MAX} characters")


def _released(state: DispatchState, **changes: Any) -> dict[str, Any]:
    """The columns that end a lease, after checking the move out of DISPATCHING."""
    require_transition(_D.DISPATCHING, state)
    return {"dispatch_state": state, "lease_owner": None, "lease_until": None, **changes}


class _LeaseWrites:
    """The writes a lease owner may make; a subclass applies them to its store."""

    async def _write(self, case_id: str, owner: str, changes: Mapping[str, Any]) -> bool:
        raise NotImplementedError

    async def finish(self, case_id: str, owner: str, finished_at: datetime) -> bool:
        changes = _released(_D.DONE, finished_at=finished_at, failure_reason=None)
        return await self._write(case_id, owner, changes)

    async def retry_later(
        self, case_id: str, owner: str, next_try_at: datetime, reason: str
    ) -> bool:
        _check_reason(reason)
        changes = _released(_D.PENDING, next_try_at=next_try_at, failure_reason=reason)
        return await self._write(case_id, owner, changes)

    async def exhaust(self, case_id: str, owner: str, reason: str) -> bool:
        _check_reason(reason)
        return await self._write(case_id, owner, _released(_D.EXHAUSTED, failure_reason=reason))


# --- memory ---


class MemoryCaseRegistry(_LeaseWrites):
    """For tests. `clock` gives the time that leases and retries are judged by."""

    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._clock = clock
        self._rows: dict[str, AgentCaseRow] = {}

    async def create_or_get(self, case: NewAgentCase) -> tuple[AgentCaseRow, bool]:
        existing = await self.get_by_request(case.request_id)
        if existing is not None:
            return existing, False
        now = self._clock()
        row = AgentCaseRow(
            **case.model_dump(),
            dispatch_state=_D.PENDING,
            attempts=0,
            lease_owner=None,
            lease_until=None,
            next_try_at=now,
            failure_reason=None,
            created_at=now,
            finished_at=None,
        )
        self._rows[row.case_id] = row
        return row, True

    async def get(self, case_id: str) -> AgentCaseRow | None:
        return self._rows.get(case_id)

    async def get_by_request(self, request_id: str) -> AgentCaseRow | None:
        return next((r for r in self._rows.values() if r.request_id == request_id), None)

    async def claim(self, owner: str, limit: int, lease_seconds: float) -> list[AgentCaseRow]:
        require_transition(_D.PENDING, _D.DISPATCHING)
        now = self._clock()
        due = sorted(
            (row for row in self._rows.values() if self._claimable(row, now)),
            key=lambda row: row.created_at,
        )
        claimed = []
        for row in due[: max(0, limit)]:
            taken = row.model_copy(
                update={
                    "dispatch_state": _D.DISPATCHING,
                    "lease_owner": owner,
                    "lease_until": now + timedelta(seconds=lease_seconds),
                    "attempts": row.attempts + 1,
                }
            )
            self._rows[row.case_id] = taken
            claimed.append(taken)
        return claimed

    @staticmethod
    def _claimable(row: AgentCaseRow, now: datetime) -> bool:
        if row.dispatch_state is _D.PENDING:
            return row.next_try_at <= now
        expired = row.lease_until is not None and row.lease_until <= now
        return row.dispatch_state is _D.DISPATCHING and expired

    async def renew(self, case_id: str, owner: str, lease_seconds: float) -> bool:
        until = self._clock() + timedelta(seconds=lease_seconds)
        return await self._write(case_id, owner, {"lease_until": until})

    async def _write(self, case_id: str, owner: str, changes: Mapping[str, Any]) -> bool:
        row = self._rows.get(case_id)
        if row is None or row.lease_owner != owner or row.dispatch_state is not _D.DISPATCHING:
            return False
        self._rows[case_id] = row.model_copy(update=dict(changes))
        return True


# --- Postgres ---

_INSERT: LiteralString = """
INSERT INTO agent_cases (
    case_id, request_id, npi, gold_version, trust_matrix_version, supplement_version
) VALUES (
    %(case_id)s, %(request_id)s, %(npi)s, %(gold_version)s, %(trust_matrix_version)s,
    %(supplement_version)s
)
ON CONFLICT (request_id) DO NOTHING
RETURNING *
"""
_BY_REQUEST: LiteralString = "SELECT * FROM agent_cases WHERE request_id = %s"
_BY_CASE: LiteralString = "SELECT * FROM agent_cases WHERE case_id = %s"
# SKIP LOCKED: two workers claiming at once never get, or wait for, the same row.
_CLAIM: LiteralString = """
UPDATE agent_cases
SET dispatch_state = 'DISPATCHING',
    lease_owner = %(owner)s,
    lease_until = now() + make_interval(secs => %(seconds)s),
    attempts = attempts + 1
WHERE case_id IN (
    SELECT case_id FROM agent_cases
    WHERE (dispatch_state = 'PENDING' AND next_try_at <= now())
       OR (dispatch_state = 'DISPATCHING' AND lease_until <= now())
    ORDER BY created_at, case_id
    LIMIT %(limit)s
    FOR UPDATE SKIP LOCKED
)
RETURNING *
"""
_RENEW: LiteralString = """
UPDATE agent_cases SET lease_until = now() + make_interval(secs => %(seconds)s)
WHERE case_id = %(case_id)s AND lease_owner = %(owner)s AND dispatch_state = 'DISPATCHING'
RETURNING case_id
"""
# Ending a lease. COALESCE keeps next_try_at and finished_at when not given.
_RELEASE: LiteralString = """
UPDATE agent_cases
SET dispatch_state = %(dispatch_state)s,
    lease_owner = NULL,
    lease_until = NULL,
    failure_reason = %(failure_reason)s,
    next_try_at = COALESCE(%(next_try_at)s, next_try_at),
    finished_at = COALESCE(%(finished_at)s, finished_at)
WHERE case_id = %(case_id)s AND lease_owner = %(owner)s AND dispatch_state = 'DISPATCHING'
RETURNING case_id
"""


class PostgresCaseRegistry(_LeaseWrites):
    """The `agent_cases` table. Get one from `open_case_registry`."""

    def __init__(self, pool: AsyncConnectionPool[AsyncConnection[DictRow]]) -> None:
        self._pool = pool

    async def _fetch(self, query: LiteralString, params: Any) -> list[DictRow]:
        async with self._pool.connection() as conn:
            return await (await conn.execute(query, params)).fetchall()

    async def create_or_get(self, case: NewAgentCase) -> tuple[AgentCaseRow, bool]:
        rows = await self._fetch(_INSERT, case.model_dump())
        if rows:
            return AgentCaseRow.model_validate(rows[0]), True
        existing = await self.get_by_request(case.request_id)
        if existing is None:  # cannot happen: rows are never deleted
            raise LookupError("the case recorded for this request id is gone")
        return existing, False

    async def get_by_request(self, request_id: str) -> AgentCaseRow | None:
        rows = await self._fetch(_BY_REQUEST, (request_id,))
        return AgentCaseRow.model_validate(rows[0]) if rows else None

    async def close(self) -> None:
        """Close the connections early; `open_case_registry` also does it on exit."""
        await self._pool.close()

    async def get(self, case_id: str) -> AgentCaseRow | None:
        rows = await self._fetch(_BY_CASE, (case_id,))
        return AgentCaseRow.model_validate(rows[0]) if rows else None

    async def claim(self, owner: str, limit: int, lease_seconds: float) -> list[AgentCaseRow]:
        require_transition(_D.PENDING, _D.DISPATCHING)
        params = {"owner": owner, "limit": max(0, limit), "seconds": float(lease_seconds)}
        rows = [AgentCaseRow.model_validate(row) for row in await self._fetch(_CLAIM, params)]
        return sorted(rows, key=lambda row: (row.created_at, row.case_id))

    async def renew(self, case_id: str, owner: str, lease_seconds: float) -> bool:
        params = {"case_id": case_id, "owner": owner, "seconds": float(lease_seconds)}
        return bool(await self._fetch(_RENEW, params))

    async def _write(self, case_id: str, owner: str, changes: Mapping[str, Any]) -> bool:
        params = {
            "case_id": case_id,
            "owner": owner,
            "dispatch_state": changes["dispatch_state"].value,
            "failure_reason": changes.get("failure_reason"),
            "next_try_at": changes.get("next_try_at"),
            "finished_at": changes.get("finished_at"),
        }
        return bool(await self._fetch(_RELEASE, params))


@asynccontextmanager
async def open_case_registry(url: SecretStr) -> AsyncGenerator[PostgresCaseRegistry]:
    """A registry on a connection pool, with its table created if missing."""
    pool: AsyncConnectionPool[AsyncConnection[DictRow]] = AsyncConnectionPool(
        url.get_secret_value(),
        min_size=1,
        max_size=POOL_MAX_SIZE,
        kwargs={"autocommit": True, "row_factory": dict_row},
        timeout=POOL_OPEN_TIMEOUT_SECONDS,  # how long a request waits for a connection
        open=False,
    )
    try:
        await pool.open(wait=True, timeout=POOL_OPEN_TIMEOUT_SECONDS)
        async with pool.connection() as conn:
            await conn.execute(TABLE_SQL.read_text(encoding="utf-8").encode())
        yield PostgresCaseRegistry(pool)
    finally:
        await pool.close()
