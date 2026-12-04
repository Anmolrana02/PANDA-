"""Start async code in a way that also works on Windows (spec 02c Part A).

Async Postgres (psycopg) refuses Windows' default ProactorEventLoop, so every
place that starts async code calls `run_async` instead of `asyncio.run`.
"""

import asyncio
import sys
from collections.abc import Callable, Coroutine
from typing import Any

__all__ = ["run_async"]


def _loop_factory(platform: str) -> Callable[[], asyncio.AbstractEventLoop] | None:
    """The event loop to use on `platform`: SelectorEventLoop on Windows, else the default."""
    if platform == "win32":
        return asyncio.SelectorEventLoop
    return None


def run_async[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run the coroutine to the end and return its result. Errors reach the caller unchanged."""
    return asyncio.run(coro, loop_factory=_loop_factory(sys.platform))
