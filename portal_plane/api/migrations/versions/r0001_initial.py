"""The shared validation_reports table and the five portal tables (spec P1 Part A5).

Runs `data_plane/stores/sql/validation_reports.sql` (spec 02d-1 decision 4; it
already holds spec 05's columns, spec 09 P1-4) and is safe on a database where
the agent already made that table. Whenever that file changes, add a migration
that runs it again.

Revision ID: 0001
Revises:
Create Date: 2026-12-05
"""

from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REPORTS_SQL = Path(__file__).parents[4] / "data_plane" / "stores" / "sql" / "validation_reports.sql"


def _when(name: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.get_bind().exec_driver_sql(REPORTS_SQL.read_text(encoding="utf-8"))

    op.create_table(
        "audits",
        sa.Column("audit_id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("gold_version", sa.Text(), nullable=False),
        sa.Column("representation", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        _when("created_at"),
    )
    op.create_table(
        "audit_batches",
        sa.Column("batch_id", sa.Text(), primary_key=True),
        sa.Column("audit_id", sa.Text(), sa.ForeignKey("audits.audit_id"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("assignee", sa.Text(), nullable=True),
        _when("reviewer_decided_at", nullable=True),
        _when("closed_at", nullable=True),
        sa.UniqueConstraint("audit_id", "position"),
    )
    op.create_table(
        "audit_cases",
        sa.Column("case_id", sa.Text(), primary_key=True),
        sa.Column("audit_id", sa.Text(), sa.ForeignKey("audits.audit_id"), nullable=False),
        sa.Column("batch_id", sa.Text(), sa.ForeignKey("audit_batches.batch_id"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("npi", sa.CHAR(10), nullable=False),
        sa.Column("send_state", sa.Text(), nullable=False),
        sa.Column("send_attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("send_error", sa.Text(), nullable=True),
        sa.Column("agent_case_id", sa.Text(), nullable=True, unique=True),
        sa.Column("fully_actioned", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.UniqueConstraint("audit_id", "npi"),
        sa.UniqueConstraint("batch_id", "position"),
    )
    op.create_table(
        "audit_actions",
        sa.Column("action_id", sa.Text(), primary_key=True),
        sa.Column("case_id", sa.Text(), sa.ForeignKey("audit_cases.case_id"), nullable=False),
        sa.Column("agent_case_id", sa.Text(), nullable=False),
        sa.Column("finding_key", sa.Text(), nullable=False),
        sa.Column("field_name", sa.Text(), nullable=False),
        sa.Column("representation", sa.Text(), nullable=False),
        sa.Column("location_key", sa.Text(), nullable=False),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("decided_value", sa.Text(), nullable=True),
        sa.Column("baseline_value", sa.Text(), nullable=True),
        sa.Column("recommended_value", sa.Text(), nullable=True),
        sa.Column("validation_status", sa.Text(), nullable=False),
        sa.Column("confidence_score", sa.Float(53), nullable=True),
        sa.Column("feedback", sa.Text(), nullable=True),
        sa.Column("reviewer", sa.Text(), nullable=False),
        _when("created_at"),
    )
    op.create_index(
        "audit_actions_case_key_time", "audit_actions", ["case_id", "finding_key", "created_at"]
    )
    op.create_table(
        "expert_review_findings",
        sa.Column("batch_id", sa.Text(), sa.ForeignKey("audit_batches.batch_id"), nullable=False),
        sa.Column("case_id", sa.Text(), sa.ForeignKey("audit_cases.case_id"), nullable=False),
        sa.Column("finding_key", sa.Text(), nullable=False),
        _when("captured_at"),
        sa.PrimaryKeyConstraint("batch_id", "case_id", "finding_key"),
    )


def downgrade() -> None:
    """Drops the portal tables only; validation_reports is shared and stays."""
    op.drop_table("expert_review_findings")
    op.drop_index("audit_actions_case_key_time", table_name="audit_actions")
    op.drop_table("audit_actions")
    op.drop_table("audit_cases")
    op.drop_table("audit_batches")
    op.drop_table("audits")
