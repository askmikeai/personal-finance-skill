"""What Money Check answers besides the money check itself (finlib/connector.py): the payments a search finds
(find_payments), what one more payment would do to the forecast (try_a_payment), and the forecast in a few lines for
the money check's own answer.

All of it works from report.build's data for one read, after the connector has taken out what it never passes on
(connector._private): the bank's own wording of each transaction, account numbers and, unless the person asked for
them, the names of people paid or paying through Zelle, Venmo, Cash App or Apple Cash. So nothing here can say more
than the chat's screens already show."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta

MAX_ROWS = 200          # payments listed one by one; the totals always cover every one found
TOP = 15                # payees listed in the totals, the largest first
MAX_WARNINGS = 6        # the forecast's own limits, passed on as they are, at most this many
TYPES = {"spending": "spend", "income": "income", "transfers": "transfer", "investing": "investing"}
DIRECTIONS = ("out", "in", "both")
ALL = "all"             # the projection's view of every bank account together (finlib/forecast.py)


def dollars(cents: int, sign: bool = False) -> str:
    """$1,234.50; −$1,234.50 for less than nothing; with sign, +$1,234.50 for more than nothing as well."""
    text = f"${abs(cents) / 100:,.2f}"
    if cents < 0:
        return "−" + text
    return ("+" + text) if sign and cents > 0 else text


def day(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%b} {d.day}, {d.year}"


def weekday(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%a}, {d:%b} {d.day}, {d.year}"


def _plain(text: str) -> str:
    """Lowercase letters, digits and single spaces: "Trader Joe's" and "trader joes" are the same search."""
    return " ".join(re.sub(r"[^a-z0-9 ]+", "", str(text).lower().replace("&", " and ").replace("-", " ")).split())


# ------------------------------------------------------------------ find_payments

def search(transactions: list[dict], *, words: str = "", category: str = "", accounts: set[str] | None = None,
           start: date | None = None, end: date | None = None, least: int | None = None, most: int | None = None,
           types: set[str] | None = None, direction: str = "both") -> list[dict]:
    """The transactions that pass every filter given, newest first.

    words: each word is in the payee's name or the category, case and punctuation ignored. category: the category's
    name, case ignored. accounts: account ids. start, end: dates, both counted. least, most: cents, the amount without
    its sign. types: the report's kinds (spend, income, transfer, investing). direction: out, in or both."""
    wanted = _plain(words).split()
    cat = _plain(category)
    out = []
    for t in transactions:
        cents = t["amount_cents"]
        if (direction == "out" and cents >= 0) or (direction == "in" and cents <= 0):
            continue
        if types and t.get("kind") not in types:
            continue
        if accounts is not None and t["account_id"] not in accounts:
            continue
        if (start and t["date"] < start.isoformat()) or (end and t["date"] > end.isoformat()):
            continue
        if (least is not None and abs(cents) < least) or (most is not None and abs(cents) > most):
            continue
        if cat and _plain(t.get("category") or "") != cat:
            continue
        if wanted:
            hay = _plain(f"{t.get('merchant') or ''} {t.get('category') or ''}")
            if not all(word in hay for word in wanted):
                continue
        out.append(t)
    out.sort(key=lambda t: (t["date"], t.get("id") or 0), reverse=True)
    return out


def _tally(found: list[dict], key) -> dict:
    groups: dict = defaultdict(lambda: [0, 0, 0])          # how many, cents out, cents in
    for t in found:
        row = groups[key(t)]
        row[0] += 1
        if t["amount_cents"] < 0:
            row[1] -= t["amount_cents"]
        else:
            row[2] += t["amount_cents"]
    return groups


def _tally_line(name: str, row: list[int]) -> str:
    count, out, came = row
    parts = [f"{count} payment{'s' * (count != 1)}"]
    if out:
        parts.append(f"{dollars(out)} out")
    if came:
        parts.append(f"{dollars(came)} in")
    return f"- {name}: " + ", ".join(parts)


