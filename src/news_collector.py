"""Collect HK/China/Global focus news, economic calendar, and USDCNH/HSI quotes from Jin10 MCP & RSS."""

from __future__ import annotations

import json
import logging
import re
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from zoneinfo import ZoneInfo

import feedparser

logger = logging.getLogger(__name__)

HKT_TZ = ZoneInfo("Asia/Hong_Kong")
JIN10_MCP_URL = "https://mcp.jin10.com/mcp"
JIN10_PROTOCOL_VERSION = "2025-11-25"

HK_RSS_FEEDS: list[tuple[str, str]] = [
    (
        "Google News 港股",
        "https://news.google.com/rss/search?q=%E6%B8%AF%E8%82%A1+OR+%E6%81%92%E6%8C%87+OR+%E6%B8%AF%E4%BA%A4%E6%89%80+when:1d&hl=zh-HK&gl=HK&ceid=HK:zh-Hant",
    ),
    (
        "Google News 中概/科網",
        "https://news.google.com/rss/search?q=%E4%B8%AD%E6%A6%82%E8%82%A1+OR+%E9%A8%B0%E8%A8%8A+OR+%E9%98%BF%E9%87%8C%E5%B7%B4%E5%B7%B4+OR+%E7%BE%8E%E5%9C%98+when:1d&hl=zh-HK&gl=HK&ceid=HK:zh-Hant",
    ),
    (
        "Google News 日韓台股",
        "https://news.google.com/rss/search?q=%E6%97%A5%E8%82%A1+OR+%E6%97%A5%E7%B6%93+OR+%E9%9F%93%E8%82%A1+OR+KOSPI+OR+%E5%8F%B0%E8%82%A1+OR+%E5%8F%B0%E7%A9%8D%E9%9B%BB+when:1d&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
    ),
    ("CNBC Asia", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=19832390"),
    ("CNBC Markets", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),
]

HK_JIN10_KEYWORDS = (
    "港股", "恒指", "恒生", "港交所", "南向资金", "南向資金", "北水", "香港",
    "A股", "上证", "上證", "沪深300", "滬深300", "深成指", "创业板", "創業板", "沪指", "滬指",
    "中概", "人民币", "人民幣", "央行", "中国", "中國", "降准", "降準", "降息",
    "LPR", "PMI", "CPI", "GDP", "美联储", "美聯儲", "美股", "关税", "關稅",
    "日经", "日經", "日股", "日本央行", "日元", "日圓", "韩国", "韓國", "韩股", "韓股",
    "台股", "台积电", "台積電", "台湾", "台灣", "三星", "海力士", "亚太", "亞太",
    "腾讯", "騰訊", "阿里", "美团", "美團", "小米", "比亚迪", "比亞迪",
    "中芯", "理想", "小鹏", "小鵬", "蔚来", "蔚來", "京东", "京東", "百度",
    "汇丰", "滙豐", "友邦", "芯片", "半導體", "AI", "原油", "黄金", "黃金",
)


class Jin10McpClient:
    def __init__(self, token: str, timeout: int = 20) -> None:
        self.token = token
        self.timeout = timeout
        self.session_id: str | None = None
        self._req_id = 0
        self._initialized = False

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self.token}",
            "MCP-Protocol-Version": JIN10_PROTOCOL_VERSION,
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        return headers

    def _parse_response(self, content_type: str, raw_body: str) -> dict[str, Any] | None:
        text = raw_body.strip()
        if not text:
            return None
        if "text/event-stream" in content_type.lower() or text.startswith("event:") or text.startswith("data:"):
            messages: list[dict[str, Any]] = []
            data_lines: list[str] = []
            for line in text.splitlines():
                if line.startswith("data:"):
                    data_lines.append(line[5:].strip())
                elif line == "" and data_lines:
                    payload = "\n".join(data_lines)
                    data_lines = []
                    if payload and payload != "[DONE]":
                        try:
                            messages.append(json.loads(payload))
                        except json.JSONDecodeError:
                            pass
            if data_lines:
                payload = "\n".join(data_lines)
                if payload and payload != "[DONE]":
                    try:
                        messages.append(json.loads(payload))
                    except json.JSONDecodeError:
                        pass
            for msg in reversed(messages):
                if isinstance(msg, dict) and ("result" in msg or "error" in msg):
                    return msg
            return messages[-1] if messages else None
        return json.loads(text)

    def _post(self, payload: dict[str, Any], expect_response: bool = True) -> dict[str, Any] | None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(JIN10_MCP_URL, data=data, headers=self._headers(), method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
            if sid:
                self.session_id = sid
            content_type = resp.headers.get("Content-Type", "")
            body = resp.read().decode("utf-8", errors="replace")
        if not expect_response:
            return None
        parsed = self._parse_response(content_type, body)
        if not parsed:
            raise RuntimeError("Empty Jin10 MCP response")
        if "error" in parsed:
            raise RuntimeError(f"Jin10 MCP error: {parsed['error']}")
        return parsed

    def initialize(self) -> None:
        if self._initialized:
            return
        self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "initialize",
                "params": {
                    "protocolVersion": JIN10_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "hk-market-brief-bot", "version": "1.0.0"},
                },
            }
        )
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, expect_response=False)
        self._initialized = True

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        self.initialize()
        clean_args = {k: v for k, v in (arguments or {}).items() if v is not None}
        resp = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/call",
                "params": {"name": name, "arguments": clean_args},
            }
        )
        result = (resp or {}).get("result", {})
        if result.get("isError"):
            raise RuntimeError(f"Jin10 tool {name} failed: {result}")
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        return result


