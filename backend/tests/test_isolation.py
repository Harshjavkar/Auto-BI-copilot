"""G36: unit tests never use the provider or key in backend/.env."""

from app.core.config import Settings
from app.services.llm import build_providers


def test_no_real_provider_is_configured_in_unit_tests():
    settings = Settings()
    assert build_providers(settings) == []
    assert settings.NVIDIA_BASE_URL.startswith("http://127.0.0.1")
