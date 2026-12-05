"""Save one live Firecrawl scrape or search reply to a file (spec 06-web C7, D5).

Run by hand, never in tests:

    uv run --env-file .env python -m agent_plane.evs.adapters.record_web \
        (--url <page> | --query "<words>") --out <file.json>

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
    FIRECRAWL_SEARCH_URL,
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
    """Scrape a URL or run a search and write the reply. Returns 0, or 1 with one error line."""
    parser = argparse.ArgumentParser(description="Record one Firecrawl reply.")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--url")
    what.add_argument("--query")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    key = environ.get("FIRECRAWL_API_KEY", "")
    if not key:
        print("error: set FIRECRAWL_API_KEY", file=sys.stderr)
        return 1

    async def record() -> dict[str, object]:
        options = {"formats": ["markdown"], "onlyMainContent": True}
        if args.url:
            endpoint, body = FIRECRAWL_SCRAPE_URL, {"url": args.url, **options}
        else:
            endpoint = FIRECRAWL_SEARCH_URL
            body = {"query": args.query, "limit": 5, "scrapeOptions": options}
        async with client or httpx.AsyncClient() as http:
            return await firecrawl_post(http, endpoint, SecretStr(key), body)

    try:
        reply = run_async(record())
    except FirecrawlError as error:
        print(f"error: firecrawl: {error}", file=sys.stderr)
        return 1
    args.out.write_text(json.dumps(reply, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved {args.out}. Replace every real value by hand before using it as a fixture.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
