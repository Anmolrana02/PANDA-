"""The demo pass: the first eval providers through the running case opener (spec 08-eval D2).

    docker compose up -d postgres
    uv run --env-file .env python -m agent_plane.case_opener      # first terminal
    uv run --env-file .env python -m agent_plane.eval.demo_run    # second terminal

It opens real cases, which save reports in the local database, and uses the
sources the opener is configured with. It prints eval ids, case ids, routes and
numbers: never an NPI.
"""

import argparse
import asyncio
import os
import secrets
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

import httpx
import psycopg
from pydantic import BaseModel, ConfigDict

from agent_plane.eval.pick_providers import EVAL_DIR, EVAL_SET_FILE, Pick, read_eval_set
from common.aio import run_async
from common.states import AgentCaseState, DispatchState
from data_plane.stores.report_store import (
    CaseOutcome,
    ReportStoreConfigError,
    ReportStoreSettings,
    open_report_store,
)

__all__ = ["DemoError", "DemoLine", "check_opener", "demo", "main", "table"]

DEFAULT_URL = "http://127.0.0.1:8100"
_CASES = "/api/v1/cases"
_ENDED = (DispatchState.DONE.value, DispatchState.EXHAUSTED.value)


class DemoError(Exception):
    """The demo can't run; the message never holds provider data."""


class OutcomeReader(Protocol):
    async def get_outcome(self, case_id: str) -> CaseOutcome | None: ...

    async def get_staged_actions(self, case_id: str) -> tuple[dict[str, Any], ...]: ...


class DemoLine(BaseModel):
    """One provider's case. `failure` is None when it finished with a result."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    eval_id: str
    case_id: str | None = None
    state: AgentCaseState | None = None
    route: str | None = None
    score: float | None = None
    coverage: float | None = None
    actions: int | None = None
    failure: str | None = None


async def check_opener(client: httpx.AsyncClient, *, wait_seconds: float = 10.0) -> None:
    """The opener answers and its dispatcher is running (it takes a moment to start)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait_seconds
    while True:
        try:
            health = await client.get("/health")
        except httpx.HTTPError:
            raise DemoError(f"no case opener at {client.base_url}: start it first") from None
        if health.status_code != 200:
            raise DemoError(f"the case opener answered {health.status_code}: is Postgres up?")
        state = str(health.json().get("dispatcher"))
        if state == "running":
            return
        if loop.time() >= deadline:
            raise DemoError(f"the opener's dispatcher is {state}, so no case would run")
        await asyncio.sleep(0.2)


async def demo(
    client: httpx.AsyncClient,
    store: OutcomeReader,
    picks: Sequence[Pick],
    *,
    run_id: str,
    poll_seconds: float = 1.0,
    timeout_seconds: float = 300.0,
) -> list[DemoLine]:
    """Open one case per provider, wait for each and read what was saved."""
    opened = [await _open(client, pick, run_id) for pick in picks]
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    return [
        line if line.case_id is None else await _finish(client, store, line, deadline, poll_seconds)
        for line in opened
    ]


async def _open(client: httpx.AsyncClient, pick: Pick, run_id: str) -> DemoLine:
    body = {"request_id": f"demo-{run_id}-{pick.eval_id}", "npi": pick.npi}
    response = await client.post(_CASES, json=body)
    if response.status_code not in (200, 201):
        # The code only: it says why without repeating anything sent.
        code = response.json().get("code", response.status_code)
        return DemoLine(eval_id=pick.eval_id, failure=f"refused: {code}")
    return DemoLine(eval_id=pick.eval_id, case_id=response.json()["agent_case_id"])


async def _finish(
    client: httpx.AsyncClient,
    store: OutcomeReader,
    line: DemoLine,
    deadline: float,
    poll_seconds: float,
) -> DemoLine:
    case_id = line.case_id or ""
    while True:
        progress = (await client.get(f"{_CASES}/{case_id}")).json()
        dispatch = progress.get("dispatch_state")
        if dispatch in _ENDED or asyncio.get_running_loop().time() >= deadline:
            break
        await asyncio.sleep(poll_seconds)
    state = progress.get("agent_state")
    if dispatch == DispatchState.EXHAUSTED.value:
        reason = progress.get("failure_reason") or "no reason given"
        return line.model_copy(update={"failure": f"failed: {reason}"})
    if dispatch != DispatchState.DONE.value:
        return line.model_copy(update={"failure": f"not finished: dispatch {dispatch}"})
    outcome = await store.get_outcome(case_id)
    if outcome is None:
        return line.model_copy(update={"failure": "finished, but no saved report was found"})
    return line.model_copy(
        update={
            "state": AgentCaseState(state),
            "route": outcome.route,
            "score": outcome.case_score,
            "coverage": outcome.coverage,
            "actions": len(await store.get_staged_actions(case_id)),
        }
    )


def table(lines: Sequence[DemoLine]) -> str:
    rows = [("provider", "case", "state", "route", "score", "coverage", "actions")]
    for line in lines:
        if line.failure is not None:
            rows.append((line.eval_id, line.case_id or "-", line.failure, "", "", "", ""))
            continue
        rows.append(
            (
                line.eval_id,
                line.case_id or "-",
                str(line.state.value if line.state else "-"),
                line.route or "-",
                "n/a" if line.score is None else f"{line.score:.2f}",
                "n/a" if line.coverage is None else f"{line.coverage:.2f}",
                str(line.actions),
            )
        )
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in rows
    )


async def _run(
    url: str,
    key: str,
    settings: ReportStoreSettings,
    picks: Sequence[Pick],
    timeout: float,
) -> list[DemoLine]:
    headers = {"X-Panda-Key": key}
    async with httpx.AsyncClient(base_url=url, headers=headers, timeout=30) as client:
        await check_opener(client)
        async with open_report_store(settings) as store:
            return await demo(
                client, store, picks, run_id=secrets.token_hex(3), timeout_seconds=timeout
            )


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] = os.environ) -> int:
    parser = argparse.ArgumentParser(description="Run the demo pass.")
    parser.add_argument("--count", type=int, default=5)
    parser.add_argument("--url", default=DEFAULT_URL, help="the running case opener")
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds for all cases")
    parser.add_argument("--out", type=Path, default=EVAL_DIR, help="the eval folder")
    args = parser.parse_args(argv)
    try:
        key = environ.get("CASE_OPENER_API_KEY", "")
        if not key:
            raise DemoError("set CASE_OPENER_API_KEY to the opener's key")
        settings = ReportStoreSettings.from_env(environ)
        picks = read_eval_set(args.out / EVAL_SET_FILE)
        if not 1 <= args.count <= len(picks):
            raise DemoError(f"--count {args.count}: the eval set has {len(picks)} providers")
        lines = run_async(_run(args.url, key, settings, picks[: args.count], args.timeout))
    except (DemoError, ReportStoreConfigError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except (httpx.HTTPError, psycopg.Error, OSError, TimeoutError, ValueError) as error:
        print(f"error: {type(error).__name__}", file=sys.stderr)
        return 1
    print(table(lines))
    return 0 if all(line.failure is None for line in lines) else 1


if __name__ == "__main__":
    raise SystemExit(main())
