"""Acceptance tests for docs/specs/00-seed_loader.md (cases 1-10) and
docs/specs/00b-trust-supplement-loader.md (cases 1-12, named test_00b_*).

Tests that read the client CSVs are marked `seed` and skip when the files are
absent (for example in CI). Their assertions report counts only, never row
contents. Every other case uses tiny made-up fixtures.
"""

import re
from pathlib import Path

import pytest

from data_plane.seed import load_seed as seed
from data_plane.seed.load_seed import (
    SEED_DIR,
    load_caqh,
    load_csv,
    load_gold,
    load_trust_matrix,
)

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE_GOLD = FIXTURES / "sample_gold.csv"
SAMPLE_TRUST = FIXTURES / "sample_trust.csv"


def _needs_seed(*names: str) -> pytest.MarkDecorator:
    missing = [n for n in names if not (SEED_DIR / n).is_file()]
    return pytest.mark.skipif(bool(missing), reason=f"seed CSV absent: {', '.join(missing)}")


def _row(rows: list[dict[str, object]], npi: str) -> dict[str, object]:
    matches = [r for r in rows if r["npi"] == npi]
    assert len(matches) == 1, f"expected one row for NPI ending {npi[-4:]}, got {len(matches)}"
    return matches[0]


# --- Cases 1-3: real seed CSVs -------------------------------------------------


@pytest.mark.seed
@_needs_seed("gold_.csv")
def test_1_gold_shape() -> None:
    rows = load_gold()
    assert len(rows) == 1000
    assert all(len(r) == 46 for r in rows), "every Gold row should have 46 columns"
    npis = [r["npi"] for r in rows]
    duplicates = len(npis) - len(set(npis))
    assert duplicates == 0, f"{duplicates} duplicate NPIs in Gold"


@pytest.mark.seed
@_needs_seed("gold_.csv", "caqh_.csv")
def test_2_caqh_npis_all_in_gold() -> None:
    caqh = load_caqh()
    assert len(caqh) == 832
    gold_npis = {r["npi"] for r in load_gold()}
    not_in_gold = sum(1 for r in caqh if r["npi"] not in gold_npis)
    assert not_in_gold == 0, f"{not_in_gold} CAQH NPIs are not in Gold"


@pytest.mark.seed
@_needs_seed("trust.csv")
def test_3_trust_matrix_shape() -> None:
    rows = load_trust_matrix()
    assert len(rows) == 59
    active = sum(1 for r in rows if str(r["is_active"]).lower() == "true")
    assert active == 55
    versions = {r["matrix_version"] for r in rows}
    assert len(versions) == 1, f"expected one matrix version, got {len(versions)}"


# --- Cases 4-10: made-up sample fixtures ---------------------------------------


def test_4_null_text_becomes_none() -> None:
    row = _row(load_csv(SAMPLE_GOLD), "1000000001")
    assert row["middle_name"] is None


def test_5_five_locations_give_five_phone_numbers() -> None:
    row = _row(load_csv(SAMPLE_GOLD), "1000000001")
    assert row["phone_number"] == [
        "5550000001",
        "5550000002",
        "5550000003",
        "5550000004",
        "5550000005",
    ]


def test_6_npi_leading_zero_is_kept_as_text() -> None:
    npis = [r["npi"] for r in load_csv(SAMPLE_GOLD)]
    assert "0123456789" in npis
    assert all(isinstance(n, str) for n in npis)


def test_7_missing_file_error_names_the_file(tmp_path: Path) -> None:
    missing = tmp_path / "no_such_seed.csv"
    with pytest.raises(FileNotFoundError, match="no_such_seed.csv"):
        load_csv(missing)


def test_7_missing_seed_dir_file_names_the_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="gold_.csv"):
        load_gold(tmp_path)


def test_8_empty_cell_becomes_none() -> None:
    row = _row(load_csv(SAMPLE_GOLD), "0123456789")
    assert row["middle_name"] is None


def test_9_bare_number_list_items_stay_text() -> None:
    rows = load_csv(SAMPLE_GOLD)
    assert _row(rows, "1000000001")["provider_zip"] == [
        "04101",
        "04102",
        "04103",
        "04104",
        "04105",
    ]
    assert _row(rows, "0123456789")["provider_zip"] == ["02139"]


def test_rule_3_null_list_item_becomes_none() -> None:
    row = _row(load_csv(SAMPLE_GOLD), "0123456789")
    assert row["phone_number"] == ["5550000009", None]


def test_10_json_object_cell_becomes_dict() -> None:
    rows = load_csv(SAMPLE_TRUST)
    assert rows[0]["acl_effective_weights"] == {"source_trust": 0.5, "freshness": 0.25}
    assert rows[0]["acl_allowed_actions"] == ["AUTO_CLOSE", "HITL"]
    assert rows[1]["acl_allowed_actions"] == []


def test_header_has_no_bom_or_wrapping_quotes() -> None:
    rows = load_csv(SAMPLE_GOLD)
    assert list(rows[0]) == ["npi", "first_name", "middle_name", "phone_number", "provider_zip"]
    assert len(rows) == 2


