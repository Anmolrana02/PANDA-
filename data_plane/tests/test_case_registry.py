"""Tests for the case registry (spec 07-infra Part A): memory and Postgres.

Tests marked `postgres` need PANDA_TEST_POSTGRES_URL. Not set: skipped. Each
one works in its own temporary schema, so it can never claim real cases.
"""

import asyncio
import os
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from pydantic import SecretStr

from common.aio import run_async
from common.states import DispatchState
from data_plane.stores.case_registry import (
    CaseRegistry,
    MemoryCaseRegistry,
    NewAgentCase,
    open_case_registry,
)

TEST_PG_URL = os.environ.get("PANDA_TEST_POSTGRES_URL", "")
NEEDS_PG = [
    pytest.mark.postgres,
    pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set"),
]
BOTH = ["memory", pytest.param("postgres", marks=NEEDS_PG)]
_D = DispatchState


def _case(request_id: str | None = None, npi: str = "1000000004") -> NewAgentCase:
    unique = uuid4().hex
    return NewAgentCase(
        case_id=f"case-{unique}",
        request_id=request_id or f"req-{unique}",
        npi=npi,
        gold_version="gold-1",
        trust_matrix_version="client-1",
        supplement_version="supplement-1",
    )


@asynccontextmanager
async def _temp_schema() -> AsyncGenerator[str]:
    """A throwaway schema; gives the URL that works inside it."""
    schema = f"t_{uuid4().hex}"
    async with await psycopg.AsyncConnection.connect(TEST_PG_URL, autocommit=True) as conn:
        await conn.execute(f'CREATE SCHEMA "{schema}"'.encode())
        try:
            joiner = "&" if "?" in TEST_PG_URL else "?"
            yield f"{TEST_PG_URL}{joiner}options=-csearch_path%3D{schema}"
        finally:
            await conn.execute(f'DROP SCHEMA "{schema}" CASCADE'.encode())


def _run(kind: str, body: Callable[[CaseRegistry], Awaitable[Any]]) -> Any:
    async def run() -> Any:
        if kind == "memory":
            return await body(MemoryCaseRegistry())
        async with _temp_schema() as url, open_case_registry(SecretStr(url)) as registry:
            return await body(registry)

    return run_async(run())


async def _add(registry: CaseRegistry, count: int) -> list[str]:
    ids = []
    for _ in range(count):
        row, _created = await registry.create_or_get(_case())
        ids.append(row.case_id)
    return ids


@pytest.mark.parametrize("kind", BOTH)
def test_a3_the_same_request_id_makes_one_row(kind: str) -> None:
    async def body(registry: CaseRegistry) -> None:
        first = _case("req-1")
        row, created = await registry.create_or_get(first)
        again, created_again = await registry.create_or_get(_case("req-1", npi="1000000012"))

        assert (created, created_again) == (True, False)
        assert again == row
        assert (row.case_id, row.npi) == (first.case_id, first.npi)
        assert (row.dispatch_state, row.attempts) == (_D.PENDING, 0)
        assert row.lease_owner is None and row.finished_at is None
        assert await registry.get(first.case_id) == row
        assert await registry.get("case-unknown") is None

    _run(kind, body)


@pytest.mark.parametrize("kind", BOTH)
def test_a3_claim_takes_the_oldest_first_up_to_the_limit(kind: str) -> None:
    async def body(registry: CaseRegistry) -> None:
        ids = await _add(registry, 3)

        first = await registry.claim("worker-1", 2, 60)
        rest = await registry.claim("worker-2", 5, 60)

        assert [r.case_id for r in first] == ids[:2]
        assert [r.case_id for r in rest] == ids[2:]
        assert {(r.dispatch_state, r.attempts, r.lease_owner) for r in first} == {
            (_D.DISPATCHING, 1, "worker-1")
        }
        assert all(r.lease_until is not None for r in first)
        assert await registry.claim("worker-3", 5, 60) == []
        assert await registry.claim("worker-3", 0, 60) == []

    _run(kind, body)


@pytest.mark.parametrize("kind", BOTH)
def test_a3_an_expired_lease_is_claimed_again_and_the_old_owner_refused(kind: str) -> None:
    async def body(registry: CaseRegistry) -> None:
        (case_id,) = await _add(registry, 1)
        await registry.claim("old", 1, 0)

        (taken,) = await registry.claim("new", 1, 60)

        assert (taken.lease_owner, taken.attempts) == ("new", 2)
        now = datetime.now(UTC)
        assert not await registry.renew(case_id, "old", 60)
        assert not await registry.finish(case_id, "old", now)
        assert not await registry.retry_later(case_id, "old", now, "TimeoutError: will retry")
        assert not await registry.exhaust(case_id, "old", "TimeoutError: out of retries")
        assert await registry.get(case_id) == taken
        assert await registry.renew(case_id, "new", 60)
        assert await registry.finish(case_id, "new", now)

    _run(kind, body)


@pytest.mark.parametrize("kind", BOTH)
def test_a3_renew_keeps_others_away(kind: str) -> None:
    async def body(registry: CaseRegistry) -> None:
        (case_id,) = await _add(registry, 1)
        await registry.claim("w", 1, 0)

        assert await registry.renew(case_id, "w", 60)
        assert await registry.claim("other", 1, 60) == []

    _run(kind, body)


