"""A payment to a credit card from a bank account, told apart from spending when the bank's wording does not say so.

finlib/categorize.py knows a card payment by the card's bank ("CAPITAL ONE MOBILE PMT"). A payment to a card at a
bank it has no name for looks like spending on the bank account's side. When the card's own account shows the same
amount arriving within a few days, it is that card's payment.

report.build runs this on the transactions it has just read, so every door counts such a payment the same way:
as a move between the person's own accounts, never as spending. Nothing is written to the database."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date

from .regular import PERSON

PAYMENT_DAYS = 5        # a payment leaves the bank and reaches the card within this many days
PAYMENT_WORDS = re.compile(r"\b(PAYMENT|PYMT|PMT|PAY|AUTOPAY|E-?PAY|BILL ?PAY|CARD|VISA|MASTERCARD)\b", re.I)


def pair(txns: list[dict], kinds: dict[str, str]) -> list[dict]:
    """Mark the rows of txns that are such payments as card payments, in place, and return what was matched:
    [{"name", "account", "card", "count", "cents"}].

    txns: transactions as report.build reads them. kinds: {account id: bank | credit | brokerage}."""
    rows = sorted(txns, key=lambda r: (r["date"], r["id"]))
    bank_out = [r for r in rows if kinds.get(r["account_id"]) == "bank" and r["amount_cents"] < 0]
    known = [r for r in bank_out if r["category"] == "Card Payment"]
    unknown = [r for r in bank_out if r["kind"] == "spend" and r["category"] == "Other" and not PERSON.match(r["merchant"] or "")]
    received = [r for r in rows if kinds.get(r["account_id"]) == "credit" and r["amount_cents"] > 0 and r["category"] == "Card Payment"]
    if not unknown or not received:
        return []
    used: set[int] = set()

    def partner(pool: list[dict], payment: dict) -> dict | None:
        day = date.fromisoformat(payment["date"])
        near = [(abs((date.fromisoformat(r["date"]) - day).days), r["id"], r) for r in pool
                if r["id"] not in used and r["amount_cents"] == -payment["amount_cents"]]
        near = [n for n in near if n[0] <= PAYMENT_DAYS]
        if not near:
            return None
        used.add(min(near)[1])
        return min(near)[2]

    unpaired = [r for r in received if not partner(known, r)]    # a payment the program knew by name takes its own partner first
    pairs: dict[str, list[tuple[dict, str]]] = defaultdict(list)
    for payment in unpaired:
        row = partner(unknown, payment)
        if row:
            pairs[row["merchant_key"]].append((row, payment["account_id"]))
    found = []
    for key, hits in pairs.items():
        if len(hits) == 1 and not PAYMENT_WORDS.search(hits[0][0]["description"] or ""):
            continue    # one match by amount alone could be chance
        chosen = {row["id"]: row for row, _ in hits}
        if len(hits) >= 2:
            # the same payee paid this card twice: its other payments are card payments too, in months the card's history does not cover
            chosen.update({r["id"]: r for r in unknown if r["merchant_key"] == key})
        found.append({"name": hits[0][0]["merchant"], "account": hits[0][0]["account_id"], "card": hits[0][1],
                      "count": len(chosen), "cents": -sum(r["amount_cents"] for r in chosen.values())})
        for row in chosen.values():
            row.update({"merchant": "Card payment", "merchant_key": "card-payment", "category": "Card Payment", "kind": "transfer"})
    return found
