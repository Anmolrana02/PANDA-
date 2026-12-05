"""Tests for a case's fields and the batch view (spec P1 Part C, spec 09 P1-7/P1-10/P1-12).

Made-up Gold (gold_mini) and the fake case opener. Tests marked `postgres` need
PANDA_TEST_POSTGRES_URL (see conftest.py).
"""

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from common.aio import run_async
from common.states import AgentCaseState, DispatchState
from common.validation_report import ValidationReport
from data_plane.seed.load_seed import GOLD_FILE
from data_plane.stores.report_store import (
    CaseOutcome,
    ReportStoreSettings,
    open_report_store,
    report_id_for,
)
from portal_plane.api.db import Database
from portal_plane.api.main import create_app
from portal_plane.api.services.audit_service import create_audit, send_pending_cases
from portal_plane.api.services.case_opener_client import FakeCaseOpener
from portal_plane.api.settings import PortalSettings
from portal_plane.tests.conftest import GOLD_MINI, TEST_PG_URL, portal_env, query, running_app
from portal_plane.tests.test_review_findings import staged_for

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(not TEST_PG_URL, reason="PANDA_TEST_POSTGRES_URL not set"),
]

SAMPLE = Path(__file__).parents[2] / "common" / "tests" / "fixtures" / "sample_report.json"
NPIS = ["1000000101", "1000000202"]


def _settings(url: str, seed_dir: Path = GOLD_MINI) -> PortalSettings:
    return PortalSettings.from_env(portal_env(url, PANDA_SEED_DIR=str(seed_dir)))


class World:
    """An audit of 2 made-up providers, created and (unless told not to) sent."""

    def __init__(self, url: str, seed_dir: Path = GOLD_MINI, send: bool = True) -> None:
        self.url = url
        self.settings = _settings(url, seed_dir)
        self.fake = FakeCaseOpener()

        async def setup() -> str:
            database = Database(self.settings)
            try:
                async with database.sessions() as session:
                    audit = await create_audit(session, self.settings, name="W", npis=NPIS)
                if send:
                    await send_pending_cases(database.sessions, self.fake, audit.audit_id)
                return audit.audit_id
            finally:
                await database.close()

        self.audit_id = run_async(setup())
        rows = query(
            url,
            "SELECT case_id, agent_case_id, batch_id FROM audit_cases "
            "WHERE audit_id = %s ORDER BY position",
            self.audit_id,
        )
        self.case_ids = [row[0] for row in rows]
        self.agent_ids = [row[1] for row in rows]
        self.batch_id = rows[0][2]

    def progress(self, index: int, **values: Any) -> None:
        self.fake.set_progress(self.agent_ids[index], **values)

    def save_report(self, index: int) -> None:
        agent_case_id = self.agent_ids[index]
        data: dict[str, Any] = json.loads(SAMPLE.read_text(encoding="utf-8"))
        data.update(case_id=agent_case_id, report_id=report_id_for(agent_case_id))
        report = ValidationReport.model_validate(data)
        outcome = CaseOutcome(route="needs_review", case_score=0.71, coverage=0.8)

        async def save() -> None:
            settings = ReportStoreSettings(database_url=SecretStr(self.url))
            async with open_report_store(settings) as store:
                await store.save(report, outcome)
                await store.save_staged_actions(agent_case_id, staged_for(report))

        run_async(save())

    def get(self, path: str) -> Any:
        async def go() -> Any:
            app = create_app(self.settings, case_opener=self.fake)
            async with running_app(app) as client:
                return await client.get(path)

        return run_async(go())

    def fields(self, index: int = 0) -> Any:
        response = self.get(f"/api/v1/cases/{self.case_ids[index]}/fields")
        assert response.status_code == 200, response.text
        return response.json()


def _ago(seconds: int) -> datetime:
    return datetime.now(UTC) - timedelta(seconds=seconds)


def test_c6_not_sent(migrated_url: str) -> None:
    world = World(migrated_url, send=False)
    body = world.fields()
    assert (body["state"], body["pending_step"]) == ("pending", "start_being_tried")
    assert body["findings"] == []
    assert body["npi"] == NPIS[0]


def test_c7_dispatch_pending(migrated_url: str) -> None:
    world = World(migrated_url)
    world.progress(0, agent_state=AgentCaseState.CREATED, dispatch_state=DispatchState.PENDING)
    body = world.fields()
    assert (body["state"], body["pending_step"]) == ("pending", "waiting_for_worker")


def test_dispatching_before_the_agent_starts_is_still_waiting(migrated_url: str) -> None:
    world = World(migrated_url)
    world.progress(0, agent_state=AgentCaseState.CREATED, dispatch_state=DispatchState.DISPATCHING)
    assert world.fields()["pending_step"] == "waiting_for_worker"


def test_c8_agent_working_while_dispatching(migrated_url: str) -> None:
    """Spec 09 P1-12: the case opener stays DISPATCHING for the whole run."""
    world = World(migrated_url)
    world.progress(
        0, agent_state=AgentCaseState.VALIDATING, dispatch_state=DispatchState.DISPATCHING
    )
    body = world.fields()
    assert (body["state"], body["pending_step"]) == ("pending", "worker_on_it")


