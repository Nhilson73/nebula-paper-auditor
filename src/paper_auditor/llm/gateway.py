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
litellm.drop_params = True

Role = Literal["extraction", "codegen", "verification", "collection"]
T = TypeVar("T", bound=BaseModel)

_ENV_BY_PREFIX = {
    "gemini": ("NEBULA_GEMINI_KEY", "GEMINI_API_KEY"),
    "anthropic": ("NEBULA_ANTHROPIC_KEY", "ANTHROPIC_API_KEY"),
    "openai": ("NEBULA_OPENAI_KEY", "OPENAI_API_KEY"),
}


def _extract_json(raw: str) -> str:
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, flags=re.DOTALL)
    candidate = fenced.group(1) if fenced else raw
    start = candidate.find("{")
    if start == -1:
        return candidate
    try:
        decoder = json.JSONDecoder()
        obj, _end = decoder.raw_decode(candidate, idx=start)
        return json.dumps(obj, ensure_ascii=False)
    except json.JSONDecodeError:
        end = candidate.rfind("}")
        if end > start:
            return candidate[start : end + 1]
        return candidate


class CallUsage(BaseModel):
    model: str
    tokens: int = 0
    cost_usd: float = 0.0


class HybridLLMGateway:
    """Routes fast extraction/codegen to Claude Haiku 5.5 / Gemini Flash and deep auditing to Claude Sonnet 5."""

    def __init__(self, settings: AuditorSettings):
        self.settings = settings
        self.models_used: set[str] = set()
        self.total_tokens: int = 0
        self.total_cost_usd: float = 0.0

    def _resolve_api_key(self, model: str) -> str | None:
        if self.settings.auditor_mode == "deterministic":
            return None
        prefix = model.split("/", 1)[0] if "/" in model else "openai"
        env_vars = _ENV_BY_PREFIX.get(prefix, ())
        for env_var in env_vars:
            val = os.getenv(env_var)
            if val:
                return val.strip()
        std_attr = f"{prefix}_api_key"
        val = getattr(self.settings, std_attr, None)
        return val.strip() if isinstance(val, str) and val.strip() else None

    def _has_key(self, model: str) -> bool:
        return bool(self._resolve_api_key(model))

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
        max_tokens: int = 8192,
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
            "No markdown fences, no prose outside JSON.\n"
            f"{schema_str}"
        )

        for model in candidates:
            try:
                api_key = self._resolve_api_key(model)
                stream = await litellm.acompletion(
                    model=model,
                    api_key=api_key,
                    messages=[
                        {"role": "system", "content": full_system},
                        {"role": "user", "content": user_prompt},
                    ],
                    max_tokens=max_tokens,
                    reasoning_effort="low",
                    timeout=120,
                    stream=True,
                    stream_options={"include_usage": True},
                )
                chunks: list[str] = []
                prompt_tokens = 0
                completion_tokens = 0
                async for chunk in stream:
                    choices = getattr(chunk, "choices", None) or []
                    if choices:
                        delta = getattr(choices[0], "delta", None)
                        piece = getattr(delta, "content", None) if delta else None
                        if piece:
                            chunks.append(piece)
                    u = getattr(chunk, "usage", None)
                    if u:
                        prompt_tokens = int(getattr(u, "prompt_tokens", 0) or prompt_tokens)
                        completion_tokens = int(getattr(u, "completion_tokens", 0) or completion_tokens)

                content = "".join(chunks)
                tokens = prompt_tokens + completion_tokens
                try:
                    info = litellm.model_cost.get(model) or litellm.model_cost.get(
                        model.split("/", 1)[-1]
                    ) or {}
                    cost = (
                        prompt_tokens * float(info.get("input_cost_per_token", 0.0))
                        + completion_tokens * float(info.get("output_cost_per_token", 0.0))
                    )
                except (ValueError, KeyError, TypeError, AttributeError):
                    cost = 0.0

                raw_json = _extract_json(content)
                try:
                    parsed = schema.model_validate_json(raw_json)
                except Exception:  # noqa: BLE001
                    parsed = schema.model_validate(json.loads(raw_json, strict=False))
                self.models_used.add(model)
                self.total_tokens += tokens
                self.total_cost_usd += cost
                return parsed, CallUsage(model=model, tokens=tokens, cost_usd=cost)
            except Exception as exc:  # noqa: BLE001  # pragma: no cover - provider fallback
                logger.warning("LLM call failed for role=%s model=%s: %s", role, model, exc)

        return None, CallUsage(model="deterministic_fallback")
