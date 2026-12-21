"""LLM endpoints."""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException

from ..core.config import Settings, get_settings
from ..core.errors import LLMAuthError, LLMError
from ..schemas import LLPingResponse
from ..services import llm as llm_service

router = APIRouter()


def get_llm_client(settings: Settings = Depends(get_settings)) -> llm_service.NvidiaLLMClient:
    return llm_service.NvidiaLLMClient(settings=settings)


@router.post("/llm/ping", response_model=LLPingResponse)
async def llm_ping(client: llm_service.NvidiaLLMClient = Depends(get_llm_client)):
    """Send a tiny fixed prompt to the LLM and return {ok, model, latency_ms}.

    No user-supplied prompt text is accepted.
    """
    messages = [{"role": "user", "content": "Reply with exactly the word pong."}]
    start = time.perf_counter()
    try:
        await client.complete(
            messages,
            thinking=False,
            temperature=0.0,
            max_tokens=10,
        )
    except LLMAuthError:
        raise
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - defensive
        raise HTTPException(status_code=502, detail="LLM request failed") from exc
    latency_ms = (time.perf_counter() - start) * 1000.0
    return LLPingResponse(
        ok=True,
        model=client._settings.NVIDIA_MODEL,
        latency_ms=round(latency_ms, 2),
    )
