"""Job: Hong Kong Midday Briefing (12:05 HKT) — 2 text Discord Embed cards:
1) HK Midday Wrap (HSI/HSCE/3033.HK/2800.HK + A-shares & APAC live comparison + sector bellwethers + morning focus with source links)
2) HKEX Midday Volume Anomaly Movers (calibrated for half-day session: RVOL >= 1.2x, Turnover >= HK$50M, MCap >= HK$10B)
"""

from __future__ import annotations

import json
import logging
from typing import Any

from src.config import Config
from src.discord_client import DiscordClient
from src.hk_calendar import format_hk_timestamps, should_run_hk_today
from src.hk_volume_movers import build_hk_volume_movers_embed, fetch_hk_volume_movers
from src.llm_client import LLMClient, format_generation_footer
from src.market_data import fetch_hk_midday_snapshot
from src.news_collector import collect_hk_news

logger = logging.getLogger(__name__)

HK_MIDDAY_PROMPT = """你係機構買方交易室嘅香港及亞太股市交易員，專門喺港股早市收市（12:05 HKT）對標 Morning Note 標準，撰寫**精煉、觀點鮮明（Opinionated）、先講結論（Lead with the Headline）**嘅【港股午盤速報】。

你必須嚴格遵守以下語言風格、格式結構同準確性規則：

## 1. 語言與撰寫原則
- 使用地道、俐落嘅**香港繁體中文／廣東話財經風格**（例如：「高開低走」、「低開高走」、「半日反覆偏軟」、「科網承壓」、「A股帶動回穩」、「午後要睇承接」、「沽壓未散」）。
- **必須有觀點（So What）**：每條早市焦點要講清「對午後／板塊／倉位意味著咩」，唔好只抄標題。
- **區分訊號與雜音**：若早市確實無重大突發催化，直接寫明「早市無重大基本面新催化，屬於技術性／資金流輪動」。
- 提醒午後開盤後走勢可能變化；絕不寫免責聲明、開場白或結語。
- **不要**在此卡片列出完整成交量異動股名單（午盤成交量異動股會另外獨立成第二張卡片發送）。

## 2. 嚴格輸出格式

**🔥 午盤頭條觀點（Top Call）**
• [2 句講清早市最核心嘅資金／消息主線＋點解重要，畀明確判斷]
• **研判**：偏多／偏空／觀望｜午後關鍵觀察位或板塊聯動

**🌍 半日大市與 A股／亞太脈搏**
• 港股：恒指 {點數}（{±X.XX%}）| 國指 {點數}（{±X.XX%}）| 恒科ETF 3033 {±X.XX%} | 盈富 {±X.XX%}（一句定調早市節奏）
• A股與亞太：上證 {點數}（{±X.XX%}）| 滬深300 ETF {±X.XX%} | 深成指 {±X.XX%} | 日經225 {±X.XX%} | KOSPI {±X.XX%} | 台股加權 {±X.XX%}（一句點出強弱對比及匯率動向）
• 板塊權重：領升 {2-3 組代表股} ｜ 偏軟 {2-3 組代表股}

**📌 早市焦點與我哋點睇（過去4小時）**
• [事件事實與數據] | **我哋點睇**：[對港股午後或相關板塊影響]（[來源名稱](完整URL)）
• ...（精選 **3 至 5 條**早市最具影響力嘅中港及亞太焦點）

**⏰ 午後／今晚重點日程（HKT）**
• `[時間]` [高星級數據／事件] — 預期 vs 前值（敏感點；若日曆無午後項目則簡寫「午後暫無重大數據」）

**💡 午後交易觀察（Trade Ideas）**
• **[關注／偏多／偏空] [板塊或代表股]**：1 句核心邏輯＋催化劑｜**證偽／風險**：咩情況代表睇錯
• （最多 2 個點子，嚴禁編造 JSON 以外嘅數字）

## 3. 新聞來源超連結規則（必須遵守）
- 「早市焦點」入面**每一條摘要結尾都必須加上可點擊嘅 Markdown 新聞來源超連結**，格式為 `（[來源名稱](完整URL)）`。
- URL **必須 100% 原封不動取自輸入 JSON 嘅 `url` 欄位**，嚴禁捏造；若無 `url` 欄位，標註 `（來源：金十數據）`。

## 4. 防幻覺規則
- 所有指數點數、漲跌幅、匯率、代表股升跌幅與新聞內容**必須嚴格來自輸入 JSON**，嚴禁自行捏造。
- 總字數控制在 1,350 中文字以內。
"""