def test_rule_5_loader_never_changes_the_file() -> None:
    before_bytes = SAMPLE_GOLD.read_bytes()
    before_mtime = SAMPLE_GOLD.stat().st_mtime_ns
    load_csv(SAMPLE_GOLD)
    assert SAMPLE_GOLD.read_bytes() == before_bytes
    assert SAMPLE_GOLD.stat().st_mtime_ns == before_mtime


# ===============================================================================
# Spec 00b - trust supplement loader
# ===============================================================================

SAMPLE_TRUST_PLAIN = FIXTURES / "sample_trust_plain.csv"
RULES_CLIENT = FIXTURES / "rules_client.csv"
RULES_SUPPLEMENT = FIXTURES / "rules_supplement.csv"

CLIENT_V = "client-test-v1"
TEAM_V = "panda-test-v1"
REAL_SUPPLEMENT_V = "panda-supplement-v0.1-2026-12-04"

RULE_HEADER = "matrix_version,canonical_field_name,source_system,rule_notes,is_active"
TEAM_NOTE = '"PANDA team rule, NOT client-approved (made up)"'


def _write_plain(folder: Path, name: str, lines: list[str]) -> Path:
    """Write a small made-up CSV with no extra quotes (like our supplement)."""
    path = folder / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _write_wrapped(folder: Path, name: str, lines: list[str]) -> Path:
    """Write a small made-up CSV with every line wrapped (like the client files)."""
    wrapped = ['"' + line.replace('"', '""') + '"' for line in lines]
    return _write_plain(folder, name, wrapped)


def _team_row(field: str, source: str, active: str = "true", version: str = TEAM_V) -> str:
    return f"{version},{field},{source},{TEAM_NOTE},{active}"


def _keys(rows: list[dict[str, object]]) -> list[tuple[object, object, object]]:
    return [(r["canonical_field_name"], r["source_system"], r["matrix_version"]) for r in rows]


def _for_field(rows: list[dict[str, object]], field: str) -> list[tuple[object, object, object]]:
    return [key for key in _keys(rows) if key[0] == field]


# --- Cases 1-3: real files -----------------------------------------------------


def test_00b_1_real_supplement_shape() -> None:
    rows = seed.load_trust_supplement()
    assert len(rows) == 29
    assert len({r["canonical_field_name"] for r in rows}) == 12
    assert {r["matrix_version"] for r in rows} == {REAL_SUPPLEMENT_V}


@pytest.mark.seed
@_needs_seed("trust.csv")
def test_00b_2_real_active_rules_count() -> None:
    rows = seed.load_active_rules()
    client = sum(1 for r in rows if r["matrix_version"] != REAL_SUPPLEMENT_V)
    team = sum(1 for r in rows if r["matrix_version"] == REAL_SUPPLEMENT_V)
    assert (client, team, len(rows)) == (55, 29, 84)


@pytest.mark.seed
@_needs_seed("trust.csv")
def test_00b_3_real_rule_versions() -> None:
    versions = seed.rule_versions()
    assert set(versions) == {"trust_matrix_version", "supplement_version"}
    assert versions["trust_matrix_version"], "client version must not be empty"
    assert versions["supplement_version"] == REAL_SUPPLEMENT_V


# --- Cases 4-12: made-up fixtures ------------------------------------------------


def test_00b_4_wrapped_and_plain_files_give_the_same_rows() -> None:
    wrapped = load_csv(SAMPLE_TRUST)
    plain = load_csv(SAMPLE_TRUST_PLAIN)
    assert plain == wrapped
    assert len(plain) == 2


def test_00b_5_missing_column_is_named(tmp_path: Path) -> None:
    header = "matrix_version,canonical_field_name,rule_notes,is_active"  # no source_system
    bad = _write_plain(
        tmp_path, "supplement.csv", [header, f"{TEAM_V},office_hours,{TEAM_NOTE},true"]
    )
    with pytest.raises(ValueError, match="source_system"):
        seed.load_active_rules(RULES_CLIENT, bad)


def test_00b_rule_2_extra_column_is_named(tmp_path: Path) -> None:
    lines = [RULE_HEADER + ",surprise_column", _team_row("office_hours", "CAQH") + ",x"]
    bad = _write_plain(tmp_path, "supplement.csv", lines)
    with pytest.raises(ValueError, match="surprise_column"):
        seed.load_active_rules(RULES_CLIENT, bad)


def test_00b_rule_2_rule_versions_checks_columns_too(tmp_path: Path) -> None:
    lines = [RULE_HEADER + ",surprise_column", _team_row("office_hours", "CAQH") + ",x"]
    bad = _write_plain(tmp_path, "supplement.csv", lines)
    with pytest.raises(ValueError, match="surprise_column"):
        seed.rule_versions(RULES_CLIENT, bad)


def test_00b_6_supplement_with_two_versions_refused(tmp_path: Path) -> None:
    lines = [
        RULE_HEADER,
        _team_row("office_hours", "CAQH"),
        _team_row("weekend_hours", "CAQH", version="panda-test-v2"),
    ]
    bad = _write_plain(tmp_path, "supplement.csv", lines)
    with pytest.raises(ValueError, match="matrix_version"):
        seed.load_trust_supplement(bad)


