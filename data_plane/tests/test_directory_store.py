"""Tests for reading the Gold record (spec 02d-1 Part A): get_gold_record, GoldRecord."""

import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from data_plane.seed.load_seed import GOLD_FILE, SEED_DIR, load_gold
from data_plane.stores.directory_store import (
    GoldRecord,
    ProviderNotInDirectory,
    get_gold_record,
    gold_fingerprint,
)

GOLD_MINI = Path(__file__).parent / "fixtures" / "gold_mini"
TWO_LOCATIONS = "1000000101"
THREE_LOCATIONS = "1000000202"
REAL_GOLD = SEED_DIR / GOLD_FILE


def _mini_row(npi: str = TWO_LOCATIONS) -> dict[str, Any]:
    """A fresh copy of one gold_mini row, as load_gold returns it."""
    return next(row for row in load_gold(GOLD_MINI) if row["npi"] == npi)


def _record(values: dict[str, Any], npi: str = TWO_LOCATIONS) -> GoldRecord:
    return GoldRecord(npi=npi, gold_version="gold-sha256-000000000000", values=values)


# --- A1-A3: fingerprint ---


def test_a1_fingerprint_is_stable_and_shaped() -> None:
    first = gold_fingerprint(GOLD_MINI / GOLD_FILE)
    assert first == gold_fingerprint(GOLD_MINI / GOLD_FILE)
    assert re.fullmatch(r"gold-sha256-[0-9a-f]{12}", first)


def test_a2_one_changed_character_changes_the_fingerprint(tmp_path: Path) -> None:
    copy = tmp_path / GOLD_FILE
    shutil.copyfile(GOLD_MINI / GOLD_FILE, copy)
    text = copy.read_text(encoding="utf-8")
    copy.write_text(text.replace("Jamie", "Jamey"), encoding="utf-8", newline="")
    assert gold_fingerprint(copy) != gold_fingerprint(GOLD_MINI / GOLD_FILE)


def test_a3_missing_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        gold_fingerprint(tmp_path / GOLD_FILE)


# --- A4-A6: get_gold_record ---


def test_a4_reads_one_provider() -> None:
    record = get_gold_record(TWO_LOCATIONS, seed_dir=GOLD_MINI)
    assert record.npi == TWO_LOCATIONS
    assert record.gold_version == gold_fingerprint(GOLD_MINI / GOLD_FILE)
    assert record.location_ids == tuple(_mini_row()["practice_location_id"])
    assert len(record.location_ids) == 2


def test_a5_unknown_provider_shows_only_the_last_four_digits() -> None:
    with pytest.raises(ProviderNotInDirectory) as caught:
        get_gold_record("1999999876", seed_dir=GOLD_MINI)
    assert "9876" in str(caught.value)
    assert "1999999876" not in str(caught.value)


def test_a6_npi_format_is_checked_before_reading(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        get_gold_record("12345", seed_dir=tmp_path / "does-not-exist")


# --- A7-A12: GoldRecord checks ---


def test_a7_npi_must_match_the_row() -> None:
    values = _mini_row()
    values["npi"] = THREE_LOCATIONS
    with pytest.raises(ValidationError):
        _record(values)


def test_a8_missing_catalog_column_is_named() -> None:
    values = _mini_row()
    del values["phone_number"]
    with pytest.raises(ValidationError, match="phone_number"):
        _record(values)


def test_a9_location_lists_must_have_the_same_length() -> None:
    values = _mini_row()
    values["phone_number"] = values["phone_number"][:-1]
    with pytest.raises(ValidationError):
        _record(values)


@pytest.mark.parametrize("ids", [["PL-11", "PL-11"], []])
def test_a10_repeated_or_no_location_ids_are_refused(ids: list[str]) -> None:
    values = _mini_row()
    for column, cell in list(values.items()):
        if isinstance(cell, list) and len(cell) == 2:
            values[column] = [cell[0]] * len(ids)
    values["practice_location_id"] = ids
    with pytest.raises(ValidationError):
        _record(values)


def test_a11_values_are_read_only() -> None:
    record = get_gold_record(TWO_LOCATIONS, seed_dir=GOLD_MINI)
    with pytest.raises(TypeError):
        record.values["npi"] = THREE_LOCATIONS  # type: ignore[index]


def test_a12_json_round_trip() -> None:
    record = get_gold_record(THREE_LOCATIONS, seed_dir=GOLD_MINI)
    assert GoldRecord.model_validate_json(record.model_dump_json()) == record


# --- A13: the real Gold file ---


@pytest.mark.seed
@pytest.mark.skipif(not REAL_GOLD.is_file(), reason=f"seed CSV absent: {GOLD_FILE}")
def test_a13_real_gold_first_provider_loads() -> None:
    first_npi = load_gold()[0]["npi"]
    record = get_gold_record(first_npi)
    assert len(record.location_ids) >= 2
