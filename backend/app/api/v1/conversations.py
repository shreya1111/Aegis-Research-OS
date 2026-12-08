"""Chat history: ``/projects/{id}/conversations`` (design §6.5, FR-D).

Until now answers were persisted but there was no way to read them back, so a
page reload emptied the chat.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, status

from app.api.deps import ConversationRepositoryDep, DbSessionDep, MessageRepositoryDep
from app.api.v1.deps import ProjectInScopeDep
from app.core.envelope import ok
from app.core.errors import NotFoundError
from app.schemas.common import ApiResponse
from app.schemas.conversation import ConversationRead, CurrentConversation, MessageRead

router = APIRouter(tags=["conversations"])

#: Most recent turns returned for one conversation.
HISTORY_LIMIT = 200


@router.get(
    "/projects/{project_id}/conversations",
    response_model=ApiResponse[list[ConversationRead]],
    summary="List a project's conversations, newest first",
)
async def list_conversations(
    project: ProjectInScopeDep,
    conversations: ConversationRepositoryDep,
) -> ApiResponse[list[ConversationRead]]:
    items = await conversations.list_for_project(project_id=project.id)
    return ok([ConversationRead.model_validate(item) for item in items])


@router.get(
    "/projects/{project_id}/conversations/current",
    response_model=ApiResponse[CurrentConversation],
    summary="The conversation the next question continues, with its messages",
)
async def get_current_conversation(
    project: ProjectInScopeDep,
    conversations: ConversationRepositoryDep,
    messages: MessageRepositoryDep,
) -> ApiResponse[CurrentConversation]:
    conversation = await conversations.get_latest(project_id=project.id)
    if conversation is None:
        return ok(CurrentConversation(conversation=None, messages=[]))
    history = await messages.list_for_conversation(conversation.id, limit=HISTORY_LIMIT)
    return ok(
        CurrentConversation(
            conversation=ConversationRead.model_validate(conversation),
            messages=[MessageRead.model_validate(message) for message in history],
        )
    )


@router.get(
    "/projects/{project_id}/conversations/{conversation_id}/messages",
    response_model=ApiResponse[list[MessageRead]],
    summary="Read one conversation's messages, oldest first",
)
async def list_messages(
    conversation_id: UUID,
    project: ProjectInScopeDep,
    conversations: ConversationRepositoryDep,
    messages: MessageRepositoryDep,
) -> ApiResponse[list[MessageRead]]:
    # Scoped to the project in the path, so another project's conversation id is
    # a 404 rather than readable history.
    conversation = await conversations.get_by_id_for_project(conversation_id, project_id=project.id)
    if conversation is None:
        raise NotFoundError("Conversation not found.")
    history = await messages.list_for_conversation(conversation.id, limit=HISTORY_LIMIT)
    return ok([MessageRead.model_validate(message) for message in history])


@router.post(
    "/projects/{project_id}/conversations",
    response_model=ApiResponse[ConversationRead],
    status_code=status.HTTP_201_CREATED,
    summary="Start a new, empty conversation",
)
async def create_conversation(
    project: ProjectInScopeDep,
    conversations: ConversationRepositoryDep,
    session: DbSessionDep,
) -> ApiResponse[ConversationRead]:
    """Any project member may chat (viewers included), so any member may start a
    new thread. It becomes the one the next question continues."""
    conversation = await conversations.create(project_id=project.id)
    await session.commit()
    return ok(ConversationRead.model_validate(conversation))
