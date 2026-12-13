"""Where the money goes: spending by month, by category and by payee, worked out once for every door.

report.build puts this in its data under "spending". The look's text and page, the phone page and the Money Check
connector's answer all quote it. Card payments, transfers between the person's own accounts and investing are not
spending and are left out (a transaction's kind says which it is: finlib/categorize.py, finlib/card_payments.py).

An average needs whole months. A month counts as full only when every account that is spent from covers it from
about its first day to about its last, so a month a card's history does not reach is not averaged in as a cheap one."""
from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date

from .categorize import CATEGORY_GROUPS

BUSY = 10           # an account with at least this many purchases is one the person spends from
MOST_MONTHS = 12
MOST_PAYEES = 10


def months_between(start: str, end: str) -> list[str]:
    y, m = int(start[:4]), int(start[5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= end[:7]:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def full_months(spans: list[tuple[str, str]]) -> list[str]:
    """Months that every span covers from about the first day to about the last."""
    if not spans:
        return []
    start, end = max(s[0] for s in spans), min(s[1] for s in spans)
    if start > end:
        return []
    full = []
    for month in months_between(start, end):
        y, m = int(month[:4]), int(month[5:7])
        last = calendar.monthrange(y, m)[1]
        if start <= f"{month}-04" and end >= f"{month}-{last - 3:02d}":
            full.append(month)
    return full


def stretch(spans: list[tuple[str, str]], first: str, last: str, days: int = 14) -> list[tuple[str, str]]:
    """A history covers more days than it has transactions on. When an account's first or last transaction is
    within two weeks of the earliest or latest date of all of them, take its history to reach that date too."""
    def near(a: str, b: str) -> bool:
        return abs((date.fromisoformat(a) - date.fromisoformat(b)).days) <= days
    return [(first if near(start, first) else start, last if near(end, last) else end) for start, end in spans]


def account_spans(txns: list[dict]) -> dict[str, tuple[str, str]]:
    """{account id: its first and last transaction dates}."""
    spans: dict[str, list[str]] = {}
    for t in txns:
        span = spans.setdefault(t["account_id"], [t["date"], t["date"]])
        span[0], span[1] = min(span[0], t["date"]), max(span[1], t["date"])
    return {a: (s[0], s[1]) for a, s in spans.items()}


def summary(txns: list[dict], kinds: dict[str, str]) -> dict:
    """txns: transactions as report.build reads them. kinds: {account id: bank | credit | brokerage}.

    months: [{"month", "cents", "full"}], the last twelve. full_months: the months an average is taken over.
    average_cents: spending a month over those, or None when no month is full. categories and merchants: totals
    over the full months (over everything when there are none), the largest first. income_average_cents: money
    into bank accounts a month over the same months, or None when no bank account is here."""
    if not txns:
        return {"months": [], "full_months": [], "average_cents": None, "categories": [], "merchants": [],
                "income_average_cents": None}
    dates = [t["date"] for t in txns]
    first, last = min(dates), max(dates)
    spans = account_spans(txns)
    purchases: dict[str, int] = defaultdict(int)
    for t in txns:
        purchases[t["account_id"]] += t["kind"] == "spend"
    busy = [spans[a] for a in spans if purchases[a] >= BUSY]
    full = full_months(stretch(busy or list(spans.values()), first, last))
    window = set(full)

    spend = [t for t in txns if t["kind"] == "spend"]
    by_month: dict[str, int] = defaultdict(int)
    for t in spend:
        by_month[t["date"][:7]] += -t["amount_cents"]
    months = [{"month": m, "cents": by_month.get(m, 0), "full": m in window} for m in months_between(first, last)][-MOST_MONTHS:]

    in_window = [t for t in spend if t["date"][:7] in window] if window else spend
    by_category: dict[str, int] = defaultdict(int)
    by_merchant: dict[str, dict] = {}
    for t in in_window:
        by_category[t["category"]] += -t["amount_cents"]
        m = by_merchant.setdefault(t["merchant_key"], {"name": t["merchant"], "cents": 0, "count": 0})
        m["cents"] += -t["amount_cents"]
        m["count"] += 1
    categories = sorted(({"name": c, "group": CATEGORY_GROUPS.get(c, "Everyday"), "cents": v}
                         for c, v in by_category.items() if v > 0), key=lambda c: -c["cents"])
    merchants = sorted((m for m in by_merchant.values() if m["cents"] > 0), key=lambda m: -m["cents"])[:MOST_PAYEES]

    has_bank = any(kind == "bank" for kind in kinds.values())
    income_month: dict[str, int] = defaultdict(int)
    for t in txns:
        if t["kind"] == "income" and kinds.get(t["account_id"]) == "bank":
            income_month[t["date"][:7]] += t["amount_cents"]
    return {
        "months": months,
        "full_months": full,
        "average_cents": round(sum(by_month.get(m, 0) for m in full) / len(full)) if full else None,
        "categories": categories,
        "merchants": merchants,
        "income_average_cents": round(sum(income_month.get(m, 0) for m in full) / len(full)) if full and has_bank else None,
    }
