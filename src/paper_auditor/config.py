"""Runtime configuration for Nebula Paper Auditor (zero external retrieval during judging)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

AuditorMode = Literal["hybrid", "deterministic"]


class AuditorSettings(BaseSettings):
    """Configuration loaded from environment or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    auditor_mode: AuditorMode = "hybrid"

    # Project policy aligned with Specific Rule 5(b): review supplied folder files only, no external assessments
    allow_external_retrieval: bool = False

    # Hybrid model routing: ultra-fast Haiku 5.5 ($0.10/1M) for extraction/codegen + Sonnet 5 for deep review
    extraction_model: str = "anthropic/claude-haiku-5-5"
    codegen_model: str = "anthropic/claude-haiku-5-5"
    verification_model: str = "anthropic/claude-sonnet-5"
    collection_model: str = "anthropic/claude-sonnet-5"
    fallback_models: str = "anthropic/claude-sonnet-4-6,gemini/gemini-3.5-flash-lite"

    # Optional API keys (gracefully degrades to deterministic $0 mode if omitted)
    gemini_api_key: str | None = None
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None

    # Speed, safety & budget bounds
    max_concurrency: int = Field(default=3, ge=1, le=16)
    code_timeout_seconds: int = Field(default=30, ge=5, le=120)
    max_pdf_pages: int = Field(default=60, ge=1, le=250)
    max_claims_per_paper: int = Field(default=12, ge=1, le=30)

    def fallback_models_list(self) -> list[str]:
        return [m.strip() for m in self.fallback_models.split(",") if m.strip()]