def payments_text(found: list[dict], *, read: int, span: dict | None, asked: list[str], names: dict[str, str],
                  categories: list[str], limit: int = MAX_ROWS) -> str:
    """find_payments' answer: what was searched for, the totals of everything found, then each payment.

    read: how many transactions the read has. span: its first and last dates. names: each account's name by its id."""
    lines = []
    reach = f", {day(span['from'])} to {day(span['to'])}" if span and span.get("from") else ""
    lines.append(f"PAYMENTS FOUND: {len(found):,} of the {read:,} transactions in this read{reach}. "
                 "SimpleFIN sends about the last 86 days; nothing older is in it.")
    if asked:
        lines.append("Searched for: " + "; ".join(asked) + ".")
    lines.append("Payees are named as Money Check's screens name them, not in the bank's own wording, and amounts "
                 "are in US dollars: − is money out, + is money in.")
    if not found:
        lines += ["", "Nothing matches. Categories in this read: " + ", ".join(categories) + "."]
        return "\n".join(lines) + "\n"
    out = sum(-t["amount_cents"] for t in found if t["amount_cents"] < 0)
    came = sum(t["amount_cents"] for t in found if t["amount_cents"] > 0)
    lines.append(f"Money out {dollars(out)}, money in {dollars(came)}, together {dollars(came - out, sign=True)}.")
    payees = _tally(found, lambda t: t.get("merchant") or "Unnamed")
    ranked = sorted(payees.items(), key=lambda kv: (-(kv[1][1] + kv[1][2]), kv[0]))
    lines += ["", "== BY PAYEE ==" + (f" (the {TOP} largest of {len(ranked)})" if len(ranked) > TOP else "")]
    lines += [_tally_line(name, row) for name, row in ranked[:TOP]]
    kinds = _tally(found, lambda t: t.get("category") or "Other")
    lines += ["", "== BY CATEGORY =="]
    lines += [_tally_line(name, row) for name, row in sorted(kinds.items(), key=lambda kv: (-(kv[1][1] + kv[1][2]), kv[0]))]
    months = _tally(found, lambda t: t["date"][:7])
    lines += ["", "== BY MONTH =="]
    lines += [_tally_line(f"{date.fromisoformat(m + '-01'):%b %Y}", row) for m, row in sorted(months.items())]
    lines += ["", "== EACH PAYMENT == (newest first)"]
    for t in found[:limit]:
        lines.append(f"- {day(t['date'])} · {t.get('merchant') or 'Unnamed'} · {dollars(t['amount_cents'], sign=True)} · "
                     f"{names.get(t['account_id'], 'An account')} · {t.get('category') or 'Other'}")
    if len(found) > limit:
        lines.append(f"(These are the newest {limit} of {len(found):,}. The totals above count all of them. "
                     "A narrower search lists the rest.)")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ the forecast

def since_lines(transactions: list[dict], last_check: str, names: dict[str, str]) -> list[str]:
    """The NEW SINCE YOUR LAST CHECK section: what is dated after the day of the last check, with the biggest few."""
    after = [t for t in transactions if t["date"] > last_check]
    lines = [f"== NEW SINCE YOUR LAST CHECK ON {day(last_check).upper()} =="]
    if not after:
        return lines + ["- Nothing dated after it."]
    out = sum(-t["amount_cents"] for t in after if t["amount_cents"] < 0)
    came = sum(t["amount_cents"] for t in after if t["amount_cents"] > 0)
    lines.append(f"- {len(after)} transaction{'' if len(after) == 1 else 's'} dated after it: {dollars(out)} out, "
                 f"{dollars(came)} in. The biggest:")
    for t in sorted(after, key=lambda t: (-abs(t["amount_cents"]), t["date"]))[:5]:
        lines.append(f"- {day(t['date'])} · {t.get('merchant') or 'Unnamed'} · {dollars(t['amount_cents'], sign=True)} · "
                     f"{names.get(t['account_id'], 'An account')}")
    return lines


