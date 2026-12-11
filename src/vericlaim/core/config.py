"""Runtime configuration loaded from environment variables or a local ``.env``.

Everything is optional so the project runs offline without credentials. The
Gemini key is held as ``SecretStr`` and never appears in ``repr`` or dumps.
No Gemini model name is assumed: ``GEMINI_MODEL`` stays empty until chosen.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    ai_provider: Literal["gemini", "mock"] = "gemini"
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = None
    vericlaim_assistant_enabled: bool = False
    vericlaim_assistant_provider: Literal["gemini", "groq"] = "gemini"
    groq_api_key: SecretStr | None = None
    vericlaim_assistant_model: str | None = None
    ai_timeout_seconds: float = Field(default=30.0, gt=0, le=600, allow_inf_nan=False)
    ai_max_retries: int = Field(default=1, ge=0, le=5)

    @field_validator("gemini_api_key", "groq_api_key", mode="before")
    @classmethod
    def _blank_key_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("gemini_model", "vericlaim_assistant_model", mode="before")
    @classmethod
    def _blank_model_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def gemini_configured(self) -> bool:
        """True only when both a key and a model identifier are set."""
        return (
            self.gemini_api_key is not None
            and not self.gemini_api_key.get_secret_value().startswith("gsk_")
            and self.gemini_model is not None
        )


def load_settings(*, env_file: str | None = ".env") -> Settings:
    """Load settings; pass ``env_file=None`` to ignore any local ``.env`` (tests)."""
    return Settings(_env_file=env_file)  # type: ignore[call-arg]