@pytest.mark.parametrize("kind", BOTH)
def test_a3_finish_marks_done_for_good(kind: str) -> None:
    async def body(registry: CaseRegistry) -> None:
        (case_id,) = await _add(registry, 1)
        await registry.claim("w", 1, 60)
        when = datetime(2026, 12, 5, 12, tzinfo=UTC)

        assert await registry.finish(case_id, "w", when)

        row = await registry.get(case_id)
        assert row is not None
        assert (row.dispatch_state, row.finished_at) == (_D.DONE, when)
        assert row.lease_owner is None and row.lease_until is None
        assert not await registry.finish(case_id, "w", when)
        assert not await registry.exhaust(case_id, "w", "X: out of retries")
        assert await registry.claim("w", 1, 0) == []
        assert await registry.get(case_id) == row

    _run(kind, body)


@pytest.mark.parametrize("kind", BOTH)
def test_a3_retry_later_waits_until_its_time(kind: str) -> None:
    async def body(registry: CaseRegistry) -> None:
        (case_id,) = await _add(registry, 1)
        await registry.claim("w", 1, 60)
        later = datetime.now(UTC) + timedelta(hours=1)

        assert await registry.retry_later(case_id, "w", later, "TimeoutError: will retry")

        row = await registry.get(case_id)
        assert row is not None
        assert (row.dispatch_state, row.attempts) == (_D.PENDING, 1)
        assert (row.failure_reason, row.next_try_at) == ("TimeoutError: will retry", later)
        assert row.lease_owner is None
        assert await registry.claim("w", 1, 60) == []

    _run(kind, body)


@pytest.mark.parametrize("kind", BOTH)
def test_a3_a_due_retry_is_claimed_and_success_clears_the_reason(kind: str) -> None:
    async def body(registry: CaseRegistry) -> None:
        (case_id,) = await _add(registry, 1)
        await registry.claim("w", 1, 60)
        past = datetime.now(UTC) - timedelta(hours=1)
        await registry.retry_later(case_id, "w", past, "TimeoutError: will retry")

        (again,) = await registry.claim("w", 1, 60)
        await registry.finish(case_id, "w", datetime.now(UTC))

        assert again.attempts == 2
        row = await registry.get(case_id)
        assert row is not None and row.failure_reason is None

    _run(kind, body)


@pytest.mark.parametrize("kind", BOTH)
def test_a3_exhaust_is_final(kind: str) -> None:
    async def body(registry: CaseRegistry) -> None:
        (case_id,) = await _add(registry, 1)
        assert not await registry.exhaust(case_id, "w", "never claimed")
        await registry.claim("w", 1, 60)

        assert await registry.exhaust(case_id, "w", "ValueError: out of retries")

        row = await registry.get(case_id)
        assert row is not None
        assert (row.dispatch_state, row.failure_reason) == (
            _D.EXHAUSTED,
            "ValueError: out of retries",
        )
        assert await registry.claim("w", 1, 0) == []

    _run(kind, body)


@pytest.mark.parametrize("kind", BOTH)
@pytest.mark.parametrize("reason", ["", "x" * 201])
def test_a3_a_bad_failure_reason_is_refused(kind: str, reason: str) -> None:
    async def body(registry: CaseRegistry) -> None:
        (case_id,) = await _add(registry, 1)
        (claimed,) = await registry.claim("w", 1, 60)

        with pytest.raises(ValueError, match="reason"):
            await registry.exhaust(case_id, "w", reason)
        assert await registry.get(case_id) == claimed

    _run(kind, body)


def test_a3_the_memory_registry_uses_its_clock() -> None:
    now = [datetime(2026, 12, 5, 10, tzinfo=UTC)]

    async def body() -> None:
        registry = MemoryCaseRegistry(clock=lambda: now[0])
        await _add(registry, 1)
        await registry.claim("a", 1, 120)
        now[0] += timedelta(seconds=119)
        assert await registry.claim("b", 1, 120) == []
        now[0] += timedelta(seconds=1)
        assert len(await registry.claim("b", 1, 120)) == 1

    run_async(body())


# --- Postgres only ---


@pytest.mark.postgres
@pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set")
def test_a2_the_table_sql_runs_twice() -> None:
    async def body() -> None:
        async with _temp_schema() as url:
            async with open_case_registry(SecretStr(url)) as first:
                (case_id,) = await _add(first, 1)
            async with open_case_registry(SecretStr(url)) as second:
                assert await second.get(case_id) is not None

    run_async(body())


@pytest.mark.postgres
@pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set")
def test_a5_two_workers_never_get_the_same_case() -> None:
    async def body() -> None:
        async with (
            _temp_schema() as url,
            open_case_registry(SecretStr(url)) as one,
            open_case_registry(SecretStr(url)) as two,
        ):
            ids = await _add(one, 12)
            batches = await asyncio.gather(
                *(r.claim(name, 3, 60) for r, name in [(one, "a"), (two, "b")] * 3)
            )
            claimed = [row.case_id for batch in batches for row in batch]
            claimed += [row.case_id for row in await one.claim("c", 12, 60)]

            assert sorted(claimed) == sorted(ids)

    run_async(body())


@pytest.mark.postgres
@pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set")
def test_a5_a_locked_row_is_skipped_not_waited_for() -> None:
    async def body() -> None:
        async with _temp_schema() as url, open_case_registry(SecretStr(url)) as registry:
            locked, free = await _add(registry, 2)
            async with await psycopg.AsyncConnection.connect(url) as other:
                await other.execute(
                    "SELECT 1 FROM agent_cases WHERE case_id = %s FOR UPDATE", (locked,)
                )
                claimed = await asyncio.wait_for(registry.claim("w", 2, 60), timeout=5)
                await other.rollback()

            assert [row.case_id for row in claimed] == [free]

    run_async(body())
