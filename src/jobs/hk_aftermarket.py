"""Job: Hong Kong Post-Market Briefing (16:20 HKT) — 2 separate Discord Embed cards:
1) HK Market Wrap (HSI / HSCE / HSTECH ETF / Sector Bellwethers + Full-Day Focus Summary)
2) HKEX Volume Anomaly Movers (Relative Volume >= 2.0x, Turnover >= HK$100M, MCap >= HK$10B)
"""

from __future__ import annotations

import json
import logging
from typing import Any

from src.config import Config
from src.discord_client import DiscordClient
from src.hk_calendar import format_hk_timestamps, should_run_hk_today
from src.hk_volume_movers import build_hk_volume_movers_embed, fetch_hk_volume_movers
from src.jobs.hk_index_analysis import run_hk_index_charts
from src.llm_client import LLMClient, format_generation_footer
from src.market_data import fetch_hk_aftermarket_snapshot
from src.news_collector import collect_hk_news

logger = logging.getLogger(__name__)

HK_AFTERMARKET_PROMPT = """你係機構買方交易室首席香港股市交易員，專門喺港股收市後（16:20 HKT）對標 Morning Note 標準，撰寫**精煉、觀點鮮明（Opinionated）、先講結論（Lead with the Headline）**嘅【港股盤後速報】。

你必須嚴格遵守以下語言風格、格式結構同準確性規則：

## 1. 語言與撰寫原則
- 使用地道、俐落嘅**香港繁體中文／廣東話財經風格**（例如：「高開低走」、「尾市抽升」、「科網拖累大市」、「高息中特估有承接」、「成交配合」、「沽壓未散」）。
- **必須有觀點（So What）**：唔好只列數據同抄新聞，每條重點都要點出對後市／倉位嘅啟示。
- **區分訊號與雜音**：若全日無實質新催化，誠實標註「全日無重大基本面新變化」。
- 絕不寫免責聲明、開場白或結語。
- **不要**在此卡片列出完整成交量異動股名單（成交量異動股會另外獨立成第二張卡片發送，指數圖亦會另行附上）。

## 2. 嚴格輸出格式

**🔥 收市頭條觀點（Top Call）**
• [2 句講清今日最關鍵嘅定價邏輯＋點解重要，畀明確判斷]
• **研判**：偏多／偏空／觀望｜聽日留意 [關鍵板塊或風險點]

**🌍 大市收盤與板塊脈搏**
• 指數：恒指 {點數}（{±X.XX%}）| 國指 {點數}（{±X.XX%}）| 恒科ETF 3033 {±X.XX%}（一句定調全日市況節奏）
• 領升板塊／權重：{2-3 個領升方向及代表股升跌幅}
• 偏軟板塊／權重：{2-3 個偏軟方向及代表股跌幅}

**📌 全日焦點與我哋點睇（Our Take）**
• [事件事實或政策／業績／資金面催化劑] | **我哋點睇**：[對港股板塊及後市影響]（[來源名稱](完整URL)）
• ...（精選 **4 至 5 條**全日最具影響力嘅中港焦點）

**⏰ 今晚重點日程（HKT）**
• `[時間]` [歐美重要經濟數據／央行事件] — 預期 vs 前值（對隔晚美股／中概及聽日港股嘅傳導風險）

**💡 聽日交易觀察（Trade Ideas）**
• **[關注／偏多／偏空] [板塊或代表股]**：1 句核心邏輯＋催化劑｜**證偽／風險**：咩情況代表睇錯
• （最多 2 個點子，嚴禁編造 JSON 以外嘅數字）

## 3. 新聞來源超連結規則（必須遵守）
- 「全日焦點」入面**每一條摘要結尾都必須加上可點擊嘅 Markdown 新聞來源超連結**，格式為 `（[來源名稱](完整URL)）`。
- URL **必須 100% 原封不動取自輸入 JSON 嘅 `url` 欄位**，嚴禁捏造；若無 `url` 欄位，標註 `（來源：金十數據）`。

## 4. 防幻覺規則
- 所有指數點數、漲跌幅、代表股升跌幅與新聞內容**必須嚴格來自輸入 JSON**，嚴禁自行捏造。
- 總字數控制在 1,350 中文字以內。
"""


