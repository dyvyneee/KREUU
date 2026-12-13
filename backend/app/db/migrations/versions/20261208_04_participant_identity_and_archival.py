"""Add external sender identity to participants and 30-day archived_at to messages.

Revision ID: 20261208_04
Revises: 20261208_03
Create Date: 2026-12-08
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261208_04"
down_revision: Union[str, Sequence[str], None] = "20261208_03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "participants",
        sa.Column("external_sender_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "participants",
        sa.Column("display_name", sa.String(length=150), nullable=True),
    )
    op.create_index(
        "ix_participants_conv_sender",
        "participants",
        ["conversation_id", "kind", "external_sender_id"],
        unique=False,
    )
    op.add_column(
        "messages",
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_messages_archived_at",
        "messages",
        ["archived_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_messages_archived_at", table_name="messages")
    op.drop_column("messages", "archived_at")
    op.drop_index("ix_participants_conv_sender", table_name="participants")
    op.drop_column("participants", "display_name")
    op.drop_column("participants", "external_sender_id")
