"""Hands opened cases to the graph (spec 07-infra Part C).

The dispatcher claims due cases under a lease, runs them, renews the lease
while they run, and records DONE, a later retry or EXHAUSTED. A case that stops
midway resumes from its checkpoint. Failure reasons hold an error type and a
fixed sentence, never the error message (D7); logs show the case id and type.

    uv run python -m agent_plane.case_opener.dispatcher   # on its own
"""

import asyncio
import logging
import os
import socket
import sys
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, Self

import psycopg
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from agent_plane.evs.adapters.web_common import WebConfigError
from agent_plane.evs.llm_extract import ExtractConfigError
from agent_plane.graph.checkpointer import CheckpointConfigError
from agent_plane.graph.eva.eva_planner import PlannerConfigError, RuleVersionMismatch
from agent_plane.graph.eva.evidence_agent import CollectConfigError
from agent_plane.graph.run_case_graph import CaseRequest, PinnedVersionChanged, RunConfigError
from agent_plane.graph.runtime import open_runtime
from agent_plane.graph.tracing import TraceConfigError
from common.aio import run_async
from common.states import AgentCaseState
from data_plane.stores.case_registry import AgentCaseRow, CaseRegistry, open_case_registry
from data_plane.stores.directory_store import ProviderNotInDirectory
from data_plane.stores.report_store import ReportStoreConfigError

__all__ = [
    "CaseRuntime",
    "Dispatcher",
    "DispatcherConfigError",
    "DispatcherHost",
    "DispatcherSettings",
    "dispatcher_owner",
    "main",
]

logger = logging.getLogger(__name__)

POLL_SECONDS = 2.0
GRACE_SECONDS = 30.0
RESTART_SECONDS = 10.0
_RETRY_DELAYS = (10.0, 60.0)  # after the 1st attempt, then after every later one
_VERSIONS_CHANGED = "versions changed since the case was opened"
_FINISHED = (AgentCaseState.CLOSED, AgentCaseState.HITL_PENDING)
_PERMANENT = (ProviderNotInDirectory, PinnedVersionChanged, RuleVersionMismatch)
_CONFIG_ERRORS = (
    CheckpointConfigError,
    CollectConfigError,
    ExtractConfigError,
    PlannerConfigError,
    ReportStoreConfigError,
    RunConfigError,
    TraceConfigError,
    WebConfigError,
)


class DispatcherConfigError(ValueError):
    """A PANDA_DISPATCH* setting is wrong."""


class DispatcherSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True
    concurrency: int = Field(default=2, ge=1)
    max_attempts: int = Field(default=3, ge=1)
    lease_seconds: float = Field(default=120, gt=0)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Read the PANDA_DISPATCH* settings; unset or empty means the default."""
        enabled = environ.get("PANDA_DISPATCHER_ENABLED", "") or "true"
        if enabled not in ("true", "false"):
            raise DispatcherConfigError("PANDA_DISPATCHER_ENABLED must be true or false")
        values: dict[str, Any] = {"enabled": enabled == "true"}
        for field, name in (
            ("concurrency", "PANDA_DISPATCH_CONCURRENCY"),
            ("max_attempts", "PANDA_DISPATCH_MAX_ATTEMPTS"),
            ("lease_seconds", "PANDA_DISPATCH_LEASE_SECONDS"),
        ):
            raw = environ.get(name, "").strip()
            if not raw:
                continue
            if not raw.isdigit() or int(raw) < 1:
                raise DispatcherConfigError(f"{name} must be a whole number of 1 or more")
            values[field] = int(raw)
        return cls(**values)


class _Finished(Protocol):
    @property
    def status(self) -> AgentCaseState: ...


class CaseRuntime(Protocol):
    """What the dispatcher needs from `graph.runtime.Runtime`."""

    async def run(self, request: CaseRequest) -> _Finished: ...

    async def has_run(self, case_id: str) -> bool: ...

    async def current_versions(self, npi: str) -> dict[str, str]: ...


def dispatcher_owner() -> str:
    """Host name and process id: who holds a lease."""
    return f"{socket.gethostname()}:{os.getpid()}"


class Dispatcher:
    def __init__(
        self,
        registry: CaseRegistry,
        runtime: CaseRuntime,
        settings: DispatcherSettings,
        owner: str,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        poll_seconds: float = POLL_SECONDS,
        grace_seconds: float = GRACE_SECONDS,
    ) -> None:
        self._registry = registry
        self._runtime = runtime
        self._settings = settings
        self._owner = owner
        self._now = now
        self._poll = poll_seconds
        self._grace = grace_seconds
        self._running: set[asyncio.Task[None]] = set()

    async def run_forever(self, stop: asyncio.Event) -> None:
        """Claim and run cases until `stop` is set, then wind down."""
        try:
            while not stop.is_set():
                try:
                    await self.pass_once()
                except Exception as error:  # noqa: BLE001 - the loop must survive a database blip
                    logger.warning("dispatcher: could not claim (%s)", type(error).__name__)
                try:
                    await asyncio.wait_for(stop.wait(), self._poll)
                except TimeoutError:
                    pass
        finally:
            await self.stop()

    async def pass_once(self) -> int:
        """Claim as many cases as there is room for and start them."""
        free = self._settings.concurrency - len(self._running)
        if free <= 0:
            return 0
        rows = await self._registry.claim(self._owner, free, self._settings.lease_seconds)
        for row in rows:
            task = asyncio.create_task(self._handle(row))
            self._running.add(task)
            task.add_done_callback(self._running.discard)
        return len(rows)

    async def drain(self) -> None:
        """Wait for the running cases."""
        if self._running:
            await asyncio.gather(*self._running, return_exceptions=True)

    async def stop(self) -> None:
        """Give running cases the grace time. Their leases then run out by themselves."""
        if not self._running:
            return
        _done, late = await asyncio.wait(self._running, timeout=self._grace)
        for task in late:
            task.cancel()
        await asyncio.gather(*late, return_exceptions=True)

    async def _handle(self, row: AgentCaseRow) -> None:
        try:
            await self._attempt(row)
        except Exception as error:  # noqa: BLE001 - the lease runs out and the case comes back
            logger.error(
                "case %s: could not record the result (%s)", row.case_id, type(error).__name__
            )

    async def _attempt(self, row: AgentCaseRow) -> None:
        if row.attempts > self._settings.max_attempts:
            # Claimed again and again without a result: it kills its worker.
            await self._exhaust(row, "TooManyAttempts: out of retries")
            return
        work = asyncio.create_task(self._run(row))
        lost = asyncio.Event()
        keeper = asyncio.create_task(self._keep_lease(row, work, lost))
        try:
            state = await work
        except asyncio.CancelledError:
            if not lost.is_set():
                raise  # we are shutting down
            logger.warning("case %s: lease lost, run cancelled", row.case_id)
        except _PERMANENT as error:
            await self._exhaust(row, f"{type(error).__name__}: cannot succeed on retry")
        except Exception as error:  # noqa: BLE001 - anything else may work next time
            await self._failed(row, type(error).__name__)
        else:
            if state is None:
                await self._exhaust(row, _VERSIONS_CHANGED)
            elif state.status in _FINISHED:
                await self._check(row, self._registry.finish(row.case_id, self._owner, self._now()))
            else:
                await self._failed(row, "UnfinishedRun")
        finally:
            keeper.cancel()

    async def _run(self, row: AgentCaseRow) -> _Finished | None:
        """Run the case; None if its versions changed before its first run (D5)."""
        if not await self._runtime.has_run(row.case_id):
            current = await self._runtime.current_versions(row.npi)
            if any(getattr(row, name) != value for name, value in current.items()):
                return None
        return await self._runtime.run(CaseRequest(case_id=row.case_id, npi=row.npi))

    async def _keep_lease(
        self, row: AgentCaseRow, work: "asyncio.Task[Any]", lost: asyncio.Event
    ) -> None:
        seconds = self._settings.lease_seconds
        while True:
            await asyncio.sleep(seconds / 3)
            try:
                renewed = await self._registry.renew(row.case_id, self._owner, seconds)
            except Exception as error:  # noqa: BLE001 - try again at the next tick
                logger.warning("case %s: renew failed (%s)", row.case_id, type(error).__name__)
                continue
            if not renewed:  # another worker has it: stop writing its checkpoint
                lost.set()
                work.cancel()
                return

    async def _failed(self, row: AgentCaseRow, error_type: str) -> None:
        logger.warning("case %s: attempt %s failed (%s)", row.case_id, row.attempts, error_type)
        if row.attempts >= self._settings.max_attempts:
            await self._exhaust(row, f"{error_type}: out of retries")
            return
        delay = _RETRY_DELAYS[min(row.attempts, len(_RETRY_DELAYS)) - 1]
        again = self._now() + timedelta(seconds=delay)
        reason = f"{error_type}: will retry"
        await self._check(row, self._registry.retry_later(row.case_id, self._owner, again, reason))

    async def _exhaust(self, row: AgentCaseRow, reason: str) -> None:
        logger.warning("case %s: exhausted (%s)", row.case_id, reason)
        await self._check(row, self._registry.exhaust(row.case_id, self._owner, reason))

    async def _check(self, row: AgentCaseRow, write: Awaitable[bool]) -> None:
        if not await write:
            logger.warning("case %s: lease lost, result not recorded", row.case_id)


class DispatcherHost:
    """Starts and stops a dispatcher inside another program, and says how it is."""

    def __init__(
        self,
        registry: CaseRegistry,
        open_case_runtime: Callable[[], AbstractAsyncContextManager[CaseRuntime]],
        settings: DispatcherSettings,
        owner: str,
        *,
        poll_seconds: float = POLL_SECONDS,
        restart_seconds: float = RESTART_SECONDS,
    ) -> None:
        self._registry = registry
        self._open_runtime = open_case_runtime
        self._settings = settings
        self._owner = owner
        self._poll = poll_seconds
        self._restart = restart_seconds
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.state = "off"
        """'off', 'running', 'not configured: <why>' or 'not running: <error type>'."""

    async def start(self) -> None:
        if self._settings.enabled and self._task is None:
            self._stop = asyncio.Event()
            self._task = asyncio.create_task(self._serve())

    async def stop(self) -> None:
        if self._task is not None:
            self._stop.set()
            await self._task
            self._task = None
        self.state = "off"

    async def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                async with self._open_runtime() as runtime:
                    self.state = "running"
                    dispatcher = Dispatcher(
                        self._registry,
                        runtime,
                        self._settings,
                        self._owner,
                        poll_seconds=self._poll,
                    )
                    await dispatcher.run_forever(self._stop)
            except _CONFIG_ERRORS as error:  # cases stay PENDING (D6)
                self.state = f"not configured: {error}"
                logger.warning("dispatcher %s", self.state)
                return
            except Exception as error:  # noqa: BLE001 - e.g. the report database is down
                self.state = f"not running: {type(error).__name__}"
                logger.warning("dispatcher %s", self.state)
                try:
                    await asyncio.wait_for(self._stop.wait(), self._restart)
                except TimeoutError:
                    pass


async def _serve_alone(url: SecretStr, environ: Mapping[str, str]) -> None:
    settings = DispatcherSettings.from_env(environ)
    async with open_case_registry(url) as registry, open_runtime(environ) as runtime:
        dispatcher = Dispatcher(registry, runtime, settings, dispatcher_owner())
        await dispatcher.run_forever(asyncio.Event())


def main(*, environ: Mapping[str, str] = os.environ) -> int:
    """Run the dispatcher until stopped. Returns 1 with one error line if it can't start."""
    url = environ.get("CHECKPOINT_POSTGRES_URL", "")
    if not url:
        print("error: set CHECKPOINT_POSTGRES_URL", file=sys.stderr)
        return 1
    try:
        run_async(_serve_alone(SecretStr(url), environ))
    except (DispatcherConfigError, *_CONFIG_ERRORS) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except (psycopg.Error, OSError, TimeoutError) as error:
        print(f"error: cannot use the database: {type(error).__name__}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its lines show URLs with NPIs
    raise SystemExit(main())
