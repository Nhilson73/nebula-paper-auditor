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

    # Specific Rule 5(b): NEVER perform open web search or retrieve third-party assessments/reviews
    allow_external_retrieval: bool = False

    # Specific Rule 5(a)(ii): identify & safely fetch public datasets/code/supplements cited by the paper itself
    allow_cited_resource_fetch: bool = True
    fetch_in_deterministic_mode: bool = False
    cited_resource_timeout_seconds: float = Field(default=10.0, ge=2.0, le=30.0)
    cited_resource_budget_seconds: float = Field(default=25.0, ge=5.0, le=90.0)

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

    def should_fetch_cited_resources(self) -> bool:
        if not self.allow_cited_resource_fetch:
            return False
        if self.auditor_mode == "deterministic":
            return self.fetch_in_deterministic_mode
        return True
