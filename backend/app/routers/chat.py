"""Chat sessions and the SSE question endpoint (docs/contract/phase3.md)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import partial
from typing import Optional

from fastapi import APIRouter, Body, Depends, Response
from fastapi.responses import StreamingResponse

from ..core.config import Settings, get_settings
from ..core.db import get_session_factory
from ..core.errors import RateLimited, ValidationError
from ..schemas.chat import (
    AskRequest,
    ChatSessionDetail,
    ChatSessionList,
    ChatSessionOut,
    CreateSessionRequest,
)
from ..services import chat_sessions
from ..services.chat import ChatEngine
from ..services.chat_ratelimit import RATE_LIMITER
from ..services.llm import NvidiaLLMClient

router = APIRouter()

EngineFactory = Callable[[Settings], ChatEngine]


def default_engine_factory(settings: Settings) -> ChatEngine:
    """The real model client, guard and executor (tests override get_engine_factory)."""
    return ChatEngine(settings, NvidiaLLMClient(settings=settings))


def get_engine_factory() -> EngineFactory:
    return default_engine_factory


@router.post("/datasets/{dataset_id}/chat/sessions", response_model=ChatSessionOut, status_code=201)
def create_session(
    dataset_id: str,
    body: Optional[CreateSessionRequest] = Body(default=None),
    settings: Settings = Depends(get_settings),
):
    body = body or CreateSessionRequest()
    return chat_sessions.create_session(dataset_id, body.privacy_mode, body.sample_rows, settings)


@router.get("/datasets/{dataset_id}/chat/sessions", response_model=ChatSessionList)
def list_sessions(dataset_id: str):
    return ChatSessionList(sessions=chat_sessions.list_sessions(dataset_id))


@router.get("/chat/sessions/{session_id}", response_model=ChatSessionDetail)
def get_session(session_id: str):
    session, messages = chat_sessions.get_session_detail(session_id)
    return ChatSessionDetail(session=session, messages=messages)


@router.delete("/chat/sessions/{session_id}", status_code=204)
def delete_session(session_id: str):
    chat_sessions.delete_session(session_id)
    RATE_LIMITER.forget(session_id)
    return Response(status_code=204)


@router.post("/chat/sessions/{session_id}/messages")
async def ask(
    session_id: str,
    body: AskRequest,
    settings: Settings = Depends(get_settings),
    engine_factory: EngineFactory = Depends(get_engine_factory),
):
    """Answer one question as ``text/event-stream``.

    Everything that can fail before the model is called (bad id or body, unknown session
    or deleted dataset, rate limit) is a plain JSON error, before the stream starts.
    """
    db = get_session_factory()()
    try:
        session, dataset = chat_sessions.session_or_404(db, session_id)
        kind, display_name = dataset.kind, dataset.display_name
        privacy_mode, sample_rows = session.privacy_mode, session.sample_rows
    finally:
        db.close()

    question = body.question
    if not question.strip() or len(question) > int(settings.CHAT_QUESTION_MAX_CHARS):
        raise ValidationError(
            f"question must be 1 to {settings.CHAT_QUESTION_MAX_CHARS} characters."
        )
    if not RATE_LIMITER.allow(session_id, int(settings.CHAT_RATE_LIMIT_PER_MINUTE)):
        raise RateLimited()

    history = chat_sessions.load_history(session_id)
    engine = engine_factory(settings)
    dataset_id = session.dataset_id

    async def load_context():
        return await asyncio.to_thread(
            chat_sessions.load_dataset_context,
            dataset_id,
            kind,
            display_name,
            privacy_mode,
            sample_rows,
            settings,
        )

    stream = chat_sessions.stream_events(
        engine,
        question=question,
        history=history,
        load_context=load_context,
        store=partial(chat_sessions.store_message, session_id=session_id, question=question),
        settings=settings,
    )
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
