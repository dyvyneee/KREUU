from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ConversationCreate(BaseModel):
    workspace_id: UUID | None = None

    platform: str = Field(
        default="kreuu",
        min_length=1,
        max_length=100,
    )

    external_id: str | None = Field(
        default=None,
        max_length=255,
    )

    title: str | None = Field(
        default=None,
        max_length=255,
    )


class ConversationResponse(BaseModel):
    id: UUID
    workspace_id: UUID | None
    platform: str
    external_id: str
    title: str | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)