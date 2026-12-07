from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ParticipantCreate(BaseModel):
    conversation_id: UUID | None = None
    kind: Literal["human", "ai"]
    user_id: UUID | None = None
    agent_id: UUID | None = None

    role: str = Field(
        default="member",
        min_length=1,
        max_length=50,
    )


class ParticipantResponse(BaseModel):
    id: UUID
    conversation_id: UUID | None
    kind: Literal["human", "ai"]
    user_id: UUID | None
    agent_id: UUID | None
    role: str
    joined_at: datetime
    left_at: datetime | None

    model_config = ConfigDict(from_attributes=True)