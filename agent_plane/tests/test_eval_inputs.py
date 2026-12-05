"""Tests for the eval set, the checking sheet and the labels (spec 08-eval Part A).

A made-up Gold file with enough providers in every group; one `seed` test uses
the real CSVs and shows only group counts.
"""

import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from agent_plane.eval import label_sheet, pick_providers
from agent_plane.eval.labels import LabelError, Truth, load_labels
from agent_plane.eval.labels import main as check_labels
from common.field_catalog import first_build_fields
from common.finding_key import FindingKey
from data_plane.seed.load_seed import GOLD_FILE, SEED_DIR, load_gold

ROOT = Path(__file__).parents[2]
GOLD_MINI = ROOT / "data_plane" / "tests" / "fixtures" / "gold_mini"
QUOTAS = {"caqh_web": 8, "caqh_only": 6, "web_only": 3, "neither": 2, "organization": 1}
SIZES = {"caqh_web": 12, "caqh_only": 12, "web_only": 5, "neither": 4, "organization": 2}
PROVIDER_FIELDS = [
    "npi_type",
    "provider_name",
    "provider_suffix",
    "gender",
    "degree",
    "specialty",
    "role",
]
LOCATION_FIELDS = [
    "practice_address",
    "practice_locations",
    "location_name",
    "phone",
    "website",
    "accepting_new_patients",
]
SHEET_COLUMNS = [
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
]
INELIGIBLE = ("9000000001", "9000000002")


def _row(npi: str, group: str, offices: int = 2, address: str = "12 Elm Street") -> dict[str, Any]:
    base = dict(load_gold(GOLD_MINI)[0])
    for column, value in base.items():
        if isinstance(value, list):
            base[column] = [value[0]] * offices
    web = "https://example.org/team" if group in ("caqh_web", "web_only") else None
    base.update(
        npi=npi,
        npi_type="ORGANIZATION" if group == "organization" else "INDIVIDUAL",
        first_name="Ada",
        last_name="Example",
        practice_location_id=[f"loc-{npi}-{i}" for i in range(offices)],
        provider_address_line_1=[address, *["34 Oak Road"] * (offices - 1)],
        provider_city=["Portland"] * offices,
        # Only a later office has the website: any office counts (spec D6).
        web_address=[None] * (offices - 1) + [web],
    )
    return base


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(list(rows[0]))
        for row in rows:
            writer.writerow(
                [
                    json.dumps(v) if isinstance(v, list | dict) else ("" if v is None else v)
                    for v in row.values()
                ]
            )


@pytest.fixture
def seed_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "seed"
    folder.mkdir()
    rows, caqh, number = [], [], 1_000_000_000
    for group, size in SIZES.items():
        for _ in range(size):
            number += 7
            rows.append(_row(str(number), group))
            if group.startswith("caqh"):
                caqh.append({"npi": str(number), "extra": "x"})
    rows.append(_row(INELIGIBLE[0], "neither", offices=5))
    rows.append(_row(INELIGIBLE[1], "neither", address=""))
    _write(folder / GOLD_FILE, rows)
    _write(folder / "caqh_.csv", caqh)
    return folder


def _picker(seed_dir: Path, out: Path, count: int, *extra: str) -> int:
    return pick_providers.main(
        ["--count", str(count), "--out", str(out), *extra],
        environ={"PANDA_SEED_DIR": str(seed_dir)},
    )


def _sheet(seed_dir: Path, out: Path) -> int:
    environ = {"PANDA_SEED_DIR": str(seed_dir), "PANDA_REPRESENTATION": "HPHC"}
    return label_sheet.main(["--out", str(out)], environ=environ)


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


# --- A2, D6: the list ---


def test_a2_the_same_seed_gives_the_same_list(seed_dir: Path, tmp_path: Path) -> None:
    for name in ("a", "b"):
        assert _picker(seed_dir, tmp_path / name, 20) == 0
    assert _picker(seed_dir, tmp_path / "c", 20, "--seed", "7") == 0

    first, again, other = (_read(tmp_path / n / "eval_set.csv") for n in "abc")
    assert first == again
    assert [r["npi"] for r in first] != [r["npi"] for r in other]
    assert [r["eval_id"] for r in first] == [f"eval-{i:02d}" for i in range(1, 21)]
    assert len({r["npi"] for r in first}) == 20


