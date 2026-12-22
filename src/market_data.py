"""Market data fetchers for Hong Kong pre-market (US/China ETFs/ADRs) and post-market (HSI/HSCE/HSTECH/sectors)."""

from __future__ import annotations

import logging
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import feedparser
import requests
import yfinance as yf

logger = logging.getLogger(__name__)

# Pre-market global, Asia-Pacific (JP/KR/TW), and China proxy symbols
HK_PREMARKET_SYMBOLS: dict[str, str] = {
    "^DJI": "道指",
    "^GSPC": "標普500",
    "^IXIC": "納指",
    "KWEB": "中概互聯網 ETF (KWEB)",
    "FXI": "中國大盤 ETF (FXI)",
    "EWH": "香港 ETF (EWH)",
    "^N225": "日經225 (日股)",
    "^KS11": "韓國綜合指數 (KOSPI)",
    "^TWII": "台灣加權指數 (TAIEX)",
    "TSM": "台積電 ADR (TSM)",
    "CNY=X": "美元兌在岸人民幣",
    "JPY=X": "美元兌日圓 (USD/JPY)",
    "GC=F": "現貨黃金",
    "CL=F": "WTI 原油",
}

# Midday A-share & Asia-Pacific live comparison symbols
# Note: 000300.SS and 399300.SZ return no Yahoo data; 510300.SS tracks CSI 300 cleanly.
HK_MIDDAY_APAC_SYMBOLS: dict[str, str] = {
    "000001.SS": "上證指數",
    "510300.SS": "滬深300 ETF (510300.SS)",
    "399001.SZ": "深證成指",
    "^N225": "日經225",
    "^KS11": "韓國 KOSPI",
    "^TWII": "台灣加權",
    "CNY=X": "美元兌在岸人民幣",
    "JPY=X": "美元兌日圓",
}

# Heavyweight HK-listed ADRs & major China US-listed proxies
# (us_symbol, hk_code, name_zh, sector_zh)
HK_ADR_UNIVERSE: list[tuple[str, str, str, str]] = [
    ("BABA", "9988.HK", "阿里巴巴", "科網"),
    ("TCEHY", "0700.HK", "騰訊控股", "科網"),
    ("MPNGY", "3690.HK", "美團", "科網"),
    ("JD", "9618.HK", "京東集團", "科網"),
    ("NTES", "9999.HK", "網易", "遊戲科網"),
    ("BIDU", "9888.HK", "百度集團", "AI/科網"),
    ("PDD", "美股中概", "拼多多", "電商"),
    ("LI", "2015.HK", "理想汽車", "新能源車"),
    ("XPEV", "9868.HK", "小鵬汽車", "新能源車"),
    ("NIO", "9866.HK", "蔚來", "新能源車"),
    ("TCOM", "9961.HK", "攜程集團", "旅遊消費"),
    ("BEKE", "2423.HK", "貝殼", "地產服務"),
    ("BILI", "9626.HK", "嗶哩嗶哩", "科網"),
    ("YUMC", "9987.HK", "百勝中國", "餐飲消費"),
    ("HSBC", "0005.HK", "滙豐控股", "國際銀行"),
    ("AAGIY", "1299.HK", "友邦保險", "保險"),
    ("ZTO", "2057.HK", "中通快遞", "物流"),
    ("HTHT", "1179.HK", "華住集團", "酒店旅遊"),
]

# Post-market & midday HK indices & ETFs
HK_INDEX_SYMBOLS: dict[str, str] = {
    "^HSI": "恒生指數 (HSI)",
    "^HSCE": "國企指數 (HSCEI)",
    "3033.HK": "南方恒生科技 ETF (3033.HK)",
    "2800.HK": "盈富基金 (2800.HK)",
}

# Post-market & midday HK sector bellwethers (grouped by theme)
HK_SECTOR_BELLWETHERS: list[tuple[str, str, str]] = [
    ("0700.HK", "騰訊", "大型科網"),
    ("9988.HK", "阿里", "大型科網"),
    ("3690.HK", "美團", "大型科網"),
    ("1810.HK", "小米", "消費電子/車"),
    ("0981.HK", "中芯", "半導體"),
    ("1211.HK", "比亞迪", "新能源車"),
    ("0005.HK", "滙控", "國際金融"),
    ("1299.HK", "友邦", "保險"),
    ("0939.HK", "建行", "內銀"),
    ("2318.HK", "平保", "內險"),
    ("0941.HK", "中移動", "高息電訊"),
    ("0883.HK", "中海油", "能源高息"),
    ("2269.HK", "藥明生物", "醫藥生技"),
    ("0027.HK", "銀河娛樂", "濠賭"),
    ("0688.HK", "中海外", "內房"),
]


