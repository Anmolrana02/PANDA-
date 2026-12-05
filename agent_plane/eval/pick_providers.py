"""The fixed list of providers to check by hand (spec 08-eval Part A, D1 and D6).

One ordered list of 20 is worked out from the seed; `--count` says how far into
it to write, so 10 today and 20 later agree. The file holds NPIs and stays on
this machine. Only group counts are printed.

    uv run python -m agent_plane.eval.pick_providers --count 10
"""

import argparse
import csv
import hashlib
import os
import sys
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from data_plane.seed.load_seed import Row, load_caqh, load_gold, seed_dir_from_env

__all__ = ["EVAL_DIR", "EVAL_SET_FILE", "EvalSetError", "Pick", "main", "pick", "read_eval_set"]

EVAL_DIR = Path(__file__).parents[2] / "data_plane" / "eval"
EVAL_SET_FILE = "eval_set.csv"
DEFAULT_SEED = 2026
# Group -> how many of the 20, in the order the list takes from them (D6).
QUOTAS = (("caqh_web", 8), ("caqh_only", 6), ("web_only", 3), ("neither", 2), ("organization", 1))
_MAX_COUNT = sum(quota for _group, quota in QUOTAS)
_MAX_OFFICES = 4
_COLUMNS = ("eval_id", "npi", "group")


class EvalSetError(ValueError):
    """The eval set can't be made or doesn't fit the one on disk."""


class Pick(NamedTuple):
    eval_id: str
    npi: str
    group: str


def _blank(value: object) -> bool:
    return value is None or not str(value).strip()


def _group(row: Row, caqh_npis: Collection[str]) -> str | None:
    """The provider's group, or None when it can't be picked."""
    if len(row["practice_location_id"]) > _MAX_OFFICES or _blank(row["provider_address_line_1"][0]):
        return None
    if str(row["npi_type"]).upper() != "INDIVIDUAL":
        return "organization"
    website = any(not _blank(value) for value in row["web_address"])
    if row["npi"] in caqh_npis:
        return "caqh_web" if website else "caqh_only"
    return "web_only" if website else "neither"


def pick(gold: Sequence[Row], caqh_npis: Collection[str], seed: int) -> list[Pick]:
    """The whole ordered list: one from each group in turn until the quotas are full."""
    groups: dict[str, list[str]] = {group: [] for group, _quota in QUOTAS}
    for row in gold:
        group = _group(row, caqh_npis)
        if group is not None:
            groups[group].append(row["npi"])
    queues = {
        group: sorted(groups[group], key=lambda npi: _order(seed, npi))[:quota]
        for group, quota in QUOTAS
    }
    chosen: list[tuple[str, str]] = []
    while any(queues.values()):
        for group, _quota in QUOTAS:
            if queues[group]:
                chosen.append((queues[group].pop(0), group))
    return [Pick(f"eval-{i:02d}", npi, group) for i, (npi, group) in enumerate(chosen, start=1)]


def _order(seed: int, npi: str) -> str:
    return hashlib.sha256(f"{seed}{npi}".encode()).hexdigest()


def read_eval_set(path: Path) -> list[Pick]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [Pick(r["eval_id"], r["npi"], r["group"]) for r in csv.DictReader(handle)]


def _write(path: Path, full: Sequence[Pick], count: int) -> int:
    """Append what is missing up to `count`. Returns the rows now in the file."""
    existing = read_eval_set(path)
    if existing != list(full[: len(existing)]):
        raise EvalSetError("eval set changed; use the same seed")
    new = full[len(existing) : count]
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        header = not existing
        with path.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            if header:
                writer.writerow(_COLUMNS)
            writer.writerows(new)
    return len(existing) + len(new)


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] = os.environ) -> int:
    parser = argparse.ArgumentParser(description="Pick the providers to check by hand.")
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", type=Path, default=EVAL_DIR)
    args = parser.parse_args(argv)
    try:
        if not 1 <= args.count <= _MAX_COUNT:
            raise EvalSetError(f"--count must be 1 to {_MAX_COUNT}")
        seed_dir = seed_dir_from_env(environ)
        caqh = {str(row["npi"]) for row in load_caqh(seed_dir)}
        full = pick(load_gold(seed_dir), caqh, args.seed)
        if len(full) < args.count:
            raise EvalSetError(f"only {len(full)} providers can be picked")
        rows = _write(args.out / EVAL_SET_FILE, full, args.count)
    except (EvalSetError, FileNotFoundError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"{rows} providers in {args.out / EVAL_SET_FILE}")
    for group, number in sorted(Counter(p.group for p in full[:rows]).items()):
        print(f"  {group}: {number}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
