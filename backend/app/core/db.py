"""SQLAlchemy engine and session for app metadata stored in DATA_DIR/app.db."""

from __future__ import annotations

import os
from typing import Optional

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


_session_factory: Optional[sessionmaker] = None


def create_engine_and_session(settings=None):
    """Create the SQLAlchemy engine and a session factory for ``settings``.

    Ensures DATA_DIR exists so the SQLite file can be created.
    """
    settings = settings or get_settings()
    os.makedirs(settings.DATA_DIR, exist_ok=True)
    database_url = f"sqlite:///{os.path.join(settings.DATA_DIR, 'app.db')}"
    engine = create_engine(database_url, connect_args={"check_same_thread": False})
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return engine, session_factory


def get_session_factory(settings=None):
    """Return (creating if needed) the session factory for the current settings."""
    global _session_factory
    settings = settings or get_settings()
    if _session_factory is None:
        _, _session_factory = create_engine_and_session(settings)
    return _session_factory


def reset_session_factory(settings=None) -> sessionmaker:
    """Replace the module session factory (mainly for tests)."""
    global _session_factory
    _, _session_factory = create_engine_and_session(settings)
    return _session_factory


engine, SessionLocal = create_engine_and_session()


def init_db(settings=None) -> None:
    """Create all SQLAlchemy-mapped tables."""
    # Import models so they register on Base.metadata before create_all.
    from ..models import chat as _chat_model  # noqa: F401
    from ..models import dataset as _dataset_model  # noqa: F401
    from ..models import report as _report_model  # noqa: F401

    settings = settings or get_settings()
    engine_local, _ = create_engine_and_session(settings)
    Base.metadata.create_all(bind=engine_local)


def get_db():
    """Yield a SQLAlchemy session using the module session factory."""
    factory = get_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()
