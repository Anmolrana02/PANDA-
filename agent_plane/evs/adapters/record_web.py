"""Save one live Firecrawl scrape reply to a file (spec 06-web Part C, C7).

Run by hand, never in tests:

    uv run --env-file .env python -m agent_plane.evs.adapters.record_web \
        --url <page> --out <file.json>

The reply is saved exactly as received. Before it becomes a test fixture,
replace every real name, phone, address and other private value by hand.
"""

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import httpx
from pydantic import SecretStr

from agent_plane.evs.adapters.web_common import (
    FIRECRAWL_SCRAPE_URL,
    FirecrawlError,
    firecrawl_post,
)
from common.aio import run_async

__all__ = ["main"]


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] = os.environ,
    client: httpx.AsyncClient | None = None,
) -> int:
    """Scrape one URL and write the reply. Returns 0, or 1 with one error line."""
    parser = argparse.ArgumentParser(description="Record one Firecrawl scrape reply.")
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    key = environ.get("FIRECRAWL_API_KEY", "")
    if not key:
        print("error: set FIRECRAWL_API_KEY", file=sys.stderr)
        return 1

    async def scrape() -> dict[str, object]:
        body = {"url": args.url, "formats": ["markdown"], "onlyMainContent": True}
        async with client or httpx.AsyncClient() as http:
            return await firecrawl_post(http, FIRECRAWL_SCRAPE_URL, SecretStr(key), body)

    try:
        reply = run_async(scrape())
    except FirecrawlError as error:
        print(f"error: firecrawl: {error}", file=sys.stderr)
        return 1
    args.out.write_text(json.dumps(reply, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved {args.out}. Replace every real value by hand before using it as a fixture.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
