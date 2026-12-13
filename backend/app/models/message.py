import uuid

from sqlalchemy import (
    Column,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID, TSVECTOR

from app.db.database import Base


class Message(Base):
    __tablename__ = "messages"

    __table_args__ = (
        UniqueConstraint(
            "conversation_id",
            "external_id",
            name="uq_messages_conversation_external_id",
        ),
        Index(
            "ix_messages_conversation_created_at",
            "conversation_id",
            "created_at",
        ),
        Index(
            "ix_messages_body_tsv",
            "body_tsv",
            postgresql_using="gin",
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
        nullable=False,
    )

    participant_id = Column(
        UUID(as_uuid=True),
        ForeignKey("participants.id"),
        nullable=False,
    )

    external_id = Column(String, nullable=True)

    reply_to_id = Column(
        UUID(as_uuid=True),
        ForeignKey("messages.id"),
        nullable=True,
    )

    body = Column(Text, nullable=False)

    body_tsv = Column(
        TSVECTOR,
        Computed(
            "to_tsvector('english', body)",
            persisted=True,
        ),
    )

    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    edited_at = Column(DateTime(timezone=True), nullable=True)

    deleted_at = Column(DateTime(timezone=True), nullable=True)

    archived_at = Column(DateTime(timezone=True), nullable=True)

    invocation_id = Column(UUID(as_uuid=True), nullable=True)