def _fetch_single_v8_quote(symbol: str) -> dict[str, Any] | None:
    """Fallback single-symbol fetch via Yahoo Finance Chart v8 API.

    Strictly computes 1-day change using closes[-1] vs closes[-2] (never meta.chartPreviousClose,
    which is the start-of-range close for range=10d/5d).
    """
    try:
        resp = requests.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
            params={"range": "10d", "interval": "1d"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        resp.raise_for_status()
        res = (resp.json().get("chart", {}).get("result") or [None])[0]
        if not res:
            return None
        timestamps = res.get("timestamp") or []
        raw_closes = ((res.get("indicators", {}).get("quote") or [{}])[0]).get("close") or []
        valid: list[tuple[int, float]] = [
            (int(t), float(c))
            for t, c in zip(timestamps, raw_closes)
            if t is not None and c is not None
        ]
        if len(valid) < 2:
            return None
        last_ts, price = valid[-1]
        _, prev_close = valid[-2]
        if prev_close == 0:
            return None
        from datetime import datetime, timezone

        trade_date = datetime.fromtimestamp(last_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        change_pct = (price - prev_close) / prev_close * 100.0
        return {
            "symbol": symbol,
            "date": trade_date,
            "price": round(price, 3 if symbol.endswith(".SS") or symbol == "3033.HK" else 2),
            "prev_close": round(prev_close, 3 if symbol.endswith(".SS") or symbol == "3033.HK" else 2),
            "change_pct": round(change_pct, 2),
        }
    except Exception as exc:
        logger.debug("Yahoo Chart v8 fallback failed for %s: %s", symbol, exc)
        return None


def _batch_fetch_quotes(symbols: list[str]) -> dict[str, dict[str, Any]]:
    """Fetch latest valid close & previous close via yf.download, with Yahoo Chart v8 fallback."""
    if not symbols:
        return {}
    results: dict[str, dict[str, Any]] = {}
    try:
        df = yf.download(
            tickers=symbols,
            period="10d",
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            threads=False,
            progress=False,
        )
    except Exception as exc:
        logger.warning("Batch yf.download failed: %s", exc)
        df = None

    if df is not None and not df.empty:
        is_multi = hasattr(df.columns, "levels") and len(df.columns.levels) > 1
        for sym in symbols:
            try:
                if is_multi:
                    if sym not in df.columns.get_level_values(0):
                        continue
                    sub = df[sym]
                else:
                    sub = df
                if "Close" not in sub:
                    continue
                closes = sub["Close"].dropna()
                if len(closes) < 2:
                    continue
                price = float(closes.iloc[-1])
                prev_close = float(closes.iloc[-2])
                if prev_close == 0:
                    continue
                change_pct = (price - prev_close) / prev_close * 100.0
                decimals = 3 if sym in ("3033.HK", "510300.SS") else 2
                results[sym] = {
                    "symbol": sym,
                    "date": closes.index[-1].strftime("%Y-%m-%d"),
                    "price": round(price, decimals),
                    "prev_close": round(prev_close, decimals),
                    "change_pct": round(change_pct, 2),
                }
            except Exception as exc:
                logger.debug("Skipping %s in batch parse: %s", sym, exc)

    missing = [s for s in symbols if s not in results]
    if missing:
        logger.info("Fetching %d missing symbol(s) via Yahoo Chart v8 fallback: %s", len(missing), missing)
        with ThreadPoolExecutor(max_workers=4) as pool:
            fmap = {pool.submit(_fetch_single_v8_quote, s): s for s in missing}
            for fut in as_completed(fmap):
                sym = fmap[fut]
                q = fut.result()
                if q:
                    results[sym] = q
    return results


def fetch_hk_premarket_snapshot() -> dict[str, Any]:
    """Fetch overnight US indices, China/HK ETFs, FX, and commodities in one batch."""
    raw = _batch_fetch_quotes(list(HK_PREMARKET_SYMBOLS.keys()))
    quotes: dict[str, Any] = {}
    for sym, label in HK_PREMARKET_SYMBOLS.items():
        if sym in raw:
            q = dict(raw[sym])
            q["label"] = label
            quotes[sym] = q
    return quotes


def _fetch_adr_news(us_symbol: str, name_zh: str, max_items: int = 2) -> list[str]:
    titles: list[str] = []
    seen: set[str] = set()
    try:
        q = urllib.parse.quote(f"{us_symbol} stock when:1d")
        feed = feedparser.parse(f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en")
        for entry in feed.entries[:max_items]:
            t = (entry.get("title") or "").strip()
            if t and t.lower() not in seen:
                seen.add(t.lower())
                titles.append(t[:120])
    except Exception:
        pass
    return titles


def fetch_hk_adr_movers() -> list[dict[str, Any]]:
    """Fetch overnight performance for 18 heavyweight HK ADRs in one batch and enrich top movers with news."""
    us_symbols = [item[0] for item in HK_ADR_UNIVERSE]
    raw = _batch_fetch_quotes(us_symbols)

    rows: list[dict[str, Any]] = []
    for us_sym, hk_code, name_zh, sector_zh in HK_ADR_UNIVERSE:
        q = raw.get(us_sym)
        if not q:
            continue
        rows.append(
            {
                "us_symbol": us_sym,
                "hk_code": hk_code,
                "name_zh": name_zh,
                "sector_zh": sector_zh,
                "price_usd": q["price"],
                "change_pct": q["change_pct"],
                "date": q["date"],
                "news": [],
            }
        )

    rows.sort(key=lambda r: abs(r["change_pct"]), reverse=True)
    top_for_news = rows[:8]
    with ThreadPoolExecutor(max_workers=4) as pool:
        fmap = {pool.submit(_fetch_adr_news, r["us_symbol"], r["name_zh"]): r for r in top_for_news}
        for fut in as_completed(fmap):
            try:
                fmap[fut]["news"] = fut.result()
            except Exception:
                fmap[fut]["news"] = []

    return rows


def fetch_hk_aftermarket_snapshot() -> dict[str, Any]:
    """Fetch HK indices (HSI/HSCE/3033.HK/2800.HK) and sector bellwethers in one batch."""
    all_syms = list(HK_INDEX_SYMBOLS.keys()) + [b[0] for b in HK_SECTOR_BELLWETHERS]
    raw = _batch_fetch_quotes(all_syms)

    indices: dict[str, Any] = {}
    for sym, label in HK_INDEX_SYMBOLS.items():
        if sym in raw:
            q = dict(raw[sym])
            q["label"] = label
            indices[sym] = q

    bellwethers: list[dict[str, Any]] = []
    for sym, name, sector in HK_SECTOR_BELLWETHERS:
        if sym in raw:
            q = dict(raw[sym])
            q["name_zh"] = name
            q["sector_zh"] = sector
            bellwethers.append(q)

    bellwethers.sort(key=lambda x: x["change_pct"], reverse=True)
    return {"indices": indices, "bellwethers": bellwethers}


def fetch_hk_midday_snapshot() -> dict[str, Any]:
    """Fetch HK morning-close indices, sector bellwethers, A-shares, and APAC live quotes in one batch."""
    all_syms = (
        list(HK_INDEX_SYMBOLS.keys())
        + [b[0] for b in HK_SECTOR_BELLWETHERS]
        + list(HK_MIDDAY_APAC_SYMBOLS.keys())
    )
    raw = _batch_fetch_quotes(all_syms)

    indices: dict[str, Any] = {}
    for sym, label in HK_INDEX_SYMBOLS.items():
        if sym in raw:
            q = dict(raw[sym])
            q["label"] = label
            indices[sym] = q

    bellwethers: list[dict[str, Any]] = []
    for sym, name, sector in HK_SECTOR_BELLWETHERS:
        if sym in raw:
            q = dict(raw[sym])
            q["name_zh"] = name
            q["sector_zh"] = sector
            bellwethers.append(q)
    bellwethers.sort(key=lambda x: x["change_pct"], reverse=True)

    apac_and_ashares: dict[str, Any] = {}
    for sym, label in HK_MIDDAY_APAC_SYMBOLS.items():
        if sym in raw:
            q = dict(raw[sym])
            q["label"] = label
            apac_and_ashares[sym] = q

    return {
        "indices": indices,
        "bellwethers": bellwethers,
        "apac_and_ashares": apac_and_ashares,
    }