def test_d6_quotas_and_every_prefix_is_balanced(seed_dir: Path, tmp_path: Path) -> None:
    _picker(seed_dir, tmp_path, 20)
    groups = [r["group"] for r in _read(tmp_path / "eval_set.csv")]

    assert Counter(groups) == QUOTAS
    assert Counter(groups[:10]) == {
        "caqh_web": 3,
        "caqh_only": 2,
        "web_only": 2,
        "neither": 2,
        "organization": 1,
    }
    for size in (5, 10, 20):
        taken = Counter(groups[:size])
        full = {group for group, count in taken.items() if count == QUOTAS[group]}
        assert set(taken) | full == set(QUOTAS)


def test_d6_five_offices_or_no_first_address_is_never_picked(
    seed_dir: Path, tmp_path: Path
) -> None:
    for seed in range(15):
        _picker(seed_dir, tmp_path / str(seed), 20, "--seed", str(seed))
        npis = {r["npi"] for r in _read(tmp_path / str(seed) / "eval_set.csv")}
        assert not npis & set(INELIGIBLE)


def test_a2_growing_keeps_the_first_rows_byte_for_byte(seed_dir: Path, tmp_path: Path) -> None:
    _picker(seed_dir, tmp_path, 10)
    _sheet(seed_dir, tmp_path)
    before_set = (tmp_path / "eval_set.csv").read_bytes()
    before_sheet = (tmp_path / "labels.csv").read_bytes()

    assert _picker(seed_dir, tmp_path, 20) == 0
    assert _sheet(seed_dir, tmp_path) == 0

    assert (tmp_path / "eval_set.csv").read_bytes().startswith(before_set)
    assert (tmp_path / "labels.csv").read_bytes().startswith(before_sheet)
    assert len(_read(tmp_path / "eval_set.csv")) == 20
    assert len(_read(tmp_path / "labels.csv")) == 260


def test_a2_a_smaller_count_never_removes_rows(seed_dir: Path, tmp_path: Path) -> None:
    _picker(seed_dir, tmp_path, 20)
    before = (tmp_path / "eval_set.csv").read_bytes()

    assert _picker(seed_dir, tmp_path, 10) == 0

    assert (tmp_path / "eval_set.csv").read_bytes() == before


