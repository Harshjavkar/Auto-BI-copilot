"""SQLAlchemy models for the dataset registry."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from ..core.db import Base


class Dataset(Base):
    """Registry row for an uploaded dataset."""

    __tablename__ = "datasets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # "csv" | "sqlite"
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="ready"
    )  # ready | deleted


class DatasetProfileMeta(Base):
    """Cached profile metadata for a dataset (registry side).

    Kept in a separate table so existing ``datasets`` rows do not need a
    schema migration. ``generated_at`` is the profile timestamp;
    ``profile_version`` bumps whenever the profiling code or config changes.
    """

    __tablename__ = "dataset_profile_meta"

    dataset_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    profile_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    source_mtime: Mapped[float] = mapped_column(Float, nullable=False)
    source_size: Mapped[int] = mapped_column(Integer, nullable=False)
