"""How an amount of money and a date are written: one way, for every door.

The terminal, the daily briefing, the look, the counseling prep and the Money Check connector all write "$1,234.50",
"-$12.00" and "Dec 1, 2026" through here, so the same figure reads the same wherever it is said. The minus is the
plain "-" a keyboard has: it survives being copied into a chat, a spreadsheet or a search."""
from __future__ import annotations

from datetime import date, timedelta


def money(cents: int, sign: bool = False, whole: bool = False) -> str:
    """$1,234.50, and -$1,234.50 for less than nothing. sign: +$1,234.50 for more than nothing as well.
    whole: to the dollar ($1,235)."""
    text = f"${abs(cents) / 100:,.0f}" if whole else f"${abs(cents) / 100:,.2f}"
    return ("-" if cents < 0 else "+" if sign and cents > 0 else "") + text


def whole(cents: int) -> str:
    return money(cents, whole=True)


def _date(iso: str) -> date:
    return date.fromisoformat(iso[:10])


def day(iso: str) -> str:
    """Dec 1, 2026"""
    d = _date(iso)
    return f"{d:%b} {d.day}, {d.year}"


def weekday(iso: str) -> str:
    """Tue, Dec 1, 2026"""
    d = _date(iso)
    return f"{d:%a}, {d:%b} {d.day}, {d.year}"


def near_day(iso: str, today: date) -> str:
    """Today, Tomorrow, or Tue, Dec 1: for a list of what is coming in the next weeks."""
    d = _date(iso)
    if d == today:
        return "Today"
    if d == today + timedelta(days=1):
        return "Tomorrow"
    return f"{d:%a}, {d:%b} {d.day}"