def _facts(view: dict) -> dict | None:
    """The lowest balance a projection view expects, and the first day below $0, both as expected and as when
    spending runs heavy (the projection's cautious line)."""
    days = view.get("days") or []
    if not days:
        return None
    low = min(days, key=lambda d: d["expected_cents"])
    heavy = min(days, key=lambda d: d["low_cents"])
    return {"low": low["expected_cents"], "low_on": low["date"], "heavy": heavy["low_cents"], "heavy_on": heavy["date"],
            "below": next((d["date"] for d in days if d["expected_cents"] < 0), None),
            "below_heavy": next((d["date"] for d in days if d["low_cents"] < 0), None),
            "to": days[-1]["date"]}


def _below(f: dict) -> str:
    if f["below"]:
        return weekday(f["below"]) + (f" ({weekday(f['below_heavy'])} if spending runs heavy)"
                                      if f["below_heavy"] and f["below_heavy"] != f["below"] else "")
    if f["below_heavy"]:
        return f"none expected, but {weekday(f['below_heavy'])} if spending runs heavy"
    return "none"


def views(health: dict) -> tuple[list[str], dict]:
    """The bank accounts the projection has, in its order, and its views by account id (ALL among them)."""
    projection = health.get("projection") or {}
    if not projection.get("available"):
        return [], {}
    views = projection.get("views") or {}
    return [a for a in projection.get("order") or [] if a != ALL and a in views], views


def _period(spend: dict | None, iso: str) -> dict | None:
    """The pay period a day falls in (budget.pay_periods): from its first day up to, not counting, its last."""
    for p in (spend or {}).get("periods") or []:
        if p["from"] <= iso < p["until"]:
            return p
    return None


def _payday(spend: dict | None) -> str:
    nxt = (spend or {}).get("next_payday")
    return f"payday on {weekday(nxt)}" if nxt else "the end of this period"


def forecast_lines(health: dict | None, names: dict[str, str], today: date) -> list[str]:
    """The money check's FORECAST section: what the screens' Today tab and Calendar show, in words, so that Claude
    can answer "how much can I spend" and "will I run short" from the text. Empty when there is no forecast."""
    if not health:
        return []
    order, seen = views(health)
    out = []
    spend = health.get("spend") or {}
    now = (spend.get("periods") or [None])[0]
    if now:
        out.append(f"- Available to spend until {_payday(spend)}: {dollars(now['available_cents'])}. That is what the bank "
                   "accounts hold after the bills, card payments and reserves due before then, and before any everyday "
                   "spending" + (f" (usually about {dollars(spend['usual_per_day_cents'])} a day)."
                                 if spend.get("usual_per_day_cents") else "."))
    pay = (health.get("income") or {}).get("pay") or {}
    coming = [d for d in pay.get("next_dates") or [] if d >= today.isoformat()]
    if coming and pay.get("typical_cents"):
        out.append(f"- Next paycheck (estimated from past ones): {dollars(pay['typical_cents'])} on {weekday(coming[0])}"
                   + (f" into {names[pay['account_id']]}" if pay.get("account_id") in names else "") + ".")
    for ident in order + ([ALL] if len(order) > 1 else []):
        f = _facts(seen[ident])
        if not f:
            continue
        who = "All bank accounts together" if ident == ALL else names.get(ident, "A bank account")
        out.append(f"- {who}, to {day(f['to'])}: lowest expected balance {dollars(f['low'])} on {weekday(f['low_on'])}"
                   f" ({dollars(f['heavy'])} if spending runs heavy); first day below $0: {_below(f)}.")
    if not out:
        return []
    out.append("- The forecast adds the bills, subscriptions and paychecks expected to everyday spending guessed from "
               "the history above. Card payments are in it only for cards whose autopay or minimum was given (cards). "
               "try_a_payment shows what one more payment would change.")
    limits = list(dict.fromkeys([*(health.get("warnings") or []), *((health.get("projection") or {}).get("warnings") or [])]))
    out += [f"- LIMIT: {w}" for w in limits[:MAX_WARNINGS]]
    if len(limits) > MAX_WARNINGS:
        out.append(f"- LIMIT: {len(limits) - MAX_WARNINGS} more like these.")
    return out


# ------------------------------------------------------------------ try_a_payment

