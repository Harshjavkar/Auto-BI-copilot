"""Application configuration loaded from backend/.env via pydantic-settings.

Every field can be set with an environment variable of the same name.
``LLM_FALLBACKS`` is read as JSON.
"""

from functools import lru_cache
from typing import Literal, Optional

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class LLMFallback(BaseModel):
    """One OpenAI-compatible fallback provider (G31: only these and the primary are contacted).

    ``api_key_env`` names the environment variable that holds this provider's key; the
    key itself is never stored in settings. It may be empty (for example local Ollama).
    """

    name: str = Field(min_length=1)
    base_url: str = Field(min_length=1)
    model: str = Field(min_length=1)
    api_key_env: str = ""
    supports_thinking: bool = False


class Settings(BaseSettings):
    """Runtime configuration. All values come from environment / .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # Nemotron / NVIDIA API (primary model)
    NVIDIA_API_KEY: Optional[SecretStr] = None
    NVIDIA_BASE_URL: str = "https://integrate.api.nvidia.com/v1"
    NVIDIA_MODEL: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"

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
    LLM_THINKING: bool = True  # reasoning switch for SQL generation (primary model)
    LLM_TEMPERATURE: float = Field(default=0.1, gt=0, le=1)  # NVIDIA accepts (0, 1]
    LLM_MAX_TOKENS: int = Field(default=16384, ge=1, le=32768)  # includes reasoning tokens
    LLM_TIMEOUT_SECONDS: float = Field(default=60, gt=0)  # per HTTP request
    LLM_SDK_MAX_RETRIES: int = Field(default=1, ge=0, le=5)  # openai SDK retries per call
    LLM_COOLDOWN_SECONDS: float = Field(default=60, ge=0)
    LLM_FALLBACKS: list[LLMFallback] = Field(default_factory=list)

    # Chat limits (docs/contract/phase3.md "Limits")
    CHAT_MAX_ROWS: int = Field(default=1000, ge=1)
    QUERY_TIMEOUT_SECONDS: float = Field(default=10, gt=0)
    QUERY_MEMORY_LIMIT_MB: int = Field(default=512, ge=1)
    CHAT_RATE_LIMIT_PER_MINUTE: int = Field(default=10, ge=1)
    CHAT_QUESTION_MAX_CHARS: int = Field(default=1000, ge=1)
    CHAT_TOTAL_TIMEOUT_SECONDS: float = Field(default=120, gt=0)
    LLM_MAX_VALIDATION_ATTEMPTS: int = Field(default=3, ge=1)
    LLM_MAX_CALLS_PER_QUESTION: int = Field(default=6, ge=1)
    PRIVACY_MODE: Literal["schema_only", "schema_plus_samples"] = "schema_only"
    SAMPLE_ROWS_MAX: int = Field(default=10, ge=1, le=10)

    # Auto-insights (docs/contract/phase5.md)
    INSIGHTS_MAX_ROWS: int = Field(default=100_000, ge=100)
    INSIGHTS_MAX_COLUMNS: int = Field(default=30, ge=1)
    INSIGHTS_TIMEOUT_SECONDS: float = Field(default=30, gt=0)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings instance. Tests can clear the cache and rebuild."""
    return Settings()


# Convenience module-level instance for direct imports.
settings = get_settings()
