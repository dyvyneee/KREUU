import uuid

from sqlalchemy import Boolean, Column, ForeignKey, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from app.db.database import Base


class AgentDefinition(Base):
    __tablename__ = "agent_definitions"

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "key",
            name="uq_agent_definitions_workspace_key",
        ),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    key = Column(String, nullable=False)

    display_name = Column(String, nullable=False)

    system_prompt = Column(Text, nullable=False)

    model_tier = Column(
        String,
        nullable=False,
        default="default",
        server_default="default",
    )

    tool_allowlist = Column(
        ARRAY(Text),
        nullable=False,
        default=list,
        server_default=text("'{}'::text[]"),
    )

    limits = Column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    active = Column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
