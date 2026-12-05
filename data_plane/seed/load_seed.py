"""Read the seed CSVs (Gold, CAQH, trust matrix) and our trust supplement into plain Python rows.

Specs: docs/specs/00-seed_loader.md and docs/specs/00b-trust-supplement-loader.md.
Read-only: this module never writes a file and never loads anything into a store.

File format (all client seed CSVs):
- a UTF-8 BOM at the start, CRLF line endings;
- every line is one normal CSV row stored as a single quoted cell, with its
  inner quotes doubled, so it has to be decoded twice;
- missing values are the text "null" or an empty cell;
- location fields hold a JSON list in one cell, one item per location;
- some trust-matrix cells hold a JSON object.

Our supplement (data_plane/policy/trust_supplement.csv) is a normal CSV with no
extra quotes and the same columns as the client's trust matrix.
"""

import csv
import io
import json
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

SEED_DIR = Path(__file__).parent
POLICY_DIR = SEED_DIR.parent / "policy"

GOLD_FILE = "gold_.csv"
CAQH_FILE = "caqh_.csv"
TRUST_FILE = "trust.csv"
SUPPLEMENT_FILE = "trust_supplement.csv"

TRUST_PATH = SEED_DIR / TRUST_FILE
SUPPLEMENT_PATH = POLICY_DIR / SUPPLEMENT_FILE

TEAM_RULE_NOTE = "PANDA team rule"
"""Every supplement row's rule_notes must start with this, so a client row never sneaks in."""

Row = dict[str, Any]

_FIRST_DATA_LINE = 2  # line 1 is the header

# A bare number between list delimiters, e.g. the 04101 in [04101,04102].
_BARE_NUMBER = re.compile(r"(?<=[\[,])\s*(-?[0-9][0-9.eE+-]*)\s*(?=[,\]])")


def seed_dir_from_env(environ: Mapping[str, str] = os.environ) -> Path:
    """PANDA_SEED_DIR, the folder with the client CSVs; empty means this folder."""
    folder = environ.get("PANDA_SEED_DIR", "")
    return Path(folder) if folder else SEED_DIR


def load_gold(seed_dir: Path = SEED_DIR) -> list[Row]:
    """Load the published (Gold) directory record: one row per provider."""
    return load_csv(seed_dir / GOLD_FILE)


def load_caqh(seed_dir: Path = SEED_DIR) -> list[Row]:
    """Load the CAQH extract: one row per provider that has a CAQH record."""
    return load_csv(seed_dir / CAQH_FILE)


def load_trust_matrix(seed_dir: Path = SEED_DIR) -> list[Row]:
    """Load the trust matrix: one row per (field, source) rule."""
    return load_csv(seed_dir / TRUST_FILE)


def load_trust_supplement(path: Path = SUPPLEMENT_PATH) -> list[Row]:
    """Load our own trust rules: same row shape as load_trust_matrix(), checked."""
    rows = load_csv(path)
    _single_version(rows, path)
    _active_rows(rows, path)  # checks every is_active value
    for line_no, row in enumerate(rows, start=_FIRST_DATA_LINE):
        notes = row.get("rule_notes")
        if not isinstance(notes, str) or not notes.startswith(TEAM_RULE_NOTE):
            raise ValueError(
                f"{path.name} line {line_no}: rule_notes must start with {TEAM_RULE_NOTE!r}"
            )
    return rows


def load_active_rules(
    trust_path: Path = TRUST_PATH, supplement_path: Path = SUPPLEMENT_PATH
) -> list[Row]:
    """Active rules from both files: client rows first, then the team rows that fill gaps.

    A field with any active client row takes no team rows at all. This also
    covers the same (field, source) being active in both files: the client
    row wins. Each row keeps its own matrix_version.
    """
    client, team = _load_both(trust_path, supplement_path)
    active_client = _active_rows(client, trust_path)
    client_fields = {row["canonical_field_name"] for row in active_client}
    kept_team = [
        row
        for row in _active_rows(team, supplement_path)
        if row["canonical_field_name"] not in client_fields
    ]
    return active_client + kept_team


def rule_versions(
    trust_path: Path = TRUST_PATH, supplement_path: Path = SUPPLEMENT_PATH
) -> dict[str, str]:
    """The two rule versions every case pins: client trust matrix and our supplement."""
    client, team = _load_both(trust_path, supplement_path)
    return {
        "trust_matrix_version": _single_version(client, trust_path),
        "supplement_version": _single_version(team, supplement_path),
    }


def _load_both(trust_path: Path, supplement_path: Path) -> tuple[list[Row], list[Row]]:
    """Load and check both rule files, and check they have the same columns."""
    client = load_csv(trust_path)
    _single_version(client, trust_path)
    _active_rows(client, trust_path)  # checks every is_active value
    team = load_trust_supplement(supplement_path)
    _same_columns(client, team, trust_path, supplement_path)
    return client, team


