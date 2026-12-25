"""Job: Hong Kong & APAC Pre-Market Briefing (09:05 HKT) — 2 separate Discord Embed cards:
1) HK & APAC Pre-Market Focus (overnight US/China ETFs/USDCNH + JP/KR/TW indices + past 12h catalysts)
2) Overnight Heavyweight HK ADR & China Proxy Movers
"""

from __future__ import annotations

import json
import logging
from typing import Any

from src.config import Config
from src.discord_client import DiscordClient
from src.hk_calendar import format_hk_timestamps, should_run_hk_today
from src.llm_client import LLMClient, format_generation_footer
from src.market_data import fetch_hk_adr_movers, fetch_hk_premarket_snapshot
from src.news_collector import collect_hk_news

logger = logging.getLogger(__name__)

HK_PREMARKET_PROMPT = """你係機構買方晨會首席香港及亞太股市交易員，專門喺港股開市前（09:05 HKT，台股開盤後 5 分鐘）對標機構 Morning Note 標準，撰寫**精煉（2 分鐘讀完）、觀點鮮明（Opinionated）、先講結論（Lead with the Headline）**嘅【港股及亞太盤前晨會速報】。

你必須嚴格遵守以下語言風格、格式結構同準確性規則：

## 1. 語言與撰寫原則
- 使用地道、俐落嘅**香港繁體中文／廣東話財經風格**（例如：「外圍偏暖但高位有回吐壓力」、「日圓抽升牽動日股」、「韓台晶片鏈受壓」、「北水動向要留意」、「勝預期／低過預期」）。
- **必須有觀點（So What）**：唔好淨係轉述新聞標題，每條重點都要講清對港股／板塊／倉位意味著咩。
- **區分訊號與雜音**：聚焦業績、指引、監管、央行／宏觀數據同資金流；如果隔夜確實無重大催化，直接寫明「隔夜無重大基本面變化，維持原有觀察」，唔好夾硬放大細新聞。
- 提醒開盤後行情可能波動，但絕不寫長篇免責聲明、開場白或結語。
- **不要**在此卡片列出隔晚 ADR 完整名單（ADR 會另外獨立成第二張卡片發送）。

## 2. 嚴格輸出格式（控制在 1 頁、單屏快讀）

**🔥 今日頭條觀點（Top Call）**
• [2 句講清最主導今日港股開盤定價嘅一件事＋點解重要，唔好只轉述新聞，要畀明確判斷]
• **研判**：偏多／偏空／觀望｜重點留意 [具體板塊或價位聯動]

**🌍 隔夜宏觀與亞太脈搏**
• 美股／中概：道指 {±X.X%} | 標普 {±X.X%} | 納指 {±X.X%} | KWEB {±X.X%} | 離岸人民幣 {報價}（一句定調開盤氣氛）
• 亞太早盤：日經225 {點數}（{±X.X%}）| 韓股 KOSPI {點數}（{±X.X%}）| 台股加權 {點數}（{±X.X%}）| 台積電 ADR {±X.X%}（一句概括日圓／晶片鏈動向）

**📌 重點焦點與我哋點睇（Our Take）**
• [事件事實與關鍵數據] | **我哋點睇**：[對今日港股或日韓台板塊嘅實際定價影響]（[來源名稱](完整URL)）
• ...（精選 **4 至 6 條**可交易焦點，同時涵蓋**中港／中概**與**日、韓、台**消息）

**⏰ 今日重點日程（HKT）**
• `[時間]` [高星級經濟數據／央行事件] — 預期 vs 前值（一句市場敏感點；若當日日曆為空則寫「今日暫無重大經濟數據」）

**💡 交易觀察／點子（Trade Ideas）**
• **[關注／偏多／偏空] [板塊或代表股]**：1–2 句核心邏輯＋短期催化劑｜**證偽／風險**：咩情況代表睇錯
• （最多 2 個點子，嚴禁編造 JSON 以外嘅目標價或消息）

## 3. 新聞來源超連結規則（必須遵守）
- 「重點焦點」入面**每一條摘要結尾都必須加上可點擊嘅 Markdown 新聞來源超連結**，格式為 `（[來源名稱](完整URL)）`。
- URL **必須 100% 原封不動取自輸入 JSON 嘅 `url` 欄位**，嚴禁捏造；若該條資料確實無 `url`，標註 `（來源：金十數據）`。

## 4. 防幻覺規則
- 所有指數點數、漲跌幅、匯率、經濟數據預期與前值**必須嚴格來自輸入 JSON**，嚴禁自行編造。
- 總字數控制在 1,350 中文字以內（確保符合 Discord Embed 上限）。
"""


