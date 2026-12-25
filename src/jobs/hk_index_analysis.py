"""HK Index Technical Analysis & Annotated Candlestick Charts (^HSI & 3033.HK)."""

from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pandas as pd
import yfinance as yf

from src.analysis.technicals import build_usindex_analysis
from src.charts.candlestick import render_candlestick_chart
from src.config import Config
from src.discord_client import DiscordClient
from src.llm_client import LLMClient, format_generation_footer

logger = logging.getLogger(__name__)

HK_INDEX_TICKERS: tuple[str, ...] = ("^HSI", "3033.HK")

HK_INDEX_NAMES: dict[str, str] = {
    "^HSI": "Hang Seng Index (恆生指數)",
    "3033.HK": "CSOP Hang Seng TECH ETF (恒生科技)",
}

HK_DISPLAY_TITLES: dict[str, str] = {
    "^HSI": "HSI (香港恆指)",
    "3033.HK": "3033.HK (香港科指 ETF)",
}


def _safe_chart_name(ticker: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", ticker.lower()).strip("_") or "hk_index"
    return f"{slug}_chart.png"


def _fetch_yahoo_chart_v8(ticker: str, range_str: str = "2y") -> pd.DataFrame:
    import requests as _req

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
    resp = _req.get(
        url,
        params={"range": range_str, "interval": "1d"},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=15,
    )
    resp.raise_for_status()
    result = (resp.json().get("chart", {}).get("result") or [None])[0]
    if not result:
        return pd.DataFrame()
    timestamps = result.get("timestamp") or []
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    if not timestamps or not quote:
        return pd.DataFrame()
    df = pd.DataFrame(
        {
            "Open": quote.get("open"),
            "High": quote.get("high"),
            "Low": quote.get("low"),
            "Close": quote.get("close"),
            "Volume": quote.get("volume"),
        },
        index=pd.to_datetime(timestamps, unit="s", utc=True).tz_convert("Asia/Hong_Kong").tz_localize(None).normalize(),
    )
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df.dropna(subset=["Open", "High", "Low", "Close"])


def fetch_hk_ohlcv(ticker: str, period: str = "2y") -> pd.DataFrame:
    """Fetch clean daily OHLCV DataFrame for a HK index or ETF with Yahoo v8 fallback."""
    for p in (period, "1y"):
        try:
            df = yf.download(
                tickers=ticker,
                period=p,
                interval="1d",
                auto_adjust=False,
                threads=False,
                progress=False,
            )
            if df is not None and not df.empty:
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.get_level_values(0)
                cols = [c for c in ("Open", "High", "Low", "Close", "Volume") if c in df.columns]
                df = df[cols].dropna(subset=["Open", "High", "Low", "Close"])
                if len(df) >= 60:
                    if "Volume" not in df.columns:
                        df["Volume"] = 0.0
                    df["Volume"] = df["Volume"].fillna(0.0)
                    return df
        except Exception as exc:
            logger.debug("yf.download failed for %s (%s): %s", ticker, p, exc)

    # Fallback: Yahoo Finance Chart v8 API directly
    df_v8 = _fetch_yahoo_chart_v8(ticker, range_str="2y")
    if df_v8 is not None and len(df_v8) >= 60:
        df_v8["Volume"] = df_v8["Volume"].fillna(0.0)
        return df_v8
    raise RuntimeError(f"No OHLCV data returned for {ticker}")


def _build_deterministic_report(analysis: dict[str, Any]) -> str:
    close = analysis["close"]
    ema10 = analysis["ema10"]
    ema20 = analysis["ema20"]
    ema50 = analysis["ema50"]
    ema200 = analysis["ema200"]
    below_emas = analysis["below_emas"]
    above_emas = analysis["above_emas"]
    macd_summary = analysis["macd_state"]["summary_zh"]
    res_zones = analysis["resistance_zones"]
    sup_zones = analysis["support_zones"]
    high = analysis["high"]
    low = analysis["low"]
    pwh = analysis["prev_week_high"]
    pwl = analysis["prev_week_low"]

    if below_emas and above_emas:
        ema_desc = f"收市高於 {'、'.join(above_emas)}，但仍受制於 {'、'.join(below_emas)}。"
    elif below_emas:
        ema_desc = f"收市仍低於 {'、'.join(below_emas)}，短線結構偏弱。"
    else:
        ema_desc = "收市企穩於全組主要 EMA（10/20/50/200）上方，多頭結構維持完整。"
    trend_line = f"• **趨勢判讀**：{ema_desc}{macd_summary}。"

    if res_zones:
        r1 = res_zones[0]
        r1_tags = "／".join(r1["sources"][:2])
        up_parts = [f"先看能否收復 **{r1['text']}**（{r1_tags}）"]
        emas_above = sorted(
            [(name, val) for name, val in [("EMA10", ema10), ("EMA20", ema20), ("EMA50", ema50), ("EMA200", ema200)] if val > r1["mid"]],
            key=lambda x: x[1],
        )
        if emas_above:
            n1, v1 = emas_above[0]
            up_parts.append(f"回踩守穩後再觀察 **{v1:.2f}**（{n1}）")
        if len(res_zones) >= 2:
            up_parts.append(f"進一步阻力位於 **{res_zones[1]['text']}**")
        elif pwh > r1["mid"]:
            up_parts.append(f"上方前週高位為 **{pwh:.2f}**")
        up_line = (
            f"• **向上觀察**：{'，'.join(up_parts)}。"
            f"若突破後未能企穩並跌回 **{r1['text']}** 下方，反彈情境便轉弱。"
        )
    else:
        up_line = (
            f"• **向上觀察**：現價處於近月高位附近，先留意能否企穩 **{high:.2f}**（當日高位）上方，"
            f"若放量突破可順勢延伸，跌回 **{ema10:.2f}**（EMA10）下方則轉為整固。"
        )

    if sup_zones:
        s1 = sup_zones[0]
        s1_tags = "／".join(s1["sources"][:2])
        reclaim_lvl = res_zones[0]["text"] if res_zones else f"{high:.2f}"
        next_s = f"，再往下留意 **{sup_zones[1]['text']}**" if len(sup_zones) >= 2 else ""
        down_line = (
            f"• **向下觀察**：**{s1['text']}**（{s1_tags}）為首要候選支持{next_s}。"
            f"若收市跌穿且反彈受阻，短線弱勢延續風險增加；若重新站回 **{reclaim_lvl}** 並守穩，則削弱跌破延續的判斷。"
        )
    else:
        down_line = (
            f"• **向下觀察**：留意 **{low:.2f}**（當日低位）及上週低位 **{pwl:.2f}** 支持。"
            f"若收市失守 **{ema20:.2f}**（EMA20），短線需防回測更低區間。"
        )

    return "\n".join([trend_line, up_line, down_line])


def _build_llm_report(llm: LLMClient, analysis: dict[str, Any]) -> str | None:
    if not llm.is_available:
        return None
    facts = {
        "ticker": analysis["ticker"],
        "date": analysis["date"],
        "close": analysis["close"],
        "change": analysis["change"],
        "change_pct": analysis["change_pct"],
        "high": analysis["high"],
        "low": analysis["low"],
        "prev_week_high": analysis["prev_week_high"],
        "prev_week_low": analysis["prev_week_low"],
        "ema10": analysis["ema10"],
        "ema20": analysis["ema20"],
        "ema50": analysis["ema50"],
        "ema200": analysis["ema200"],
        "below_emas": analysis["below_emas"],
        "above_emas": analysis["above_emas"],
        "macd_exact_description": analysis["macd_state"]["summary_zh"],
        "resistance_zones": analysis["resistance_zones"],
        "support_zones": analysis["support_zones"],
    }
    system_prompt = (
        "你係專業港股技術分析師，負責撰寫 Discord 港股收市指數交易觀察。\n"
        "嚴格規則：\n"
        "1. 使用繁體中文，只輸出以下 3 點（每點一段）：\n"
        "   • **趨勢判讀**：結合收市相對於 EMA 的位置，以及原封不動準確表達 macd_exact_description 的狀態（例如動能柱收窄不等於死叉，絕對唔可以將收窄寫成已經死叉）。\n"
        "   • **向上觀察**：只可使用 JSON 內嘅 resistance_zones、EMA、當日／上週高位數值，講清楚突破及失效條件。\n"
        "   • **向下觀察**：只可使用 JSON 內嘅 support_zones、EMA、當日／上週低位數值，講清楚失守及否定條件。\n"
        "2. 禁止編造任何 JSON 以外嘅價格、新聞或基本面原因。\n"
        "3. 用 `**粗體**` 標註關鍵價位，整體簡潔專業，唔好加其他標題或免責聲明。"
    )
    return llm.generate(
        system_prompt=system_prompt,
        user_prompt=f"TECHNICAL_FACTS:\n{json.dumps(facts, ensure_ascii=False)}",
        temperature=0.15,
        max_tokens=1000,
    )


def run_hk_index_charts(
    config: Config,
    client: DiscordClient,
    llm: LLMClient,
    *,
    tickers: tuple[str, ...] = HK_INDEX_TICKERS,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Render ^HSI and 3033.HK technical charts and send Discord Embeds with PNG attachments."""
    chart_dir = Path(config.output_dir) / "hk_aftermarket"
    chart_dir.mkdir(parents=True, exist_ok=True)

    analyzed: list[tuple[str, dict[str, Any], Path, str]] = []
    for ticker in tickers:
        try:
            df = fetch_hk_ohlcv(ticker, period="24mo")
            analysis = build_usindex_analysis(df, ticker=ticker, display_bars=125)
            chart_name = _safe_chart_name(ticker)
            chart_path = render_candlestick_chart(
                analysis["df_with_indicators"],
                ticker=ticker,
                company_name=HK_INDEX_NAMES.get(ticker, ticker),
                out_path=chart_dir / chart_name,
                display_bars=125,
                overlays=analysis["overlays"],
            )
            analyzed.append((ticker, analysis, chart_path, chart_name))
        except Exception as exc:
            logger.warning("Failed generating HK index chart for %s: %s", ticker, exc)

    if not analyzed:
        return []

    def _gen_text(item: tuple[str, dict[str, Any], Path, str]) -> tuple[str, str]:
        _, analysis, _, _ = item
        txt = _build_llm_report(llm, analysis)
        model_footer = format_generation_footer(llm, used_llm=bool(txt))
        return (txt or _build_deterministic_report(analysis), model_footer)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_gen_text, analyzed))

    reports: list[dict[str, Any]] = []
    for idx, ((ticker, analysis, chart_path, chart_name), (report_text, model_footer)) in enumerate(
        zip(analyzed, results)
    ):
        trendline = analysis.get("trendline")
        base_footer = (
            trendline["footer_zh"]
            if trendline
            else "水平點線為程式自動識別之候選支持／阻力與關鍵 EMA 參考。"
        )
        footer_text = f"{base_footer} ｜ {model_footer}"
        display_title = HK_DISPLAY_TITLES.get(ticker, ticker)
        header = (
            f"**{display_title}｜每日交易觀察**\n"
            f"{analysis['date']} 港股收市\n"
            f"收市 **{analysis['close']:,.2f} ({analysis['change_pct']:+.2f}%)** "
            f"｜高位 **{analysis['high']:,.2f}** ｜低位 **{analysis['low']:,.2f}**"
        )
        embed = {
            "title": "🔍 交易觀察",
            "description": report_text[:4000],
            "color": 0x475569,
            "image": {"url": f"attachment://{chart_name}"},
            "footer": {"text": footer_text},
        }
        res = client.send(
            content=header,
            embeds=[embed],
            attachments=[chart_path],
        )
        reports.append(
            {
                "ticker": ticker,
                "trade_date": analysis["date"],
                "close": analysis["close"],
                "change_pct": analysis["change_pct"],
                "chart": str(chart_path),
                "discord_result": res,
            }
        )
        if not dry_run and idx < len(analyzed) - 1:
            time.sleep(0.8)

    return reports
