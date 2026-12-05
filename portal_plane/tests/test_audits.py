"""Tests for providers, audits and sending cases (spec P1 Part B, spec 09 corrections).

Made-up Gold only (gold_mini, or a copy with more made-up providers). Tests marked
`postgres` need PANDA_TEST_POSTGRES_URL (see conftest.py).
"""

import asyncio
import csv
from pathlib import Path
from typing import Any

import pytest

from common.aio import run_async
from data_plane.seed.load_seed import GOLD_FILE
from data_plane.stores.directory_store import gold_fingerprint
from portal_plane.api.db import Database
from portal_plane.api.main import create_app
from portal_plane.api.services.audit_service import create_audit, send_pending_cases
from portal_plane.api.services.case_opener_client import FakeCaseOpener
from portal_plane.api.settings import PortalConfigError, PortalSettings
from portal_plane.tests.conftest import (
    GOLD_MINI,
    TEST_KEY,
    needs_postgres,
    portal_env,
    query,
    running_app,
)

MINI_NPIS = ["1000000101", "1000000202", "1000000303"]


def _settings(url: str | None = None, seed_dir: Path = GOLD_MINI) -> PortalSettings:
    env = portal_env(PANDA_SEED_DIR=str(seed_dir))
    if url is not None:
        env["DATABASE_URL"] = url
    return PortalSettings.from_env(env)


def _gold_with(tmp_path: Path, count: int) -> Path:
    """A plain-CSV Gold with `count` made-up providers, copies of gold_mini's first row."""
    with (GOLD_MINI / GOLD_FILE).open(encoding="utf-8-sig", newline="") as handle:
        lines = [cells[0] for cells in csv.reader(handle)]
    header, first, *_ = list(csv.reader(lines))
    column = header.index("npi")
    rows = []
    for number in range(count):
        row = list(first)
        row[column] = f"20000{number:05d}"
        rows.append(row)
    with (tmp_path / GOLD_FILE).open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows([header, *rows])
    return tmp_path


def _call(
    settings: PortalSettings,
    method: str,
    path: str,
    body: Any = None,
    opener: FakeCaseOpener | None = None,
) -> Any:
    async def go() -> Any:
        app = create_app(settings, case_opener=opener or FakeCaseOpener())
        async with running_app(app) as client:
            return await client.request(method, path, json=body)

    return run_async(go())


def _new_audit(settings: PortalSettings, npis: list[str], name: str = "Week 1") -> str:
    """An audit made through the service (no background send), so its cases stay NOT_SENT."""

    async def go() -> str:
        database = Database(settings)
        try:
            async with database.sessions() as session:
                audit = await create_audit(session, settings, name=name, npis=npis)
                return audit.audit_id
        finally:
            await database.close()

    return run_async(go())


def _send(settings: PortalSettings, opener: FakeCaseOpener, audit_id: str, times: int = 1) -> None:
    async def go() -> None:
        database = Database(settings)
        try:
            await asyncio.gather(
                *(send_pending_cases(database.sessions, opener, audit_id) for _ in range(times))
            )
        finally:
            await database.close()

    run_async(go())


def _cases(url: str, audit_id: str) -> list[tuple[Any, ...]]:
    return query(
        url,
        "SELECT c.npi, c.send_state, c.send_attempts, c.send_error, c.agent_case_id "
        "FROM audit_cases c JOIN audit_batches b ON b.batch_id = c.batch_id "
        "WHERE c.audit_id = %s ORDER BY b.position, c.position",
        audit_id,
    )


def _count(url: str, table: str) -> int:
    return int(query(url, f"SELECT count(*) FROM {table}")[0][0])


# --- settings (spec 09 P1-3) ---


@pytest.mark.parametrize("name", ["CASE_OPENER_URL", "CASE_OPENER_API_KEY"])
def test_case_opener_settings_required(name: str) -> None:
    env = portal_env()
    del env[name]
    with pytest.raises(PortalConfigError, match=name):
        PortalSettings.from_env(env)


def test_case_opener_key_at_least_16_characters() -> None:
    with pytest.raises(PortalConfigError, match="CASE_OPENER_API_KEY") as caught:
        PortalSettings.from_env(portal_env(CASE_OPENER_API_KEY="short-key"))
    assert "short-key" not in str(caught.value)


