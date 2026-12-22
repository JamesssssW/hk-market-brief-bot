"""Local LLM (Cloudflare Tunnel) + OpenRouter LLM client with automatic fallback."""

from __future__ import annotations

import logging
import os
from typing import Optional

import requests

from src.config import Config

logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

DEFAULT_LOCAL_LLM_MODEL = "qwen4:35b-a3b"
DEFAULT_LOCAL_REASONING_EFFORT = "none"
DEFAULT_LOCAL_CONNECT_TIMEOUT = 4.0
DEFAULT_LOCAL_READ_TIMEOUT = 120.0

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


def _resolve_local_chat_url(raw_base_url: str) -> str:
    base = raw_base_url.strip().rstrip("/")
    if not base:
        return ""
    if base.endswith("/chat/completions"):
        return base
    if base.endswith("/v1"):
        return f"{base}/chat/completions"
    return f"{base}/v1/chat/completions"


def _parse_timeout_env(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
        return val if val > 0 else default
    except ValueError:
        logger.warning("Invalid %s=%r; using default %.1fs.", name, raw, default)
        return default


def _build_local_headers() -> dict[str, str]:
    headers: dict[str, str] = {"Content-Type": "application/json"}
    api_key = os.getenv("LOCAL_LLM_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    cf_id = os.getenv("CF_ACCESS_CLIENT_ID", "").strip()
    cf_secret = os.getenv("CF_ACCESS_CLIENT_SECRET", "").strip()
    if cf_id:
        headers["CF-Access-Client-Id"] = cf_id
    if cf_secret:
        headers["CF-Access-Client-Secret"] = cf_secret
    return headers


class LLMClient:
    def __init__(self, config: Config, timeout: int = 60) -> None:
        self.config = config
        self.timeout = timeout

    @property
    def is_available(self) -> bool:
        return bool(os.getenv("LOCAL_LLM_BASE_URL", "").strip() or self.config.openrouter_api_key)

    def _call_local_llm(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> Optional[str]:
        raw_base = os.getenv("LOCAL_LLM_BASE_URL", "").strip()
        if not raw_base:
            return None

        url = _resolve_local_chat_url(raw_base)
        model_id = os.getenv("LOCAL_LLM_MODEL", "").strip() or DEFAULT_LOCAL_LLM_MODEL
        connect_timeout = _parse_timeout_env("LOCAL_LLM_CONNECT_TIMEOUT", DEFAULT_LOCAL_CONNECT_TIMEOUT)
        read_timeout = _parse_timeout_env("LOCAL_LLM_TIMEOUT", DEFAULT_LOCAL_READ_TIMEOUT)
        headers = _build_local_headers()
        body: dict[str, object] = {
            "model": model_id,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        reasoning_effort = os.getenv("LOCAL_LLM_REASONING_EFFORT", DEFAULT_LOCAL_REASONING_EFFORT).strip()
        if reasoning_effort and reasoning_effort.lower() != "omit":
            body["reasoning_effort"] = reasoning_effort
        for attempt in range(1, 3):
            try:
                resp = requests.post(
                    url,
                    headers=headers,
                    json=body,
                    timeout=(connect_timeout, read_timeout),
                )
                if resp.status_code >= 400:
                    detail = (getattr(resp, "text", "") or "").strip().replace("\n", " ")[:300]
                    is_cold_load_crash = (
                        resp.status_code == 500
                        and (
                            "shared object initialization failed" in detail
                            or "0xc0000409" in detail
                            or "llama-server process has terminated" in detail
                        )
                    )
                    if is_cold_load_crash and attempt == 1:
                        import time

                        logger.warning(
                            "Local LLM (%s) hit transient HTTP 500 cold-load crash (%s); retrying once...",
                            model_id,
                            detail[:140],
                        )
                        time.sleep(3.0)
                        continue
                    logger.warning(
                        "Local LLM (%s) returned HTTP %d: %s; falling back to OpenRouter.",
                        model_id,
                        resp.status_code,
                        detail or getattr(resp, "reason", ""),
                    )
                    return None
                data = resp.json()
                choices = data.get("choices") or []
                if choices:
                    text = (choices[0].get("message", {}).get("content") or "").strip()
                    if text:
                        actual = data.get("model") or model_id
                        logger.info("Generated copy via Local LLM (%s, %d chars).", actual, len(text))
                        return text
                logger.warning("Local LLM (%s) returned empty content; falling back to OpenRouter.", model_id)
                return None
            except Exception as exc:
                logger.warning("Local LLM (%s) unavailable, falling back to OpenRouter: %s", model_id, exc)
                return None
        return None

    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.25,
        max_tokens: int = 1800,
    ) -> Optional[str]:
        if not self.is_available:
            logger.info("No LOCAL_LLM_BASE_URL or OPENROUTER_API_KEY set; using deterministic fallback.")
            return None

        # 0. Priority: Local LLM via Cloudflare Tunnel (fast-fail when PC is off)
        local_text = self._call_local_llm(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        if local_text:
            return local_text

        if not self.config.openrouter_api_key:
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
