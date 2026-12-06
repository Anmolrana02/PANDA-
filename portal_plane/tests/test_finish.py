"""Tests for Finish Batch and Expert Review (spec P1 Part E).

Made-up Gold (gold_mini), the sample report (4 staged keys per case) and the
fake case opener. All need PANDA_TEST_POSTGRES_URL (see conftest.py).
"""

import asyncio
from typing import Any

import pytest
from pydantic import SecretStr

from common.aio import run_async
from data_plane.stores.report_store import ReportStoreSettings, open_report_store
from portal_plane.api.main import create_app
from portal_plane.tests.conftest import TEST_PG_URL, query, running_app
from portal_plane.tests.test_actions import (
    PHONE_KEY,
    STAGED_KEYS,
    batch_state,
    call,
    save,
    set_batch_state,
    take,
)
from portal_plane.tests.test_case_fields import World

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set"),
]

ESCALATED = STAGED_KEYS[1:3]  # PHONE_KEY and the reported location's practice_locations row


def finish(world: World) -> Any:
    return call(world, "POST", f"/api/v1/batches/{world.batch_id}/finish")


def both_reported(url: str) -> World:
    world = World(url)
    world.save_report(0)
    world.save_report(1)
    take(world)
    return world


def decide_all(world: World, escalate: list[str] | None = None) -> None:
    """A decision on every staged key of both cases; `escalate` keys of case 0 are escalated."""
    chosen = escalate or []
    for index in (0, 1):
        for key in STAGED_KEYS:
            decision = "ESCALATE" if index == 0 and key in chosen else "OUTREACH"
            response = save(world, decision, key=key, index=index)
            assert response.status_code == 201, response.text


def drop_staged(world: World, index: int) -> None:
    """Make a case auto-confirmed: its report stays, nothing needs a decision."""

    async def go() -> None:
        settings = ReportStoreSettings(database_url=SecretStr(world.url))
        async with open_report_store(settings) as store:
            await store.save_staged_actions(world.agent_ids[index], [])

    run_async(go())


def batch_row(world: World) -> tuple[Any, ...]:
    return tuple(
        query(
            world.url,
            "SELECT state, reviewer_decided_at, closed_at FROM audit_batches WHERE batch_id = %s",
            world.batch_id,
        )[0]
    )


def expert_rows(world: World) -> list[tuple[Any, ...]]:
    return query(
        world.url,
        "SELECT case_id, finding_key FROM expert_review_findings WHERE batch_id = %s "
        "ORDER BY finding_key",
        world.batch_id,
    )


def to_expert_review(world: World) -> None:
    decide_all(world, escalate=ESCALATED)
    response = finish(world)
    assert response.status_code == 200, response.text
    assert response.json()["batch"]["state"] == "EXPERT_REVIEW"


# --- E1 first finish ---


def test_e1_one_key_without_a_decision(migrated_url: str) -> None:
    other = both_reported(migrated_url)  # case 1 leaves PHONE_KEY undecided
    for index in (0, 1):
        for key in STAGED_KEYS:
            if index == 1 and key == PHONE_KEY:
                continue
            assert save(other, "OUTREACH", key=key, index=index).status_code == 201
    response = finish(other)
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "BATCH_INCOMPLETE"
    assert body["missing"] == [
        {"case_id": other.case_ids[1], "report_missing": False, "keys": [PHONE_KEY]}
    ]
    assert batch_state(other) == "IN_PROGRESS"
    assert expert_rows(other) == []


def test_e2_a_case_with_no_report(migrated_url: str) -> None:
    world = World(migrated_url)
    world.save_report(0)
    take(world)
    for key in STAGED_KEYS:
        assert save(world, "OUTREACH", key=key).status_code == 201
    response = finish(world)
    assert response.status_code == 409
    assert response.json()["missing"] == [
        {"case_id": world.case_ids[1], "report_missing": True, "keys": []}
    ]
    state, decided_at, closed_at = batch_row(world)
    assert (state, decided_at, closed_at) == ("IN_PROGRESS", None, None)


def test_e3_all_decided_none_escalated_closes(migrated_url: str) -> None:
    world = both_reported(migrated_url)
    decide_all(world)
    response = finish(world)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["batch"]["state"] == "CLOSED"
    assert body["batch"]["progress"] == {"done": 2, "total": 2}
    assert body["expert_review_keys"] == []
    state, decided_at, closed_at = batch_row(world)
    assert state == "CLOSED"
    assert decided_at is not None
    assert closed_at is not None