def _build_deterministic_aftermarket(snapshot: dict[str, Any], news_bundle: dict[str, Any]) -> str:
    indices = snapshot.get("indices") or {}
    bellwethers = snapshot.get("bellwethers") or []

    def _idx(sym: str, label: str) -> str:
        q = indices.get(sym)
        if not q:
            return f"{label} N/A"
        return f"{label} {q['price']:,.2f}（{q['change_pct']:+.2f}%）"

    top_up = [f"{b['name_zh']} {b['change_pct']:+.1f}%" for b in bellwethers[:4] if b["change_pct"] > 0]
    top_dn = [f"{b['name_zh']} {b['change_pct']:+.1f}%" for b in reversed(bellwethers[-4:]) if b["change_pct"] < 0]

    lines = [
        "**大市收盤**",
        f"• {_idx('^HSI', '恒指')} | {_idx('^HSCE', '國指')} | {_idx('3033.HK', '恒科ETF')}",
        "",
        "**板塊與權重表現**",
        f"• 領升權重：{'、'.join(top_up) if top_up else '暫無明顯領升'}",
        f"• 偏軟權重：{'、'.join(top_dn) if top_dn else '暫無明顯偏軟'}",
        "",
        "**全日焦點總結**",
    ]
    for fl in (news_bundle.get("jin10_flashes") or [])[:4]:
        u = fl.get("url") or ""
        src = f"（[金十快訊]({u})）" if u else "（來源：金十數據）"
        lines.append(f"• {fl['content'][:100]}{src}")
    return "\n".join(lines)


def run_hk_aftermarket(
    config: Config,
    *,
    dry_run: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    ok, reason = should_run_hk_today(force=force)
    logger.info(reason)
    if not ok:
        return {"skipped": True, "reason": reason}

    ts = format_hk_timestamps()
    snapshot = fetch_hk_aftermarket_snapshot()
    vol_movers = fetch_hk_volume_movers(
        min_market_cap_hkd=config.hk_min_market_cap_hkd,
        min_turnover_hkd=config.hk_min_turnover_hkd,
        min_avg_vol_10d=config.hk_min_avg_vol_10d,
        min_rvol=config.hk_min_rvol,
        min_abs_change_pct=config.hk_min_abs_change_pct,
        max_per_side=config.hk_max_movers_per_side,
    )
    news_bundle = collect_hk_news(token=config.jin10_mcp_token, hours=10)

    llm = LLMClient(config)
    context = {
        "timestamps": ts,
        "hk_indices": snapshot.get("indices"),
        "hk_sector_bellwethers": snapshot.get("bellwethers"),
        "top_volume_anomalies_for_context": {
            "gainers": [
                {"hk_code": m["hk_code"], "name_en": m["name_en"], "rvol": m["rvol"], "change_pct": m["change_pct"]}
                for m in vol_movers.get("gainers", [])[:4]
            ],
            "losers": [
                {"hk_code": m["hk_code"], "name_en": m["name_en"], "rvol": m["rvol"], "change_pct": m["change_pct"]}
                for m in vol_movers.get("losers", [])[:4]
            ],
        },
        "jin10_flashes": news_bundle.get("jin10_flashes"),
        "economic_calendar_today": news_bundle.get("economic_calendar_today"),
        "hk_rss_headlines": news_bundle.get("hk_rss_headlines"),
    }

    wrap_desc = llm.generate(
        system_prompt=HK_AFTERMARKET_PROMPT,
        user_prompt="以下係港股今日收市結構化資料（JSON），請撰寫【港股盤後短報】卡片：\n\n"
        + json.dumps(context, ensure_ascii=False),
        temperature=0.25,
        max_tokens=1600,
    )
    wrap_used_llm = bool(wrap_desc)
    if not wrap_desc:
        wrap_desc = _build_deterministic_aftermarket(snapshot, news_bundle)

    embed_wrap = {
        "title": f"港股盤後速報 ｜ {ts['hkt_header']}（{ts['weekday_zh']}）",
        "description": wrap_desc[:4000],
        "color": 0x22C55E,
        "footer": {"text": format_generation_footer(llm, used_llm=wrap_used_llm)},
    }
    embed_volume_movers = build_hk_volume_movers_embed(vol_movers, llm=llm)

    client = DiscordClient(
        config.webhooks,
        dry_run=dry_run,
        output_dir=config.output_dir,
        job_name="hk_aftermarket",
        username="港股盤後速報",
    )
    res = client.send(
        content=f"**港股盤後速報（HK Aftermarket） ｜ {ts['hkt_date']}**",
        embeds=[embed_wrap, embed_volume_movers],
    )
    index_reports = run_hk_index_charts(config, client, llm, dry_run=dry_run)
    return {
        "skipped": False,
        "timestamp_hkt": ts["hkt_header"],
        "indices_count": len(snapshot.get("indices") or {}),
        "volume_gainers_count": len(vol_movers.get("gainers") or []),
        "volume_losers_count": len(vol_movers.get("losers") or []),
        "embeds_count": 2,
        "index_charts_count": len(index_reports),
        "discord_result": res,
        "index_reports": index_reports,
    }
