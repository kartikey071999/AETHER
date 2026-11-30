"""Chat API: a user message becomes an objective; the thread view shows the agents' work."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from aether.api.services import Services, require_admin
from aether.chat.intake import MAX_MESSAGE_CHARS

chat_reads = APIRouter(prefix="/chat")
chat_admin = APIRouter(prefix="/chat", dependencies=[Depends(require_admin)])


class ChatPost(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    thread_id: UUID | None = None


@chat_admin.post("/messages", status_code=202)
async def post_message(body: ChatPost, api: Services) -> JSONResponse:
    try:
        queued = await api.chat.post(body.text, body.thread_id)
    except ValidationError:
        # Never echo the input back: it may contain something the user pasted by mistake.
        raise HTTPException(422, "the message could not be turned into an objective") from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return api.response(queued, status_code=202)


@chat_reads.get("/threads")
async def list_threads(
    api: Services, limit: Annotated[int, Query(ge=1, le=100)] = 30
) -> JSONResponse:
    return api.response({"items": await api.chat.threads(limit)})


@chat_reads.get("/threads/{thread_id}")
async def get_thread(thread_id: UUID, api: Services) -> JSONResponse:
    return api.response(await api.chat.thread(thread_id))
