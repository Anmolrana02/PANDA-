"""Request and answer shapes of the portal API (spec P1). Pydantic models only."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict

__all__ = [
    "AuditAnswer",
    "AuditListItem",
    "BatchItem",
    "CaseItem",
    "NewAuditBody",
    "ProviderItem",
]


class _Answer(BaseModel):
    model_config = ConfigDict(frozen=True)


class ProviderItem(_Answer):
    """P1 B1: one Gold provider in a search."""

    npi: str
    name: str
    npi_type: str | None
    location_count: int


class NewAuditBody(BaseModel):
    """P1 B2 body. The rules (lengths, NPI format, repeats) are checked by the service."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    name: str
    npis: list[str]


class CaseItem(_Answer):
    case_id: str
    npi: str
    position: int
    send_state: str
    send_error: str | None


class BatchItem(_Answer):
    batch_id: str
    position: int
    state: str
    assignee: str | None
    case_count: int
    cases: list[CaseItem]


class AuditAnswer(_Answer):
    """P1 B2: one audit with its batches and their cases."""

    audit_id: str
    name: str
    gold_version: str
    representation: str
    created_by: str
    created_at: datetime
    batches: list[BatchItem]


class AuditListItem(_Answer):
    """P1 B2: one line of the audit list."""

    audit_id: str
    name: str
    created_at: datetime
    batch_count: int
    case_count: int
    batch_states: list[str]
