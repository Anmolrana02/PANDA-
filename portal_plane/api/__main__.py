"""Start the portal API (spec 09 P1-9).

    uv run --env-file .env python -m portal_plane.api [--host 127.0.0.1] [--port 8000]

uvicorn runs inside `run_async`, because psycopg refuses Windows' default event
loop. It listens on this machine only unless `--host` says otherwise.
"""

import argparse
import logging
import os
import sys
from collections.abc import Mapping, Sequence

import uvicorn

from common.aio import run_async
from portal_plane.api.main import create_app
from portal_plane.api.settings import PortalConfigError, PortalSettings

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000  # the case opener uses 8100


async def _serve(settings: PortalSettings, host: str, port: int) -> None:
    app = create_app(settings)
    await uvicorn.Server(uvicorn.Config(app, host=host, port=port)).serve()


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] = os.environ) -> int:
    """Serve until stopped. Returns 1 with one error line when the settings are wrong."""
    parser = argparse.ArgumentParser(description="Run the portal API.")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its lines show URLs with NPIs
    try:
        settings = PortalSettings.from_env(environ)
        run_async(_serve(settings, args.host, args.port))
    except PortalConfigError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
