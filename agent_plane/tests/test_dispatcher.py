"""Tests for the dispatcher, the shared runtime and the transport (spec 07-infra Part C).

Memory registry and a fake runtime unless a test says otherwise. Made-up data
only; tests marked `postgres` need PANDA_TEST_POSTGRES_URL and work in their
own temporary schema.
"""

import asyncio
import logging
import os
import shutil
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import psycopg
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from agent_plane.case_opener import dispatcher as dispatcher_module
from agent_plane.case_opener.app import CaseOpenerSettings, create_app, open_services
from agent_plane.case_opener.dispatcher import (
    Dispatcher,
    DispatcherConfigError,
    DispatcherHost,
    DispatcherSettings,
)
from agent_plane.evs.transport import InProcessTransport
from agent_plane.graph.checkpointer import make_serializer
from agent_plane.graph.eva.eva_planner import RuleVersionMismatch
from agent_plane.graph.run_case_graph import (
    CaseRequest,
    PinnedVersionChanged,
    RunConfigError,
    build_adapters,
)
from agent_plane.graph.runtime import open_runtime
from agent_plane.tests.fake_adapters import FakeAdapter
from common.aio import run_async
from common.evidence import SourceId
from common.states import AgentCaseState, DispatchState
from data_plane.seed.load_seed import GOLD_FILE, SUPPLEMENT_PATH, TRUST_FILE
from data_plane.stores.case_registry import MemoryCaseRegistry, NewAgentCase
from data_plane.stores.directory_store import ProviderNotInDirectory
from data_plane.stores.report_store import SaveResult

TESTS = Path(__file__).parent
GOLD_MINI = TESTS.parents[1] / "data_plane" / "tests" / "fixtures" / "gold_mini"
CAQH_MINI = TESTS / "fixtures" / "caqh_mini"
PLANNER_TRUST = TESTS / "fixtures" / "rules_planner" / TRUST_FILE
TEST_PG_URL = os.environ.get("PANDA_TEST_POSTGRES_URL", "")
NPI = "1000000101"
KEY = "test-key-0123456789abcdef"
VERSIONS = {
    "gold_version": "gold-1",
    "trust_matrix_version": "client-1",
    "supplement_version": "supplement-1",
}
_D = DispatchState
_DONE = AgentCaseState.HITL_PENDING


class _Runtime:
    """Answers run() with its outcomes in order; the last one repeats."""

    def __init__(
        self, *outcomes: Any, ran_before: bool = False, versions: dict[str, str] | None = None
    ) -> None:
        self.outcomes = list(outcomes) or [_DONE]
        self.ran_before = ran_before
        self.versions = {**VERSIONS, **(versions or {})}
        self.calls: list[CaseRequest] = []
        self.gate: asyncio.Event | None = None
        self.now = self.peak = self.cancelled = 0

    async def has_run(self, case_id: str) -> bool:
        return self.ran_before

    async def current_versions(self, npi: str) -> dict[str, str]:
        return self.versions

    async def run(self, request: CaseRequest) -> Any:
        self.calls.append(request)
        self.now += 1
        self.peak = max(self.peak, self.now)
        try:
            if self.gate is not None:
                await self.gate.wait()
            outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
            if isinstance(outcome, BaseException):
                raise outcome
            return SimpleNamespace(status=outcome)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self.now -= 1


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 5, 10, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def forward(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


async def _add(registry: MemoryCaseRegistry, count: int = 1) -> list[str]:
    ids = []
    for _ in range(count):
        unique = uuid4().hex
        case = NewAgentCase(case_id=f"case-{unique}", request_id=unique, npi=NPI, **VERSIONS)
        row, _created = await registry.create_or_get(case)
        ids.append(row.case_id)
    return ids


def _dispatcher(
    registry: Any, runtime: Any, clock: _Clock | None = None, owner: str = "w1", **settings: Any
) -> Dispatcher:
    return Dispatcher(
        registry,
        runtime,
        DispatcherSettings(**settings),
        owner,
        now=clock or (lambda: datetime.now(UTC)),
        poll_seconds=0.01,
        grace_seconds=0.05,
    )


async def _pass(dispatcher: Dispatcher) -> int:
    claimed = await dispatcher.pass_once()
    await dispatcher.drain()
    return claimed


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)


