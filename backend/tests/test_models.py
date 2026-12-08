from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint

from app.db.database import Base
from app.models import (
    User,
    Workspace,
    AgentDefinition,
    Conversation,
    Participant,
    Message,
)


def test_all_core_models_are_registered():
    expected = {
        "users",
        "workspaces",
        "agent_definitions",
        "conversations",
        "participants",
        "messages",
    }

    assert expected.issubset(Base.metadata.tables.keys())


def test_user_model_structure():
    assert User.__tablename__ == "users"
    assert User.__table__.c.email.unique is True
    assert User.__table__.c.hashed_password.nullable is False


def test_workspace_model_structure():
    assert Workspace.__tablename__ == "workspaces"
    assert "name" in Workspace.__table__.columns


def test_agent_definition_model_structure():
    assert AgentDefinition.__tablename__ == "agent_definitions"

    columns = AgentDefinition.__table__.columns.keys()

    assert "system_prompt" in columns
    assert "tool_allowlist" in columns
    assert "limits" in columns


def test_conversation_model_constraints():
    assert Conversation.__tablename__ == "conversations"

    constraints = [
        constraint
        for constraint in Conversation.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    ]

    assert any(
        constraint.name == "uq_conversations_platform_external_id"
        for constraint in constraints
    )


def test_participant_kind_constraint():
    constraints = [
        constraint
        for constraint in Participant.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    ]

    assert any(
        "human" in str(constraint.sqltext)
        and "ai" in str(constraint.sqltext)
        for constraint in constraints
    )


def test_message_model_structure():
    assert Message.__tablename__ == "messages"

    columns = Message.__table__.columns

    assert "body" in columns
    assert "reply_to_id" in columns
    assert "body_tsv" in columns
    assert columns["body_tsv"].computed is not None


def test_message_foreign_keys():
    foreign_keys = {
        fk.target_fullname
        for fk in Message.__table__.foreign_keys
    }

    assert "conversations.id" in foreign_keys
    assert "participants.id" in foreign_keys
    assert "messages.id" in foreign_keys


def test_multi_org_models_and_constraints_registered():
    from app.models import (
        Decision,
        GroupPermission,
        PlatformIntegration,
        UsageRecord,
        WorkspaceMember,
    )

    expected = {
        "workspace_members",
        "platform_integrations",
        "group_permissions",
        "decisions",
        "usage_records",
    }
    assert expected.issubset(Base.metadata.tables.keys())
    assert "slug" in Workspace.__table__.columns
    assert "sso_enabled" in Workspace.__table__.columns
    assert "workspace_id" in AgentDefinition.__table__.columns
    assert WorkspaceMember.__tablename__ == "workspace_members"
    assert PlatformIntegration.__tablename__ == "platform_integrations"
    assert GroupPermission.__tablename__ == "group_permissions"
    assert Decision.__tablename__ == "decisions"
    assert UsageRecord.__tablename__ == "usage_records"


def test_supabase_database_url_ssl_translation():
    from app.db.database import build_async_database_config

    clean_url, connect_args = build_async_database_config(
        "postgresql+asyncpg://postgres.proj:secret@aws-0-eu-west-1.pooler.supabase.com:5432/postgres?sslmode=require"
    )
    assert "sslmode" not in clean_url.query
    assert connect_args.get("ssl") == "require"