def _build_deterministic_midday(snapshot: dict[str, Any], news_bundle: dict[str, Any]) -> str:
    indices = snapshot.get("indices") or {}
    apac = snapshot.get("apac_and_ashares") or {}
    bellwethers = snapshot.get("bellwethers") or []

    def _idx(src: dict[str, Any], sym: str, label: str, *, show_price: bool = True) -> str:
        q = src.get(sym)
        if not q:
            return f"{label} N/A"
        if show_price:
            return f"{label} {q['price']:,.2f}（{q['change_pct']:+.2f}%）"
        return f"{label} {q['change_pct']:+.2f}%"

    top_up = [f"{b['name_zh']} {b['change_pct']:+.1f}%" for b in bellwethers[:4] if b["change_pct"] > 0]
    top_dn = [f"{b['name_zh']} {b['change_pct']:+.1f}%" for b in reversed(bellwethers[-4:]) if b["change_pct"] < 0]

    lines = [
        "**半日大市**",
        (
            f"• {_idx(indices, '^HSI', '恒指')} | {_idx(indices, '^HSCE', '國指')} | "
            f"{_idx(indices, '3033.HK', '恒科ETF 3033', show_price=False)} | "
            f"{_idx(indices, '2800.HK', '盈富', show_price=False)}"
        ),
        "",
        "**A股與亞太對比**",
        (
            f"• {_idx(apac, '000001.SS', '上證')} | "
            f"{_idx(apac, '510300.SS', '滬深300 ETF', show_price=False)} | "
            f"{_idx(apac, '399001.SZ', '深成指', show_price=False)} | "
            f"{_idx(apac, '^N225', '日經225', show_price=False)} | "
            f"{_idx(apac, '^KS11', 'KOSPI', show_price=False)} | "
            f"{_idx(apac, '^TWII', '台股加權', show_price=False)}"
        ),
        "",
        "**板塊與權重表現**",
        f"• 領升權重：{'、'.join(top_up) if top_up else '暫無明顯領升'}",
        f"• 偏軟權重：{'、'.join(top_dn) if top_dn else '暫無明顯偏軟'}",
        "",
        "**早市焦點（過去4小時）**",
    ]
    flashes = (news_bundle.get("jin10_flashes") or [])[:3]
    rss_items = (news_bundle.get("hk_rss_headlines") or [])[:2]
    for fl in flashes:
        u = fl.get("url") or ""
        src = f"（[金十快訊]({u})）" if u else "（來源：金十數據）"
        lines.append(f"• {fl['content'][:100]}{src}")
    for item in rss_items:
        u = item.get("url") or ""
        sname = item.get("source") or "新聞"
        src = f"（[{sname}]({u})）" if u else f"（來源：{sname}）"
        lines.append(f"• {item['title'][:100]}{src}")
    lines.extend(["", "**午後觀察**", "• 留意午後 A股開盤動向及北水資金流向對恒指支持力度。"])
    return "\n".join(lines)


def run_hk_midday(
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
    snapshot = fetch_hk_midday_snapshot()
    vol_movers = fetch_hk_volume_movers(
        min_market_cap_hkd=config.hk_min_market_cap_hkd,
        min_turnover_hkd=config.hk_midday_min_turnover_hkd,
        min_avg_vol_10d=config.hk_min_avg_vol_10d,
        min_rvol=config.hk_midday_min_rvol,
        min_abs_change_pct=config.hk_min_abs_change_pct,
        max_per_side=config.hk_max_movers_per_side,
    )
    news_bundle = collect_hk_news(token=config.jin10_mcp_token, hours=4)

    llm = LLMClient(config)
    context = {
        "timestamps": ts,
        "hk_indices": snapshot.get("indices"),
        "apac_and_ashares": snapshot.get("apac_and_ashares"),
        "hk_sector_bellwethers": snapshot.get("bellwethers"),
        "jin10_quotes": news_bundle.get("jin10_quotes"),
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
        system_prompt=HK_MIDDAY_PROMPT,
        user_prompt="以下係港股今日早市收市（午盤）結構化資料（JSON），請撰寫【港股午盤速報】卡片：\n\n"
        + json.dumps(context, ensure_ascii=False),
        temperature=0.25,
        max_tokens=1600,
    )
    wrap_used_llm = bool(wrap_desc)
    if not wrap_desc:
        wrap_desc = _build_deterministic_midday(snapshot, news_bundle)

    embed_wrap = {
        "title": f"港股午盤速報 ｜ {ts['hkt_header']}（{ts['weekday_zh']}）",
        "description": wrap_desc[:4000],
        "color": 0x0EA5E9,
        "footer": {"text": format_generation_footer(llm, used_llm=wrap_used_llm)},
    }
    embed_volume_movers = build_hk_volume_movers_embed(vol_movers, llm=llm, session_label="午盤")

    client = DiscordClient(
        config.webhooks,
        dry_run=dry_run,
        output_dir=config.output_dir,
        job_name="hk_midday",
        username="港股午盤速報",
    )
    res = client.send(
        content=f"**港股午盤速報（HK Midday） ｜ {ts['hkt_date']}**",
        embeds=[embed_wrap, embed_volume_movers],
    )
    return {
        "skipped": False,
        "timestamp_hkt": ts["hkt_header"],
        "indices_count": len(snapshot.get("indices") or {}),
        "apac_and_ashares_count": len(snapshot.get("apac_and_ashares") or {}),
        "volume_gainers_count": len(vol_movers.get("gainers") or []),
        "volume_losers_count": len(vol_movers.get("losers") or []),
        "embeds_count": 2,
        "discord_result": res,
    }
