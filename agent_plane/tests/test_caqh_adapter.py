"""Tests for the adapter interface and the CAQH adapter (spec 03-evidence Part B)."""

import csv
import io
import json
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from agent_plane.evs.adapters.base import (
    EvidenceRequest,
    SourceUnavailable,
    field_text,
    unavailable_bundle,
)
from agent_plane.evs.adapters.caqh import CaqhAdapter
from agent_plane.graph.eva.eva_planner import build_search_plan
from agent_plane.graph.state import CaseState
from common.aio import run_async
from common.evidence import (
    AssertionStatus,
    DataGroup,
    EvidenceAssertion,
    EvidenceBundle,
    LocationRef,
    QualityLabel,
    SourceId,
)
from common.search_plan import CaseType, SourceTask, TaskOrigin, task_id_for
from data_plane.seed.load_seed import (
    CAQH_FILE,
    GOLD_FILE,
    SEED_DIR,
    load_active_rules,
    load_caqh,
    load_gold,
    rule_versions,
)
from data_plane.stores.directory_store import GoldRecord

CAQH_MINI = Path(__file__).parent / "fixtures" / "caqh_mini"
PROVIDER_1 = "1000000101"  # 2 offices, office_languages with 3 items
PROVIDER_2 = "1000000202"  # no offices
ABSENT = "1999999876"  # not in the file
_ID = DataGroup.IDENTITY
_LOC = DataGroup.LOCATION
_S = AssertionStatus

OFFICE_1 = LocationRef(
    display_address="1 Main St, Springfield MA 01001",
    location_name="North Clinic",
    practice_location_id="CAQH-OFF-1",
)
OFFICE_2 = LocationRef(
    display_address="2 Side St Suite 5, Shelbyville MA 01002",
    location_name="South Clinic",
    practice_location_id="CAQH-OFF-2",
)


def _request(npi: str, group: DataGroup, fields: tuple[str, ...]) -> EvidenceRequest:
    task = SourceTask(
        task_id=task_id_for(SourceId.CAQH, group),
        source_id=SourceId.CAQH,
        data_group=group,
        fields=fields,
        trust_weights=dict.fromkeys(fields, 0.85),
        search_params={"npi": npi},
        origin=TaskOrigin.TRUST_MATRIX,
    )
    return EvidenceRequest(
        case_id="case-caqh",
        npi=npi,
        gold_version="gold-sha256-000000000000",
        trust_matrix_version="client-test-v1",
        supplement_version="panda-test-v1",
        correlation_id=f"case-caqh:{task.task_id}",
        task=task,
    )


def _fetch(request: EvidenceRequest, seed_dir: Path = CAQH_MINI) -> EvidenceBundle:
    return run_async(CaqhAdapter(seed_dir).fetch(request))


def _write_caqh(folder: Path, rows: list[dict[str, Any]]) -> Path:
    """Write rows as a client-format caqh_.csv (each line wrapped in quotes)."""
    folder.mkdir(parents=True, exist_ok=True)

    def cell(value: Any) -> str:
        if value is None:
            return "null"
        return json.dumps(value) if isinstance(value, list) else str(value)

    def line(cells: list[str]) -> str:
        buffer = io.StringIO()
        csv.writer(buffer, lineterminator="").writerow(cells)
        return buffer.getvalue()

    header = list(rows[0])
    inner = [line(header), *(line([cell(row[c]) for c in header]) for row in rows)]
    with (folder / CAQH_FILE).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\r\n", quoting=csv.QUOTE_ALL)
        for text in inner:
            writer.writerow([text])
    return folder


def _mini_rows() -> list[dict[str, Any]]:
    return load_caqh(CAQH_MINI)


def _by(bundle: EvidenceBundle, field_name: str) -> list[EvidenceAssertion]:
    return [item for item in bundle.assertions if item.field_name == field_name]


# --- B1: field_text ---


@pytest.mark.parametrize(
    ("columns", "values", "expected"),
    [
        (["a"], ["x"], "x"),
        (["a", "b"], ["x", None], '{"a": "x", "b": null}'),
        (["a"], [None], None),
        (["a"], [["p", "q"]], '["p", "q"]'),
        (["a", "b"], ["", []], None),
    ],
)
def test_b1_field_text(columns: list[str], values: list[Any], expected: str | None) -> None:
    assert field_text(columns, values) == expected


# --- B2-B5: what CAQH returns ---


def test_b2_provider_fields() -> None:
    bundle = _fetch(_request(PROVIDER_1, _ID, ("degree", "provider_name", "role")))

    degree, name, role = bundle.assertions
    assert (degree.field_name, degree.status, degree.raw_value) == ("degree", _S.FOUND, "MD")
    assert name.status is _S.FOUND
    assert name.raw_value == '{"first_name": "Ada", "middle_name": "B", "last_name": "Example"}'
    assert role.status is _S.UNAVAILABLE
    assert role.status_detail == "CAQH has no column for this field"
    assert role.raw_value is None
    assert all(item.location_ref is None for item in bundle.assertions)


