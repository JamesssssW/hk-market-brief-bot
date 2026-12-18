"""OpenRouter LLM client with automatic fallback model."""

from __future__ import annotations

import logging
from typing import Optional

import requests

from src.config import Config

logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


class LLMClient:
    def __init__(self, config: Config, timeout: int = 55) -> None:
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
        models = [self.config.openrouter_model]
        if self.config.openrouter_fallback_model and self.config.openrouter_fallback_model not in models:
            models.append(self.config.openrouter_fallback_model)

        for model_id in models:
            try:
                body = {
                    "model": model_id,
                    "temperature": temperature,
                    "max_tokens": max(max_tokens, 2000),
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
                        logger.info("Generated copy via OpenRouter (%s, %d chars).", model_id, len(text))
                        return text
            except Exception as exc:
                logger.warning("OpenRouter model %s failed: %s", model_id, exc)
        return None
