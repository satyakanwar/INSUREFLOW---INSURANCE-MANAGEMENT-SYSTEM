"""knowledge documents: allowed staff roles (BR-KB-13) and content type (PDF or DOCX)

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
    # Additive only: existing rows keep working (NULL roles = every staff role; existing files are PDFs).
    op.add_column("knowledge_documents", sa.Column("allowed_roles", sa.JSON(), nullable=True))
    op.add_column(
        "knowledge_documents",
        sa.Column("content_type", sa.String(length=100), nullable=False, server_default="application/pdf"),
    )


def downgrade() -> None:
    op.drop_column("knowledge_documents", "content_type")
    op.drop_column("knowledge_documents", "allowed_roles")
