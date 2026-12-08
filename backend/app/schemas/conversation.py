"""Wire contracts for chat history (design §6.1, FR-D)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ConversationRead(BaseModel):
    """One chat thread in a project."""

    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    title: str | None
    created_at: datetime


class MessageRead(BaseModel):
    """One turn of a conversation, with the citations recorded for it.

    ``citations`` only holds markers that resolved to a retrieved source when the
    answer was produced; the cited text itself is fetched on demand through
    ``GET /chunks/{chunk_id}``.
    """

    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    role: str
    content: str
    citations: list[dict[str, object]]
    created_at: datetime


class CurrentConversation(BaseModel):
    """The conversation a new question would continue, with its history.

    ``conversation`` is ``None`` for a project that has never been asked anything.
    """

    model_config = ConfigDict(frozen=True)

    conversation: ConversationRead | None
    messages: list[MessageRead]
