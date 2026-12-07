"""AI KYC validation (ADR-020): kyc_checks, kyc_fingerprints, AI summary columns, RESUBMISSION_REQUIRED status

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "kyc_status IN ('NOT_SUBMITTED', 'PENDING', 'VERIFIED', 'REJECTED')"
NEW = "kyc_status IN ('NOT_SUBMITTED', 'PENDING', 'VERIFIED', 'REJECTED', 'RESUBMISSION_REQUIRED')"


def upgrade() -> None:
    op.alter_column("customers", "kyc_status", type_=sa.String(length=30), existing_type=sa.String(length=20), existing_nullable=False)
    op.drop_constraint("ck_customers_kyc", "customers", type_="check")
    op.create_check_constraint("ck_customers_kyc", "customers", NEW)
    op.add_column("customers", sa.Column("kyc_resubmit_message", sa.Text(), nullable=True))
    op.add_column("customers", sa.Column("kyc_auto_resubmit_count", sa.Integer(), server_default="0", nullable=False))
    op.add_column("customers", sa.Column("kyc_ai_recommendation", sa.String(length=15), nullable=True))
    op.add_column("customers", sa.Column("kyc_ai_confidence", sa.String(length=8), nullable=True))
    op.add_column("customers", sa.Column("kyc_ai_fast_track", sa.Boolean(), server_default="false", nullable=False))
    op.add_column("customers", sa.Column("kyc_ai_outcome", sa.String(length=12), nullable=True))

    op.create_table(
        "kyc_checks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("run_no", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(length=12), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("mode", sa.String(length=12), nullable=True),
        sa.Column("model", sa.String(length=80), nullable=True),
        sa.Column("prompt_version", sa.String(length=40), nullable=True),
        sa.Column("id_type", sa.String(length=30), nullable=True),
        sa.Column("documents", sa.JSON(), nullable=False),
        sa.Column("checks", sa.JSON(), nullable=False),
        sa.Column("risk_flags", sa.JSON(), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("recommendation", sa.String(length=15), nullable=True),
        sa.Column("confidence", sa.String(length=8), nullable=True),
        sa.Column("fast_track", sa.Boolean(), nullable=False),
        sa.Column("customer_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('PENDING','RUNNING','COMPLETED','FAILED','SUPERSEDED')", name="ck_kyc_checks_status"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("customer_id", "run_no", name="uq_kyc_checks_run"),
    )
    op.create_index(op.f("ix_kyc_checks_customer_id"), "kyc_checks", ["customer_id"], unique=False)
    op.create_index("ix_kyc_checks_queue", "kyc_checks", ["status", "next_attempt_at"], unique=False)

    op.create_table(
        "kyc_fingerprints",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("value", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("customer_id", "kind", "value", name="uq_kyc_fingerprint"),
    )
    op.create_index(op.f("ix_kyc_fingerprints_customer_id"), "kyc_fingerprints", ["customer_id"], unique=False)
    op.create_index("ix_kyc_fingerprint_lookup", "kyc_fingerprints", ["kind", "value"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_kyc_fingerprint_lookup", table_name="kyc_fingerprints")
    op.drop_index(op.f("ix_kyc_fingerprints_customer_id"), table_name="kyc_fingerprints")
    op.drop_table("kyc_fingerprints")
    op.drop_index("ix_kyc_checks_queue", table_name="kyc_checks")
    op.drop_index(op.f("ix_kyc_checks_customer_id"), table_name="kyc_checks")
    op.drop_table("kyc_checks")
    for col in ("kyc_ai_outcome", "kyc_ai_fast_track", "kyc_ai_confidence", "kyc_ai_recommendation", "kyc_auto_resubmit_count",
                "kyc_resubmit_message"):
        op.drop_column("customers", col)
    op.execute("UPDATE customers SET kyc_status = 'REJECTED' WHERE kyc_status = 'RESUBMISSION_REQUIRED'")
    op.drop_constraint("ck_customers_kyc", "customers", type_="check")
    op.create_check_constraint("ck_customers_kyc", "customers", OLD)
    op.alter_column("customers", "kyc_status", type_=sa.String(length=20), existing_type=sa.String(length=30), existing_nullable=False)