def _single_version(rows: list[Row], path: Path) -> str:
    """The file's one matrix_version; zero, empty or several is an error."""
    versions = {row.get("matrix_version") for row in rows}
    only = next(iter(versions)) if len(versions) == 1 else None
    if not isinstance(only, str) or not only:
        shown = sorted(str(v) for v in versions)
        raise ValueError(f"{path.name}: expected exactly one matrix_version, got {shown}")
    return only


def _active_rows(rows: list[Row], path: Path) -> list[Row]:
    """Rows whose is_active is "true". Only "true"/"false" are allowed (any case, spaces ignored)."""
    active: list[Row] = []
    for line_no, row in enumerate(rows, start=_FIRST_DATA_LINE):
        value = row.get("is_active")
        raw = "" if value is None else str(value)
        flag = raw.strip().lower()
        if flag not in ("true", "false"):
            raise ValueError(
                f"{path.name} line {line_no}: is_active must be 'true' or 'false', got {raw!r}"
            )
        if flag == "true":
            active.append(row)
    return active


def _same_columns(client: list[Row], team: list[Row], client_path: Path, team_path: Path) -> None:
    """Both rule files must have exactly the same column names."""
    client_cols, team_cols = set(client[0]), set(team[0])
    if client_cols != team_cols:
        missing = sorted(client_cols - team_cols)
        extra = sorted(team_cols - client_cols)
        raise ValueError(
            f"{team_path.name} columns differ from {client_path.name}: "
            f"missing {missing}, extra {extra}"
        )


def load_csv(path: Path) -> list[Row]:
    """Load one seed CSV (wrapped or plain) into rows keyed by the real column names."""
    if not path.is_file():
        raise FileNotFoundError(f"Seed file not found: {path}")
    reader = csv.reader(_csv_lines(path))
    header = next(reader, None)
    if header is None:
        raise ValueError(f"{path.name}: file is empty, expected a header line")
    rows: list[Row] = []
    for line_no, cells in enumerate(reader, start=2):
        if len(cells) != len(header):
            raise ValueError(
                f"{path.name} line {line_no}: expected {len(header)} columns, got {len(cells)}"
            )
        rows.append({name: _parse_cell(cell) for name, cell in zip(header, cells, strict=True)})
    return rows


def _csv_lines(path: Path) -> Iterable[str]:
    """The CSV text to parse: unwrapped lines for a wrapped file, the file as-is otherwise.

    A file is wrapped when its header line reads as one single cell (the client
    files). A plain file (our supplement) has several cells on that line.
    """
    with path.open(encoding="utf-8-sig", newline="") as handle:
        text = handle.read()
    header = next(csv.reader(io.StringIO(text)), None)
    if header is not None and len(header) == 1:
        return _unwrap_lines(path)
    return io.StringIO(text)


def _unwrap_lines(path: Path) -> list[str]:
    """Remove the outer quotes around every line and return the inner CSV lines."""
    lines: list[str] = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for line_no, outer in enumerate(csv.reader(handle), start=1):
            if not outer:
                continue
            if len(outer) != 1:
                raise ValueError(
                    f"{path.name} line {line_no}: expected one wrapped cell, got {len(outer)}"
                )
            lines.append(outer[0])
    return lines


def _parse_cell(value: str) -> Any:
    """Turn one raw cell into None, a list, a dict, or the original text."""
    if value in ("", "null"):
        return None
    stripped = value.strip()
    if stripped.startswith("[") and stripped.endswith("]"):
        return _parse_list(stripped, original=value)
    if stripped.startswith("{") and stripped.endswith("}"):
        return _parse_object(stripped, original=value)
    return value


def _parse_list(text: str, original: str) -> Any:
    """Parse a JSON list, keeping every item as text exactly as written."""
    for candidate in (text, _BARE_NUMBER.sub(r'"\1"', text)):
        try:
            parsed = json.loads(candidate, parse_int=str, parse_float=str, parse_constant=str)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, list):
            return [_as_text(item) for item in parsed]
    return original


def _parse_object(text: str, original: str) -> Any:
    """Parse a JSON object with plain JSON types; leave the text if it is not one."""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return original
    return parsed if isinstance(parsed, dict) else original


def _as_text(item: Any) -> Any:
    """Keep a list item as text: None stays None, booleans become "true"/"false"."""
    if item is None or isinstance(item, (str, dict)):
        return item
    if isinstance(item, bool):
        return "true" if item else "false"
    if isinstance(item, list):
        return [_as_text(inner) for inner in item]
    return str(item)
