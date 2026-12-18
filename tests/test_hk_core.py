"""Unit tests for HK holiday calendar, volume anomaly movers Embed, ADR Embed, and dry-run Discord client."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.discord_client import DiscordClient
from src.hk_calendar import is_hk_market_holiday, should_run_hk_today
from src.hk_volume_movers import build_hk_volume_movers_embed
from src.jobs.hk_premarket import _build_adr_embed
from src.llm_client import LLMClient
from src.config import Config


def _dummy_config(tmp_path: Path) -> Config:
    return Config(
        webhooks=(),
        openrouter_api_key="",
        openrouter_model="openai/gpt-4o-mini",
        openrouter_fallback_model="google/gemini-2.5-flash-lite",
        jin10_mcp_token="",
        hk_min_market_cap_hkd=10_000_000_000.0,
        hk_min_turnover_hkd=100_000_000.0,
        hk_min_avg_vol_10d=500_000,
        hk_min_rvol=2.0,
        hk_min_abs_change_pct=2.0,
        hk_max_movers_per_side=8,
        include_source_links=False,
        output_dir=tmp_path,
    )


def test_hk_calendar_holidays_and_weekdays() -> None:
    # 2026-12-25 Christmas Day (Friday) -> holiday
    assert is_hk_market_holiday(date(2026, 12, 25)) is True
    # 2026-12-19 Saturday -> weekend
    assert is_hk_market_holiday(date(2026, 12, 19)) is True
    # 2026-12-18 Friday -> normal HKEX trading day
    assert is_hk_market_holiday(date(2026, 12, 18)) is False

    hkt = ZoneInfo("Asia/Hong_Kong")
    ok_day, _ = should_run_hk_today(datetime(2026, 12, 18, 8, 45, tzinfo=hkt))
    assert ok_day is True
    ok_hol, _ = should_run_hk_today(datetime(2026, 12, 25, 8, 45, tzinfo=hkt))
    assert ok_hol is False
    ok_forced, _ = should_run_hk_today(datetime(2026, 12, 25, 8, 45, tzinfo=hkt), force=True)
    assert ok_forced is True


def test_hk_volume_movers_embed_deterministic() -> None:
    sample = {
        "filters": {
            "min_market_cap_hkd_yi": 100.0,
            "min_turnover_hkd_yi": 1.0,
            "min_rvol": 2.0,
            "min_abs_change_pct": 2.0,
        },
        "gainers": [
            {
                "hk_code": "0981.HK",
                "name_en": "SMIC",
                "change_pct": 6.2,
                "rvol": 3.4,
                "turnover_hkd_yi": 42.5,
                "sector_zh": "半導體",
                "news": ["中芯國際受國產芯片替代消息刺激急升"],
            }
        ],
        "losers": [
            {
                "hk_code": "3696.HK",
                "name_en": "InSilico Medicine",
                "change_pct": -4.7,
                "rvol": 3.2,
                "turnover_hkd_yi": 6.5,
                "sector_zh": "生技醫藥",
                "news": [],
            }
        ],
    }
    embed = build_hk_volume_movers_embed(sample, llm=None)
    assert "港股成交量異動股" in embed["title"]
    assert "[**0981.HK**](https://www.futunn.com/hk/stock/00981-HK)" in embed["description"]
    assert "[SMIC](https://www.tradingview.com/chart/?symbol=HKEX:981)" in embed["description"]
    assert "量比 3.4x" in embed["description"]
    assert "+6.2%" in embed["description"]
    assert "成交 42.5億" in embed["description"]
    assert "[**3696.HK**](https://www.futunn.com/hk/stock/03696-HK)" in embed["description"]
    assert "-4.7%" in embed["description"]


def test_hk_adr_embed_and_discord_dry_run(tmp_path: Path) -> None:
    llm = LLMClient(_dummy_config(tmp_path))
    adrs = [
        {"us_symbol": "BABA", "hk_code": "9988.HK", "name_zh": "阿里巴巴", "change_pct": 3.5, "news": []},
        {"us_symbol": "JD", "hk_code": "9618.HK", "name_zh": "京東集團", "change_pct": -2.4, "news": []},
    ]
    embed = _build_adr_embed(adrs, llm)
    assert "隔晚重磅港股 ADR" in embed["title"]
    assert "阿里巴巴" in embed["description"]
    assert "9988.HK" in embed["description"]
    assert "京東集團" in embed["description"]

    client = DiscordClient((), dry_run=True, output_dir=tmp_path, job_name="hk_premarket")
    res = client.send(content="Test HK", embeds=[embed])
    assert res["dry_run"] is True
    assert (tmp_path / "hk_premarket" / "payload_01.json").exists()
