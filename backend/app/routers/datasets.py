"""Dataset upload, list, get, and delete endpoints."""

from __future__ import annotations

import os
import shutil
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy.orm import Session

from ..core.config import Settings, get_settings
from ..core.db import get_session_factory
from ..core.errors import NotFoundError, UploadError, ValidationError
from ..schemas import (  # noqa: E402
    ColumnInfo,
    DatasetDetail,
    DatasetList,
    DatasetMetadata,
    DatasetProfile,
    DatasetSchema,
    DatasetUploadResponse,
    TableInfo,
)
from ..services import dataset as dataset_service
from ..services.profiler import (
    _PREVIEW_LIMIT_CAP,
    _PREVIEW_OFFSET_CAP,
    Profiler,
    preview_table,
)
from ..services.storage import StoredFile, store_upload

router = APIRouter()


def get_db():
    factory = get_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()


DbDep = Annotated[Session, Depends(get_db)]


def _validate_dataset_id(dataset_id: str) -> None:
    """Raise 422 for malformed (non-UUID) dataset ids."""
    try:
        uuid.UUID(dataset_id)
    except (ValueError, AttributeError) as exc:
        raise ValidationError(f"Invalid dataset id '{dataset_id}'.") from exc


def _get_dataset_or_404(dataset_id: str, db: Session):
    _validate_dataset_id(dataset_id)
    from ..models import dataset as dataset_model

    row = db.get(dataset_model.Dataset, dataset_id)
    if row is None or row.status != "ready":
        raise NotFoundError("Dataset not found")
    return row


@router.post("/datasets", response_model=DatasetUploadResponse, status_code=201)
async def upload_dataset(
    file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
):
    """Validate, store, and register an uploaded CSV or SQLite dataset."""
    stored: StoredFile = await store_upload(file, settings)

    source_path = os.path.join(stored.storage_dir, stored.stored_name)
    try:
        if stored.kind == "csv":
            schema = dataset_service.inspect_csv(source_path, stored.display_name)
        else:
            schema = dataset_service.inspect_sqlite(source_path)
    except UploadError:
        shutil.rmtree(stored.storage_dir, ignore_errors=True)
        raise

    # Enforce row / column limits after parse.
    for table in schema["tables"]:
        if len(table["columns"]) > settings.MAX_COLUMNS:
            shutil.rmtree(stored.storage_dir, ignore_errors=True)
            raise UploadError(
                "validation_error",
                f"Table '{table['name']}' has {len(table['columns'])} columns; "
                f"limit is {settings.MAX_COLUMNS}.",
                status_code=422,
            )
        if table["row_count"] > settings.MAX_ROWS:
            shutil.rmtree(stored.storage_dir, ignore_errors=True)
            raise UploadError(
                "validation_error",
                f"Table '{table['name']}' has {table['row_count']} rows; "
                f"limit is {settings.MAX_ROWS}.",
                status_code=422,
            )

    from ..models import dataset as dataset_model

    db = get_session_factory()()
    try:
        row = dataset_model.Dataset(
            id=stored.dataset_id,
            display_name=stored.display_name,
            kind=stored.kind,
            size_bytes=stored.size_bytes,
            status="ready",
        )
        db.add(row)
        db.commit()
    finally:
        db.close()

    return DatasetUploadResponse(
        id=stored.dataset_id,
        display_name=stored.display_name,
        kind=stored.kind,
        size_bytes=stored.size_bytes,
        status="ready",
    )


@router.get("/datasets", response_model=DatasetList)
def list_datasets(
    db: DbDep,
    settings: Settings = Depends(get_settings),
):
    from ..models import dataset as dataset_model

    rows = db.query(dataset_model.Dataset).order_by(dataset_model.Dataset.created_at.desc()).all()
    return DatasetList(
        datasets=[
            DatasetMetadata(
                id=r.id,
                display_name=r.display_name,
                kind=r.kind,
                size_bytes=r.size_bytes,
                created_at=r.created_at,
                status=r.status,
            )
            for r in rows
        ]
    )


