"""Reads the filled-in checking sheet (spec 08-eval Part A, A4).

Errors name the spreadsheet row, never a value or an NPI. Run it while you
check, to find typing mistakes early:

    uv run python -m agent_plane.eval.labels
"""

import argparse
import csv
import json
import sys
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

from pydantic import BaseModel, ConfigDict

from agent_plane.eval.label_sheet import COLUMNS, LABELS_FILE
from agent_plane.eval.pick_providers import EVAL_DIR
from common.field_catalog import first_build_fields, get_field
from common.finding_key import FindingKey

__all__ = ["Label", "LabelError", "LoadedLabels", "Truth", "load_labels", "main"]

_FIELDS = frozenset(spec.name for spec in first_build_fields())
# Their comparators read a JSON object of the Gold columns, so right_value must be one.
_OBJECT_FIELDS = frozenset({"provider_name", "practice_address"})
_FIRST_DATA_ROW = 2  # row 1 is the header


class LabelError(ValueError):
    """The sheet can't be read as it is."""


class Truth(StrEnum):
    """Is Gold's value right in the real world today? (D3)"""

    RIGHT = "RIGHT"
    WRONG = "WRONG"
    UNKNOWN = "UNKNOWN"


class Label(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    truth: Truth
    right_value: str | None = None


class LoadedLabels(NamedTuple):
    labels: dict[str, dict[str, Label]]
    """eval id -> finding key -> label."""
    not_checked: int
    """Rows whose truth is still empty."""


def load_labels(path: Path) -> LoadedLabels:
    """Every filled-in row of the sheet."""
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not set(COLUMNS) <= set(reader.fieldnames or ()):
                raise LabelError(
                    f"{path.name}: the columns are not the sheet's; save it as comma-separated CSV"
                )
            rows = list(reader)
    except UnicodeDecodeError:
        raise LabelError(f"{path.name}: save it as 'CSV UTF-8' in your spreadsheet") from None
    except FileNotFoundError:
        raise LabelError(f"{path.name} not found: run label_sheet first") from None
    labels: dict[str, dict[str, Label]] = {}
    not_checked = 0
    seen: set[tuple[str, str]] = set()
    for number, row in enumerate(rows, start=_FIRST_DATA_ROW):
        key = _key(row["finding_key"], number, path)
        identity = (row["eval_id"], key.to_str())
        if identity in seen:
            raise LabelError(f"{path.name} row {number}: repeated finding")
        seen.add(identity)
        if not (row["truth"] or "").strip():
            not_checked += 1
            continue
        labels.setdefault(row["eval_id"], {})[key.to_str()] = _label(row, key, number, path)
    return LoadedLabels(labels, not_checked)


def _key(text: str, number: int, path: Path) -> FindingKey:
    try:
        key = FindingKey.from_str(text or "")
    except ValueError:
        key = None
    if key is None or key.field_name not in _FIELDS:
        raise LabelError(f"{path.name} row {number}: unknown finding key")
    return key


def _label(row: dict[str, str], key: FindingKey, number: int, path: Path) -> Label:
    where = f"{path.name} row {number}"
    try:
        truth = Truth(row["truth"].strip().upper())
    except ValueError:
        raise LabelError(f"{where}: truth must be RIGHT, WRONG or UNKNOWN") from None
    right = (row["right_value"] or "").strip() or None
    if right is not None and truth is not Truth.WRONG:
        raise LabelError(f"{where}: right_value is only for WRONG")
    if right is not None and key.field_name in _OBJECT_FIELDS:
        _check_object(right, key.field_name, where)
    return Label(truth=truth, right_value=right)


def _check_object(text: str, field: str, where: str) -> None:
    columns = set(get_field(field).gold_columns)
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        value = None
    if not isinstance(value, dict) or set(value) != columns:
        raise LabelError(f"{where}: write right_value like gold_value (copy it and edit)")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the filled-in sheet.")
    parser.add_argument("--out", type=Path, default=EVAL_DIR)
    args = parser.parse_args(argv)
    try:
        loaded = load_labels(args.out / LABELS_FILE)
    except LabelError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    answers = [label.truth for found in loaded.labels.values() for label in found.values()]
    print(f"checked: {len(answers)}")
    for truth in Truth:
        print(f"  {truth.value}: {answers.count(truth)}")
    print(f"not checked yet: {loaded.not_checked}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
