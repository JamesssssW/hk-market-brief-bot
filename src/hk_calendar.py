"""Hong Kong Stock Exchange (HKEX) holiday calendar and trading-day guard."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

HKT_TZ = ZoneInfo("Asia/Hong_Kong")

# Official Hong Kong Public Holidays (HKEX full-day market closures) for 2025-2028
HKEX_HOLIDAYS: set[date] = {
    # 2025
    date(2025, 1, 1),
    date(2025, 1, 29),
    date(2025, 1, 30),
    date(2025, 1, 31),
    date(2025, 4, 4),
    date(2025, 4, 18),
    date(2025, 4, 21),
    date(2025, 5, 1),
    date(2025, 5, 5),
    date(2025, 7, 1),
    date(2025, 10, 1),
    date(2025, 10, 7),
    date(2025, 10, 29),
    date(2025, 12, 25),
    date(2025, 12, 26),
    # 2026
    date(2026, 1, 1),
    date(2026, 2, 17),
    date(2026, 2, 18),
    date(2026, 2, 19),
    date(2026, 4, 3),
    date(2026, 4, 6),
    date(2026, 4, 7),
    date(2026, 5, 1),
    date(2026, 5, 25),
    date(2026, 6, 19),
    date(2026, 7, 1),
    date(2026, 9, 26),
    date(2026, 10, 1),
    date(2026, 10, 19),
    date(2026, 12, 25),
    # 2027
    date(2027, 1, 1),
    date(2027, 2, 8),
    date(2027, 2, 9),
    date(2027, 3, 26),
    date(2027, 3, 29),
    date(2027, 4, 5),
    date(2027, 5, 1),
    date(2027, 5, 13),
    date(2027, 6, 9),
    date(2027, 7, 1),
    date(2027, 9, 16),
    date(2027, 10, 1),
    date(2027, 10, 8),
    date(2027, 12, 27),
}

WEEKDAY_ZH = {
    0: "星期一",
    1: "星期二",
    2: "星期三",
    3: "星期四",
    4: "星期五",
    5: "星期六",
    6: "星期日",
}


def is_hk_market_holiday(d: date) -> bool:
    """Return True if date is a weekend or HKEX public holiday."""
    if d.weekday() >= 5:
        return True
    return d in HKEX_HOLIDAYS


def should_run_hk_today(now_hkt: datetime | None = None, *, force: bool = False) -> tuple[bool, str]:
    now = (now_hkt or datetime.now(HKT_TZ)).astimezone(HKT_TZ)
    if force:
        return True, f"Forced HK run at {now.strftime('%Y-%m-%d %H:%M HKT')}"
    if is_hk_market_holiday(now.date()):
        return False, f"Skipping HK job: {now.date()} is a weekend or HKEX holiday."
    return True, f"HKEX trading day confirmed: {now.strftime('%Y-%m-%d %H:%M HKT')}"


def format_hk_timestamps(now_hkt: datetime | None = None) -> dict[str, str]:
    now = (now_hkt or datetime.now(HKT_TZ)).astimezone(HKT_TZ)
    return {
        "hkt_header": now.strftime("%Y-%m-%d %H:%M HKT"),
        "hkt_date": now.strftime("%Y-%m-%d"),
        "weekday_zh": WEEKDAY_ZH[now.weekday()],
    }
