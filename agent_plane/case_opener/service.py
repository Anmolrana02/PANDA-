"""Opens cases and reports how they are going (spec 07-infra Part B).

A new case checks the NPI against Gold, pins the Gold, trust-matrix and
supplement versions and is recorded as PENDING; the dispatcher (Part C) runs it.
Error messages show an NPI's last four digits at most.
"""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

from agent_plane.graph.run_case_graph import new_case_id
from common.case_opener_contract import (
    CaseOpenerErrorCode,
    CaseProgress,
    OpenCaseRequest,
    OpenCaseResponse,
)
from common.states import AgentCaseState
from data_plane.seed.load_seed import rule_versions
from data_plane.stores.case_registry import AgentCaseRow, CaseRegistry, NewAgentCase
from data_plane.stores.directory_store import ProviderNotInDirectory, get_gold_record

__all__ = ["CaseOpenerFailure", "CaseOpenerService", "ReadStatus"]

ReadStatus = Callable[[str], Awaitable[AgentCaseState | None]]
_Code = CaseOpenerErrorCode


class CaseOpenerFailure(Exception):
    """A request that is refused; `code` and the message go to the caller."""

    def __init__(self, code: CaseOpenerErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class CaseOpenerService:
    def __init__(
        self,
        registry: CaseRegistry,
        seed_dir: Path,
        trust_path: Path,
        supplement_path: Path,
        read_status: ReadStatus,
    ) -> None:
        self._registry = registry
        self._seed_dir = seed_dir
        self._trust_path = trust_path
        self._supplement_path = supplement_path
        self._read_status = read_status

    async def open(self, request: OpenCaseRequest) -> OpenCaseResponse:
        """One case per request id: a repeated request gets its case back, whatever changed."""
        existing = await self._registry.get_by_request(request.request_id)
        if existing is not None:
            return _existing(existing, request)
        case = await asyncio.to_thread(self._new_case, request)  # reads the CSVs
        row, created = await self._registry.create_or_get(case)
        if not created:  # another call with this request id got there first
            return _existing(row, request)
        return OpenCaseResponse(agent_case_id=row.case_id, created=True)

    def _new_case(self, request: OpenCaseRequest) -> NewAgentCase:
        try:
            gold = get_gold_record(request.npi, self._seed_dir)
        except ProviderNotInDirectory as error:
            raise CaseOpenerFailure(_Code.NOT_IN_DIRECTORY, str(error)) from None
        if request.gold_version is not None and request.gold_version != gold.gold_version:
            raise CaseOpenerFailure(
                _Code.GOLD_VERSION_CHANGED, "the directory changed since this version was shown"
            )
        return NewAgentCase(
            case_id=new_case_id(),
            request_id=request.request_id,
            npi=request.npi,
            gold_version=gold.gold_version,
            **rule_versions(self._trust_path, self._supplement_path),
        )

    async def progress(self, case_id: str) -> CaseProgress:
        """The registry's row, with the agent state read from the checkpoint (D4)."""
        row = await self._registry.get(case_id)
        if row is None:
            raise CaseOpenerFailure(_Code.NOT_FOUND, "no such case")
        status = await self._read_status(case_id)
        return CaseProgress(
            agent_case_id=row.case_id,
            agent_state=status or AgentCaseState.CREATED,
            dispatch_state=row.dispatch_state,
            attempts=row.attempts,
            failure_reason=row.failure_reason,
            finished_at=row.finished_at,
        )


def _existing(row: AgentCaseRow, request: OpenCaseRequest) -> OpenCaseResponse:
    if row.npi != request.npi:
        raise CaseOpenerFailure(
            _Code.REQUEST_ID_REUSED, "this request id was already used for another provider"
        )
    return OpenCaseResponse(agent_case_id=row.case_id, created=False)
