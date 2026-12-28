"""LLM endpoints."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends

from ..core.config import Settings, get_settings
from ..core.errors import AppError, LLMError
from ..schemas import LLPingResponse
from ..services import llm as llm_service

router = APIRouter()

# Fixed prompt: the ping never accepts user text.
_PING_MESSAGES = [{"role": "user", "content": "Reply with exactly the word pong."}]


async def get_llm_client(
    settings: Settings = Depends(get_settings),
) -> AsyncIterator[llm_service.LLMClient]:
    client = llm_service.NvidiaLLMClient(settings=settings)
    try:
        yield client
    finally:
        await client.aclose()


@router.post("/llm/ping", response_model=LLPingResponse)
async def llm_ping(
    client: llm_service.LLMClient = Depends(get_llm_client),
    settings: Settings = Depends(get_settings),
):
    """Send a tiny fixed prompt and return ``{ok, model, latency_ms}``.

    ``model`` is the model that answered (a fallback when the primary is unavailable).
    401 ``llm_auth_error`` when a key is rejected; 503 ``model_unavailable`` when every
    configured model fails.
    """
    start = time.perf_counter()
    try:
        response = await client.complete(
            _PING_MESSAGES,
            thinking=False,
            temperature=settings.LLM_TEMPERATURE,
            max_tokens=16,
        )
    except AppError:
        raise
    except Exception as exc:  # pragma: no cover - defensive
        raise LLMError("LLM request failed") from exc
    latency_ms = (time.perf_counter() - start) * 1000.0
    return LLPingResponse(
        ok=True,
        model=response.model or settings.NVIDIA_MODEL,
        latency_ms=round(latency_ms, 2),
    )
