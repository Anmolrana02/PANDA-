"""How the graph reaches the evidence sources (spec 07-infra Part C, C2).

Today the adapters run in the same process (decision 006). Part F will add a
Service Bus transport with the same two members, without changing the graph.
"""

from collections.abc import Mapping
from typing import Protocol

from agent_plane.evs.adapters.base import EvidenceRequest, SourceAdapter
from agent_plane.evs.retrieve_core import retrieve
from common.evidence import EvidenceBundle, SourceId

__all__ = ["EvidenceTransport", "InProcessTransport"]


class EvidenceTransport(Protocol):
    @property
    def sources(self) -> frozenset[SourceId]:
        """The sources that can be asked."""
        ...

    async def fetch(self, request: EvidenceRequest) -> EvidenceBundle: ...


class InProcessTransport:
    """Calls the task's adapter here, through `retrieve`."""

    def __init__(self, adapters: Mapping[SourceId, SourceAdapter]) -> None:
        self._adapters = dict(adapters)

    @property
    def sources(self) -> frozenset[SourceId]:
        return frozenset(self._adapters)

    async def fetch(self, request: EvidenceRequest) -> EvidenceBundle:
        return await retrieve(self._adapters[request.task.source_id], request)
