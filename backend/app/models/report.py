"""SQLAlchemy models for reports: one per dataset, holding pinned, masked snapshots."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..core.db import Base
from .chat import _now


class Report(Base):
    __tablename__ = "reports"

    dataset_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)


class ReportItem(Base):
    __tablename__ = "report_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    dataset_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    snapshot: Mapped[str] = mapped_column(Text, nullable=False)  # JSON, already PII-masked
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
