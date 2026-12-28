"""Cleaning endpoints (docs/contract/cleaning.md)."""

from __future__ import annotations

import asyncio
import io

from fastapi import APIRouter, Depends, UploadFile

from ..core.config import Settings, get_settings
from ..core.errors import ValidationError
from ..schemas import DatasetUploadResponse
from ..schemas.cleaning import CleaningPreview, CleaningRequest
from ..services import cleaning
from .datasets import upload_dataset

router = APIRouter()


@router.post("/datasets/{dataset_id}/cleaning/preview", response_model=CleaningPreview)
def preview_cleaning(
    dataset_id: str, body: CleaningRequest, settings: Settings = Depends(get_settings)
):
    return cleaning.preview(dataset_id, body.fixes, settings)


@router.post(
    "/datasets/{dataset_id}/cleaning", response_model=DatasetUploadResponse, status_code=201
)
async def clean_dataset(
    dataset_id: str, body: CleaningRequest, settings: Settings = Depends(get_settings)
):
    if not body.fixes:
        raise ValidationError("Choose at least one fix.")
    name, content = await asyncio.to_thread(cleaning.clean, dataset_id, body.fixes, settings)
    # Stored like any upload: same limits, same checks, a new id.
    return await upload_dataset(UploadFile(io.BytesIO(content), filename=name), settings)
