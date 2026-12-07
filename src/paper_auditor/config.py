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

    # Rule 6(b) compliance: web search and external retrieval are strictly disabled during judging
    allow_external_retrieval: bool = False

    # Hybrid model routing: fast Gemini Flash for extraction/codegen + Claude Sonnet for deep review
    extraction_model: str = "gemini/gemini-2.5-flash"
    codegen_model: str = "gemini/gemini-2.5-flash"
    verification_model: str = "anthropic/claude-sonnet-4-5"
    collection_model: str = "anthropic/claude-sonnet-4-5"
    fallback_models: str = "openai/gpt-4.1-mini,gemini/gemini-2.5-flash"

    # Optional API keys (gracefully degrades to deterministic $0 mode if omitted)
    gemini_api_key: str | None = None
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None

    # Speed, safety & budget bounds
    max_concurrency: int = Field(default=4, ge=1, le=16)
    code_timeout_seconds: int = Field(default=30, ge=5, le=120)
    max_pdf_pages: int = Field(default=60, ge=1, le=250)
    max_claims_per_paper: int = Field(default=12, ge=1, le=30)

    def fallback_models_list(self) -> list[str]:
        return [m.strip() for m in self.fallback_models.split(",") if m.strip()]
