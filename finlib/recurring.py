"""Find recurring charges (subscriptions and bills) and flag likely waste."""
from __future__ import annotations

import calendar
from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import median, pstdev
from urllib.parse import quote

from .categorize import BILL_CATEGORIES, CATEGORY_GROUPS, SUBSCRIPTION_CATEGORIES

# label, shortest gap, longest gap, typical gap (days), charges per month
CADENCES = (
    ("Weekly", 5, 9, 7, 52 / 12),
    ("Every 2 weeks", 12, 17, 14, 26 / 12),
    ("Monthly", 25, 36, 30.44, 1.0),
    ("Every 2 months", 55, 68, 61, 0.5),
    ("Quarterly", 82, 100, 91, 1 / 3),
    ("Twice a year", 165, 200, 182, 1 / 6),
    ("Yearly", 345, 385, 365, 1 / 12),
)
FLEXIBLE = {"Monthly", "Every 2 months", "Quarterly", "Twice a year", "Yearly"}
RECURRING_FRIENDLY = set(BILL_CATEGORIES) | set(SUBSCRIPTION_CATEGORIES) | {"Utilities", "Loans & Buy Now Pay Later"}


def _d(s: str) -> date:
    return date.fromisoformat(s)


def cadence_of(dates: list[date]):
    """Return (label, typical gap, per-month factor) when the dates repeat on a schedule."""
    days = sorted(set(dates))
    if len(days) < 2:
        return None
    gaps = [(b - a).days for a, b in zip(days, days[1:])]
    mid = median(gaps)
    for label, lo, hi, typical, per_month in CADENCES:
        if lo <= mid <= hi:
            # a gap of about two periods (one missed or late charge) still counts
            fit = [lo <= g <= hi or 2 * lo <= g <= 2 * hi for g in gaps]
            if sum(fit) / len(gaps) >= 0.75:
                return (label, typical, per_month)
            # the first charge on a card can come off schedule (the first try was declined and went through
            # days later), as long as everything after it is on schedule
            if label in FLEXIBLE and len(gaps) >= 3 and gaps[0] < lo and all(fit[1:]):
                return (label, typical, per_month)
            # monthly charges on a card that is often declined go through late, sometimes weeks late
            if label == "Monthly" and _monthly_with_retries(days):
                return (label, typical, per_month)
            return None
    return None


RETRY_DAYS = 21   # a declined monthly charge can still go through this many days after its billing day


