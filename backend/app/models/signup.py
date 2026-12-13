"""People who joined the waitlist, asked to partner, sent a suggestion, or set KREUU up
for a group from the website. Registered accounts live in `users`."""

import uuid

from sqlalchemy import JSON, Column, DateTime, Index, String, Uuid, func

from app.db.database import Base

SIGNUP_KINDS = ("waitlist", "partner", "feedback", "setup")


class Signup(Base):
    __tablename__ = "signups"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind = Column(String(20), nullable=False)          # waitlist | partner | feedback | setup
    email = Column(String(320), nullable=True)
    name = Column(String(100), nullable=True)
    source = Column(String(60), nullable=True)         # which page or button it came from
    data = Column(JSON, nullable=False, default=dict)  # the rest of the form, cleaned
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        Index("ix_signups_kind_created", "kind", "created_at"),
        Index("ix_signups_email", "email"),
    )