def test_c9_results_arriving(migrated_url: str) -> None:
    world = World(migrated_url)
    world.progress(
        0,
        agent_state=AgentCaseState.HITL_PENDING,
        dispatch_state=DispatchState.DONE,
        finished_at=_ago(60),
    )
    body = world.fields()
    assert (body["state"], body["pending_step"]) == ("pending", "results_arriving")


def test_c10_finished_without_a_report(migrated_url: str) -> None:
    world = World(migrated_url)
    world.progress(
        0,
        agent_state=AgentCaseState.HITL_PENDING,
        dispatch_state=DispatchState.DONE,
        finished_at=_ago(400),
    )
    body = world.fields()
    assert (body["state"], body["failure_reason"]) == ("failed", "finished without a report")
    assert body["pending_step"] is None


def test_c11_exhausted_and_send_failed(migrated_url: str) -> None:
    world = World(migrated_url)
    world.progress(
        0,
        agent_state=AgentCaseState.CREATED,
        dispatch_state=DispatchState.EXHAUSTED,
        failure_reason="SourceError: every attempt failed",
    )
    body = world.fields()
    assert (body["state"], body["failure_reason"]) == (
        "failed",
        "SourceError: every attempt failed",
    )

    unsent = World(migrated_url, send=False)
    unsent.fake.fail_call(1, "gold version changed")

    async def send() -> None:
        database = Database(unsent.settings)
        try:
            await send_pending_cases(database.sessions, unsent.fake, unsent.audit_id)
        finally:
            await database.close()

    run_async(send())
    body = unsent.fields()
    assert (body["state"], body["failure_reason"]) == ("failed", "gold version changed")


def test_c12_ready_with_outcome_and_findings(migrated_url: str) -> None:
    world = World(migrated_url)
    world.save_report(0)
    body = world.fields()
    assert body["state"] == "ready"
    assert body["pending_step"] is None
    assert (body["route"], body["case_score"], body["coverage"]) == ("needs_review", 0.71, 0.8)
    assert body["staged_count"] == 4
    assert len(body["findings"]) == 6
    first = body["findings"][0]
    assert first["field"] == "degree"
    assert first["editable"] is False  # the batch is still OPEN
    assert first["review_state"] == "NO_ACTION_NEEDED"


def test_c13_reads_never_open_cases(migrated_url: str) -> None:
    world = World(migrated_url)
    opened = len(world.fake.open_calls)
    world.fields(0)
    world.fields(0)
    world.progress(1, agent_state=AgentCaseState.ROUTING, dispatch_state=DispatchState.DISPATCHING)
    world.fields(1)
    world.save_report(0)
    world.fields(0)
    assert len(world.fake.open_calls) == opened


def test_c14_batch_view_with_a_provider_gone_from_gold(migrated_url: str, tmp_path: Path) -> None:
    shutil.copy(GOLD_MINI / GOLD_FILE, tmp_path / GOLD_FILE)
    world = World(migrated_url, seed_dir=tmp_path)
    # take the second provider out of Gold after the audit was made
    lines = (tmp_path / GOLD_FILE).read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if not line.startswith(f'"{NPIS[1]},')]
    assert len(kept) == len(lines) - 1
    (tmp_path / GOLD_FILE).write_text("\n".join(kept) + "\n", encoding="utf-8")

    response = world.get(f"/api/v1/batches/{world.batch_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "OPEN"
    assert body["audit_name"] == "W"
    assert body["position"] == 1
    assert body["progress"] == {"done": 0, "total": 2}
    cases = body["cases"]
    assert [case["npi"] for case in cases] == NPIS
    assert cases[0]["name"] == "Jamie Example"
    assert cases[1]["name"] is None
    assert cases[1]["npi_type"] is None
    assert cases[0]["send_state"] == "SENT"
    assert cases[0]["fully_actioned"] is False

    # and that case's fields now say it is not in the directory (C2 row 1)
    assert world.fields(1)["state"] == "not_in_directory"


def test_case_opener_unreachable_is_503(migrated_url: str) -> None:
    world = World(migrated_url)
    world.fake.cases.clear()  # progress calls now raise
    world.fake.progress_unavailable = True
    response = world.get(f"/api/v1/cases/{world.case_ids[0]}/fields")
    assert response.status_code == 503
    assert response.json()["code"] == "STORE_UNAVAILABLE"


def test_case_unknown_to_the_case_opener_fails(migrated_url: str) -> None:
    world = World(migrated_url)
    world.fake.cases.clear()
    body = world.fields()
    assert body["state"] == "failed"
    assert body["failure_reason"] == "the case opener has no record of this case"


@pytest.mark.parametrize("path", ["/api/v1/cases/pcase-nothing/fields", "/api/v1/batches/bat-x"])
def test_unknown_case_or_batch_is_404(migrated_url: str, path: str) -> None:
    world = World(migrated_url, send=False)
    response = world.get(path)
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"
