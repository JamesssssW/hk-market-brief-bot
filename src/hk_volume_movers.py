"""Scan HKEX volume anomaly movers (relative volume >= 2.0x, turnover >= HK$100M, MCap >= HK$10B) via TradingView."""

from __future__ import annotations

import json
import logging
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Literal

import feedparser
import requests
import yfinance as yf

from src.llm_client import LLMClient, format_generation_footer

logger = logging.getLogger(__name__)

TV_HK_SCAN_URL = "https://scanner.tradingview.com/hongkong/scan"
TV_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Content-Type": "application/json",
    "Origin": "https://www.tradingview.com",
    "Referer": "https://www.tradingview.com/",
}

SECTOR_ZH_MAP: dict[str, str] = {
    "Electronic Technology": "半導體/硬件",
    "Technology Services": "科網軟件",
    "Finance": "金融",
    "Health Technology": "生技醫藥",
    "Health Services": "醫療服務",
    "Consumer Services": "消費服務",
    "Consumer Non-Durables": "必需消費",
    "Consumer Durables": "消費製造",
    "Retail Trade": "零售",
    "Energy Minerals": "能源",
    "Producer Manufacturing": "工業製造",
    "Industrial Services": "工業服務",
    "Transportation": "航運物流",
    "Utilities": "公用事業",
    "Communications": "電訊",
    "Non-Energy Minerals": "礦業金屬",
    "Process Industries": "化工材料",
    "Commercial Services": "商業服務",
    "Distribution Services": "分銷貿易",
}


def _fmt_hk_code(raw_code: str) -> str:
    code = str(raw_code).strip().upper().replace(".HK", "")
    if code.isdigit():
        return f"{int(code):04d}.HK"
    return f"{code}.HK"


def _sector_to_zh(sector: str, industry: str) -> str:
    ind_low = (industry or "").lower()
    if "semiconductor" in ind_low:
        return "半導體"
    if "bank" in ind_low:
        return "銀行"
    if "insurance" in ind_low:
        return "保險"
    if "real estate" in ind_low:
        return "地產"
    if "motor" in ind_low or "auto" in ind_low:
        return "汽車"
    if "biotech" in ind_low or "pharma" in ind_low:
        return "生技醫藥"
    if "casino" in ind_low or "gaming" in ind_low:
        return "濠賭"
    if "internet" in ind_low or "software" in ind_low:
        return "科網軟件"
    return SECTOR_ZH_MAP.get(sector, sector or "港股")


