"""Run one adapter for one request and turn a source failure into UNAVAILABLE evidence (spec 03 D1).

A SourceUnavailable from the adapter becomes a bundle of UNAVAILABLE
assertions with the reason (decision 17): the case goes on. Any other
exception is a bug in our code and goes up unchanged, so the case stops and
stays resumable (02b). Adapters run in-process for now; in Phase 7 this is
where the Service Bus round trip goes.
"""

from agent_plane.evs.adapters.base import (
    EvidenceRequest,
    SourceAdapter,
    SourceUnavailable,
    unavailable_bundle,
)
from common.evidence import EvidenceBundle

__all__ = ["retrieve"]


async def retrieve(adapter: SourceAdapter, request: EvidenceRequest) -> EvidenceBundle:
    """The adapter's bundle for the request, checked to be for that request."""
    source = request.task.source_id
    try:
        bundle = await adapter.fetch(request)
    except SourceUnavailable as error:
        return unavailable_bundle(request, source, adapter.adapter_version, str(error))
    expected = {
        "case_id": request.case_id,
        "source_id": source,
        "data_group": request.task.data_group,
        "correlation_id": request.correlation_id,
    }
    for name, value in expected.items():
        if getattr(bundle, name) != value:
            raise ValueError(f"{source.value} adapter returned a bundle with a different {name}")
    return bundle
