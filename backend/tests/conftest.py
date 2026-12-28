"""Pytest configuration and shared test fixtures.

Provides a :func:`tmp_settings` fixture that overrides DATA_DIR to a temporary
directory so tests never touch the real ``data/`` tree.
"""

from __future__ import annotations

import os

import pytest
from app.core import config as config_module
from app.core.config import Settings

from tests.chat_harness import h, make_harness  # noqa: F401  (shared fixtures)


def pytest_configure(config):
    """Never use the provider or key from backend/.env, except in ``-m live`` runs (G36)."""
    if config.getoption("markexpr", "") != "live":
        os.environ["NVIDIA_API_KEY"] = ""
        os.environ["NVIDIA_BASE_URL"] = "http://127.0.0.1:9/v1"
        os.environ["LLM_FALLBACKS"] = "[]"
        config_module.get_settings.cache_clear()


@pytest.fixture
def tmp_settings(tmp_path, monkeypatch):
    """Override DATA_DIR to a temp dir and clear the settings cache."""
    config_module.get_settings.cache_clear()
    settings = Settings(DATA_DIR=str(tmp_path / "data"))
    monkeypatch.setattr(config_module, "settings", settings, raising=False)
    monkeypatch.setattr(config_module, "get_settings", lambda: settings, raising=False)
    return settings
