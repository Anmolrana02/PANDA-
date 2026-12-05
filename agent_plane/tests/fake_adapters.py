"""A fake source adapter for tests: no file, no network.

It returns one NO_VALUE assertion per task field. It can wait (per task), fail,
change a field of the bundle it returns, record the order tasks finish in, and
count how many fetches run at the same time.
"""

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from agent_plane.evs.adapters.base import EvidenceRequest, SourceAdapter, make_bundle
from common.evidence import (
    AssertionStatus,
    EvidenceAssertion,
    EvidenceBundle,
    QualityLabel,
    SourceId,
)


class RunCounter:
    """How many fetches run at once, and the most there ever were."""

    def __init__(self) -> None:
        self.now = 0
        self.peak = 0

    def enter(self) -> None:
        self.now += 1
        self.peak = max(self.peak, self.now)

    def leave(self) -> None:
        self.now -= 1


class FakeAdapter:
    """A SourceAdapter that answers NO_VALUE for every field."""

    adapter_version = "fake-v1"

    def __init__(
        self,
        source_id: SourceId,
        *,
        delays: Mapping[str, float] | None = None,
        error: BaseException | None = None,
        change: Mapping[str, Any] | None = None,
        finished: list[str] | None = None,
        counter: RunCounter | None = None,
    ) -> None:
        self.source_id = source_id
        self.delays = delays or {}
        self.error = error
        self.change = change
        self.finished = finished
        self.counter = counter
        self.requests: list[EvidenceRequest] = []

    async def fetch(self, request: EvidenceRequest) -> EvidenceBundle:
        self.requests.append(request)
        if self.counter:
            self.counter.enter()
        try:
            await asyncio.sleep(self.delays.get(request.task.task_id, 0))
            if self.error is not None:
                raise self.error
            bundle = _no_value_bundle(request, self.source_id)
            if self.finished is not None:
                self.finished.append(request.task.task_id)
            return bundle.model_copy(update=dict(self.change)) if self.change else bundle
        finally:
            if self.counter:
                self.counter.leave()


def _no_value_bundle(request: EvidenceRequest, source_id: SourceId) -> EvidenceBundle:
    now = datetime.now(UTC)
    assertions = [
        EvidenceAssertion(
            case_id=request.case_id,
            npi=request.npi,
            field_name=name,
            data_group=request.task.data_group,
            source_id=source_id,
            raw_value=None,
            status=AssertionStatus.NO_VALUE,
            url_or_identifier=f"{source_id.value}:fake",
            retrieved_at=now,
            quality_label=QualityLabel.STATED,
            adapter_version=FakeAdapter.adapter_version,
        )
        for name in request.task.fields
    ]
    return make_bundle(request, source_id, assertions, now)


def fake_adapters() -> dict[SourceId, SourceAdapter]:
    """Fakes for the two sources the planner can plan today."""
    return {source: FakeAdapter(source) for source in (SourceId.CAQH, SourceId.NPPES)}
