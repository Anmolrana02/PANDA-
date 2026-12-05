"""Start the case opener (spec 07-infra Part B).

    uv run python -m agent_plane.case_opener [--host 127.0.0.1] [--port 8100]

uvicorn runs inside `run_async`, because psycopg refuses Windows' default event
loop. It listens on this machine only unless `--host` says otherwise.
"""

import argparse
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from contextlib import nullcontext

import psycopg
import uvicorn

from agent_plane.case_opener.app import (
    CaseOpenerConfigError,
    CaseOpenerSettings,
    create_app,
    open_services,
)
from agent_plane.case_opener.dispatcher import (
    DispatcherConfigError,
    DispatcherHost,
    DispatcherSettings,
    dispatcher_owner,
)
from agent_plane.graph.runtime import open_runtime
from common.aio import run_async

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8100  # the portal API uses 8000


async def _serve(
    settings: CaseOpenerSettings, environ: Mapping[str, str], host: str, port: int
) -> None:
    dispatch = DispatcherSettings.from_env(environ)
    async with open_services(settings) as (registry, saver):
        dispatcher = DispatcherHost(
            registry,
            lambda: open_runtime(environ, open_saver=lambda: nullcontext(saver)),
            dispatch,
            dispatcher_owner(),
        )
        app = create_app(settings, registry=registry, saver=saver, dispatcher=dispatcher)
        await uvicorn.Server(uvicorn.Config(app, host=host, port=port)).serve()


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] = os.environ) -> int:
    """Serve until stopped. Returns 1 with one error line when it cannot start."""
    parser = argparse.ArgumentParser(description="Run the case opener.")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its lines show URLs with NPIs
    try:
        settings = CaseOpenerSettings.from_env(environ)
        run_async(_serve(settings, environ, args.host, args.port))
    except (CaseOpenerConfigError, DispatcherConfigError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except (psycopg.Error, OSError, TimeoutError) as error:  # PoolTimeout is a psycopg error
        print(f"error: cannot use the database: {type(error).__name__}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
