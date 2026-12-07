from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class MessageCreate(BaseModel):
    body: str = Field(min_length=1)

    reply_to_id: UUID | None = None


class MessageResponse(BaseModel):
    id: UUID
    conversation_id: UUID
    participant_id: UUID
    external_id: str | None
    reply_to_id: UUID | None
    body: str
    created_at: datetime
    edited_at: datetime | None
    deleted_at: datetime | None
    invocation_id: UUID | None

    model_config = ConfigDict(from_attributes=True)