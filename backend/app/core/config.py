"""Application configuration loaded from backend/.env via pydantic-settings."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. All values come from environment / .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # Nemotron / NVIDIA API
    NVIDIA_API_KEY: SecretStr = SecretStr("")
    NVIDIA_BASE_URL: str = "https://integrate.api.nvidia.com/v1"
    NVIDIA_MODEL: str = "nvidia/nemotron-3-ultra-550b-a55b"

    # Upload limits
    MAX_UPLOAD_MB: int = 50
    MAX_ROWS: int = 2_000_000
    MAX_COLUMNS: int = 500

    # Storage
    DATA_DIR: str = "./data"

    # Profiling limits
    PROFILE_SAMPLE_ROWS: int = 500_000
    PROFILE_TIMEOUT_SECONDS: float = 30.0
    PROFILE_MAX_COLUMNS: int = 200

    # LLM client
    LLM_TIMEOUT_SECONDS: int = 60


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings instance. Tests can clear the cache and rebuild."""
    return Settings()


# Convenience module-level instance for direct imports.
settings = get_settings()