def _query_hk_volume_movers(
    *,
    direction: Literal["gainers", "losers"],
    min_market_cap_hkd: float,
    min_turnover_hkd: float,
    min_avg_vol_10d: int,
    min_rvol: float,
    min_abs_change_pct: float,
    limit: int,
) -> list[dict[str, Any]]:
    is_gainer = direction == "gainers"
    change_filter = {
        "left": "change",
        "operation": "egreater" if is_gainer else "eless",
        "right": abs(min_abs_change_pct) if is_gainer else -abs(min_abs_change_pct),
    }

    payload = {
        "filter": [
            {"left": "type", "operation": "in_range", "right": ["stock", "dr"]},
            {"left": "exchange", "operation": "equal", "right": "HKEX"},
            {"left": "market_cap_basic", "operation": "egreater", "right": min_market_cap_hkd},
            {"left": "Value.Traded", "operation": "egreater", "right": min_turnover_hkd},
            {"left": "average_volume_10d_calc", "operation": "egreater", "right": min_avg_vol_10d},
            {"left": "relative_volume_10d_calc", "operation": "egreater", "right": min_rvol},
            change_filter,
        ],
        "options": {"lang": "zh_TW"},
        "markets": ["hongkong"],
        "symbols": {"query": {"types": []}, "tickers": []},
        "columns": [
            "name",
            "description",
            "change",
            "close",
            "volume",
            "average_volume_10d_calc",
            "relative_volume_10d_calc",
            "Value.Traded",
            "market_cap_basic",
            "sector",
            "industry",
        ],
        "sort": {"sortBy": "relative_volume_10d_calc", "sortOrder": "desc"},
        "range": [0, limit],
    }

    resp = requests.post(TV_HK_SCAN_URL, headers=TV_HEADERS, json=payload, timeout=20)
    resp.raise_for_status()
    data = resp.json()

    movers: list[dict[str, Any]] = []
    for row in data.get("data", []):
        vals = row.get("d", [])
        if len(vals) < 11:
            continue
        raw_code, desc, chg, close_p, vol, avg_vol, rvol, turnover, mcap, sector, industry = vals[:11]
        if chg is None or rvol is None:
            continue
        hk_code = _fmt_hk_code(str(raw_code))
        clean_name = str(desc or hk_code).replace("\u3000", " ").strip()
        movers.append(
            {
                "hk_code": hk_code,
                "raw_code": str(raw_code),
                "name_zh": clean_name,
                "name_en": clean_name,
                "change_pct": round(float(chg), 2),
                "close_hkd": round(float(close_p), 2) if close_p is not None else None,
                "volume": int(vol) if vol is not None else 0,
                "avg_vol_10d": int(avg_vol) if avg_vol is not None else 0,
                "rvol": round(float(rvol), 2),
                "turnover_hkd_yi": round(float(turnover) / 1e8, 2) if turnover is not None else 0.0,
                "market_cap_hkd_yi": round(float(mcap) / 1e8, 1) if mcap is not None else 0.0,
                "sector": str(sector or ""),
                "industry": str(industry or ""),
                "sector_zh": _sector_to_zh(str(sector or ""), str(industry or "")),
            }
        )
    return movers


def _fetch_hk_ticker_news(hk_code: str, name_en: str, max_items: int = 3) -> list[str]:
    titles: list[str] = []
    seen: set[str] = set()

    # 1. Google News HK Traditional Chinese search by HKEX code (e.g., 0981.HK)
    try:
        q = urllib.parse.quote(f"{hk_code} OR {hk_code.replace('.HK', '')} 港股 when:2d")
        rss_url = f"https://news.google.com/rss/search?q={q}&hl=zh-HK&gl=HK&ceid=HK:zh-Hant"
        feed = feedparser.parse(rss_url)
        for entry in feed.entries[:max_items]:
            t = (entry.get("title") or "").strip()
            if t and t.lower() not in seen:
                seen.add(t.lower())
                titles.append(t[:120])
    except Exception as exc:
        logger.debug("Google News HK failed for %s: %s", hk_code, exc)

    # 2. yfinance news fallback
    if len(titles) < 2:
        try:
            raw_news = yf.Ticker(hk_code).news or []
            for item in raw_news:
                content = item.get("content") if isinstance(item.get("content"), dict) else item
                t = (content.get("title") or "").strip()
                if t and t.lower() not in seen:
                    seen.add(t.lower())
                    titles.append(t[:120])
                    if len(titles) >= max_items:
                        break
        except Exception as exc:
            logger.debug("yfinance news failed for %s: %s", hk_code, exc)

    return titles


