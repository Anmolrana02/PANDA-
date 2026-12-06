"""Request and answer shapes of the portal API (spec P1). Pydantic models only."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

__all__ = [
    "AuditAnswer",
    "AuditListItem",
    "BatchAnswer",
    "BatchCaseItem",
    "BatchItem",
    "CapturedKeyItem",
    "CaseFieldsAnswer",
    "CaseItem",
    "ConfidenceItem",
    "FinishedBatchAnswer",
    "HistoryItem",
    "LatestActionItem",
    "LocationItem",
    "NewActionBody",
    "NewAuditBody",
    "ProgressItem",
    "ProviderItem",
    "ReviewFinding",
    "SavedActionAnswer",
    "SourceItem",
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


# --- Part C: a case's fields and the batch view ---


class LocationItem(_Answer):
    display_address: str
    location_name: str | None
    practice_location_id: str | None


class ConfidenceItem(_Answer):
    """The row's own confidence; never another row's score (guide 5.4)."""

    scored: bool
    score: float | None
    action: str


class SourceItem(_Answer):
    """One source of a finding (the report entry's source summary)."""

    source_id: str
    value: str | None
    url: str
    data_group: str
    quality_label: str
    source_last_update: date | None
    retrieved_at: datetime
    matches_directory: bool | None
    status_detail: str | None


class LatestActionItem(_Answer):
    decision: str
    decided_value: str | None
    feedback: str | None
    reviewer: str
    created_at: datetime


class ReviewFinding(_Answer):
    """P1 C3: one finding on the review screen."""

    finding_key: str
    field: str
    representation: str
    location_key: str
    scope: Literal["provider", "location"]
    location: LocationItem | None
    location_number: int | None
    outcome: str
    reason_code: str
    gold_value: str | None
    evidence_value: str | None
    recommended_value: str | None
    confidence: ConfidenceItem
    sources: list[SourceItem]
    rationale: str
    rule_origin: str
    needs_decision: bool
    staged_kind: str | None
    latest_action: LatestActionItem | None
    review_state: str
    allowed_decisions: list[str]
    editable: bool


class CaseFieldsAnswer(_Answer):
    """P1 C1 + spec 09 P1-10: a case's state and, when ready, its findings."""

    case_id: str
    npi: str
    state: Literal["ready", "pending", "failed", "not_in_directory"]
    pending_step: (
        Literal["start_being_tried", "waiting_for_worker", "worker_on_it", "results_arriving"]
        | None
    )  # the same words as services/case_state.py
    failure_reason: str | None
    route: str | None
    case_score: float | None
    coverage: float | None
    staged_count: int
    findings: list[ReviewFinding]


class ProgressItem(_Answer):
    done: int
    total: int


class BatchCaseItem(_Answer):
    """P1 C6: a provider in the batch view; name and type are null if Gold lacks the NPI."""

    case_id: str
    npi: str
    name: str | None
    npi_type: str | None
    fully_actioned: bool
    send_state: str


class BatchAnswer(_Answer):
    """P1 C6: a batch with its cases in order and how many are fully actioned."""

    batch_id: str
    audit_id: str
    audit_name: str
    position: int
    state: str
    assignee: str | None
    cases: list[BatchCaseItem]
    progress: ProgressItem


# --- Part D: decisions ---


class NewActionBody(BaseModel):
    """P1 D2 body. Values are checked by the service; errors never echo them."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    finding_key: str
    decision: Literal["ACCEPT", "MODIFY", "OUTREACH", "ESCALATE"]
    decided_value: str | None = None
    feedback: str | None = None


class SavedActionAnswer(_Answer):
    """P1 D2 step 9: the updated finding and the batch progress."""

    finding: ReviewFinding
    progress: ProgressItem


class HistoryItem(_Answer):
    """P1 D4: one saved decision."""

    action_id: str
    stage: str
    decision: str
    decided_value: str | None
    feedback: str | None
    reviewer: str
    created_at: datetime


# --- Part E: finish ---


class CapturedKeyItem(_Answer):
    """A finding captured for Expert Review at the first finish."""

    case_id: str
    finding_key: str


class FinishedBatchAnswer(_Answer):
    """P1 E4: the batch after a finish and, for EXPERT_REVIEW, the captured keys (else empty)."""

    batch: BatchAnswer
    expert_review_keys: list[CapturedKeyItem]