def _strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "").strip()


def _parse_jin10_time(ts_str: str) -> datetime | None:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(ts_str.strip(), fmt).replace(tzinfo=HKT_TZ)
        except ValueError:
            continue
    return None


def collect_hk_news(token: str = "", hours: int = 12) -> dict[str, Any]:
    """Collect Jin10 MCP flashes/calendar/quotes (USDCNH, HSI) and HK/China RSS headlines."""
    flashes: list[dict[str, Any]] = []
    calendar_events: list[dict[str, Any]] = []
    jin10_quotes: dict[str, Any] = {}

    now_hkt = datetime.now(HKT_TZ)
    cutoff_hkt = now_hkt - timedelta(hours=hours)
    today_str = now_hkt.strftime("%Y-%m-%d")

    if token:
        try:
            client = Jin10McpClient(token)
            # 1. Quotes for USDCNH, USDJPY, HSI, N225, and SSE Composite (000001)
            for code in ("USDCNH", "USDJPY", "HSI", "N225", "000001"):
                try:
                    q = client.call_tool("get_quote", {"code": code})
                    if isinstance(q, dict) and q.get("data"):
                        jin10_quotes[code] = q["data"]
                except Exception:
                    pass

            # 2. Flash news (up to 4 pages)
            cursor: str | None = None
            for _ in range(4):
                res = client.call_tool("list_flash", {"cursor": cursor} if cursor else {})
                data = res.get("data", {}) if isinstance(res, dict) else {}
                items = data.get("items", []) if isinstance(data, dict) else []
                if not items:
                    break
                reached_cutoff = False
                for item in items:
                    content = _strip_html(item.get("content") or "")
                    t_str = str(item.get("time") or "")
                    dt = _parse_jin10_time(t_str)
                    if dt and dt < cutoff_hkt:
                        reached_cutoff = True
                        continue
                    if not content or len(content) < 15:
                        continue
                    if any(kw in content for kw in HK_JIN10_KEYWORDS):
                        flashes.append(
                            {
                                "time_hkt": t_str,
                                "content": content[:300],
                                "url": item.get("url") or "",
                            }
                        )
                if reached_cutoff or not data.get("has_more") or not data.get("next_cursor"):
                    break
                cursor = data.get("next_cursor")

            # 3. Today's economic calendar
            cal_res = client.call_tool("list_calendar", {})
            cal_items = cal_res.get("data", []) if isinstance(cal_res, dict) else []
            if isinstance(cal_items, list):
                for ev in cal_items:
                    pub_time = str(ev.get("pub_time") or "")
                    if not pub_time.startswith(today_str):
                        continue
                    star = int(ev.get("star") or 0)
                    title = str(ev.get("title") or "")
                    if star >= 3 or any(k in title for k in ("中国", "香港", "美国", "日本")):
                        calendar_events.append(
                            {
                                "pub_time_hkt": pub_time,
                                "star": star,
                                "title": title,
                                "previous": ev.get("previous"),
                                "consensus": ev.get("consensus"),
                                "actual": ev.get("actual"),
                            }
                        )
        except Exception as exc:
            logger.warning("Jin10 MCP error (continuing with RSS): %s", exc)

    # 4. HK & China RSS headlines
    rss_items: list[dict[str, str]] = []
    seen: set[str] = set()
    cutoff_utc = datetime.now(timezone.utc) - timedelta(hours=hours + 4)

    for source_name, url in HK_RSS_FEEDS:
        try:
            feed = feedparser.parse(url)
            count = 0
            for entry in feed.entries:
                title = _strip_html(entry.get("title") or "")
                if not title or title.lower() in seen:
                    continue
                pub_dt = None
                for field in ("published", "updated"):
                    if entry.get(field):
                        try:
                            pub_dt = parsedate_to_datetime(entry[field])
                            if pub_dt.tzinfo is None:
                                pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                            pub_dt = pub_dt.astimezone(timezone.utc)
                        except Exception:
                            pass
                        break
                if pub_dt and pub_dt < cutoff_utc:
                    continue
                seen.add(title.lower())
                rss_items.append(
                    {
                        "source": source_name,
                        "title": title[:160],
                        "summary": _strip_html(entry.get("summary") or "")[:200],
                        "url": entry.get("link") or "",
                    }
                )
                count += 1
                if count >= 10:
                    break
        except Exception as exc:
            logger.warning("RSS feed failed (%s): %s", source_name, exc)

    return {
        "jin10_quotes": jin10_quotes,
        "jin10_flashes": flashes[:36],
        "economic_calendar_today": calendar_events[:15],
        "hk_rss_headlines": rss_items[:36],
    }