def test_case_opener_key_never_shown() -> None:
    settings = PortalSettings.from_env(portal_env())
    assert TEST_KEY not in repr(settings)
    assert TEST_KEY not in str(settings)


def test_seed_dir_from_env() -> None:
    assert _settings().seed_dir == GOLD_MINI


# --- B1 providers ---


def test_b1_search_by_npi_prefix() -> None:
    response = _call(_settings(), "GET", "/api/v1/providers?q=100")
    assert response.status_code == 200
    npis = [item["npi"] for item in response.json()]
    assert npis == MINI_NPIS
    only = _call(_settings(), "GET", "/api/v1/providers?q=1000000202").json()
    assert [item["npi"] for item in only] == ["1000000202"]


def test_b2_search_by_part_of_last_name_any_case() -> None:
    items = _call(_settings(), "GET", "/api/v1/providers?q=exAMP").json()
    assert [item["npi"] for item in items] == ["1000000101"]
    first = items[0]
    assert first["name"] == "Jamie Example"  # middle name "null" left out
    assert first["location_count"] == 2
    assert set(first) == {"npi", "name", "npi_type", "location_count"}


def test_empty_query_gives_first_providers_in_file_order() -> None:
    items = _call(_settings(), "GET", "/api/v1/providers?limit=2").json()
    assert [item["npi"] for item in items] == MINI_NPIS[:2]


@pytest.mark.parametrize("limit", ["0", "101", "many"])
def test_limit_out_of_range(limit: str) -> None:
    response = _call(_settings(), "GET", f"/api/v1/providers?limit={limit}")
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_INPUT"


# --- B2 create audit ---


@needs_postgres
def test_b3_create_audit(migrated_url: str) -> None:
    settings = _settings(migrated_url)
    response = _call(settings, "POST", "/api/v1/audits", {"name": "Week 1", "npis": MINI_NPIS[:2]})
    assert response.status_code == 201
    body = response.json()
    assert body["gold_version"] == gold_fingerprint(GOLD_MINI / GOLD_FILE)
    assert body["representation"] == "HPHC"
    assert body["created_by"] == "tester"
    assert [batch["state"] for batch in body["batches"]] == ["OPEN"]
    cases = body["batches"][0]["cases"]
    assert [case["npi"] for case in cases] == MINI_NPIS[:2]
    assert {case["send_state"] for case in cases} == {"NOT_SENT"}
    assert body["batches"][0]["case_count"] == 2


@needs_postgres
def test_b4_batches_of_twenty_in_order(migrated_url: str, tmp_path: Path) -> None:
    settings = _settings(migrated_url, seed_dir=_gold_with(tmp_path, 45))
    npis = [f"20000{number:05d}" for number in range(45)]
    npis.reverse()  # the given order, not the file order
    response = _call(settings, "POST", "/api/v1/audits", {"name": "Big", "npis": npis})
    assert response.status_code == 201
    batches = response.json()["batches"]
    assert [batch["position"] for batch in batches] == [1, 2, 3]
    assert [len(batch["cases"]) for batch in batches] == [20, 20, 5]
    assert [case["npi"] for batch in batches for case in batch["cases"]] == npis


@needs_postgres
def test_b5_unknown_npi(migrated_url: str) -> None:
    settings = _settings(migrated_url)
    body = {"name": "Week 1", "npis": [MINI_NPIS[0], "1999999994"]}
    response = _call(settings, "POST", "/api/v1/audits", body)
    assert response.status_code == 422
    answer = response.json()
    assert answer["code"] == "NOT_IN_DIRECTORY"
    assert answer["unknown"] == ["...9994"]
    assert "1999999994" not in response.text
    assert MINI_NPIS[0] not in response.text
    assert _count(migrated_url, "audits") == 0
    assert _count(migrated_url, "audit_cases") == 0


@needs_postgres
@pytest.mark.parametrize(
    "body",
    [
        {"name": "Week 1", "npis": [MINI_NPIS[0], MINI_NPIS[0]]},
        {"name": "Week 1", "npis": [f"20000{number:05d}" for number in range(101)]},
        {"name": "   ", "npis": MINI_NPIS[:1]},
        {"name": "Week 1", "npis": []},
        {"name": "Week 1", "npis": ["12345"]},
        {"name": "x" * 201, "npis": MINI_NPIS[:1]},
    ],
)
def test_b6_invalid_input(migrated_url: str, body: dict[str, Any]) -> None:
    response = _call(_settings(migrated_url), "POST", "/api/v1/audits", body)
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_INPUT"
    assert _count(migrated_url, "audits") == 0


