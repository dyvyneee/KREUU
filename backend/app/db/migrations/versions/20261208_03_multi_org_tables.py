"""Add multi-organisational tables and workspace settings.

Revision ID: 20261208_03
Revises: d42a56798656
Create Date: 2026-12-08
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261208_03"
down_revision: Union[str, Sequence[str], None] = "d42a56798656"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Extend workspaces & agent_definitions and create multi-org tables."""
    # --- 1. Extend workspaces ---
    op.add_column("workspaces", sa.Column("slug", sa.String(length=100), nullable=True))
    op.execute(
        """
        UPDATE workspaces
        SET slug = lower(regexp_replace(name, '[^a-zA-Z0-9]+', '-', 'g')) || '-' || left(id::text, 8)
        WHERE slug IS NULL
        """
    )
    op.alter_column("workspaces", "slug", nullable=False)
    op.create_index("ix_workspaces_slug", "workspaces", ["slug"], unique=True)

    op.add_column("workspaces", sa.Column("domain", sa.String(length=255), nullable=True))
    op.add_column(
        "workspaces",
        sa.Column(
            "default_provider",
            sa.String(length=50),
            server_default="claude",
            nullable=False,
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column(
            "default_model",
            sa.String(length=100),
            server_default="claude-sonnet-5-5",
            nullable=False,
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column(
            "sso_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column(
            "data_retention_days",
            sa.Integer(),
            server_default=sa.text("180"),
            nullable=False,
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column(
            "daily_reply_limit",
            sa.Integer(),
            server_default=sa.text("500"),
            nullable=False,
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column("byo_api_key_encrypted", sa.Text(), nullable=True),
    )

    # --- 2. Scope agent_definitions to workspaces ---
    op.add_column(
        "agent_definitions",
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(
        "ix_agent_definitions_workspace_id",
        "agent_definitions",
        ["workspace_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_agent_definitions_workspace_id",
        "agent_definitions",
        "workspaces",
        ["workspace_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.execute(
        "ALTER TABLE agent_definitions DROP CONSTRAINT IF EXISTS agent_definitions_key_key"
    )
    op.create_unique_constraint(
        "uq_agent_definitions_workspace_key",
        "agent_definitions",
        ["workspace_id", "key"],
    )

    # --- 3. workspace_members (RBAC + invites) ---
    op.create_table(
        "workspace_members",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("role", sa.String(length=32), server_default="member", nullable=False),
        sa.Column("status", sa.String(length=32), server_default="active", nullable=False),
        sa.Column(
            "invited_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'member', 'viewer')",
            name="ck_workspace_members_role",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'invited')",
            name="ck_workspace_members_status",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id", "email", name="uq_workspace_members_workspace_email"
        ),
    )
    op.create_index(
        "ix_workspace_members_workspace_id",
        "workspace_members",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_workspace_members_user_id",
        "workspace_members",
        ["user_id"],
        unique=False,
    )

    # --- 4. platform_integrations (multi-workspace OAuth & bot tokens) ---
    op.create_table(
        "platform_integrations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=150), nullable=False),
        sa.Column("external_workspace_id", sa.String(length=128), nullable=False),
        sa.Column("bot_user_id", sa.String(length=128), nullable=True),
        sa.Column("encrypted_bot_token", sa.Text(), nullable=True),
        sa.Column(
            "webhook_verified",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "platform IN ('slack', 'telegram', 'discord')",
            name="ck_platform_integrations_platform",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "platform",
            "external_workspace_id",
            name="uq_platform_integrations_platform_external",
        ),
    )
    op.create_index(
        "ix_platform_integrations_workspace_id",
        "platform_integrations",
        ["workspace_id"],
        unique=False,
    )

    # --- 5. group_permissions ---
    op.create_table(
        "group_permissions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("group_id", sa.String(length=128), nullable=False),
        sa.Column(
            "enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "is_private", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "allowed_actions",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text(
                "ARRAY['chat','summarise','research','brainstorm','extract_actions']::text[]"
            ),
            nullable=False,
        ),
        sa.Column(
            "admin_ids",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "platform IN ('slack', 'telegram', 'discord')",
            name="ck_group_permissions_platform",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id",
            "platform",
            "group_id",
            name="uq_group_permissions_workspace_platform_group",
        ),
    )
    op.create_index(
        "ix_group_permissions_workspace_id",
        "group_permissions",
        ["workspace_id"],
        unique=False,
    )

    # --- 6. decisions (Decision Ledger) ---
    op.create_table(
        "decisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="active", nullable=False),
        sa.Column("owner", sa.String(length=120), nullable=True),
        sa.Column(
            "action_items",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active', 'superseded')",
            name="ck_decisions_status",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["conversations.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_decisions_workspace_id", "decisions", ["workspace_id"], unique=False
    )
    op.create_index(
        "ix_decisions_conversation_id", "decisions", ["conversation_id"], unique=False
    )
    op.create_index(
        "ix_decisions_workspace_decided_at",
        "decisions",
        ["workspace_id", "decided_at"],
        unique=False,
    )

    # --- 7. usage_records ---
    op.create_table(
        "usage_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("billing_period", sa.String(length=7), nullable=False),
        sa.Column(
            "replies_count", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "tokens_used", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id",
            "billing_period",
            name="uq_usage_records_workspace_period",
        ),
    )
    op.create_index(
        "ix_usage_records_workspace_id",
        "usage_records",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    """Revert multi-organisational tables and workspace/agent extensions."""
    op.drop_index("ix_usage_records_workspace_id", table_name="usage_records")
    op.drop_table("usage_records")

    op.drop_index("ix_decisions_workspace_decided_at", table_name="decisions")
    op.drop_index("ix_decisions_conversation_id", table_name="decisions")
    op.drop_index("ix_decisions_workspace_id", table_name="decisions")
    op.drop_table("decisions")

    op.drop_index("ix_group_permissions_workspace_id", table_name="group_permissions")
    op.drop_table("group_permissions")

    op.drop_index(
        "ix_platform_integrations_workspace_id", table_name="platform_integrations"
    )
    op.drop_table("platform_integrations")

    op.drop_index("ix_workspace_members_user_id", table_name="workspace_members")
    op.drop_index("ix_workspace_members_workspace_id", table_name="workspace_members")
    op.drop_table("workspace_members")

    op.drop_constraint(
        "uq_agent_definitions_workspace_key", "agent_definitions", type_="unique"
    )
    op.create_unique_constraint(
        "agent_definitions_key_key", "agent_definitions", ["key"]
    )
    op.drop_constraint(
        "fk_agent_definitions_workspace_id", "agent_definitions", type_="foreignkey"
    )
    op.drop_index("ix_agent_definitions_workspace_id", table_name="agent_definitions")
    op.drop_column("agent_definitions", "workspace_id")

    op.drop_column("workspaces", "byo_api_key_encrypted")
    op.drop_column("workspaces", "daily_reply_limit")
    op.drop_column("workspaces", "data_retention_days")
    op.drop_column("workspaces", "sso_enabled")
    op.drop_column("workspaces", "default_model")
    op.drop_column("workspaces", "default_provider")
    op.drop_column("workspaces", "domain")
    op.drop_index("ix_workspaces_slug", table_name="workspaces")
    op.drop_column("workspaces", "slug")
