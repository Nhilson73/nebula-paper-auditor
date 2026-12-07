"""Hybrid LLM Gateway using LiteLLM with strict JSON schema validation and zero-crash fallback."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Literal, TypeVar

import litellm
from pydantic import BaseModel

from paper_auditor.config import AuditorSettings

logger = logging.getLogger(__name__)
litellm.suppress_debug_info = True

Role = Literal["extraction", "codegen", "verification", "collection"]
T = TypeVar("T", bound=BaseModel)

_ENV_BY_PREFIX = {
    "gemini": "GEMINI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
}


def _extract_json(raw: str) -> str:
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, flags=re.DOTALL)
    if fenced:
        return fenced.group(1)
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        return raw[start : end + 1]
    return raw


class CallUsage(BaseModel):
    model: str
    tokens: int = 0
    cost_usd: float = 0.0


class HybridLLMGateway:
    """Routes fast extraction/codegen to Gemini Flash and deep auditing to Claude Sonnet."""

    def __init__(self, settings: AuditorSettings):
        self.settings = settings
        self.models_used: set[str] = set()
        self.total_tokens: int = 0
        self.total_cost_usd: float = 0.0

    def _has_key(self, model: str) -> bool:
        if self.settings.auditor_mode == "deterministic":
            return False
        prefix = model.split("/", 1)[0] if "/" in model else "openai"
        env_var = _ENV_BY_PREFIX.get(prefix)
        if not env_var:
            return False
        val = getattr(self.settings, env_var.lower(), None) or os.getenv(env_var)
        return bool(val)

    def _candidates(self, role: Role) -> list[str]:
        role_map = {
            "extraction": self.settings.extraction_model,
            "codegen": self.settings.codegen_model,
            "verification": self.settings.verification_model,
            "collection": self.settings.collection_model,
        }
        ordered = [role_map[role]]
        for fb in self.settings.fallback_models_list():
            if fb not in ordered:
                ordered.append(fb)
        return [m for m in ordered if self._has_key(m)]

    def has_live_llm(self, role: Role = "verification") -> bool:
        return bool(self._candidates(role))

    async def structured_call(
        self,
        *,
        role: Role,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        max_tokens: int = 4096,
    ) -> tuple[T | None, CallUsage]:
        """Call the configured LLM for `role` and strictly validate against `schema`.

        Returns `(None, CallUsage)` cleanly if offline/deterministic or all providers fail.
        """
        candidates = self._candidates(role)
        if not candidates:
            return None, CallUsage(model="deterministic")

        schema_str = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        full_system = (
            f"{system_prompt}\n\n"
            "CRITICAL OUTPUT FORMAT: Return ONLY a single valid JSON object matching this JSON Schema. "
            "No prose outside JSON.\n"
            f"{schema_str}"
        )

        for model in candidates:
            try:
                resp = await litellm.acompletion(
                    model=model,
                    messages=[
                        {"role": "system", "content": full_system},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=0.0,
                    max_tokens=max_tokens,
                )
                content = resp.choices[0].message.content or ""
                usage = getattr(resp, "usage", None)
                tokens = int(
                    (getattr(usage, "prompt_tokens", 0) or 0)
                    + (getattr(usage, "completion_tokens", 0) or 0)
                )
                try:
                    cost = float(litellm.completion_cost(completion_response=resp) or 0.0)
                except (ValueError, KeyError, TypeError, AttributeError):
                    cost = 0.0

                parsed = schema.model_validate_json(_extract_json(content))
                self.models_used.add(model)
                self.total_tokens += tokens
                self.total_cost_usd += cost
                return parsed, CallUsage(model=model, tokens=tokens, cost_usd=cost)
            except Exception as exc:  # noqa: BLE001  # pragma: no cover - provider fallback
                logger.warning("LLM call failed for role=%s model=%s: %s", role, model, exc)

        return None, CallUsage(model="deterministic_fallback")