def _billing_day(year: int, month: int, day: int) -> date:
    """Day `day` of a month, or the month's last day when the month is shorter (a bill on the 31st)."""
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _billed_for(d: date, day: int) -> date | None:
    """The billing day (day of the month `day`) a charge on d paid: the one it fell on, up to 3 days before
    it, or up to RETRY_DAYS after it."""
    for months_ahead in (1, 0, -1):
        n = d.year * 12 + d.month - 1 + months_ahead
        due = _billing_day(n // 12, n % 12 + 1, day)
        if -3 <= (d - due).days <= RETRY_DAYS:
            return due
    return None


def _billed_month(d: date, day: int) -> int | None:
    """The month (year * 12 + month) whose billing day a charge on d paid, or None."""
    due = _billed_for(d, day)
    return due.year * 12 + due.month if due else None


def _monthly_with_retries(days: list[date]) -> bool:
    """Monthly charges on a card that is often declined (at its limit): the merchant bills on its usual day
    and, when the card is declined, tries again until the charge goes through, sometimes weeks later (billed
    on the 15th, then on the 1st and the 31st once a card payment frees some room, then on the 15th again).
    Each charge still pays one month's billing day: no month twice, at most one month skipped in a row, and at
    least half of them on the usual day."""
    if len(days) < 3:
        return False
    usual = Counter(d.day for d in days).most_common(1)[0][0]
    prev, on_day = None, 0
    for d in days:
        due = _billed_for(d, usual)
        if due is None:
            return False
        n = due.year * 12 + due.month
        if prev is not None and not 1 <= n - prev <= 2:
            return False
        prev, on_day = n, on_day + (abs((d - due).days) <= 2)
    return 2 * on_day >= len(days)


def _variation(amounts: list[int]) -> float:
    m = sum(amounts) / len(amounts)
    return pstdev(amounts) / m if m else 0.0


def _steady_day(dates: list[date]) -> bool:
    """Bills land on about the same day each month; restaurant visits do not."""
    mid = median(d.day for d in dates)
    return all(min(abs(d.day - mid), 31 - abs(d.day - mid)) <= 5 for d in dates)


def _split_by_amount(items: list[dict]) -> list[list[dict]]:
    """One merchant can bill several subscriptions (Apple: iCloud $2.99, Music $10.99).
    Subscription prices repeat to the cent, so the match is tight."""
    clusters: list[list[dict]] = []
    for t in sorted(items, key=lambda t: -t["amount_cents"]):
        a = -t["amount_cents"]
        if clusters:
            ref = -clusters[-1][0]["amount_cents"]
            if abs(a - ref) <= max(5, 0.005 * ref):
                clusters[-1].append(t)
                continue
        clusters.append([t])
    return clusters


def _one_per_day(items: list[dict]) -> list[dict]:
    """Charges on one day as one charge of their total; the charges themselves go along as _parts."""
    by_day: dict[str, list[dict]] = defaultdict(list)
    for t in items:
        by_day[t["date"]].append(t)
    out = [ts[0] if len(ts) == 1 else {**min(ts, key=lambda t: t["amount_cents"]),
                                        "amount_cents": sum(t["amount_cents"] for t in ts), "_parts": ts}
           for ts in by_day.values()]
    return sorted(out, key=lambda t: t["date"])


def _next_month(d: date, day: int) -> date:
    y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    for dd in (day, 30, 29, 28):
        try:
            return date(y, m, dd)
        except ValueError:
            continue
    return date(y, m, 28)


def _last_due(items: list[dict], label: str) -> date | None:
    """The day the last monthly charge was due, when it went through days late. A merchant tries on its billing
    day and, if the card can't cover it, tries again days later (a gym: the 6th, then the 10th). So when
    most charges land on one day of the month and the latest came later than a weekend explains (more than a
    day after the next weekday), up to a week late and on another day than the one before, the next try is
    on the usual day."""
    if label != "Monthly" or len(items) < 4:
        return None
    days = [_d(t["date"]).day for t in items]
    usual, n = max(((d, days.count(d)) for d in set(days)), key=lambda x: (x[1], -x[0]))
    last = _d(items[-1]["date"])
    if 2 * n < len(days) or days[-1] == days[-2] or not 0 < last.day - usual <= 7:
        return None
    due = last.replace(day=usual)
    weekday = due + timedelta(days=max(0, 7 - due.weekday()) if due.weekday() >= 5 else 0)
    return due if last > weekday + timedelta(days=1) else None


def _stream(key: str, name: str, items: list[dict], cad, variable: bool, last_seen: dict[str, date]) -> dict:
    items = sorted(items, key=lambda t: t["date"])
    label, typical_gap, per_month = cad
    amounts = [-t["amount_cents"] for t in items]
    # two price levels is a price change, not a variable bill
    variable = variable and len(set(amounts)) > 2
    typical = int(median(amounts[-3:])) if variable else amounts[-1]
    last, first = _d(items[-1]["date"]), _d(items[0]["date"])
    next_date = last + timedelta(days=round(typical_gap))
    last_due = _last_due(items, label)
    if last_due:
        next_date = _next_month(last_due, last_due.day)
    account_counts: dict[str, int] = defaultdict(int)
    for t in items:
        account_counts[t["account_id"]] += 1
    # stopped = no charge for 1.5 periods before the newest data we have for that account
    data_end = max((last_seen.get(a, last) for a in account_counts), default=last)
    stopped = (data_end - last).days > 1.5 * typical_gap + 3
    price_change = None
    if not variable:
        for i in range(len(amounts) - 1, 0, -1):
            if amounts[i] != amounts[i - 1]:
                price_change = {"from_cents": amounts[i - 1], "to_cents": amounts[i], "date": items[i]["date"]}
                break
    # the same charge on two accounts within one period
    window_start = last - timedelta(days=max(5, round(typical_gap * 0.8)))
    recent_accounts = {t["account_id"] for t in items if _d(t["date"]) >= window_start}
    category = items[-1]["category"]
    return {
        "key": key,
        "name": name,
        "merchant_key": items[-1]["merchant_key"],
        "category": category,
        "group": CATEGORY_GROUPS.get(category, "Everyday"),
        "cadence": label,
        "variable": variable,
        "typical_cents": typical,
        "per_month_cents": round(typical * per_month),
        "per_year_cents": round(typical * per_month * 12),
        "last_cents": amounts[-1],
        "first_date": first.isoformat(),
        "last_date": last.isoformat(),
        "last_due": last_due.isoformat() if last_due else None,   # the schedule counts from here (health.py)
        "next_date": None if stopped else next_date.isoformat(),
        "count": len(items),
        "accounts": sorted(account_counts, key=lambda a: -account_counts[a]),
        "on_two_accounts": len(recent_accounts) > 1 and not variable,
        "stopped": stopped,
        "price_change": price_change,
        "possible": False,
        "charges": [{"date": t["date"], "amount_cents": -t["amount_cents"], "account_id": t["account_id"]}
                    for t in reversed(items)],
    }


def stream_key(merchant_key: str, account_id: str) -> str:
    """A charge is the merchant and the account it bills, so a subscription is scheduled on the card it bills now."""
    return f"{merchant_key}|account:{quote(account_id, safe='')}"


def _on_account(merchant_key: str, account_id: str, items: list[dict], last_seen: dict[str, date]) -> list[dict]:
    """The recurring charges of one merchant on one account."""
    key = stream_key(merchant_key, account_id)
    items.sort(key=lambda t: t["date"])
    name = items[-1]["merchant"]
    category = items[-1]["category"]
    if category in ("Fees & Interest", "Cash & ATM"):
        return []
    found = []
    # Bills and subscriptions repeat by design; a store or restaurant needs more proof.
    friendly = category in RECURRING_FRIENDLY

    # 1. the merchant as one stream: one charge per period, the amount may vary or change price.
    # A rare second charge on one day (a small extra billed beside the plan) is part of that day's charge;
    # many such days are several products (Apple), sorted out by price in 2.
    one = items
    if friendly:
        merged = _one_per_day(items)
        if len(items) - len(merged) <= max(1, len(items) // 10):
            one = merged
    dates = [_d(t["date"]) for t in one]
    amounts = [-t["amount_cents"] for t in one]
    cad = cadence_of(dates)
    if cad and len(set(dates)) == len(dates) and (friendly or len(one) >= 3):
        varies = _variation(amounts) > 0.08
        if not varies or (cad[0] in FLEXIBLE and len(one) >= 3
                          and (category in RECURRING_FRIENDLY or _steady_day(dates))):
            if not varies or category in RECURRING_FRIENDLY or _variation(amounts) < 0.6:
                s = _stream(key, name, one, cad, varies, last_seen)
                s.update(legacy_keys=[merchant_key, f"{merchant_key}|{s['typical_cents']}"], _items=one, _cad=cad)
                found.append(s)

    # 2. several fixed charges from one merchant
    if not found:
        clusters = [c for c in _split_by_amount(items) if len(c) >= (2 if friendly else 4)]
        for cluster in clusters:
            cd = cadence_of([_d(t["date"]) for t in cluster])
            if cd and (friendly or cd[0] in ("Weekly", "Every 2 weeks", "Monthly")):
                amount = -cluster[-1]["amount_cents"]
                label = name if len(clusters) == 1 else f"{name} · ${amount / 100:,.2f}"
                s = _stream(f"{key}|{amount}", label, cluster, cd, False, last_seen)
                s.update(legacy_keys=[f"{merchant_key}|{amount}"], _items=cluster, _cad=cd)
                found.append(s)

    # 3. a subscription-type merchant seen once or twice: maybe yearly, maybe new
    if not found and category in RECURRING_FRIENDLY and category not in ("Rent",) and len(items) <= 2:
        cd = ("Not sure yet", 365, 1 / 12)
        s = _stream(key, name, items, cd, False, last_seen)
        s.update(possible=True, next_date=None, stopped=False, legacy_keys=[merchant_key], _items=items, _cad=cd)
        found.append(s)
    return found


MOVE_GAP_PERIODS = 2.5   # a moved subscription's first charge on the new card comes within this many periods


def _same_price(a: int, b: int) -> bool:
    return abs(a - b) <= max(100, 0.1 * max(a, b))


def _join_moves(streams: list[dict], last_seen: dict[str, date]) -> list[dict]:
    """A subscription moved to another card shows as one stream that stopped on the old account and one that
    goes on, at about the same price, on the new account. Join them into one stream on the account it bills
    now, with the whole history: its schedule follows the new card, and a choice made for it on the old card
    (legacy_keys) still applies. Each stream takes in the stopped (or once-seen) stream on another account
    that ended closest before it started, then that one's, and so on."""
    by_merchant: dict[str, list[dict]] = defaultdict(list)
    for s in streams:
        by_merchant[s["merchant_key"]].append(s)
    out = []
    for merchant_key, group in by_merchant.items():
        mine = []
        taken: set[int] = set()
        for head in sorted(group, key=lambda s: (s["last_date"], s["first_date"]), reverse=True):
            if id(head) in taken:
                continue
            taken.add(id(head))
            chain = [head]
            while True:
                cur = chain[-1]
                start = _d(cur["first_date"])
                reach = timedelta(days=round(MOVE_GAP_PERIODS * (cur["_cad"][1] if not cur["possible"] else 31)))
                accounts = {c["accounts"][0] for c in chain}
                options = [p for p in group if id(p) not in taken and p["accounts"][0] not in accounts
                           and (p["stopped"] or p["possible"])
                           and start - reach <= _d(p["last_date"]) <= start + timedelta(days=7)
                           and (any(_same_price(-t["amount_cents"], cur["typical_cents"]) for t in p["_items"])
                                if p["possible"] else _same_price(p["typical_cents"], cur["typical_cents"]))]
                if not options:
                    break
                prev = min(options, key=lambda p: (p["typical_cents"] != cur["typical_cents"],
                                                   abs((start - _d(p["last_date"])).days)))
                taken.add(id(prev))
                chain.append(prev)
            joined = _join(chain, last_seen) if len(chain) > 1 else head
            if joined is None:                     # too little to tell: leave the pieces apart
                joined = head
                for c in chain[1:]:
                    taken.discard(id(c))
            mine.append(joined)
        mine += [s for s in group if id(s) not in taken]
        out += _once_or_twice(merchant_key, mine, last_seen)
    return out


def _once_or_twice(merchant_key: str, streams: list[dict], last_seen: dict[str, date]) -> list[dict]:
    """"Seen once or twice" is about the merchant, as it was before streams were per account: a one-off charge
    of a merchant that has a recurring stream elsewhere isn't a maybe-yearly, and one-offs on several
    accounts are one merchant seen once or twice."""
    maybe = [s for s in streams if s["possible"]]
    if not maybe:
        return streams
    if len(maybe) < len(streams):
        return [s for s in streams if not s["possible"]]
    if len(maybe) == 1:
        return maybe
    items = [t for s in maybe for t in s["_items"]]
    latest = max(items, key=lambda t: t["date"])["account_id"]
    again = _on_account(merchant_key, latest, items, last_seen)
    older = [k for s in maybe for k in (s["key"], *s["legacy_keys"])]
    for s in again:
        s["accounts"] = [latest] + [a for a in s["accounts"] if a != latest] if latest in s["accounts"] else s["accounts"]
        s["legacy_keys"] = [k for k in dict.fromkeys([*s["legacy_keys"], *older]) if k != s["key"]]
    return again


def _join(chain: list[dict], last_seen: dict[str, date]) -> dict | None:
    head = chain[0]
    price = head["typical_cents"]
    # a one-off piece (seen once or twice) can hold another product's charge: only its charges at this price join
    items = sorted((t for s in chain for t in s["_items"]
                    if not (s["possible"] and s is not head) or _same_price(-t["amount_cents"], price)),
                   key=lambda t: t["date"])
    dates = [_d(t["date"]) for t in items]
    cad = cadence_of(dates) if len(set(dates)) == len(dates) else None
    if cad is None:
        if head["possible"]:
            return None
        cad = head["_cad"]
    varies = _variation([-t["amount_cents"] for t in items]) > 0.08
    s = _stream(head["key"], head["name"], items, cad, varies, last_seen)
    acct = head["accounts"][0]
    s["accounts"] = [acct] + [a for a in s["accounts"] if a != acct]   # the account it bills now comes first
    s["legacy_keys"] = [k for k in dict.fromkeys(k for c in chain for k in (c["key"], *c["legacy_keys"])) if k != head["key"]]
    s["_items"], s["_cad"] = items, cad
    return s


def _follow_moves(streams: list[dict], spend: list[dict], last_seen: dict[str, date]) -> list[dict]:
    """A subscription can move to an account where no stream of its own forms: it has billed there only
    once, or among the merchant's charges at other prices (a plan beside pay-as-you-go usage charges), or it
    moved on again before a second charge (a plan moved from card to card, a month on each).
    Its stream then looks stopped on the old account. A stopped stream takes in the charges at its price that
    belong to no stream, on any account, as long as they keep its schedule. It then bills the account of its
    latest charge, under that account's key, and a choice saved under its old key still applies."""
    used = {id(p) for s in streams for t in s["_items"] for p in t.get("_parts", [t])}
    keys = {s["key"] for s in streams}
    loose: dict[str, list[dict]] = defaultdict(list)
    for t in sorted(spend, key=lambda t: t["date"]):
        if id(t) not in used:
            loose[t["merchant_key"]].append(t)
    out = []
    for s in sorted(streams, key=lambda s: s["last_date"], reverse=True):   # the newest stream picks first
        price, cad = s["typical_cents"], s["_cad"]
        prefix = stream_key(s["merchant_key"], s["accounts"][0])
        if (not s["stopped"] or s["possible"] or s["variable"] or cad[0] not in FLEXIBLE
                or not s["key"].startswith(prefix) or not loose.get(s["merchant_key"])):
            out.append(s)
            continue
        items = sorted(s["_items"], key=lambda t: t["date"])
        # the months it has paid for, by its usual billing day: a second charge for one of them is another plan
        usual = Counter(_d(t["date"]).day for t in items).most_common(1)[0][0]
        paid = {_billed_month(_d(t["date"]), usual) for t in items} - {None}
        new = []
        for t in loose[s["merchant_key"]]:
            if id(t) in used or t["date"] <= items[-1]["date"] or abs(-t["amount_cents"] - price) > max(5, 0.005 * price):
                continue
            month = _billed_month(_d(t["date"]), usual)
            if cad[0] == "Monthly" and month in paid:
                continue
            dates = [_d(x["date"]) for x in items] + [_d(t["date"])]
            if (cadence_of(dates) or ("",))[0] == cad[0]:
                items.append(t)
                new.append(t)
                if month is not None:
                    paid.add(month)
        acct = items[-1]["account_id"]
        key = stream_key(s["merchant_key"], acct) + s["key"][len(prefix):]   # a price stream keeps its |amount
        if not new or (key != s["key"] and key in keys):
            out.append(s)
            continue
        used.update(id(t) for t in new)
        keys.add(key)
        n = _stream(key, s["name"], items, cad, False, last_seen)
        n["accounts"] = [acct] + [a for a in n["accounts"] if a != acct]   # the account it bills now comes first
        n["legacy_keys"] = [k for k in dict.fromkeys([s["key"], *s["legacy_keys"]]) if k != key]
        n["_items"], n["_cad"] = items, cad
        out.append(n)
    return out


def detect(txns: list[dict]) -> list[dict]:
    """txns: dicts with date, amount_cents, merchant, merchant_key, category, kind, account_id.

    One stream per merchant and account it bills (a subscription that moved cards is one stream on the new
    card). legacy_keys are the other keys the same charges have had, such as the merchant-wide keys of
    earlier versions ('netflix', 'godaddy|999'), so choices saved under them still apply (report.py)."""
    spend = [t for t in txns if t["kind"] == "spend" and t["amount_cents"] < 0]
    last_seen: dict[str, date] = {}
    for t in txns:
        d = _d(t["date"])
        if d > last_seen.get(t["account_id"], date.min):
            last_seen[t["account_id"]] = d
    by_key: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for t in spend:
        by_key[t["merchant_key"], t["account_id"]].append(t)

    streams = []
    for (merchant_key, account_id), items in by_key.items():
        streams.extend(_on_account(merchant_key, account_id, items, last_seen))
    streams = _join_moves(streams, last_seen)
    streams = _follow_moves(streams, spend, last_seen)
    for s in streams:
        del s["_items"], s["_cad"]

    # "On two accounts": the same charge also bills another account right now.
    def same_charge(a: dict, b: dict) -> bool:
        return (a["merchant_key"] == b["merchant_key"] and a["accounts"][0] != b["accounts"][0] and not b["stopped"]
                and not b["possible"] and not b["variable"]
                and abs(a["typical_cents"] - b["typical_cents"]) <= max(5, 0.005 * a["typical_cents"]))

    for s in streams:
        s["on_two_accounts"] = not s["stopped"] and not s["possible"] and not s["variable"] and any(
            same_charge(s, o) for o in streams)
    streams.sort(key=lambda s: (s["possible"], s["stopped"], -s["per_year_cents"]))
    return streams


def waste_flags(streams: list[dict], txns: list[dict], statuses: dict[str, dict]) -> dict:
    """Things worth a second look. Nothing here is cancelled automatically."""
    def active(s):
        return not s["stopped"] and not s["possible"] and statuses.get(s["key"], {}).get("status") not in ("canceled", "ignore")

    live = [s for s in streams if active(s)]
    fees = [t for t in txns if t["category"] == "Fees & Interest" and t["amount_cents"] < 0]
    fee_by_type: dict[str, dict] = defaultdict(lambda: {"total_cents": 0, "count": 0, "accounts": set()})
    for t in fees:
        f = fee_by_type[t["merchant"]]
        f["total_cents"] += -t["amount_cents"]
        f["count"] += 1
        f["accounts"].add(t["account_id"])
    fee_list = sorted(({"name": k, "total_cents": v["total_cents"], "count": v["count"], "accounts": sorted(v["accounts"])}
                       for k, v in fee_by_type.items()), key=lambda f: -f["total_cents"])

    overlap = []
    for cat in ("Streaming & Media", "AI Tools"):
        group = [s for s in live if s["category"] == cat]
        if len(group) >= 2:
            overlap.append({"category": cat, "count": len(group), "per_month_cents": sum(s["per_month_cents"] for s in group),
                            "names": [s["name"] for s in sorted(group, key=lambda s: -s["per_month_cents"])]})

    # the same amount from the same merchant twice on one day
    seen: dict[tuple, list[dict]] = defaultdict(list)
    for t in txns:
        if t["kind"] == "spend" and t["amount_cents"] < -500 and t["category"] not in ("Dining", "Groceries", "Gas & Auto", "Rideshare & Transit"):
            seen[(t["merchant_key"], t["date"], t["amount_cents"])].append(t)
    doubles = [{"name": v[0]["merchant"], "merchant_key": k[0], "date": k[1], "amount_cents": -k[2], "times": len(v),
                "accounts": sorted({t["account_id"] for t in v})} for k, v in seen.items() if len(v) > 1]

    small = [s for s in live if s["group"] == "Subscriptions" and s["per_month_cents"] < 1500]
    return {
        "fees": fee_list,
        "fees_total_cents": sum(f["total_cents"] for f in fee_list),
        "price_increases": [s["key"] for s in live if s["price_change"] and s["price_change"]["to_cents"] > s["price_change"]["from_cents"]],
        "two_accounts": [s["key"] for s in live if s["on_two_accounts"]],
        "overlap": overlap,
        "double_charges": sorted(doubles, key=lambda d: d["date"], reverse=True),
        "small": {"keys": [s["key"] for s in small], "per_year_cents": sum(s["per_year_cents"] for s in small)},
        "possible": [s["key"] for s in streams if s["possible"]],
        "stopped": [s["key"] for s in streams if s["stopped"]],
    }
