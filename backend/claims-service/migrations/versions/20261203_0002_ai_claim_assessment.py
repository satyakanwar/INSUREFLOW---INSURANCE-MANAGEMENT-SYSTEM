"""AI claim assessment (ADR-019): assessment runs, document fingerprints, AI-vs-officer outcome on claims

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-03 11:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Additive: existing claims keep working; they simply have no assessment until re-run.
    op.add_column("claims", sa.Column("ai_recommendation", sa.String(length=12), nullable=True))
    op.add_column("claims", sa.Column("ai_recommended_amount", sa.Numeric(14, 2), nullable=True))
    op.add_column("claims", sa.Column("ai_outcome", sa.String(length=12), nullable=True))
    op.create_table(
        "claim_assessments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("claim_id", sa.Uuid(), sa.ForeignKey("claims.id", ondelete="CASCADE"), nullable=False),
        sa.Column("run_no", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("mode", sa.String(length=12), nullable=True),
        sa.Column("documents", sa.JSON(), nullable=False),
        sa.Column("checklist", sa.JSON(), nullable=False),
        sa.Column("facts", sa.JSON(), nullable=False),
        sa.Column("checks", sa.JSON(), nullable=False),
        sa.Column("recommendation", sa.String(length=12), nullable=True),
        sa.Column("recommended_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("deductions", sa.JSON(), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("confidence", sa.String(length=8), nullable=True),
        sa.Column("risk_flags", sa.JSON(), nullable=False),
        sa.Column("customer_request", sa.Text(), nullable=True),
        sa.Column("model", sa.String(length=80), nullable=True),
        sa.Column("prompt_version", sa.String(length=20), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("claim_id", "run_no", name="uq_assessment_run"),
        sa.CheckConstraint("status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED', 'SUPERSEDED')", name="ck_assessment_status"),
        sa.CheckConstraint(
            "recommendation IS NULL OR recommendation IN ('APPROVE', 'PARTIAL', 'REJECT', 'NEED_INFO')", name="ck_assessment_rec"
        ),
    )
    op.create_index("ix_claim_assessments_claim_id", "claim_assessments", ["claim_id"])
    op.create_index("ix_assessment_queue", "claim_assessments", ["status", "next_attempt_at"])
    op.create_table(
        "claim_document_fingerprints",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("claim_id", sa.Uuid(), sa.ForeignKey("claims.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_id", sa.String(length=64), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("bill_key", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("claim_id", "document_id", name="uq_fingerprint_claim_doc"),
    )
    op.create_index("ix_claim_document_fingerprints_claim_id", "claim_document_fingerprints", ["claim_id"])
    op.create_index("ix_claim_document_fingerprints_sha256", "claim_document_fingerprints", ["sha256"])
    op.create_index("ix_claim_document_fingerprints_bill_key", "claim_document_fingerprints", ["bill_key"])


def downgrade() -> None:
    op.drop_table("claim_document_fingerprints")
    op.drop_table("claim_assessments")
    op.drop_column("claims", "ai_outcome")
    op.drop_column("claims", "ai_recommended_amount")
    op.drop_column("claims", "ai_recommendation")