def fetch_hk_volume_movers(
    *,
    min_market_cap_hkd: float = 10_000_000_000.0,
    min_turnover_hkd: float = 100_000_000.0,
    min_avg_vol_10d: int = 500_000,
    min_rvol: float = 2.0,
    min_abs_change_pct: float = 2.0,
    max_per_side: int = 8,
) -> dict[str, Any]:
    """Scan HKEX high-relative-volume gainers & losers and enrich with recent HK news."""
    gainers: list[dict[str, Any]] = []
    losers: list[dict[str, Any]] = []
    source = "TradingView HKEX Scanner"

    try:
        gainers = _query_hk_volume_movers(
            direction="gainers",
            min_market_cap_hkd=min_market_cap_hkd,
            min_turnover_hkd=min_turnover_hkd,
            min_avg_vol_10d=min_avg_vol_10d,
            min_rvol=min_rvol,
            min_abs_change_pct=min_abs_change_pct,
            limit=max_per_side,
        )
        losers = _query_hk_volume_movers(
            direction="losers",
            min_market_cap_hkd=min_market_cap_hkd,
            min_turnover_hkd=min_turnover_hkd,
            min_avg_vol_10d=min_avg_vol_10d,
            min_rvol=min_rvol,
            min_abs_change_pct=min_abs_change_pct,
            limit=max_per_side,
        )
    except Exception as exc:
        logger.warning("TradingView HKEX volume scan failed: %s", exc)
        source = f"TradingView HKEX Scanner (error: {exc})"

    all_movers = gainers + losers
    if all_movers:
        with ThreadPoolExecutor(max_workers=6) as pool:
            fmap = {
                pool.submit(_fetch_hk_ticker_news, m["hk_code"], m["name_en"]): m
                for m in all_movers
            }
            for fut in as_completed(fmap):
                try:
                    fmap[fut]["news"] = fut.result()
                except Exception:
                    fmap[fut]["news"] = []

    return {
        "source": source,
        "filters": {
            "min_market_cap_hkd_yi": round(min_market_cap_hkd / 1e8, 1),
            "min_turnover_hkd_yi": round(min_turnover_hkd / 1e8, 1),
            "min_avg_vol_10d": min_avg_vol_10d,
            "min_rvol": min_rvol,
            "min_abs_change_pct": min_abs_change_pct,
        },
        "gainers": gainers,
        "losers": losers,
    }


def _enrich_hk_movers_with_llm(
    movers: list[dict[str, Any]],
    llm: LLMClient | None,
) -> dict[str, dict[str, str]]:
    if not llm or not llm.is_available or not movers:
        return {}

    sys_prompt = """你係資深香港股市交易員。請根據輸入嘅港股成交量異動股名單同新聞標題，為每隻股票回傳：
- `name_zh`：港股常見繁體中文簡稱（2-5字，例如：中芯國際、騰訊控股、藥明生物）
- `sector`：簡潔中文板塊名（2-5字，例如：半導體、生技醫藥、內銀、新能源車、航運）
- `reason`：一句精簡香港廣東話異動原因（18-40字，突出業績、公告、政策或資金面催化劑）

只可輸出純 JSON 物件（不要任何 Markdown 代碼塊或額外文字），格式如下：
{"0981.HK": {"name_zh": "中芯國際", "sector": "半導體", "reason": "受國產芯片替代消息刺激，資金明顯湧入放量突破"}}

防幻覺規則：
- 若某隻股票嘅 `news` 冇明確單一公司公告或消息，reason 請誠實寫「暫未見明確單一公司公告，疑受板塊聯動或大額資金異動帶動」。"""

    compact = [
        {
            "hk_code": m["hk_code"],
            "name_zh": m.get("name_zh") or m.get("name_en"),
            "change_pct": m["change_pct"],
            "rvol": m["rvol"],
            "turnover_hkd_yi": m["turnover_hkd_yi"],
            "sector_hint": m.get("sector_zh"),
            "news": m.get("news", [])[:3],
        }
        for m in movers
    ]
    raw = llm.generate(
        system_prompt=sys_prompt,
        user_prompt=json.dumps(compact, ensure_ascii=False),
        temperature=0.2,
        max_tokens=1200,
    )
    if not raw:
        return {}

    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return {str(k).upper(): v for k, v in parsed.items() if isinstance(v, dict)}
    except json.JSONDecodeError as exc:
        logger.warning("Failed to parse LLM HK movers JSON: %s", exc)
    return {}


def _build_futu_url(hk_code: str) -> str:
    digits = "".join(ch for ch in hk_code if ch.isdigit())
    futu_code = f"{int(digits):05d}" if digits else hk_code.replace(".HK", "")
    return f"https://www.futunn.com/hk/stock/{futu_code}-HK"


