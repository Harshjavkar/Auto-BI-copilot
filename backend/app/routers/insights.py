"""Auto-insight endpoints (docs/contract/phase5.md)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends

from ..core.config import Settings, get_settings
from ..core.errors import RateLimited
from ..schemas.insights import InsightReport
from ..services import insights as service
from ..services.chat_ratelimit import RATE_LIMITER
from ..services.chat_sessions import validate_uuid
from ..services.insight_text import reword
from ..services.llm import LLMClient
from .llm import get_llm_client

router = APIRouter()


@router.get("/datasets/{dataset_id}/insights", response_model=InsightReport)
def get_insights(dataset_id: str, settings: Settings = Depends(get_settings)):
    validate_uuid(dataset_id, "dataset")
    return service.get_insights(dataset_id, settings)


@router.post("/datasets/{dataset_id}/insights/explain", response_model=InsightReport)
async def explain_insights(
    dataset_id: str,
    settings: Settings = Depends(get_settings),
    llm: LLMClient = Depends(get_llm_client),
):
    validate_uuid(dataset_id, "dataset")
    report = await asyncio.to_thread(service.get_insights, dataset_id, settings)
    if not RATE_LIMITER.allow(f"insights:{dataset_id}", int(settings.CHAT_RATE_LIMIT_PER_MINUTE)):
        raise RateLimited()
    return await reword(report, llm, settings)