@needs_postgres
def test_create_sends_the_cases_in_the_background(migrated_url: str) -> None:
    fake = FakeCaseOpener()
    body = {"name": "Week 1", "npis": MINI_NPIS}
    response = _call(_settings(migrated_url), "POST", "/api/v1/audits", body, opener=fake)
    assert response.status_code == 201
    rows = _cases(migrated_url, response.json()["audit_id"])
    assert [row[1] for row in rows] == ["SENT", "SENT", "SENT"]
    assert [call.npi for call in fake.open_calls] == MINI_NPIS


@needs_postgres
def test_list_and_get_audits(migrated_url: str) -> None:
    settings = _settings(migrated_url)
    first = _new_audit(settings, MINI_NPIS[:1], name="First")
    second = _new_audit(settings, MINI_NPIS, name="Second")
    listed = _call(settings, "GET", "/api/v1/audits").json()
    assert [item["audit_id"] for item in listed] == [second, first]
    assert listed[0]["batch_count"] == 1
    assert listed[0]["case_count"] == 3
    assert listed[0]["batch_states"] == ["OPEN"]
    one = _call(settings, "GET", f"/api/v1/audits/{first}")
    assert one.status_code == 200
    assert one.json()["name"] == "First"
    missing = _call(settings, "GET", "/api/v1/audits/aud-nothing")
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"


# --- B4 sending ---


@needs_postgres
def test_b7_send_every_case(migrated_url: str) -> None:
    settings = _settings(migrated_url)
    audit_id = _new_audit(settings, MINI_NPIS)
    fake = FakeCaseOpener()
    _send(settings, fake, audit_id)
    rows = _cases(migrated_url, audit_id)
    assert [row[1] for row in rows] == ["SENT"] * 3
    assert all(row[4] for row in rows)
    assert all(call.request_id.endswith("-a1") for call in fake.open_calls)
    gold_version = gold_fingerprint(GOLD_MINI / GOLD_FILE)
    assert {call.gold_version for call in fake.open_calls} == {gold_version}


@needs_postgres
def test_b8_one_failure_does_not_stop_the_others(migrated_url: str) -> None:
    settings = _settings(migrated_url)
    audit_id = _new_audit(settings, MINI_NPIS)
    fake = FakeCaseOpener()
    fake.fail_call(2, "case opener unavailable")
    _send(settings, fake, audit_id)
    rows = _cases(migrated_url, audit_id)
    assert [row[1] for row in rows] == ["SENT", "SEND_FAILED", "SENT"]
    assert rows[1][3] == "case opener unavailable"
    assert rows[1][4] is None
    assert [row[2] for row in rows] == [1, 1, 1]


@needs_postgres
def test_b9_sent_case_is_not_sent_again(migrated_url: str) -> None:
    settings = _settings(migrated_url)
    audit_id = _new_audit(settings, MINI_NPIS[:1])
    fake = FakeCaseOpener()
    _send(settings, fake, audit_id)
    _send(settings, fake, audit_id)
    assert len(fake.cases) == 1
    assert len(fake.open_calls) == 1
    assert _cases(migrated_url, audit_id)[0][2] == 1


@needs_postgres
def test_b10_gold_version_changed(migrated_url: str) -> None:
    settings = _settings(migrated_url)
    audit_id = _new_audit(settings, MINI_NPIS[:1])
    fake = FakeCaseOpener()
    fake.fail_call(1, "gold version changed")
    _send(settings, fake, audit_id)
    row = _cases(migrated_url, audit_id)[0]
    assert row[1] == "SEND_FAILED"
    assert row[3] == "gold version changed"


@needs_postgres
def test_two_senders_at_once_open_each_case_once(migrated_url: str) -> None:
    settings = _settings(migrated_url)
    audit_id = _new_audit(settings, MINI_NPIS)
    fake = FakeCaseOpener()
    _send(settings, fake, audit_id, times=2)
    assert sorted(call.npi for call in fake.open_calls) == MINI_NPIS
    assert [row[1] for row in _cases(migrated_url, audit_id)] == ["SENT"] * 3