def _build_adr_embed(adr_rows: list[dict[str, Any]], llm: LLMClient) -> dict[str, Any]:
    """Build dedicated Card 2 for Overnight Heavyweight HK ADRs."""
    if not adr_rows:
        return {
            "title": "隔晚重磅港股 ADR 與中概表現",
            "description": "• 暫未能取得隔晚港股 ADR 報價數據。",
            "color": 0xF59E0B,
        }

    gainers = sorted([r for r in adr_rows if r["change_pct"] > 0], key=lambda x: x["change_pct"], reverse=True)[:6]
    losers = sorted([r for r in adr_rows if r["change_pct"] < 0], key=lambda x: x["change_pct"])[:6]

    # Ask LLM for concise Cantonese 1-line reason only for ADRs that have news & notable move (|chg| >= 1.5%)
    notable = [r for r in (gainers + losers) if abs(r["change_pct"]) >= 1.5 and r.get("news")]
    ai_reasons: dict[str, str] = {}
    if llm.is_available and notable:
        raw = llm.generate(
            system_prompt=(
                "請根據以下重磅港股 ADR 嘅隔晚新聞標題，為每隻 ADR 寫一句極精簡香港廣東話異動原因（12-28字）。"
                '只可輸出純 JSON 物件（無代碼塊），格式：{"BABA": "受AI雲業務指引帶動隔晚造好"}'
            ),
            user_prompt=json.dumps(
                [{"us_symbol": r["us_symbol"], "name_zh": r["name_zh"], "change_pct": r["change_pct"], "news": r["news"]} for r in notable],
                ensure_ascii=False,
            ),
            temperature=0.2,
            max_tokens=700,
        )
        if raw:
            cleaned = raw.strip().strip("`")
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:].strip()
            try:
                parsed = json.loads(cleaned)
                if isinstance(parsed, dict):
                    ai_reasons = {str(k).upper(): str(v).strip() for k, v in parsed.items() if v}
            except json.JSONDecodeError:
                pass

    def _fmt_row(r: dict[str, Any]) -> str:
        sym = r["us_symbol"]
        reason = ai_reasons.get(sym, "")
        suffix = f" | {reason}" if reason else ""
        return f"• **{r['name_zh']}**（{sym} → `{r['hk_code']}`）**{r['change_pct']:+.1f}%**{suffix}"

    lines: list[str] = ["**【隔晚領升 ADR】**"]
    if gainers:
        lines.extend(_fmt_row(r) for r in gainers)
    else:
        lines.append("• 隔晚重磅港股 ADR 普遍偏軟，暫無明顯領升股")

    lines.append("")
    lines.append("**【隔晚領跌 ADR】**")
    if losers:
        lines.extend(_fmt_row(r) for r in losers)
    else:
        lines.append("• 隔晚重磅港股 ADR 普遍造好，暫無明顯下跌股")

    if not notable:
        adr_footer = "⚙️ 生成來源：基礎模板（無顯著異動 ADR 新聞）"
    else:
        adr_footer = format_generation_footer(llm, used_llm=bool(ai_reasons))

    return {
        "title": "隔晚重磅港股 ADR 與中概焦點",
        "description": "\n".join(lines)[:4000],
        "color": 0xF59E0B,
        "footer": {"text": adr_footer},
    }


