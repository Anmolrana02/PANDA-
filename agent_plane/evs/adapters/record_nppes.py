"""Record one live NPPES reply as a test fixture, with private values made up (spec 03 Part C, C7).

Run by hand, never in tests (its live test is skipped by default):

    uv run python -m agent_plane.evs.adapters.record_nppes \
        --npi <real NPI> --as-npi <made-up 10-digit NPI> --out <fixture.json>

Every name, phone and fax number, address line, city and postal code, the NPI
(`number`), and the private ids (endpoint addresses, other identifiers,
license numbers) are replaced with fixed made-up values. Keys, structure,
codes and dates are kept. Before writing, the tool checks that no replaced
value is still anywhere in the output; if one is, nothing is written. It
prints no reply value, and only the last four digits of the NPI.
"""

import argparse
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from agent_plane.evs.adapters.nppes import (
    NPPES_API_VERSION,
    NPPES_DEFAULT_URL,
    NPPES_TIMEOUT_SECONDS,
)

__all__ = ["MadeUpCheckFailed", "check_made_up", "main", "make_up", "record"]

MADE_UP_PHONE = "555-555-0100"
MADE_UP_ADDRESS = {
    "address_1": "1 MADEUP STREET",
    "address_2": "SUITE 0",
    "city": "MADEUPVILLE",
    "postal_code": "000000000",
}
PRIVATE_ID_KEYS = frozenset({"endpoint", "identifier", "license"})
_MIN_CHECKED_LENGTH = 3
_NPI = re.compile(r"^\d{10}$")


class MadeUpCheckFailed(Exception):
    """A replaced value is still somewhere in the output."""


def _is_name_key(key: str) -> bool:
    lowered = key.lower()
    return lowered != "country_name" and (lowered.endswith("name") or "name_" in lowered)


def _made_up_value(key: str, as_npi: str) -> str | None:
    """The made-up value for `key`, or None when the key is kept."""
    lowered = key.lower()
    if lowered == "number":
        return as_npi
    if _is_name_key(key):
        return f"MADEUP {key.upper()}"
    if "telephone" in lowered or "fax" in lowered:
        return MADE_UP_PHONE
    if lowered in MADE_UP_ADDRESS:
        return MADE_UP_ADDRESS[lowered]
    if lowered in PRIVATE_ID_KEYS:
        return f"MADEUP-{key.upper()}"
    return None


def make_up(reply: Any, as_npi: str) -> tuple[Any, frozenset[str]]:
    """A copy of the reply with private values made up, and the original texts replaced."""
    made, replaced, _ = _make_up(reply, as_npi)
    return made, replaced


def _make_up(reply: Any, as_npi: str) -> tuple[Any, frozenset[str], int]:
    """make_up, plus how many values were replaced."""
    replaced: set[str] = set()
    count = 0

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: visit(key, item) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item) for item in value]
        return value

    def visit(key: str, item: Any) -> Any:
        nonlocal count
        if isinstance(item, (dict, list)):
            return walk(item)
        new = _made_up_value(key, as_npi)
        if new is None or item is None or item == "" or isinstance(item, bool):
            return item
        replaced.add(str(item))
        count += 1
        return new

    made = walk(reply)
    return made, frozenset(replaced), count


def check_made_up(text: str, replaced: frozenset[str]) -> None:
    """Raise MadeUpCheckFailed if a replaced value (3+ characters) is still in `text`."""
    lowered = text.lower()
    left = [
        value
        for value in replaced
        if len(value) >= _MIN_CHECKED_LENGTH and value.lower() in lowered
    ]
    if left:
        raise MadeUpCheckFailed(
            f"{len(left)} replaced value(s) still in the output; file not written"
        )


def record(
    npi: str,
    as_npi: str,
    out: Path,
    base_url: str = NPPES_DEFAULT_URL,
    client: httpx.Client | None = None,
) -> str:
    """Fetch one reply, make it up, check it, write it. Returns a summary without reply values."""
    if not _NPI.match(as_npi):
        raise ValueError("--as-npi must be 10 digits")
    owned = client is None
    http = client or httpx.Client(timeout=NPPES_TIMEOUT_SECONDS)
    try:
        response = http.get(base_url, params={"version": NPPES_API_VERSION, "number": npi})
    finally:
        if owned:
            http.close()
    if response.status_code != httpx.codes.OK:
        raise ValueError(f"NPPES replied HTTP {response.status_code}; nothing written")
    reply = response.json()
    made, replaced, count = _make_up(reply, as_npi)
    text = json.dumps(made, indent=2, ensure_ascii=False) + "\n"
    check_made_up(text, replaced)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    results = made.get("result_count") if isinstance(made, dict) else None
    return f"saved {out} (npi ...{npi[-4:]}): result_count {results}, {count} values made up"


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Record one NPPES reply as a made-up fixture.")
    parser.add_argument("--npi", required=True, help="the real NPI to look up")
    parser.add_argument("--as-npi", required=True, help="the made-up 10-digit NPI to write")
    parser.add_argument("--out", required=True, type=Path, help="the fixture file to write")
    parser.add_argument("--base-url", default=NPPES_DEFAULT_URL, help="the NPPES API address")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """The command. Prints one summary line, or one error line and returns 1."""
    args = _parse(argv)
    try:
        print(record(args.npi, args.as_npi, args.out, args.base_url))
    except httpx.HTTPError as exc:  # its text can hold the request URL, with the full NPI
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1
    except (ValueError, MadeUpCheckFailed) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