def test_e4_two_escalated_go_to_expert_review(migrated_url: str) -> None:
    world = both_reported(migrated_url)
    decide_all(world, escalate=ESCALATED)
    response = finish(world)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["batch"]["state"] == "EXPERT_REVIEW"
    assert sorted(item["finding_key"] for item in body["expert_review_keys"]) == sorted(ESCALATED)
    assert {item["case_id"] for item in body["expert_review_keys"]} == {world.case_ids[0]}
    assert expert_rows(world) == sorted((world.case_ids[0], key) for key in ESCALATED)
    state, decided_at, closed_at = batch_row(world)
    assert (state, decided_at is not None, closed_at) == ("EXPERT_REVIEW", True, None)


def test_e5_expert_review_save_outside_the_set(migrated_url: str) -> None:
    world = both_reported(migrated_url)
    to_expert_review(world)
    response = save(world, "MODIFY", key=STAGED_KEYS[0], value="X1")
    assert response.status_code == 409
    assert response.json()["code"] == "BATCH_READ_ONLY"


# --- E2 second finish ---


def test_e6_a_captured_key_still_escalated(migrated_url: str) -> None:
    world = both_reported(migrated_url)
    to_expert_review(world)
    assert save(world, "MODIFY", key=PHONE_KEY, value="(413) 555-0122").status_code == 201
    response = finish(world)
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "BATCH_INCOMPLETE"
    assert body["missing"] == [
        {"case_id": world.case_ids[0], "report_missing": False, "keys": [ESCALATED[1]]}
    ]
    assert batch_state(world) == "EXPERT_REVIEW"


def test_e7_both_captured_keys_modified_in_expert_stage_closes(migrated_url: str) -> None:
    world = both_reported(migrated_url)
    to_expert_review(world)
    for key in ESCALATED:
        assert save(world, "MODIFY", key=key, value="checked value").status_code == 201
    response = finish(world)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["batch"]["state"] == "CLOSED"
    assert body["expert_review_keys"] == []
    assert batch_row(world)[2] is not None


def test_e8_closed_batch_refuses_finish_and_save(migrated_url: str) -> None:
    world = both_reported(migrated_url)
    decide_all(world)
    assert finish(world).status_code == 200
    again = finish(world)
    assert again.status_code == 409
    assert again.json()["code"] == "INVALID_STATE"
    late = save(world, "OUTREACH", key=PHONE_KEY)
    assert late.status_code == 409
    assert late.json()["code"] == "BATCH_READ_ONLY"


def test_e9_auto_confirmed_cases_close_an_assigned_batch(migrated_url: str) -> None:
    world = World(migrated_url)
    for index in (0, 1):
        world.save_report(index)
        drop_staged(world, index)
    take(world)
    response = finish(world)
    assert response.status_code == 200, response.text
    assert response.json()["batch"]["state"] == "CLOSED"
    assert response.json()["batch"]["progress"] == {"done": 2, "total": 2}
    assert query(
        migrated_url,
        "SELECT fully_actioned FROM audit_cases WHERE batch_id = %s",
        world.batch_id,
    ) == [(True,), (True,)]


def test_e10_two_finishes_at_once(migrated_url: str) -> None:
    world = both_reported(migrated_url)
    decide_all(world, escalate=ESCALATED)
    path = f"/api/v1/batches/{world.batch_id}/finish"

    async def go() -> list[Any]:
        app = create_app(world.settings, case_opener=world.fake)
        async with running_app(app) as client:
            return list(await asyncio.gather(client.post(path), client.post(path)))

    codes = sorted(response.status_code for response in run_async(go()))
    assert codes == [200, 409]
    assert len(expert_rows(world)) == 2
    assert batch_state(world) == "EXPERT_REVIEW"


# --- other states and errors ---


@pytest.mark.parametrize("state", ["OPEN", "REVIEWER_DECIDED"])
def test_finish_in_a_state_that_cannot_finish(migrated_url: str, state: str) -> None:
    world = World(migrated_url)
    set_batch_state(world, state)
    response = finish(world)
    assert response.status_code == 409
    assert response.json()["code"] == "INVALID_STATE"
    assert batch_state(world) == state


def test_finish_unknown_batch(migrated_url: str) -> None:
    world = World(migrated_url)
    response = call(world, "POST", "/api/v1/batches/bat-nope/finish")
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_a_review_stage_decision_does_not_settle_expert_review(migrated_url: str) -> None:
    world = both_reported(migrated_url)
    to_expert_review(world)
    # nothing decided in stage EXPERT: the earlier ESCALATE rows are the latest
    response = finish(world)
    assert response.status_code == 409
    keys = response.json()["missing"][0]["keys"]
    assert sorted(keys) == sorted(ESCALATED)
