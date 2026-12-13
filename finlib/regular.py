"""Which regular charges are subscriptions, which are bills, and which still count: one rule, for every door.

The dashboard's Subscriptions tab, the look (`fin.py look`, the phone page), `fin.py recurring`, the budget, the
to-do list and the Money Check connector's answers all ask here, so the same accounts give the same count wherever
someone looks. finlib/recurring.py finds the charges that repeat; this file only sorts them.

A choice the person made (finlib/report.py, STATUSES) changes what counts:
  keep, cancel, review   still being paid, so it counts
  canceled               done: listed apart, in no total
  ignore                 "this isn't a recurring charge": listed apart, in no total
"""
from __future__ import annotations

import re

# Shopping that happens to land on a schedule is a habit, not something you signed up for.
HABITS = {"Dining", "Groceries", "Gas & Auto", "Rideshare & Transit"}
SMALLEST_RISE = 0.03    # a price that moved less than this (tax, a charge in another currency) is not called out
# A payee this program does not know that takes the same amount on a schedule is most often a subscription.
# These are not: a person, a move at the bank, or a payment big enough to be rent, a loan or insurance.
LIKELY_MOST = 10000     # cents for one charge
PERSON = re.compile(r"(zelle|venmo|cash app|cashapp|apple cash)\b", re.I)
BANK_MOVE = re.compile(r"(paypal|withdrawal|transfer|check|atm|wire|deposit|payment|bill ?pay)\b", re.I)
FEW_VISITS = 5          # fewer charges than this, of changing amounts, at a shop it has no category for: shopping
OFF = ("canceled", "ignore")        # the choices that take a charge out of every count
PARTS = ("subscriptions", "bills", "other_regular", "everyday", "possible", "stopped", "canceled", "ignored")


def live(stopped: bool, possible: bool, status: str | None) -> bool:
    """Still being charged, seen often enough to be sure, and not set aside by the person."""
    return not stopped and not possible and status not in OFF


def is_live(stream: dict) -> bool:
    return live(stream["stopped"], stream["possible"], stream.get("status"))


def fixed(s: dict) -> bool:
    """The same amount each time, give or take what tax or another currency moves it, allowing for one change of price."""
    levels, lowest = 0, 0
    for amount in sorted({c["amount_cents"] for c in s["charges"]}):
        if not levels or amount - lowest > max(5, SMALLEST_RISE * lowest):
            levels, lowest = levels + 1, amount
    return not s["variable"] and levels <= 2


def likely_subscription(s: dict) -> bool:
    """Not a payee this program knows, but it takes the same modest amount on a schedule and is not a person or the bank."""
    return (s["group"] not in ("Bills", "Subscriptions") and s["category"] not in ("Taxes & Government", "Cash & ATM")
            and s["category"] not in HABITS and fixed(s) and s["typical_cents"] <= LIKELY_MOST
            and not PERSON.match(s["name"]) and not BANK_MOVE.match(s["name"]))


def group(streams: list[dict], ruled: set[str] | frozenset = frozenset()) -> dict:
    """Sort the recurring charges recurring.detect found. Each stream is in exactly one list, or in none.

    ruled: payees the person's own rules file names. What the person said a payee is stands: the guess that an
    unknown payee is a subscription is only for payees nobody has named.

    Marks every stream with "fixed" and "unnamed" (a subscription not known by name), and returns
      subscriptions   known by name first, then the unnamed, each by what it costs a year
      bills           rent, utilities, phone, insurance, loans
      other_regular   regular, but neither: a person, a move at the bank, an amount that changes
      everyday        regular only because of habit: a restaurant, groceries, gas, a shop visited now and then
      possible        seen once or twice
      stopped         no charge lately
      canceled        the person cancelled it, and it has not stopped showing up yet
      ignored         the person said it is not a recurring charge
      totals          {each list above: {"count", "per_month_cents", "per_year_cents"}}"""
    for s in streams:
        s["fixed"] = fixed(s)
        s["unnamed"] = likely_subscription(s) and s["merchant_key"] not in ruled

    def signed_up(s: dict) -> bool:
        # A few visits for changing amounts to a shop this program has no category for is shopping.
        return s["category"] not in HABITS and (
            s["group"] in ("Bills", "Subscriptions") or s["fixed"] or s["count"] >= FEW_VISITS
            or s["merchant_key"] in ruled or bool(PERSON.match(s["name"])))

    by_cost = lambda s: -s["per_year_cents"]    # noqa: E731
    kept = [s for s in streams if signed_up(s) and s.get("status") != "ignore"]
    paying = [s for s in kept if is_live(s)]
    out = {
        "subscriptions": (sorted((s for s in paying if s["group"] == "Subscriptions"), key=by_cost)
                          + sorted((s for s in paying if s["unnamed"]), key=by_cost)),
        "bills": sorted((s for s in paying if s["group"] == "Bills"), key=by_cost),
        "other_regular": sorted((s for s in paying if s["group"] not in ("Bills", "Subscriptions") and not s["unnamed"]),
                                key=by_cost),
        "everyday": sorted((s for s in streams if not signed_up(s) and is_live(s)), key=by_cost),
        "possible": sorted((s for s in kept if s["possible"] and s.get("status") != "canceled"),
                           key=lambda s: -s["typical_cents"]),
        "stopped": sorted((s for s in kept if s["stopped"]), key=lambda s: s["last_date"], reverse=True),
        "canceled": sorted((s for s in kept if s.get("status") == "canceled" and not s["stopped"] and not s["possible"]),
                           key=by_cost),
        "ignored": sorted((s for s in streams if s.get("status") == "ignore"), key=by_cost),
    }
    out["totals"] = {part: totals(out[part]) for part in PARTS}
    return out


def totals(rows: list[dict]) -> dict:
    month = sum(s["per_month_cents"] for s in rows)
    return {"count": len(rows), "per_month_cents": month, "per_year_cents": month * 12}


def keys(grouped: dict) -> dict:
    """group()'s answer with each stream written as its key, for report.build's data: the streams themselves are
    already in it once, under "recurring"."""
    return {**{part: [s["key"] for s in grouped[part]] for part in PARTS}, "totals": grouped["totals"]}
