"""documents: blob container per file and an index for duplicate detection (ADR-018, BR-D-04)

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02 18:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Additive: existing rows keep NULL, meaning "the legacy container / the local storage folder".
    op.add_column("documents", sa.Column("storage_container", sa.String(length=63), nullable=True))
    op.create_index("ix_documents_owner_sha256", "documents", ["owner_customer_id", "sha256"])


def downgrade() -> None:
    op.drop_index("ix_documents_owner_sha256", table_name="documents")
    op.drop_column("documents", "storage_container")