def test_b3_location_fields_one_assertion_per_office() -> None:
    bundle = _fetch(_request(PROVIDER_1, _LOC, ("phone", "office_languages")))

    phones = _by(bundle, "phone")
    assert [(p.status, p.raw_value, p.location_ref) for p in phones] == [
        (_S.FOUND, "555-0101", OFFICE_1),
        (_S.FOUND, "555-0102", OFFICE_2),
    ]
    languages = _by(bundle, "office_languages")
    assert [(item.status, item.location_ref) for item in languages] == [
        (_S.AMBIGUOUS, OFFICE_1),
        (_S.AMBIGUOUS, OFFICE_2),
    ]
    assert {item.status_detail for item in languages} == {
        "CAQH does not list this field per office"
    }
    assert all(item.raw_value is None for item in languages)


def test_b3b_per_provider_column_empty_office_value_and_several_columns() -> None:
    fields = ("website", "patient_age_restrictions", "practice_address")
    bundle = _fetch(_request(PROVIDER_1, _LOC, fields))

    websites = _by(bundle, "website")
    assert [(w.status, w.raw_value) for w in websites] == [
        (_S.NO_VALUE, None),
        (_S.FOUND, "https://south.example.test"),
    ]
    ages = _by(bundle, "patient_age_restrictions")
    assert [item.status for item in ages] == [_S.AMBIGUOUS, _S.AMBIGUOUS]
    first_address = _by(bundle, "practice_address")[0]
    assert json.loads(first_address.raw_value or "") == {
        "provider_address_line_1": "1 Main St",
        "provider_address_line_2": None,
        "provider_city": "Springfield",
        "provider_state": "MA",
        "provider_zip": "01001",
    }


def test_b4_provider_with_no_offices() -> None:
    bundle = _fetch(_request(PROVIDER_2, _LOC, ("phone", "website")))

    assert [(a.field_name, a.status) for a in bundle.assertions] == [
        ("phone", _S.NO_VALUE),
        ("website", _S.NO_VALUE),
    ]
    assert {a.status_detail for a in bundle.assertions} == {"CAQH lists no offices"}
    assert all(a.location_ref is None for a in bundle.assertions)
    assert {a.url_or_identifier for a in bundle.assertions} == {"caqh:att-0002-made-up"}


@pytest.mark.parametrize(
    ("group", "fields"), [(_ID, ("degree", "provider_name", "role")), (_LOC, ("phone",))]
)
def test_b5_npi_not_in_caqh(group: DataGroup, fields: tuple[str, ...]) -> None:
    bundle = _fetch(_request(ABSENT, group, fields))

    assert [a.field_name for a in bundle.assertions] == list(fields)
    assert {a.status for a in bundle.assertions} == {_S.NOT_FOUND}
    assert {a.url_or_identifier for a in bundle.assertions} == {"caqh:not-found"}
    assert {a.source_last_update for a in bundle.assertions} == {None}


# --- B6-B8: common values and the bundle ---


def test_b6_found_assertions_carry_source_and_time() -> None:
    before = datetime.now(UTC)
    bundle = _fetch(_request(PROVIDER_1, _LOC, ("phone", "location_name")))
    after = datetime.now(UTC)

    found = [a for a in bundle.assertions if a.status is _S.FOUND]
    assert len(found) == 4
    for item in found:
        assert item.url_or_identifier == "caqh:att-0001-made-up"
        assert item.source_last_update == date(2026, 10, 1)
        assert item.quality_label is QualityLabel.STATED
        assert item.adapter_version == "caqh-v1"
        assert item.normalized_value is None
        assert before <= item.retrieved_at <= after


def test_b6_source_date_is_the_date_as_written() -> None:
    bundle = _fetch(_request(PROVIDER_2, _ID, ("degree",)))

    assert bundle.assertions[0].source_last_update == date(2026, 9, 15)
    assert bundle.assertions[0].raw_value == "DO"


def test_b7_missing_file_makes_the_source_unavailable(tmp_path: Path) -> None:
    adapter = CaqhAdapter(tmp_path)

    with pytest.raises(SourceUnavailable) as err:
        run_async(adapter.fetch(_request(PROVIDER_1, _ID, ("degree",))))
    assert str(err.value) == "CAQH: source file not found"


