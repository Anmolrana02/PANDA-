"""Tests for taking a batch, saving decisions, history and retry (spec P1 Part D).

Made-up Gold (gold_mini), the sample report and the fake case opener. All need
PANDA_TEST_POSTGRES_URL (see conftest.py).
"""

from typing import Any

import psycopg
import pytest

from common.aio import run_async
from common.states import AgentCaseState, DispatchState
from portal_plane.api.main import create_app
from portal_plane.tests.conftest import TEST_PG_URL, query, running_app
from portal_plane.tests.test_case_fields import World

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set"),
]

ADDR = "addr:22 elm st|springfield ma 01103"


def _key(field: str, location: str) -> str:
    from common.finding_key import FindingKey

    return FindingKey(field, "HPHC", location).to_str()


PHONE_KEY = _key("phone", "PL-0001")
STAGED_KEYS = [
    _key("license_number", "provider"),
    PHONE_KEY,
    _key("practice_locations", ADDR),
    _key("phone", ADDR),
]


def execute(url: str, sql: str, *params: Any) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(sql.encode(), params or None)


def call(
    world: World,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    params: dict[str, str] | None = None,
) -> Any:
    async def go() -> Any:
        app = create_app(world.settings, case_opener=world.fake)
        async with running_app(app) as client:
            return await client.request(method, path, json=body, params=params)

    return run_async(go())


def take(world: World) -> Any:
    return call(world, "POST", f"/api/v1/batches/{world.batch_id}/take")


def save(
    world: World,
    decision: str,
    key: str = PHONE_KEY,
    value: str | None = None,
    feedback: str | None = None,
    index: int = 0,
) -> Any:
    body = {"finding_key": key, "decision": decision, "decided_value": value, "feedback": feedback}
    return call(world, "POST", f"/api/v1/cases/{world.case_ids[index]}/actions", body)


def history(world: World, key: str, index: int = 0) -> Any:
    case_id = world.case_ids[index]
    return call(world, "GET", f"/api/v1/cases/{case_id}/history", params={"finding_key": key})


def ready(url: str) -> World:
    world = World(url)
    world.save_report(0)
    return world


def batch_state(world: World) -> str:
    return str(
        query(world.url, "SELECT state FROM audit_batches WHERE batch_id = %s", world.batch_id)[0][
            0
        ]
    )


def set_batch_state(world: World, state: str) -> None:
    execute(
        world.url, "UPDATE audit_batches SET state = %s WHERE batch_id = %s", state, world.batch_id
    )


# --- D1 take ---


def test_d10_take_open_then_again(migrated_url: str) -> None:
    world = World(migrated_url)
    response = take(world)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "ASSIGNED"
    assert body["assignee"] == world.settings.reviewer
    assert body["batch_id"] == world.batch_id
    again = take(world)
    assert again.status_code == 409
    assert again.json()["code"] == "INVALID_STATE"


def test_take_closed_batch_is_409(migrated_url: str) -> None:
    world = World(migrated_url)
    set_batch_state(world, "CLOSED")
    assert take(world).json()["code"] == "INVALID_STATE"


# --- D2 save ---


def test_d5_save_on_open_batch(migrated_url: str) -> None:
    world = ready(migrated_url)
    response = save(world, "OUTREACH")
    assert response.status_code == 409
    assert response.json()["code"] == "BATCH_NOT_TAKEN"


def test_d6_save_outreach(migrated_url: str) -> None:
    world = ready(migrated_url)
    take(world)
    response = save(world, "OUTREACH", feedback="  call the office  ")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["finding"]["finding_key"] == PHONE_KEY
    assert body["finding"]["review_state"] == "FLAGGED_FOR_OUTREACH"
    assert body["finding"]["latest_action"]["feedback"] == "call the office"
    assert body["progress"] == {"done": 0, "total": 2}
    rows = query(
        migrated_url,
        "SELECT stage, decision, decided_value, baseline_value, recommended_value, "
        "validation_status, confidence_score, agent_case_id, reviewer FROM audit_actions",
    )
    assert rows == [
        (
            "REVIEW",
            "OUTREACH",
            None,
            "(413) 555-0100",
            "(413) 555-0199",
            "DISCREPANCY",
            0.42,
            world.agent_ids[0],
            world.settings.reviewer,
        )
    ]
    assert batch_state(world) == "IN_PROGRESS"