def _run(body: Callable[[MemoryCaseRegistry, _Clock], Awaitable[None]]) -> None:
    clock = _Clock()

    async def run() -> None:
        await body(MemoryCaseRegistry(clock=clock), clock)

    run_async(run())


async def _row(registry: MemoryCaseRegistry, case_id: str) -> Any:
    row = await registry.get(case_id)
    assert row is not None
    return row


# --- the dispatcher ---


@pytest.mark.parametrize("status", [AgentCaseState.CLOSED, AgentCaseState.HITL_PENDING])
def test_c3_a_pending_case_runs_once_and_is_done(status: AgentCaseState) -> None:
    async def body(registry: MemoryCaseRegistry, clock: _Clock) -> None:
        (case_id,) = await _add(registry)
        runtime = _Runtime(status)
        dispatcher = _dispatcher(registry, runtime, clock)

        assert await _pass(dispatcher) == 1
        assert await _pass(dispatcher) == 0

        row = await _row(registry, case_id)
        assert (row.dispatch_state, row.finished_at, row.attempts) == (_D.DONE, clock.now, 1)
        assert [(c.case_id, c.npi) for c in runtime.calls] == [(case_id, NPI)]

    _run(body)


def test_c3_never_more_than_the_concurrency_at_once() -> None:
    async def body(registry: MemoryCaseRegistry, clock: _Clock) -> None:
        ids = await _add(registry, 5)
        runtime = _Runtime()
        runtime.gate = asyncio.Event()
        dispatcher = _dispatcher(registry, runtime, clock, concurrency=2)

        assert await dispatcher.pass_once() == 2
        assert await dispatcher.pass_once() == 0
        await _until(lambda: runtime.now == 2)
        runtime.gate.set()
        await dispatcher.drain()
        while await _pass(dispatcher):
            pass

        assert runtime.peak == 2
        assert [(await _row(registry, i)).dispatch_state for i in ids] == [_D.DONE] * 5

    _run(body)


def test_c3_a_timeout_is_retried_after_10_seconds() -> None:
    async def body(registry: MemoryCaseRegistry, clock: _Clock) -> None:
        (case_id,) = await _add(registry)
        dispatcher = _dispatcher(registry, _Runtime(TimeoutError(), _DONE), clock)

        await _pass(dispatcher)
        row = await _row(registry, case_id)
        assert (row.dispatch_state, row.attempts) == (_D.PENDING, 1)
        assert row.failure_reason == "TimeoutError: will retry"
        assert row.next_try_at == clock.now + timedelta(seconds=10)
        clock.forward(9)
        assert await _pass(dispatcher) == 0
        clock.forward(1)
        assert await _pass(dispatcher) == 1

        assert (await _row(registry, case_id)).dispatch_state is _D.DONE

    _run(body)


def test_c3_three_failures_exhaust_the_case() -> None:
    async def body(registry: MemoryCaseRegistry, clock: _Clock) -> None:
        (case_id,) = await _add(registry)
        runtime = _Runtime(RuntimeError("boom"))
        dispatcher = _dispatcher(registry, runtime, clock)

        await _pass(dispatcher)
        clock.forward(10)
        await _pass(dispatcher)
        assert (await _row(registry, case_id)).next_try_at == clock.now + timedelta(seconds=60)
        clock.forward(60)
        await _pass(dispatcher)
        clock.forward(600)
        assert await _pass(dispatcher) == 0

        row = await _row(registry, case_id)
        assert (row.dispatch_state, row.attempts) == (_D.EXHAUSTED, 3)
        assert row.failure_reason == "RuntimeError: out of retries"
        assert len(runtime.calls) == 3

    _run(body)


@pytest.mark.parametrize(
    "error",
    [
        ProviderNotInDirectory(f"provider {NPI} is gone"),
        PinnedVersionChanged("changed"),
        RuleVersionMismatch("changed"),
    ],
)
def test_c3_a_permanent_error_exhausts_at_once(error: Exception) -> None:
    async def body(registry: MemoryCaseRegistry, clock: _Clock) -> None:
        (case_id,) = await _add(registry)

        await _pass(_dispatcher(registry, _Runtime(error), clock))

        row = await _row(registry, case_id)
        assert (row.dispatch_state, row.attempts) == (_D.EXHAUSTED, 1)
        assert row.failure_reason == f"{type(error).__name__}: cannot succeed on retry"

    _run(body)


