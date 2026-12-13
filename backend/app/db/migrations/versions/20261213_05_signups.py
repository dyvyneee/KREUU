"""Create the signups table (waitlist, partners, suggestions, website setups).

Revision ID: 20261213_05
Revises: 20261208_04
Create Date: 2026-12-13
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261213_05"
down_revision: Union[str, Sequence[str], None] = "20261208_04"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "signups",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("name", sa.String(length=100), nullable=True),
        sa.Column("source", sa.String(length=60), nullable=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_signups_kind_created", "signups", ["kind", "created_at"])
    op.create_index("ix_signups_email", "signups", ["email"])


def downgrade() -> None:
    op.drop_index("ix_signups_email", table_name="signups")
    op.drop_index("ix_signups_kind_created", table_name="signups")
    op.drop_table("signups")