def monthly(first: date, until: date) -> list[date]:
    """first, and the same day of each later month up to until; a day a month doesn't have becomes its last day."""
    out, n = [], 0
    while True:
        year, month = divmod(first.month - 1 + n, 12)
        year, month = first.year + year, month + 1
        last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)).day
        d = date(year, month, min(first.day, last))
        if d > until:
            return out
        out.append(d)
        n += 1


def _change(before: int, after: int) -> str:
    return f"{dollars(before)} now, {dollars(after)} with it"


def what_if_text(before: dict, after: dict, *, account: str, names: dict[str, str], amount_cents: int,
                 days: list[date], label: str = "") -> str:
    """try_a_payment's answer: the same forecast twice, without and with the payment, side by side.

    before, after: report.build's money health, without and with the payment. account: the bank account's id it comes
    out of. days: every day it comes out (more than one when it repeats monthly)."""
    order, views_before = views(before)
    _order, views_after = views(after)
    name = names.get(account, "the bank account")
    when = weekday(days[0].isoformat()) + (", then the same day each month" if len(days) > 1 else "")
    lines = [f"WHAT IF: {dollars(amount_cents)} goes out of {name} on {when}"
             + (f" ({label})" if label else "") + "."]
    fb = _facts(views_before.get(account) or {})
    fa = _facts(views_after.get(account) or {})
    if not (fb and fa):
        return lines[0] + "\nThere is no forecast for that account, so there is nothing to compare.\n"
    if fa["below"] and not fb["below"]:
        short = f"With it, {name} is expected to go below $0 on {weekday(fa['below'])}; without it, it isn't."
    elif fa["below"]:
        short = (f"{name} is already expected to go below $0 on {weekday(fb['below'])} without it"
                 + (f"; with it, from {weekday(fa['below'])}." if fa["below"] != fb["below"] else ", and with it too."))
    elif fa["below_heavy"] and not fb["below_heavy"]:
        short = (f"With it, {name} stays above $0 as expected, but goes below $0 on {weekday(fa['below_heavy'])} "
                 "if spending runs heavy.")
    else:
        short = f"With it, {name} is expected to stay above $0 through {weekday(fa['to'])}."
    lines += [f"In short: {short}",
              "This is the same forecast as the screens: the bills, subscriptions and paychecks expected, plus everyday "
              "spending guessed from about 86 days of history. It is a guess, not a promise.", ""]
    spend_b, spend_a = before.get("spend") or {}, after.get("spend") or {}
    now_b, now_a = (spend_b.get("periods") or [None])[0], (spend_a.get("periods") or [None])[0]
    if now_b and now_a:
        lines.append(f"AVAILABLE TO SPEND until {_payday(spend_b)}, before everyday spending: "
                     f"{_change(now_b['available_cents'], now_a['available_cents'])}.")
        later = _period(spend_b, days[0].isoformat())
        if later and later["from"] != now_b["from"]:
            after_p = _period(spend_a, days[0].isoformat()) or later
            lines.append(f"In the pay period it falls in ({day(later['from'])} to {day(later['last_day'])}): "
                         f"{_change(later['available_cents'], after_p['available_cents'])}.")
        lines.append("")
    for ident in [account] + ([ALL] if len(order) > 1 else []):
        b, a = _facts(views_before.get(ident) or {}), _facts(views_after.get(ident) or {})
        if not (b and a):
            continue
        lines += [f"{'ALL BANK ACCOUNTS TOGETHER' if ident == ALL else name.upper()}, to {day(a['to'])}:",
                  f"- Lowest expected balance: {dollars(b['low'])} on {weekday(b['low_on'])} now; "
                  f"{dollars(a['low'])} on {weekday(a['low_on'])} with it.",
                  f"- If spending runs heavy: {dollars(b['heavy'])} on {weekday(b['heavy_on'])} now; "
                  f"{dollars(a['heavy'])} on {weekday(a['heavy_on'])} with it.",
                  f"- First day below $0: {_below(b)} now; {_below(a)} with it."]
    return "\n".join(lines) + "\n"