@pytest.mark.parametrize("key", sorted(VERSIONS))
def test_d5_versions_changed_before_the_first_run(key: str) -> None:
    async def body(registry: MemoryCaseRegistry, clock: _Clock) -> None:
        (case_id,) = await _add(registry)
        runtime = _Runtime(versions={key: "newer"})

        await _pass(_dispatcher(registry, runtime, clock))

        row = await _row(registry, case_id)
        assert row.dispatch_state is _D.EXHAUSTED
        assert row.failure_reason == "versions changed since the case was opened"
        assert runtime.calls == []

    _run(body)


def test_d5_a_started_case_is_left_to_run_case_to_check() -> None:
    async def body(registry: MemoryCaseRegistry, clock: _Clock) -> None:
        await _add(registry)
        runtime = _Runtime(ran_before=True, versions={"gold_version": "newer"})

        await _pass(_dispatcher(registry, runtime, clock))

        assert len(runtime.calls) == 1

    _run(body)


def test_a_case_that_keeps_killing_the_process_is_stopped() -> None:
    async def body(registry: MemoryCaseRegistry, clock: _Clock) -> None:
        (case_id,) = await _add(registry)
        for _ in range(3):  # claimed, never finished
            await registry.claim("dead", 1, 0)
        runtime = _Runtime()

        await _pass(_dispatcher(registry, runtime, clock))

        row = await _row(registry, case_id)
        assert (row.dispatch_state, row.attempts) == (_D.EXHAUSTED, 4)
        assert row.failure_reason == "TooManyAttempts: out of retries"
        assert runtime.calls == []

    _run(body)


def test_c5_a_taken_over_case_ignores_the_first_workers_result() -> None:
    async def body(registry: MemoryCaseRegistry, clock: _Clock) -> None:
        (case_id,) = await _add(registry)
        slow, quick = _Runtime(), _Runtime()
        slow.gate, quick.gate = asyncio.Event(), asyncio.Event()
        first = _dispatcher(registry, slow, clock, owner="first")
        second = _dispatcher(registry, quick, clock, owner="second")

        await first.pass_once()
        await _until(lambda: slow.now == 1)
        clock.forward(121)
        assert await second.pass_once() == 1
        slow.gate.set()
        await first.drain()

        row = await _row(registry, case_id)
        assert (row.dispatch_state, row.lease_owner) == (_D.DISPATCHING, "second")
        quick.gate.set()
        await second.drain()
        assert (await _row(registry, case_id)).dispatch_state is _D.DONE

    _run(body)


class _Renewals(MemoryCaseRegistry):
    def __init__(self, answer: bool) -> None:
        super().__init__()
        self.answer, self.renewals = answer, 0

    async def renew(self, case_id: str, owner: str, lease_seconds: float) -> bool:
        self.renewals += 1
        return self.answer


def test_c3_the_lease_is_renewed_while_a_case_runs() -> None:
    async def body() -> None:
        registry = _Renewals(True)
        await _add(registry)
        runtime = _Runtime()
        runtime.gate = asyncio.Event()
        dispatcher = _dispatcher(registry, runtime, lease_seconds=0.03)

        await dispatcher.pass_once()
        await _until(lambda: registry.renewals >= 2)
        runtime.gate.set()
        await dispatcher.drain()

        assert runtime.cancelled == 0

    run_async(body())


def test_a_refused_renewal_cancels_the_run() -> None:
    async def body() -> None:
        registry = _Renewals(False)
        (case_id,) = await _add(registry)
        runtime = _Runtime()
        runtime.gate = asyncio.Event()  # never set
        dispatcher = _dispatcher(registry, runtime, lease_seconds=0.03)

        await dispatcher.pass_once()
        await asyncio.wait_for(dispatcher.drain(), timeout=5)

        assert runtime.cancelled == 1
        assert (await _row(registry, case_id)).dispatch_state is _D.DISPATCHING

    run_async(body())


