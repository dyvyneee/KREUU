"""Multi-organisational SQLAlchemy models: RBAC members, integrations, permissions, decisions, usage."""

import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from app.db.database import Base


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "email",
            name="uq_workspace_members_workspace_email",
        ),
        CheckConstraint(
            "role IN ('owner', 'admin', 'member', 'viewer')",
            name="ck_workspace_members_role",
        ),
        CheckConstraint(
            "status IN ('active', 'invited')",
            name="ck_workspace_members_status",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    email = Column(String(320), nullable=False)
    display_name = Column(String(100), nullable=False)
    role = Column(String(32), nullable=False, default="member", server_default="member")
    status = Column(String(32), nullable=False, default="active", server_default="active")
    invited_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    joined_at = Column(DateTime(timezone=True), nullable=True)


class PlatformIntegration(Base):
    __tablename__ = "platform_integrations"

    __table_args__ = (
        UniqueConstraint(
            "platform",
            "external_workspace_id",
            name="uq_platform_integrations_platform_external",
        ),
        CheckConstraint(
            "platform IN ('slack', 'telegram', 'discord')",
            name="ck_platform_integrations_platform",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    platform = Column(String(32), nullable=False)
    label = Column(String(150), nullable=False)
    external_workspace_id = Column(String(128), nullable=False)
    bot_user_id = Column(String(128), nullable=True)
    encrypted_bot_token = Column(Text, nullable=True)
    webhook_verified = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class GroupPermission(Base):
    __tablename__ = "group_permissions"

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "platform",
            "group_id",
            name="uq_group_permissions_workspace_platform_group",
        ),
        CheckConstraint(
            "platform IN ('slack', 'telegram', 'discord')",
            name="ck_group_permissions_platform",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    platform = Column(String(32), nullable=False)
    group_id = Column(String(128), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    is_private = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    allowed_actions = Column(
        ARRAY(Text),
        nullable=False,
        default=lambda: ["chat", "summarise", "research", "brainstorm", "extract_actions"],
        server_default=text("ARRAY['chat','summarise','research','brainstorm','extract_actions']::text[]"),
    )
    admin_ids = Column(
        ARRAY(Text),
        nullable=False,
        default=list,
        server_default=text("'{}'::text[]"),
    )
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Decision(Base):
    __tablename__ = "decisions"

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'superseded')",
            name="ck_decisions_status",
        ),
        Index("ix_decisions_workspace_decided_at", "workspace_id", "decided_at"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    conversation_id = Column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    platform = Column(String(32), nullable=False)
    title = Column(String(300), nullable=False)
    summary = Column(Text, nullable=True)
    status = Column(String(32), nullable=False, default="active", server_default="active")
    owner = Column(String(120), nullable=True)
    action_items = Column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    decided_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class UsageRecord(Base):
    __tablename__ = "usage_records"

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "billing_period",
            name="uq_usage_records_workspace_period",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    billing_period = Column(String(7), nullable=False)
    replies_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    tokens_used = Column(Integer, nullable=False, default=0, server_default=text("0"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