@pytest.mark.parametrize(
    ("npi", "group", "fields"),
    [
        (PROVIDER_1, _ID, ("degree", "provider_name", "role", "npi_type")),
        (PROVIDER_1, _LOC, ("phone", "office_languages", "office_hours")),
        (PROVIDER_2, _LOC, ("phone",)),
        (ABSENT, _ID, ("gender",)),
    ],
)
def test_b8_bundle_copies_the_request_and_keeps_task_order(
    npi: str, group: DataGroup, fields: tuple[str, ...]
) -> None:
    request = _request(npi, group, fields)
    before = datetime.now(UTC)
    bundle = _fetch(request)

    assert bundle.source_id is SourceId.CAQH
    assert bundle.data_group is group
    assert (bundle.case_id, bundle.npi) == (request.case_id, npi)
    assert bundle.gold_version == request.gold_version
    assert bundle.trust_matrix_version == request.trust_matrix_version
    assert bundle.supplement_version == request.supplement_version
    assert bundle.correlation_id == request.correlation_id
    assert before <= bundle.created_at <= datetime.now(UTC)
    order = [a.field_name for a in bundle.assertions]
    assert order == sorted(order, key=fields.index)
    assert set(order) == set(fields)


# --- B9: the real file ---


@pytest.mark.seed
@pytest.mark.skipif(
    not ((SEED_DIR / CAQH_FILE).is_file() and (SEED_DIR / GOLD_FILE).is_file()),
    reason="seed CSVs absent",
)
def test_b9_every_real_gold_provider_gives_valid_bundles() -> None:
    rules = load_active_rules()
    versions = rule_versions()
    adapter = CaqhAdapter(SEED_DIR)
    statuses: Counter[AssertionStatus] = Counter()
    for row in load_gold():
        state = CaseState(
            case_id="case-b9",
            npi=row["npi"],
            case_type=CaseType.TARGETED,
            gold_version="gold-sha256-000000000000",
            trust_matrix_version=versions["trust_matrix_version"],
            supplement_version=versions["supplement_version"],
        )
        gold = GoldRecord(npi=row["npi"], gold_version="gold-sha256-000000000000", values=row)
        plan = build_search_plan(state, rules, frozenset({SourceId.CAQH}), gold)
        for task in plan.tasks:
            request = EvidenceRequest(
                case_id=state.case_id,
                npi=state.npi,
                gold_version=state.gold_version,
                trust_matrix_version=state.trust_matrix_version,
                supplement_version=state.supplement_version,
                correlation_id=f"case-b9:{task.task_id}",
                task=task,
            )
            bundle = run_async(adapter.fetch(request))
            statuses.update(a.status for a in bundle.assertions)
    assert statuses[_S.FOUND] > 0
    assert statuses[_S.NOT_FOUND] > 0


# --- B10-B13: agreed in the Part B plan ---


def test_b10_unavailable_bundle() -> None:
    request = _request(PROVIDER_1, _LOC, ("phone", "website"))

    bundle = unavailable_bundle(request, SourceId.CAQH, "caqh-v1", "CAQH: source file not found")

    assert [(a.field_name, a.status) for a in bundle.assertions] == [
        ("phone", _S.UNAVAILABLE),
        ("website", _S.UNAVAILABLE),
    ]
    for item in bundle.assertions:
        assert item.status_detail == "CAQH: source file not found"
        assert item.url_or_identifier == "caqh:unavailable"
        assert item.adapter_version == "caqh-v1"
        assert item.raw_value is None
    assert bundle.correlation_id == request.correlation_id
    assert bundle.data_group is _LOC


def test_b11_a_value_over_2000_characters_is_refused(tmp_path: Path) -> None:
    rows = _mini_rows()
    rows[0]["degree"] = "M" * 2001
    folder = _write_caqh(tmp_path / "long", rows)

    with pytest.raises(SourceUnavailable) as err:
        _fetch(_request(PROVIDER_1, _ID, ("degree",)), folder)
    assert str(err.value) == "CAQH: value for degree is longer than 2000 characters"


def test_b12_a_bad_attestation_date_is_refused(tmp_path: Path) -> None:
    rows = _mini_rows()
    rows[0]["attenstation_date"] = "last spring"
    folder = _write_caqh(tmp_path / "date", rows)

    with pytest.raises(SourceUnavailable) as err:
        _fetch(_request(PROVIDER_1, _ID, ("degree",)), folder)
    assert str(err.value) == "CAQH: attestation date is not a date"


def test_b13_an_npi_on_two_rows_is_refused(tmp_path: Path) -> None:
    rows = _mini_rows()
    folder = _write_caqh(tmp_path / "dup", [rows[0], rows[0], rows[1]])

    with pytest.raises(SourceUnavailable) as err:
        _fetch(_request(PROVIDER_1, _ID, ("degree",)), folder)
    assert str(err.value) == "CAQH: more than one row for this NPI"
    assert _fetch(_request(PROVIDER_2, _ID, ("degree",)), folder).assertions[0].raw_value == "DO"


def test_b14_a_missing_attestation_number_is_refused(tmp_path: Path) -> None:
    rows = _mini_rows()
    rows[0]["attestation_number"] = None
    folder = _write_caqh(tmp_path / "no-number", rows)

    with pytest.raises(SourceUnavailable) as err:
        _fetch(_request(PROVIDER_1, _ID, ("degree",)), folder)
    assert str(err.value) == "CAQH: attestation number is missing"
