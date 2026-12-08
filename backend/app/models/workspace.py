import uuid

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID

from app.db.database import Base


class Workspace(Base):
    __tablename__ = "workspaces"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    name = Column(String(150), nullable=False)

    slug = Column(String(100), unique=True, index=True, nullable=False)

    domain = Column(String(255), nullable=True)

    plan = Column(
        String(50),
        nullable=False,
        default="free",
        server_default="free",
    )

    default_provider = Column(
        String(50),
        nullable=False,
        default="claude",
        server_default="claude",
    )

    default_model = Column(
        String(100),
        nullable=False,
        default="claude-sonnet-5-5",
        server_default="claude-sonnet-5-5",
    )

    sso_enabled = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    data_retention_days = Column(
        Integer,
        nullable=False,
        default=180,
        server_default=text("180"),
    )

    daily_reply_limit = Column(
        Integer,
        nullable=False,
        default=500,
        server_default=text("500"),
    )

    byo_api_key_encrypted = Column(Text, nullable=True)

    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