def test_c3_stopping_claims_nothing_and_gives_up_after_the_grace_time() -> None:
    async def body() -> None:
        registry = MemoryCaseRegistry()
        (running,) = await _add(registry)
        runtime = _Runtime()
        runtime.gate = asyncio.Event()  # never set
        stop = asyncio.Event()
        serving = asyncio.create_task(_dispatcher(registry, runtime).run_forever(stop))
        await _until(lambda: runtime.now == 1)

        stop.set()
        (waiting,) = await _add(registry)
        await asyncio.wait_for(serving, timeout=5)

        assert runtime.cancelled == 1
        assert (await _row(registry, waiting)).dispatch_state is _D.PENDING
        # Not marked failed: its lease runs out and another worker resumes it.
        assert (await _row(registry, running)).dispatch_state is _D.DISPATCHING

    run_async(body())


def test_d7_no_reason_or_log_line_holds_the_npi(caplog: pytest.LogCaptureFixture) -> None:
    async def body(registry: MemoryCaseRegistry, clock: _Clock) -> None:
        ids = await _add(registry, 2)
        runtime = _Runtime(ValueError(f"row for {NPI} is bad"), ProviderNotInDirectory(f"no {NPI}"))
        await _pass(_dispatcher(registry, runtime, clock, concurrency=2))

        reasons = [(await _row(registry, i)).failure_reason for i in ids]
        assert all(reasons) and not [r for r in reasons if NPI in r]

    with caplog.at_level(logging.DEBUG):
        _run(body)

    assert "ValueError" in caplog.text
    assert NPI not in caplog.text


# --- settings ---


def test_c3_settings_defaults_and_values() -> None:
    defaults = DispatcherSettings.from_env({})
    assert (defaults.enabled, defaults.concurrency, defaults.max_attempts) == (True, 2, 3)
    assert defaults.lease_seconds == 120
    given = DispatcherSettings.from_env(
        {
            "PANDA_DISPATCHER_ENABLED": "false",
            "PANDA_DISPATCH_CONCURRENCY": "5",
            "PANDA_DISPATCH_MAX_ATTEMPTS": "1",
            "PANDA_DISPATCH_LEASE_SECONDS": "30",
        }
    )
    assert (given.enabled, given.concurrency, given.max_attempts, given.lease_seconds) == (
        False,
        5,
        1,
        30,
    )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PANDA_DISPATCHER_ENABLED", "yes"),
        ("PANDA_DISPATCH_CONCURRENCY", "0"),
        ("PANDA_DISPATCH_MAX_ATTEMPTS", "two"),
        ("PANDA_DISPATCH_LEASE_SECONDS", "-1"),
    ],
)
def test_c3_a_bad_setting_is_named(name: str, value: str) -> None:
    with pytest.raises(DispatcherConfigError, match=name):
        DispatcherSettings.from_env({name: value})


# --- the host and /health ---


def _host(
    registry: Any, open_case_runtime: Callable[[], Any], enabled: bool = True
) -> DispatcherHost:
    return DispatcherHost(
        registry,
        open_case_runtime,
        DispatcherSettings(enabled=enabled),
        "w1",
        poll_seconds=0.01,
        restart_seconds=0.01,
    )


def _raising(error: Exception, times: int, then: Any) -> Callable[[], Any]:
    left = [times]

    @asynccontextmanager
    async def opener() -> AsyncGenerator[Any]:
        if left[0]:
            left[0] -= 1
            raise error
        yield then

    return opener


def test_c4_the_host_runs_cases_and_reports_running() -> None:
    async def body() -> None:
        registry = MemoryCaseRegistry()
        (case_id,) = await _add(registry)
        host = _host(registry, lambda: nullcontext(_Runtime()))
        assert host.state == "off"

        await host.start()
        await _until(lambda: host.state == "running")
        async with asyncio.timeout(5):
            while (await _row(registry, case_id)).dispatch_state is not _D.DONE:
                await asyncio.sleep(0.005)
        await host.stop()

        assert host.state == "off"

    run_async(body())