@router.get("/datasets/{dataset_id}", response_model=DatasetDetail)
def get_dataset(
    dataset_id: str,
    db: DbDep,
    settings: Settings = Depends(get_settings),
):
    _validate_dataset_id(dataset_id)
    from ..models import dataset as dataset_model

    row = db.get(dataset_model.Dataset, dataset_id)
    if row is None or row.status != "ready":
        raise NotFoundError("Dataset not found")

    source_path = os.path.join(
        settings.DATA_DIR,
        "datasets",
        dataset_id,
        "source.csv" if row.kind == "csv" else "source.db",
    )
    try:
        if row.kind == "csv":
            schema = dataset_service.inspect_csv(source_path, row.display_name)
        else:
            schema = dataset_service.inspect_sqlite(source_path)
    except UploadError as exc:
        raise NotFoundError("Dataset storage is unavailable") from exc

    # Attach a compact profile summary if a cached profile exists, without
    # forcing computation.
    profile_summary = None
    try:
        from ..services.profiler import profile_summary_for_dataset

        summary = profile_summary_for_dataset(dataset_id, settings)
        if isinstance(summary, dict):
            profile_summary = ProfileSummary.model_validate(summary)
    except Exception:
        # Profiling infra must never break the dataset detail endpoint.
        profile_summary = None

    return DatasetDetail(
        metadata=DatasetMetadata(
            id=row.id,
            display_name=row.display_name,
            kind=row.kind,
            size_bytes=row.size_bytes,
            created_at=row.created_at,
            status=row.status,
        ),
        schema=DatasetSchema(
            tables=[
                TableInfo(
                    name=t["name"],
                    row_count=t["row_count"],
                    columns=[
                        ColumnInfo(
                            name=c["name"],
                            original_name=c.get("original_name"),
                            data_type=c["data_type"],
                        )
                        for c in t["columns"]
                    ],
                )
                for t in schema["tables"]
            ]
        ),
        profile_summary=profile_summary,
    )


@router.delete("/datasets/{dataset_id}", status_code=204)
def delete_dataset(
    dataset_id: str,
    db: DbDep,
    settings: Settings = Depends(get_settings),
):
    from ..models import dataset as dataset_model

    row = db.get(dataset_model.Dataset, dataset_id)
    if row is None or row.status != "ready":
        raise NotFoundError("Dataset not found")

    storage_dir = os.path.join(settings.DATA_DIR, "datasets", dataset_id)
    shutil.rmtree(storage_dir, ignore_errors=True)

    # Remove cached profile if present.
    profile_path = os.path.join(storage_dir, "profile.json")
    if os.path.exists(profile_path):
        try:
            os.remove(profile_path)
        except OSError:
            pass

    row.status = "deleted"
    db.add(row)
    db.commit()
    return None


def _get_dataset_or_404(dataset_id: str, db: Session):
    from ..models import dataset as dataset_model

    row = db.get(dataset_model.Dataset, dataset_id)
    if row is None or row.status != "ready":
        raise NotFoundError("Dataset not found")
    return row


@router.get("/datasets/{dataset_id}/profile", response_model=DatasetProfile)
def get_profile(
    dataset_id: str,
    db: DbDep,
    settings: Settings = Depends(get_settings),
):
    """Return the cached profile, generating it on first call."""
    _validate_dataset_id(dataset_id)
    _get_dataset_or_404(dataset_id, db)
    return Profiler(dataset_id, settings).profile(force=False)


@router.post("/datasets/{dataset_id}/profile/refresh", response_model=DatasetProfile)
def refresh_profile(
    dataset_id: str,
    db: DbDep,
    settings: Settings = Depends(get_settings),
):
    """Force recomputation of the profile and update the cache."""
    _validate_dataset_id(dataset_id)
    _get_dataset_or_404(dataset_id, db)
    return Profiler(dataset_id, settings).profile(force=True)


@router.get("/datasets/{dataset_id}/preview")
def preview_dataset(
    dataset_id: str,
    db: DbDep,
    table: str = Query(..., description="Table to preview (must be a known table)."),
    limit: int = Query(50, ge=0),
    offset: int = Query(0, ge=0),
    settings: Settings = Depends(get_settings),
):
    """Read-only preview of rows for an allowed table."""
    _validate_dataset_id(dataset_id)
    _get_dataset_or_404(dataset_id, db)
    if limit < 0 or offset < 0:
        raise ValidationError("limit and offset must be non-negative.")
    limit = min(int(limit), _PREVIEW_LIMIT_CAP)
    offset = min(int(offset), _PREVIEW_OFFSET_CAP)
    return preview_table(dataset_id, table, limit=limit, offset=offset, settings=settings)
