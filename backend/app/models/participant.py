import uuid

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID

from app.db.database import Base


class Participant(Base):
    __tablename__ = "participants"

    __table_args__ = (
        CheckConstraint(
            "kind IN ('human', 'ai')",
            name="ck_participants_kind",
        ),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    conversation_id = Column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id"),
        nullable=True,
    )

    kind = Column(String, nullable=False)

    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=True,
    )

    agent_id = Column(
        UUID(as_uuid=True),
        ForeignKey("agent_definitions.id"),
        nullable=True,
    )

    role = Column(
        String,
        nullable=False,
        default="member",
        server_default="member",
    )

    external_sender_id = Column(String(128), nullable=True)

    display_name = Column(String(150), nullable=True)

    joined_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    left_at = Column(DateTime(timezone=True), nullable=True)