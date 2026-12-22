"""OpenRouter LLM client with automatic fallback model."""

from __future__ import annotations

import logging
import os
from typing import Optional

import requests

from src.config import Config

logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

DEFAULT_FREE_FALLBACK_MODELS: tuple[str, ...] = (
    "z-ai/glm-5.3:free",
    "google/gemma-4-31b-it:free",
    "openrouter/free",
)


def _get_free_fallback_models() -> list[str]:
    raw = os.getenv("OPENROUTER_FREE_MODELS", "").strip()
    if raw:
        return [m.strip() for m in raw.split(",") if m.strip()]
    return list(DEFAULT_FREE_FALLBACK_MODELS)


class LLMClient:
    def __init__(self, config: Config, timeout: int = 60) -> None:
        self.config = config
        self.timeout = timeout

    @property
    def is_available(self) -> bool:
        return bool(self.config.openrouter_api_key)

    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.25,
        max_tokens: int = 1800,
    ) -> Optional[str]:
        if not self.is_available:
            logger.info("OPENROUTER_API_KEY not set; using deterministic fallback.")
            return None

        headers = {
            "Authorization": f"Bearer {self.config.openrouter_api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/JamesssssW/hk-market-brief-bot",
            "X-Title": "HK Market Brief Bot",
        }
        models: list[str] = []
        for candidate in (
            self.config.openrouter_model,
            self.config.openrouter_fallback_model,
            *_get_free_fallback_models(),
        ):
            if candidate and candidate not in models:
                models.append(candidate)

        for model_id in models:
            try:
                body = {
                    "model": model_id,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                }
                resp = requests.post(OPENROUTER_URL, headers=headers, json=body, timeout=self.timeout)
                resp.raise_for_status()
                data = resp.json()
                choices = data.get("choices") or []
                if choices:
                    text = (choices[0].get("message", {}).get("content") or "").strip()
                    if text:
                        actual = data.get("model") or model_id
                        logger.info("Generated copy via OpenRouter (%s, %d chars).", actual, len(text))
                        return text
            except Exception as exc:
                logger.warning("OpenRouter model %s failed: %s", model_id, exc)
        return None