def test_00b_rule_3_client_with_two_versions_refused(tmp_path: Path) -> None:
    lines = [
        RULE_HEADER,
        "client-test-v1,degree,NPPES,Made-up client rule,true",
        "client-test-v2,gender,CAQH,Made-up client rule,true",
    ]
    bad = _write_wrapped(tmp_path, "trust.csv", lines)
    with pytest.raises(ValueError, match="matrix_version"):
        seed.load_active_rules(bad, RULES_SUPPLEMENT)


def test_00b_7_same_field_and_source_client_wins() -> None:
    rows = seed.load_active_rules(RULES_CLIENT, RULES_SUPPLEMENT)
    assert _for_field(rows, "degree") == [("degree", "NPPES", CLIENT_V)]


def test_00b_8_field_with_active_client_row_takes_no_team_rows() -> None:
    rows = seed.load_active_rules(RULES_CLIENT, RULES_SUPPLEMENT)
    assert _for_field(rows, "gender") == [("gender", "CAQH", CLIENT_V)]


def test_00b_9_field_with_only_inactive_client_rows_uses_team_rows() -> None:
    rows = seed.load_active_rules(RULES_CLIENT, RULES_SUPPLEMENT)
    assert _for_field(rows, "npi_type") == [("npi_type", "NPPES", TEAM_V)]


def test_00b_10_team_row_without_panda_note_refused(tmp_path: Path) -> None:
    lines = [RULE_HEADER, f"{TEAM_V},office_hours,CAQH,Client-approved rule,true"]
    bad = _write_plain(tmp_path, "supplement.csv", lines)
    with pytest.raises(ValueError, match="PANDA team rule"):
        seed.load_trust_supplement(bad)


def test_00b_11_inactive_team_row_not_returned() -> None:
    rows = seed.load_active_rules(RULES_CLIENT, RULES_SUPPLEMENT)
    assert _for_field(rows, "office_hours") == [("office_hours", "CAQH", TEAM_V)]


def test_00b_merged_order_is_client_rows_then_team_rows() -> None:
    rows = seed.load_active_rules(RULES_CLIENT, RULES_SUPPLEMENT)
    assert _keys(rows) == [
        ("degree", "NPPES", CLIENT_V),
        ("gender", "CAQH", CLIENT_V),
        ("npi_type", "NPPES", TEAM_V),
        ("office_hours", "CAQH", TEAM_V),
    ]


def test_00b_rule_versions_from_fixtures() -> None:
    assert seed.rule_versions(RULES_CLIENT, RULES_SUPPLEMENT) == {
        "trust_matrix_version": CLIENT_V,
        "supplement_version": TEAM_V,
    }


@pytest.mark.parametrize("bad_value", ["yes", "ture", ""])
def test_00b_12_bad_is_active_in_supplement_is_named(tmp_path: Path, bad_value: str) -> None:
    lines = [
        RULE_HEADER,
        _team_row("office_hours", "CAQH"),
        _team_row("weekend_hours", "CAQH", bad_value),
    ]
    bad = _write_plain(tmp_path, "supplement.csv", lines)
    expected = rf"supplement\.csv.*line 3.*{re.escape(repr(bad_value))}"
    with pytest.raises(ValueError, match=expected):
        seed.load_trust_supplement(bad)


def test_00b_12_bad_is_active_in_client_is_named(tmp_path: Path) -> None:
    lines = [
        RULE_HEADER,
        "client-test-v1,degree,NPPES,Made-up client rule,true",
        "client-test-v1,gender,CAQH,Made-up client rule,yes",
    ]
    bad = _write_wrapped(tmp_path, "trust.csv", lines)
    with pytest.raises(ValueError, match=r"trust\.csv.*line 3.*'yes'"):
        seed.load_active_rules(bad, RULES_SUPPLEMENT)


def test_00b_12_is_active_ignores_case_and_spaces(tmp_path: Path) -> None:
    lines = [
        RULE_HEADER,
        _team_row("office_hours", "CAQH", " TRUE "),
        _team_row("weekend_hours", "CAQH", "False"),
    ]
    supplement = _write_plain(tmp_path, "supplement.csv", lines)
    rows = seed.load_active_rules(RULES_CLIENT, supplement)
    assert _for_field(rows, "office_hours") == [("office_hours", "CAQH", TEAM_V)]
    assert _for_field(rows, "weekend_hours") == []


def test_00b_rule_8_loader_never_changes_either_file() -> None:
    files = (RULES_CLIENT, RULES_SUPPLEMENT)
    before = [(f.read_bytes(), f.stat().st_mtime_ns) for f in files]
    seed.load_active_rules(RULES_CLIENT, RULES_SUPPLEMENT)
    seed.rule_versions(RULES_CLIENT, RULES_SUPPLEMENT)
    assert [(f.read_bytes(), f.stat().st_mtime_ns) for f in files] == before
