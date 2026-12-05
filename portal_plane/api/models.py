"""Postgres tables: audit, batch, case, reviewer action, Expert Review set (spec P1 Part A4).

Alembic owns the schema (`migrations/`); these models must match it (a test
compares them). `audit_actions` is append only: the code never updates or
deletes its rows (F4, F8).
"""

from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    CHAR,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

__all__ = [
    "Audit",
    "AuditAction",
    "AuditBatch",
    "AuditCase",
    "Base",
    "ExpertReviewFinding",
    "new_id",
]


def new_id(prefix: str) -> str:
    """A new id: the prefix (aud, bat, pcase, act), a dash and a UUID4 hex."""
    return f"{prefix}-{uuid4().hex}"


def _when() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False)


def _when_or_null() -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True), nullable=True)


class Base(DeclarativeBase):
    """Base of the portal's tables."""


class Audit(Base):
    """One audit: a named list of provider NPIs, pinned to one Gold version."""

    __tablename__ = "audits"

    audit_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    gold_version: Mapped[str] = mapped_column(Text, nullable=False)
    representation: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = _when()


class AuditBatch(Base):
    """Up to 20 cases reviewed together; `state` is a PortalBatchState value."""

    __tablename__ = "audit_batches"
    __table_args__ = (UniqueConstraint("audit_id", "position"),)

    batch_id: Mapped[str] = mapped_column(Text, primary_key=True)
    audit_id: Mapped[str] = mapped_column(ForeignKey("audits.audit_id"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    assignee: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer_decided_at: Mapped[datetime | None] = _when_or_null()
    closed_at: Mapped[datetime | None] = _when_or_null()


class AuditCase(Base):
    """One provider NPI in one audit, and how sending it to the agent went."""

    __tablename__ = "audit_cases"
    __table_args__ = (
        UniqueConstraint("audit_id", "npi"),
        UniqueConstraint("batch_id", "position"),
    )

    case_id: Mapped[str] = mapped_column(Text, primary_key=True)
    audit_id: Mapped[str] = mapped_column(ForeignKey("audits.audit_id"), nullable=False)
    batch_id: Mapped[str] = mapped_column(ForeignKey("audit_batches.batch_id"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    npi: Mapped[str] = mapped_column(CHAR(10), nullable=False)
    send_state: Mapped[str] = mapped_column(Text, nullable=False)
    send_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    send_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    agent_case_id: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    fully_actioned: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=text("false")
    )


class AuditAction(Base):
    """One reviewer decision on one finding. Append only."""

    __tablename__ = "audit_actions"
    __table_args__ = (Index("audit_actions_case_key_time", "case_id", "finding_key", "created_at"),)

    action_id: Mapped[str] = mapped_column(Text, primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("audit_cases.case_id"), nullable=False)
    agent_case_id: Mapped[str] = mapped_column(Text, nullable=False)
    finding_key: Mapped[str] = mapped_column(Text, nullable=False)
    field_name: Mapped[str] = mapped_column(Text, nullable=False)
    representation: Mapped[str] = mapped_column(Text, nullable=False)
    location_key: Mapped[str] = mapped_column(Text, nullable=False)
    stage: Mapped[str] = mapped_column(Text, nullable=False)
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    decided_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    baseline_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    recommended_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    validation_status: Mapped[str] = mapped_column(Text, nullable=False)
    confidence_score: Mapped[float | None] = mapped_column(Float(53), nullable=True)
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = _when()


class ExpertReviewFinding(Base):
    """A finding escalated at the first finish, kept for Expert Review."""

    __tablename__ = "expert_review_findings"
    __table_args__ = (PrimaryKeyConstraint("batch_id", "case_id", "finding_key"),)

    batch_id: Mapped[str] = mapped_column(ForeignKey("audit_batches.batch_id"))
    case_id: Mapped[str] = mapped_column(ForeignKey("audit_cases.case_id"))
    finding_key: Mapped[str] = mapped_column(Text)
    captured_at: Mapped[datetime] = _when()
