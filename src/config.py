"""Configuration loader for hk-market-brief-bot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "y", "on"}


@dataclass(frozen=True)
class Config:
    webhooks: tuple[str, ...]
    openrouter_api_key: str
    openrouter_model: str
    openrouter_fallback_model: str
    jin10_mcp_token: str
    hk_min_market_cap_hkd: float
    hk_min_turnover_hkd: float
    hk_min_avg_vol_10d: int
    hk_min_rvol: float
    hk_min_abs_change_pct: float
    hk_max_movers_per_side: int
    hk_midday_min_turnover_hkd: float
    hk_midday_min_rvol: float
    include_source_links: bool
    output_dir: Path


def load_config() -> Config:
    load_dotenv()
    raw_webhooks = [
        os.getenv("DISCORD_WEBHOOK_HK_BRIEF", "").strip(),
        os.getenv("DISCORD_WEBHOOK_HK_BRIEF_2", "").strip(),
    ]
    urls: list[str] = []
    for item in raw_webhooks:
        for part in item.split(","):
            u = part.strip()
            if u and u not in urls:
                urls.append(u)

    return Config(
        webhooks=tuple(urls),
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
        openrouter_model=os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini").strip() or "openai/gpt-4o-mini",
        openrouter_fallback_model=(
            os.getenv("OPENROUTER_FALLBACK_MODEL", "google/gemini-2.5-flash-lite").strip()
            or "google/gemini-2.5-flash-lite"
        ),
        jin10_mcp_token=os.getenv("JIN10_MCP_TOKEN", "").strip(),
        hk_min_market_cap_hkd=_env_float("HK_MIN_MARKET_CAP_HKD", 10_000_000_000.0),
        hk_min_turnover_hkd=_env_float("HK_MIN_TURNOVER_HKD", 100_000_000.0),
        hk_min_avg_vol_10d=_env_int("HK_MIN_AVG_VOL_10D", 500_000),
        hk_min_rvol=_env_float("HK_MIN_RVOL", 2.0),
        hk_min_abs_change_pct=_env_float("HK_MIN_ABS_CHANGE_PCT", 2.0),
        hk_max_movers_per_side=_env_int("HK_MAX_MOVERS_PER_SIDE", 8),
        hk_midday_min_turnover_hkd=_env_float("HK_MIDDAY_MIN_TURNOVER_HKD", 50_000_000.0),
        hk_midday_min_rvol=_env_float("HK_MIDDAY_MIN_RVOL", 1.2),
        include_source_links=_env_bool("INCLUDE_SOURCE_LINKS", True),
        output_dir=Path(os.getenv("OUTPUT_DIR", "output")),
    )