def test_d7_history_oldest_first_and_fields_show_latest(migrated_url: str) -> None:
    world = ready(migrated_url)
    take(world)
    assert save(world, "MODIFY", value="(413) 555-0111").status_code == 201
    assert save(world, "OUTREACH").status_code == 201
    response = history(world, PHONE_KEY)
    assert response.status_code == 200
    items = response.json()
    assert [item["decision"] for item in items] == ["MODIFY", "OUTREACH"]
    assert items[0]["decided_value"] == "(413) 555-0111"
    assert items[0]["stage"] == "REVIEW"
    phone = next(f for f in world.fields()["findings"] if f["finding_key"] == PHONE_KEY)
    assert phone["latest_action"]["decision"] == "OUTREACH"


def test_history_of_a_key_without_actions_is_empty(migrated_url: str) -> None:
    world = ready(migrated_url)
    response = history(world, _key("degree", "provider"))
    assert response.status_code == 200
    assert response.json() == []


def test_d8_key_not_in_the_report(migrated_url: str) -> None:
    world = ready(migrated_url)
    take(world)
    response = save(world, "OUTREACH", key=_key("website", "PL-0001"))
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_d9_fully_actioned_after_the_last_staged_key(migrated_url: str) -> None:
    world = ready(migrated_url)
    take(world)
    for key in STAGED_KEYS[:3]:
        assert save(world, "OUTREACH", key=key).status_code == 201
    assert query(
        migrated_url, "SELECT fully_actioned FROM audit_cases WHERE case_id = %s", world.case_ids[0]
    ) == [(False,)]
    response = save(world, "ESCALATE", key=STAGED_KEYS[3])
    assert response.status_code == 201
    assert response.json()["progress"] == {"done": 1, "total": 2}
    assert query(
        migrated_url, "SELECT fully_actioned FROM audit_cases WHERE case_id = %s", world.case_ids[0]
    ) == [(True,)]


def test_accept_saves_the_recommendation_not_the_sent_value(migrated_url: str) -> None:
    world = ready(migrated_url)
    take(world)
    response = save(world, "ACCEPT", value="something else")
    assert response.status_code == 201
    assert response.json()["finding"]["latest_action"]["decided_value"] == "(413) 555-0199"


def test_bad_key_text_is_422(migrated_url: str) -> None:
    world = ready(migrated_url)
    take(world)
    response = save(world, "OUTREACH", key="not a key")
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_INPUT"
    assert history(world, "not a key").status_code == 422


def test_no_report_yet_is_409(migrated_url: str) -> None:
    world = World(migrated_url)
    take(world)
    response = save(world, "OUTREACH")
    assert response.status_code == 409
    assert response.json()["code"] == "REPORT_NOT_READY"


def test_modify_blank_is_refused_without_echo(migrated_url: str) -> None:
    world = ready(migrated_url)
    take(world)
    response = save(world, "MODIFY", value="   ", feedback="secret-ish words")
    assert response.status_code == 422
    assert response.json()["code"] == "DECISION_NOT_ALLOWED"
    assert "secret-ish" not in response.text
    assert query(migrated_url, "SELECT count(*) FROM audit_actions") == [(0,)]


def test_accept_not_allowed_on_cannot_be_verified(migrated_url: str) -> None:
    world = ready(migrated_url)
    take(world)
    response = save(world, "ACCEPT", key=STAGED_KEYS[0])
    assert response.status_code == 422
    assert response.json()["code"] == "DECISION_NOT_ALLOWED"


@pytest.mark.parametrize("state", ["CLOSED", "REVIEWER_DECIDED"])
def test_closed_batch_is_read_only(migrated_url: str, state: str) -> None:
    world = ready(migrated_url)
    set_batch_state(world, state)
    response = save(world, "OUTREACH")
    assert response.status_code == 409
    assert response.json()["code"] == "BATCH_READ_ONLY"