def _build_deterministic_premarket_focus(macro: dict[str, Any], news_bundle: dict[str, Any]) -> str:
    def _p(sym: str) -> str:
        q = macro.get(sym)
        return f"{q['change_pct']:+.1f}%" if q and q.get("change_pct") is not None else "N/A"

    lines = [
        "**外圍與中概氣氛**",
        f"• 道指 {_p('^DJI')} | 標普 {_p('^GSPC')} | 納指 {_p('^IXIC')} | KWEB {_p('KWEB')} | FXI {_p('FXI')}",
        "",
        "**亞太指數（日／韓／台）**",
        f"• 日經225 {_p('^N225')} | 韓股 KOSPI {_p('^KS11')} | 台股加權 {_p('^TWII')} | 台積電 ADR {_p('TSM')}",
        "",
        "**過去12小時焦點（中港＋日韓台）**",
    ]
    for fl in (news_bundle.get("jin10_flashes") or [])[:4]:
        u = fl.get("url") or ""
        src = f"（[金十快訊]({u})）" if u else "（來源：金十數據）"
        lines.append(f"• {fl['content'][:100]}{src}")
    for item in (news_bundle.get("hk_rss_headlines") or [])[:4]:
        u = item.get("url") or ""
        sname = item.get("source") or "新聞"
        src = f"（[{sname}]({u})）" if u else f"（來源：{sname}）"
        lines.append(f"• {item['title'][:100]}{src}")
    return "\n".join(lines)


def run_hk_premarket(
    config: Config,
    *,
    dry_run: bool = False,
    force: bool = False,
    include_sources: bool = True,
) -> dict[str, Any]:
    ok, reason = should_run_hk_today(force=force)
    logger.info(reason)
    if not ok:
        return {"skipped": True, "reason": reason}

    ts = format_hk_timestamps()
    macro = fetch_hk_premarket_snapshot()
    adr_rows = fetch_hk_adr_movers()
    news_bundle = collect_hk_news(token=config.jin10_mcp_token, hours=12)

    llm = LLMClient(config)
    sys_prompt = HK_PREMARKET_PROMPT

    context = {
        "timestamps": ts,
        "overnight_macro_and_etfs": macro,
        "jin10_quotes": news_bundle.get("jin10_quotes"),
        "top_adr_moves": adr_rows[:6],
        "jin10_flashes": news_bundle.get("jin10_flashes"),
        "economic_calendar_today": news_bundle.get("economic_calendar_today"),
        "hk_rss_headlines": news_bundle.get("hk_rss_headlines"),
    }
    focus_desc = llm.generate(
        system_prompt=sys_prompt,
        user_prompt="以下係港股盤前即時結構化資料（JSON），請撰寫【港股盤前市場焦點】卡片：\n\n"
        + json.dumps(context, ensure_ascii=False),
        temperature=0.25,
        max_tokens=1600,
    )
    focus_used_llm = bool(focus_desc)
    if not focus_desc:
        focus_desc = _build_deterministic_premarket_focus(macro, news_bundle)

    embed_focus = {
        "title": f"港股盤前速報 ｜ {ts['hkt_header']}（{ts['weekday_zh']}）",
        "description": focus_desc[:4000],
        "color": 0x3B82F6,
        "footer": {"text": format_generation_footer(llm, used_llm=focus_used_llm)},
    }
    embed_adr = _build_adr_embed(adr_rows, llm)

    client = DiscordClient(
        config.webhooks,
        dry_run=dry_run,
        output_dir=config.output_dir,
        job_name="hk_premarket",
        username="港股盤前速報",
    )
    res = client.send(
        content=f"**港股盤前速報（HK Pre-Market） ｜ {ts['hkt_date']}**",
        embeds=[embed_focus, embed_adr],
    )
    return {
        "skipped": False,
        "timestamp_hkt": ts["hkt_header"],
        "macro_count": len(macro),
        "adr_count": len(adr_rows),
        "embeds_count": 2,
        "discord_result": res,
    }
