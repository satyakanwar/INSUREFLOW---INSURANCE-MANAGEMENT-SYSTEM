"""conversation context for the supervisor (last document / claim)

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-09 17:10:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0004'
down_revision: str | None = '0003'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'agent_conversations',
        sa.Column('context', sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )
    op.alter_column('agent_conversations', 'context', server_default=None)


def downgrade() -> None:
    op.drop_column('agent_conversations', 'context')