def test_c4_a_missing_setting_leaves_cases_pending() -> None:
    async def body() -> None:
        registry = MemoryCaseRegistry()
        (case_id,) = await _add(registry)
        error = RunConfigError("set PANDA_REPRESENTATION")
        host = _host(registry, _raising(error, 99, None))

        await host.start()
        await _until(lambda: host.state.startswith("not configured"))
        await asyncio.sleep(0.05)

        assert host.state == "not configured: set PANDA_REPRESENTATION"
        row = await _row(registry, case_id)
        assert (row.dispatch_state, row.attempts) == (_D.PENDING, 0)
        await host.stop()

    run_async(body())


def test_c4_other_start_failures_are_tried_again(caplog: pytest.LogCaptureFixture) -> None:
    async def body() -> None:
        registry = MemoryCaseRegistry()
        error = psycopg.OperationalError("password S3cretPW refused")
        host = _host(registry, _raising(error, 2, _Runtime()))

        await host.start()
        await _until(lambda: host.state == "running")
        await host.stop()

    with caplog.at_level(logging.DEBUG):
        run_async(body())

    assert "OperationalError" in caplog.text and "S3cretPW" not in caplog.text


def test_c4_a_disabled_dispatcher_stays_off() -> None:
    async def body() -> None:
        host = _host(MemoryCaseRegistry(), _raising(AssertionError(), 99, None), enabled=False)

        await host.start()
        await host.stop()

        assert host.state == "off"

    run_async(body())


def _seed(folder: Path) -> Path:
    shutil.copy(GOLD_MINI / GOLD_FILE, folder / GOLD_FILE)
    shutil.copy(CAQH_MINI / "caqh_.csv", folder / "caqh_.csv")
    shutil.copy(PLANNER_TRUST, folder / TRUST_FILE)
    return folder


def _opener_settings(seed: Path, url: str, backend: str) -> CaseOpenerSettings:
    return CaseOpenerSettings.from_env(
        {
            "CASE_OPENER_API_KEY": KEY,
            "CHECKPOINT_BACKEND": backend,
            "CHECKPOINT_POSTGRES_URL": url,
            "PANDA_SEED_DIR": str(seed),
        }
    )


def test_c4_health_shows_the_dispatcher(tmp_path: Path) -> None:
    registry = MemoryCaseRegistry()
    host = _host(registry, lambda: nullcontext(_Runtime()))
    settings = _opener_settings(_seed(tmp_path), "postgresql://x@localhost/x", "memory")
    app = create_app(settings, registry=registry, saver=InMemorySaver(), dispatcher=host)

    async def body() -> list[str]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://opener") as client:
            async with app.router.lifespan_context(app):
                await _until(lambda: host.state == "running")
                during = (await client.get("/health")).json()["dispatcher"]
            after = (await client.get("/health")).json()["dispatcher"]
        return [during, after]

    assert run_async(body()) == ["running", "off"]