def test_expert_review_only_captured_keys_in_stage_expert(migrated_url: str) -> None:
    world = ready(migrated_url)
    set_batch_state(world, "EXPERT_REVIEW")
    execute(
        migrated_url,
        "INSERT INTO expert_review_findings (batch_id, case_id, finding_key, captured_at) "
        "VALUES (%s, %s, %s, now())",
        world.batch_id,
        world.case_ids[0],
        PHONE_KEY,
    )
    outside = save(world, "OUTREACH", key=STAGED_KEYS[0])
    assert outside.status_code == 409
    assert outside.json()["code"] == "BATCH_READ_ONLY"
    escalate = save(world, "ESCALATE")
    assert escalate.status_code == 422
    assert escalate.json()["code"] == "DECISION_NOT_ALLOWED"
    inside = save(world, "MODIFY", value="(413) 555-0122")
    assert inside.status_code == 201
    assert query(migrated_url, "SELECT stage FROM audit_actions") == [("EXPERT",)]
    assert batch_state(world) == "EXPERT_REVIEW"


def test_unknown_decision_is_422(migrated_url: str) -> None:
    world = ready(migrated_url)
    take(world)
    response = save(world, "APPROVE")
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_INPUT"


# --- D6 retry ---


def _send_failed_world(url: str) -> World:
    from portal_plane.api.db import Database
    from portal_plane.api.services.audit_service import send_pending_cases

    world = World(url, send=False)
    world.fake.fail_call(1, "case opener unavailable")

    async def send() -> None:
        database = Database(world.settings)
        try:
            await send_pending_cases(database.sessions, world.fake, world.audit_id)
        finally:
            await database.close()

    run_async(send())
    return world


def _case_row(world: World, index: int = 0) -> tuple[Any, ...]:
    return query(
        world.url,
        "SELECT send_state, send_attempts, agent_case_id, send_error FROM audit_cases "
        "WHERE case_id = %s",
        world.case_ids[index],
    )[0]


def retry(world: World, index: int = 0) -> Any:
    return call(world, "POST", f"/api/v1/cases/{world.case_ids[index]}/retry")


def test_d11_retry_send_failed(migrated_url: str) -> None:
    world = _send_failed_world(migrated_url)
    assert _case_row(world)[0] == "SEND_FAILED"
    response = retry(world)
    assert response.status_code == 200, response.text
    assert world.fake.open_calls[-1].request_id == f"{world.case_ids[0]}-a2"
    state, attempts, agent_case_id, error = _case_row(world)
    assert (state, attempts, error) == ("SENT", 2, None)
    assert agent_case_id is not None
    assert response.json()["state"] == "pending"


def test_d12_retry_ready_case(migrated_url: str) -> None:
    world = ready(migrated_url)
    response = retry(world)
    assert response.status_code == 409
    assert response.json()["code"] == "NOT_RETRYABLE"


def test_retry_pending_case_is_409(migrated_url: str) -> None:
    world = World(migrated_url)
    assert retry(world).json()["code"] == "NOT_RETRYABLE"


def test_retry_exhausted_links_a_new_agent_case(migrated_url: str) -> None:
    world = World(migrated_url)
    old = world.agent_ids[0]
    world.progress(0, agent_state=AgentCaseState.CREATED, dispatch_state=DispatchState.EXHAUSTED)
    response = retry(world)
    assert response.status_code == 200, response.text
    state, attempts, agent_case_id, _error = _case_row(world)
    assert (state, attempts) == ("SENT", 2)
    assert agent_case_id not in (None, old)


def test_retry_that_fails_keeps_the_old_link(migrated_url: str) -> None:
    world = World(migrated_url)
    old = world.agent_ids[0]
    world.progress(0, agent_state=AgentCaseState.CREATED, dispatch_state=DispatchState.EXHAUSTED)
    world.fake.fail_next("gold version changed")
    response = retry(world)
    assert response.status_code == 200
    assert (response.json()["state"], response.json()["failure_reason"]) == (
        "failed",
        "gold version changed",
    )
    assert _case_row(world) == ("SEND_FAILED", 2, old, "gold version changed")


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/cases/pcase-x/actions",
        "/api/v1/cases/pcase-x/retry",
    ],
)
def test_unknown_case_is_404(migrated_url: str, path: str) -> None:
    world = World(migrated_url, send=False)
    body = {
        "finding_key": PHONE_KEY,
        "decision": "OUTREACH",
        "decided_value": None,
        "feedback": None,
    }
    response = call(world, "POST", path, body)
    assert response.status_code == 404
    missing = call(world, "GET", "/api/v1/cases/pcase-x/history", params={"finding_key": PHONE_KEY})
    assert missing.status_code == 404