def _build_tradingview_url(hk_code: str) -> str:
    digits = "".join(ch for ch in hk_code if ch.isdigit())
    tv_code = str(int(digits)) if digits else hk_code.replace(".HK", "")
    return f"https://www.tradingview.com/chart/?symbol=HKEX:{tv_code}"


def build_hk_volume_movers_embed(
    movers_data: dict[str, Any],
    llm: LLMClient | None = None,
    *,
    session_label: str = "",
) -> dict[str, Any]:
    """Build dedicated Discord Embed card for HKEX Volume Anomaly Movers."""
    f = movers_data.get("filters") or {}
    rvol_min = f.get("min_rvol", 2.0)
    chg_min = f.get("min_abs_change_pct", 2.0)
    turnover_yi = f.get("min_turnover_hkd_yi", 1.0)
    mcap_yi = f.get("min_market_cap_hkd_yi", 100.0)

    gainers = movers_data.get("gainers") or []
    losers = movers_data.get("losers") or []
    ai_map = _enrich_hk_movers_with_llm(gainers + losers, llm)

    def _render_row(m: dict[str, Any], default_reason: str) -> str:
        code = str(m["hk_code"]).upper()
        ai = ai_map.get(code) or {}
        tv_name = str(m.get("name_zh") or "").replace("\u3000", " ").strip()
        if any("\u4e00" <= ch <= "\u9fff" for ch in tv_name):
            name_zh = tv_name
        else:
            name_zh = str(ai.get("name_zh") or tv_name or m.get("name_en", "")[:16]).strip()
        sector = str(ai.get("sector") or m.get("sector_zh") or "港股").strip()
        news = m.get("news") or []
        fallback_reason = news[0][:80] if news else default_reason
        reason = str(ai.get("reason") or fallback_reason).strip()
        futu_link = f"[**{code}**]({_build_futu_url(code)})"
        tv_link = f"[{name_zh}]({_build_tradingview_url(code)})"
        return (
            f"• {futu_link} {tv_link}（{sector}）"
            f"量比 {float(m['rvol']):.1f}x ｜ {float(m['change_pct']):+.1f}% ｜ 成交 {float(m['turnover_hkd_yi']):.1f}億"
            f" | {reason}"
        )

    lines: list[str] = [f"**【放量急升】量比 ≥ {rvol_min:g}x ｜ 升幅 ≥ +{chg_min:g}%**"]
    if gainers:
        for m in gainers:
            lines.append(_render_row(m, "暫未見明確單一公司公告，疑受板塊聯動或資金湧入帶動"))
    else:
        lines.append(f"• 暫無符合門檻（市值 ≥ {mcap_yi:g}億、成交 ≥ {turnover_yi:g}億）嘅放量急升港股")

    lines.append("")
    lines.append(f"**【放量急跌】量比 ≥ {rvol_min:g}x ｜ 跌幅 ≤ -{chg_min:g}%**")
    if losers:
        for m in losers:
            lines.append(_render_row(m, "暫未見明確單一公司公告，疑受獲利回吐或大額沽盤帶動"))
    else:
        lines.append(f"• 暫無符合門檻（市值 ≥ {mcap_yi:g}億、成交 ≥ {turnover_yi:g}億）嘅放量急跌港股")

    prefix = f"港股{session_label}成交量異動股" if session_label else "港股成交量異動股"
    if not (gainers or losers):
        footer_text = "⚙️ 生成來源：基礎模板（無符合條件異動股）"
    else:
        footer_text = format_generation_footer(llm, used_llm=bool(ai_map))
    return {
        "title": f"{prefix}（量比 ≥ {rvol_min:g}x ｜ 成交 ≥ {turnover_yi:g}億 ｜ 市值 ≥ {mcap_yi:g}億）",
        "description": "\n".join(lines)[:4000],
        "color": 0x8B5CF6,
        "footer": {"text": footer_text},
    }