def test_the_dispatcher_command_names_a_missing_setting(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert dispatcher_module.main(environ={}) == 1

    err = capsys.readouterr().err
    assert "CHECKPOINT_POSTGRES_URL" in err and len(err.strip().splitlines()) == 1


# --- runtime and transport ---


class _Store:
    def __init__(self) -> None:
        self.saved: list[str] = []

    async def save(self, report: Any, outcome: Any = None) -> SaveResult:
        self.saved.append(report.case_id)
        return SaveResult.SAVED

    async def save_staged_actions(self, case_id: str, actions: Any) -> None:
        return None


class _Factory:
    """The real CAQH adapter and a fake NPPES; counts how often it is asked."""

    def __init__(self) -> None:
        self.built = 0

    def __call__(self, enabled: Any, seed_dir: Path, nppes: Any, web: Any = None) -> Any:
        self.built += 1
        adapters = build_adapters(enabled - {SourceId.NPPES}, seed_dir, nppes, web)
        return {**adapters, SourceId.NPPES: FakeAdapter(SourceId.NPPES)}


def _runtime_env() -> dict[str, str]:
    return {
        "PANDA_REPRESENTATION": "HPHC",
        "PANDA_ENABLED_SOURCES": "caqh,nppes",
        "LANGSMITH_TRACING": "false",
    }


def _open_runtime(seed: Path, saver: Any, store: _Store, factory: _Factory) -> Any:
    return open_runtime(
        _runtime_env(),
        open_saver=lambda: nullcontext(saver),
        open_store=lambda: nullcontext(store),
        seed_dir=seed,
        trust_path=seed / TRUST_FILE,
        supplement_path=SUPPLEMENT_PATH,
        adapter_factory=factory,
    )


def test_c1_the_runtime_builds_new_adapters_for_every_case(tmp_path: Path) -> None:
    seed, store, factory = _seed(tmp_path), _Store(), _Factory()
    saver = InMemorySaver(serde=make_serializer())

    async def body() -> None:
        async with _open_runtime(seed, saver, store, factory) as runtime:
            assert not await runtime.has_run("case-a")
            for case_id in ("case-a", "case-b"):
                state = await runtime.run(CaseRequest(npi=NPI, case_id=case_id))
                assert state.status in (AgentCaseState.CLOSED, AgentCaseState.HITL_PENDING)
            assert await runtime.has_run("case-a")
            versions = await runtime.current_versions(NPI)
            assert set(versions) == set(VERSIONS)
            assert versions["gold_version"] == state.gold_version

    run_async(body())

    assert factory.built == 2
    assert store.saved == ["case-a", "case-b"]


def test_c1_a_missing_setting_is_raised_before_anything_opens() -> None:
    def never() -> Any:
        raise AssertionError("opened")

    async def body() -> None:
        async with open_runtime({"LANGSMITH_TRACING": "false"}, open_saver=never, open_store=never):
            raise AssertionError("started")

    with pytest.raises(RunConfigError, match="PANDA_REPRESENTATION"):
        run_async(body())


def test_c2_the_transport_asks_the_task_adapter() -> None:
    transport = InProcessTransport({SourceId.CAQH: FakeAdapter(SourceId.CAQH)})

    assert transport.sources == frozenset({SourceId.CAQH})


# --- end to end ---


def _end_to_end(seed: Path, url: str, backend: str) -> dict[str, Any]:
    settings = _opener_settings(seed, url, backend).model_copy(
        update={"supplement_path": SUPPLEMENT_PATH}
    )
    store, factory = _Store(), _Factory()

    @asynccontextmanager
    async def services() -> AsyncGenerator[tuple[Any, Any]]:
        if backend == "memory":
            yield MemoryCaseRegistry(), InMemorySaver(serde=make_serializer())
        else:
            async with open_services(settings) as opened:
                yield opened

    async def body() -> dict[str, Any]:
        async with services() as (registry, saver):
            app = create_app(settings, registry=registry, saver=saver)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://opener", headers={"X-Panda-Key": KEY}
            ) as client:
                opened = await client.post(
                    "/api/v1/cases", json={"request_id": "req-1", "npi": NPI}
                )
                case_id = opened.json()["agent_case_id"]
                async with _open_runtime(seed, saver, store, factory) as runtime:
                    await _pass(_dispatcher(registry, runtime))
                progress = await client.get(f"/api/v1/cases/{case_id}")
        assert store.saved == [case_id]
        return dict(progress.json())

    return run_async(body())


def _check_finished(progress: dict[str, Any]) -> None:
    assert progress["agent_state"] in ("HITL_PENDING", "CLOSED")
    assert (progress["dispatch_state"], progress["attempts"]) == ("DONE", 1)
    assert progress["finished_at"] and progress["failure_reason"] is None


def test_c5_open_dispatch_and_follow_a_case(tmp_path: Path) -> None:
    _check_finished(_end_to_end(_seed(tmp_path), "postgresql://x@localhost/x", "memory"))


@pytest.mark.postgres
@pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set")
def test_c5_the_same_with_postgres(tmp_path: Path) -> None:
    schema = f"t_{uuid4().hex}"
    joiner = "&" if "?" in TEST_PG_URL else "?"
    url = f"{TEST_PG_URL}{joiner}options=-csearch_path%3D{schema}"
    with psycopg.connect(TEST_PG_URL, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"'.encode())
        try:
            _check_finished(_end_to_end(_seed(tmp_path), url, "postgres"))
        finally:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE'.encode())