def test_a2_a_different_list_is_refused(
    seed_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _picker(seed_dir, tmp_path, 10)
    before = (tmp_path / "eval_set.csv").read_bytes()

    assert _picker(seed_dir, tmp_path, 20, "--seed", "7") == 1

    assert "eval set changed; use the same seed" in capsys.readouterr().err
    assert (tmp_path / "eval_set.csv").read_bytes() == before


@pytest.mark.parametrize("count", [0, 21])
def test_a2_the_count_must_be_1_to_20(seed_dir: Path, tmp_path: Path, count: int) -> None:
    assert _picker(seed_dir, tmp_path, count) == 1
    assert not (tmp_path / "eval_set.csv").exists()


def test_the_picker_prints_groups_and_no_npi(
    seed_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _picker(seed_dir, tmp_path, 10)
    _sheet(seed_dir, tmp_path)

    out = capsys.readouterr().out
    assert "caqh_web: 3" in out and "130" in out
    assert not [r for r in _read(tmp_path / "eval_set.csv") if r["npi"] in out]


# --- A3, D2: the sheet ---


def test_a3_thirteen_rows_per_provider(seed_dir: Path, tmp_path: Path) -> None:
    _picker(seed_dir, tmp_path, 10)
    assert _sheet(seed_dir, tmp_path) == 0

    rows = _read(tmp_path / "labels.csv")
    assert len(rows) == 130
    assert list(rows[0]) == SHEET_COLUMNS  # nothing the agent said (D4)
    assert sorted(PROVIDER_FIELDS + LOCATION_FIELDS) == sorted(
        spec.name for spec in first_build_fields()
    )
    first = [r for r in rows if r["eval_id"] == "eval-01"]
    npi = first[0]["npi"]
    assert sorted(r["field"] for r in first) == sorted(PROVIDER_FIELDS + LOCATION_FIELDS)
    for row in first:
        key = FindingKey.from_str(row["finding_key"])
        expected = f"loc-{npi}-0" if row["field"] in LOCATION_FIELDS else "provider"
        assert (key.field_name, key.representation, key.location_key) == (
            row["field"],
            "HPHC",
            expected,
        )
        assert row["office"].startswith("12 Elm Street") is (row["field"] in LOCATION_FIELDS)
        assert row["truth"] == row["right_value"] == row["checked_on"] == ""


def test_a3_gold_values_and_helper_links(seed_dir: Path, tmp_path: Path) -> None:
    _picker(seed_dir, tmp_path, 1)
    _sheet(seed_dir, tmp_path)
    rows = {r["field"]: r for r in _read(tmp_path / "labels.csv")}
    npi = rows["gender"]["npi"]

    name = json.loads(rows["provider_name"]["gold_value"])
    assert (name["first_name"], name["last_name"]) == ("Ada", "Example")
    assert json.loads(rows["practice_address"]["gold_value"])["provider_city"] == "Portland"
    assert npi in rows["gender"]["nppes_link"]
    assert rows["gender"]["website_link"] == ""  # this office has none
    assert rows["gender"]["search_link"].startswith("https://www.google.com/search?q=")
    assert "Ada+Example+Portland" in rows["gender"]["search_link"]


def test_a3_without_a_representation_nothing_is_written(seed_dir: Path, tmp_path: Path) -> None:
    _picker(seed_dir, tmp_path, 1)

    code = label_sheet.main(["--out", str(tmp_path)], environ={"PANDA_SEED_DIR": str(seed_dir)})

    assert code == 1
    assert not (tmp_path / "labels.csv").exists()


def test_a3_filled_rows_are_never_changed(seed_dir: Path, tmp_path: Path) -> None:
    _picker(seed_dir, tmp_path, 1)
    _sheet(seed_dir, tmp_path)
    _fill(tmp_path / "labels.csv", {0: ("RIGHT", "")})
    before = (tmp_path / "labels.csv").read_bytes()

    _sheet(seed_dir, tmp_path)

    assert (tmp_path / "labels.csv").read_bytes() == before


# --- A4: the labels ---


def _fill(path: Path, answers: dict[int, tuple[str, str]], repeat: int | None = None) -> None:
    rows = _read(path)
    for index, (truth, right_value) in answers.items():
        rows[index]["truth"], rows[index]["right_value"] = truth, right_value
    if repeat is not None:
        rows.append(rows[repeat])
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SHEET_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def sheet(seed_dir: Path, tmp_path: Path) -> Path:
    _picker(seed_dir, tmp_path, 2)
    _sheet(seed_dir, tmp_path)
    return tmp_path / "labels.csv"


def _index(path: Path, field: str) -> int:
    return next(i for i, row in enumerate(_read(path)) if row["field"] == field)


def test_a4_labels_are_loaded_and_unchecked_rows_counted(sheet: Path) -> None:
    phone, gender = _index(sheet, "phone"), _index(sheet, "gender")
    _fill(sheet, {phone: ("WRONG", " 401-432-1000 "), gender: (" right ", "")})

    loaded = load_labels(sheet)

    assert loaded.not_checked == 24
    labels = loaded.labels["eval-01"]
    keys = {FindingKey.from_str(k).field_name: k for k in labels}
    assert (labels[keys["phone"]].truth, labels[keys["phone"]].right_value) == (
        Truth.WRONG,
        "401-432-1000",
    )
    assert (labels[keys["gender"]].truth, labels[keys["gender"]].right_value) == (Truth.RIGHT, None)
    assert list(loaded.labels) == ["eval-01"]


@pytest.mark.parametrize(
    ("truth", "right_value", "message"),
    [
        ("YES", "", "truth must be RIGHT, WRONG or UNKNOWN"),
        ("RIGHT", "something", "right_value is only for WRONG"),
    ],
)
def test_a4_a_bad_row_is_named(sheet: Path, truth: str, right_value: str, message: str) -> None:
    _fill(sheet, {2: (truth, right_value)})

    with pytest.raises(LabelError, match=f"row 4: {message}"):
        load_labels(sheet)


@pytest.mark.parametrize("field", ["provider_name", "practice_address"])
@pytest.mark.parametrize("text", ["just words", '{"first_name": "Ada"}', "[1]"])
def test_right_value_of_a_name_or_address_has_the_gold_shape(
    sheet: Path, field: str, text: str
) -> None:
    index = _index(sheet, field)
    _fill(sheet, {index: ("WRONG", text)})

    with pytest.raises(LabelError, match=f"row {index + 2}: write right_value like gold_value"):
        load_labels(sheet)


def test_right_value_copied_from_gold_value_is_accepted(sheet: Path) -> None:
    index = _index(sheet, "practice_address")
    _fill(sheet, {index: ("WRONG", _read(sheet)[index]["gold_value"])})

    assert load_labels(sheet).not_checked == 25


@pytest.mark.parametrize(
    "key",
    [
        "nonsense",
        FindingKey.for_provider("languages", "HPHC").to_str(),  # not one of the 13
    ],
)
def test_a4_an_unknown_finding_key_is_named(sheet: Path, key: str) -> None:
    rows = _read(sheet)
    rows[0]["finding_key"], rows[0]["truth"] = key, "RIGHT"
    with sheet.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SHEET_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    with pytest.raises(LabelError, match="row 2: unknown finding key"):
        load_labels(sheet)


def test_a_repeated_row_is_refused(sheet: Path) -> None:
    _fill(sheet, {0: ("RIGHT", "")}, repeat=0)

    with pytest.raises(LabelError, match="row 28: repeated finding"):
        load_labels(sheet)


def test_a_sheet_saved_in_another_encoding_is_explained(sheet: Path) -> None:
    sheet.write_bytes(sheet.read_bytes() + "é".encode("cp1252"))

    with pytest.raises(LabelError, match="CSV UTF-8"):
        load_labels(sheet)


def test_a_sheet_saved_with_another_separator_is_explained(sheet: Path) -> None:
    sheet.write_text(sheet.read_text(encoding="utf-8-sig").replace(",", ";"), encoding="utf-8")

    with pytest.raises(LabelError, match="columns"):
        load_labels(sheet)


def test_the_check_command_counts_and_shows_no_value(
    sheet: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fill(sheet, {0: ("RIGHT", ""), 1: ("UNKNOWN", "")})
    capsys.readouterr()

    assert check_labels(["--out", str(sheet.parent)]) == 0
    out = capsys.readouterr().out
    assert "checked: 2" in out and "not checked yet: 24" in out

    _fill(sheet, {3: ("maybe", "")})
    assert check_labels(["--out", str(sheet.parent)]) == 1
    assert "row 5" in capsys.readouterr().err


# --- privacy: these files hold NPIs and names ---


def test_d7_the_eval_files_stay_on_this_machine() -> None:
    def lines(name: str) -> list[str]:
        return (ROOT / name).read_text(encoding="utf-8").splitlines()

    assert "data_plane/eval/*.csv" in lines(".gitignore")
    assert "data_plane/eval/**/*.csv" in lines(".dockerignore")
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert "Read(./data_plane/eval/*.csv)" in settings["permissions"]["deny"]
    assert "*/data_plane/eval/*.csv" in (ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    assert (ROOT / "data_plane" / "eval" / "README.md").is_file()


# --- the real data ---


@pytest.mark.seed
@pytest.mark.skipif(not (SEED_DIR / GOLD_FILE).exists(), reason="seed CSVs not present")
def test_seed_the_real_list_has_the_quotas(tmp_path: Path) -> None:
    assert pick_providers.main(["--count", "20", "--out", str(tmp_path)], environ={}) == 0

    assert Counter(r["group"] for r in _read(tmp_path / "eval_set.csv")) == QUOTAS
