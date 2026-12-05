"""The sheet a person fills in: is Gold right today? (spec 08-eval Part A, D2-D4).

13 rows per provider of the eval set. It shows Gold and helper links, never the
agent's answer. Rows already in the file are never touched; new providers are
appended. The file holds NPIs and names and stays on this machine.

    uv run python -m agent_plane.eval.label_sheet
"""

import argparse
import csv
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from urllib.parse import quote_plus

from agent_plane.eval.pick_providers import EVAL_DIR, EVAL_SET_FILE, Pick, read_eval_set
from agent_plane.graph.skeleton_steps import gold_value, location_context, office_values
from common.field_catalog import FieldLevel, first_build_fields
from common.finding_key import FindingKey
from data_plane.seed.load_seed import seed_dir_from_env
from data_plane.stores.directory_store import GoldRecord, ProviderNotInDirectory, get_gold_record

__all__ = ["COLUMNS", "LABELS_FILE", "main", "sheet_rows"]

LABELS_FILE = "labels.csv"
COLUMNS = (
    "eval_id",
    "npi",
    "finding_key",
    "field",
    "office",
    "gold_value",
    "truth",
    "right_value",
    "evidence_url",
    "note",
    "checked_on",
    "nppes_link",
    "website_link",
    "search_link",
)
_NPPES_PAGE = "https://npiregistry.cms.hhs.gov/provider-view/"
_SEARCH_PAGE = "https://www.google.com/search?q="


def sheet_rows(eval_id: str, gold: GoldRecord, representation: str) -> list[dict[str, str]]:
    """One row per finding to check; location fields on the first Gold office only (D2)."""
    office = office_values(gold, 0)
    context = location_context(office)
    links = _links(gold, office)
    rows = []
    for spec in first_build_fields():
        at_office = spec.level is FieldLevel.LOCATION
        if at_office:
            key = FindingKey.for_location(spec.name, representation, gold.location_ids[0])
        else:
            key = FindingKey.for_provider(spec.name, representation)
        values = office if at_office else gold.values
        if spec.name == "practice_locations":
            value: str | None = context.display_address  # "does this office exist for them?"
        else:
            value = gold_value(spec.gold_columns, values)
        rows.append(
            {
                **dict.fromkeys(COLUMNS, ""),
                "eval_id": eval_id,
                "npi": gold.npi,
                "finding_key": key.to_str(),
                "field": spec.name,
                "office": context.display_address if at_office else "",
                "gold_value": value or "",
                **links,
            }
        )
    return rows


def _links(gold: GoldRecord, office: Mapping[str, object]) -> dict[str, str]:
    who = [gold.values.get("first_name"), gold.values.get("last_name")]
    if not any(who):  # an organization
        who = [office.get("org_name") or office.get("location_name")]
    words = " ".join(str(part) for part in (*who, office.get("provider_city")) if part)
    website = str(office.get("web_address") or "")
    if website and "://" not in website:
        website = f"https://{website}"
    return {
        "nppes_link": _NPPES_PAGE + gold.npi,
        "website_link": website,
        "search_link": _SEARCH_PAGE + quote_plus(words),
    }


def _existing(path: Path) -> dict[str, str]:
    """Eval id -> NPI of the providers already in the sheet."""
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
        return {r["eval_id"]: r["npi"] for r in csv.DictReader(handle)}


def _extend(path: Path, picks: Sequence[Pick], seed_dir: Path, representation: str) -> int:
    done = _existing(path)
    changed = [p.eval_id for p in picks if p.eval_id in done and done[p.eval_id] != p.npi]
    if changed:
        raise ValueError(f"{path.name} and {EVAL_SET_FILE} disagree about {changed[0]}")
    rows = [
        row
        for p in picks
        if p.eval_id not in done
        for row in sheet_rows(p.eval_id, get_gold_record(p.npi, seed_dir), representation)
    ]
    if not rows:
        return 0
    new = not path.is_file()
    # The byte order mark makes Excel read a new file as UTF-8.
    with path.open("a", encoding="utf-8-sig" if new else "utf-8", newline="") as handle:
        if not new and not path.read_bytes().endswith(b"\n"):
            handle.write("\r\n")
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        if new:
            writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] = os.environ) -> int:
    parser = argparse.ArgumentParser(description="Make or extend the checking sheet.")
    parser.add_argument("--out", type=Path, default=EVAL_DIR)
    parser.add_argument("--representation", default=environ.get("PANDA_REPRESENTATION", ""))
    args = parser.parse_args(argv)
    path = args.out / LABELS_FILE
    try:
        if not args.representation:
            raise ValueError("set PANDA_REPRESENTATION (the directory view name, e.g. HPHC)")
        picks = read_eval_set(args.out / EVAL_SET_FILE)
        if not picks:
            raise ValueError("no eval set yet: run pick_providers first")
        added = _extend(path, picks, seed_dir_from_env(environ), args.representation)
    except PermissionError:
        print(f"error: close {path.name} (is it open in Excel?)", file=sys.stderr)
        return 1
    except (ValueError, FileNotFoundError, ProviderNotInDirectory) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"{added} rows added to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
