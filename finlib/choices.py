"""A person's choices, written in one place.

Keep or cancel a subscription, a to-do done or put off, a category fix, a budget limit, a card's details and an
account's nickname mean the same wherever they are made: on the dashboard (finlib/server.py), in a file brought in
from Money Check (finlib/settings_import.py) and inside one of Money Check's reads (finlib/connector_settings.py).
All three write through here, so the rules are the same: a note on a subscription stays when the choice changes,
card details are checked one way, and nothing else writes these tables and files.

    recurring_status   keep / cancel / canceled / ignore / review, by a subscription's key
    action_status      a to-do done or put off, by its id
    merchant_rules     the category a payee counts as
    config/budget.json monthly limits
    config/cards.json  due date, minimum, limit, interest, autopay, the account that pays
    config/accounts.json  a nickname"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from . import budget, db

CARD_FIELDS = ("due_date", "minimum", "credit_limit", "apr", "autopay", "pay_from")
AUTOPAY_WORDS = ("none", "minimum", "full balance")
TODO_STATUSES = ("done", "later")


class Refused(ValueError):
    """A choice that cannot be used as it was given. Its words say why, fit to pass on."""


# ---------- the database

def set_subscription(conn, key: str, status: str, note: str | None = None, when: str | None = None) -> None:
    """Keep, cancel and the rest for one subscription. A note already there stays unless a new one is given."""
    conn.execute(
        "INSERT INTO recurring_status(stream_key, status, note, updated_at) VALUES(?, ?, ?, ?) "
        "ON CONFLICT(stream_key) DO UPDATE SET status = excluded.status, "
        "note = COALESCE(excluded.note, recurring_status.note), updated_at = excluded.updated_at",
        (key, status, note, when or db.now_iso()))


def transfer_info(frm: str, to: str, amount_cents: int, day: str | None) -> dict:
    """What a to-do marked done keeps about the money it moved between two of the person's accounts."""
    return {"type": "transfer", "from": frm, "to": to, "amount_cents": int(amount_cents), "date": day}


def set_todo(conn, ident: str, status: str, *, title: str = "", until: str | None = None, transfer: dict | None = None,
             today: date | None = None) -> None:
    """A to-do done, put off (until a day, tomorrow when none is given), or with "undo" back on the list.
    transfer: transfer_info(), for a to-do that moved money."""
    if status == "undo":
        conn.execute("DELETE FROM action_status WHERE id = ?", (ident,))
        return
    if status not in TODO_STATUSES:
        raise Refused("A to-do's choice is done, later or undo.")
    if status == "later" and not until:
        until = ((today or date.today()) + timedelta(days=1)).isoformat()
    info = {"title": str(title or "")[:200], **(transfer or {})}
    conn.execute(
        "INSERT INTO action_status(id, status, until, data, updated_at) VALUES(?, ?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET status = excluded.status, until = excluded.until, "
        "data = excluded.data, updated_at = excluded.updated_at",
        (ident, status, until if status == "later" else None, json.dumps(info), db.now_iso()))


def set_category(conn, merchant_key: str, category: str) -> None:
    """The category a payee counts as from now on. The caller runs importer.recategorize once all are set."""
    conn.execute(
        "INSERT INTO merchant_rules(merchant_key, category, updated_at) VALUES(?, ?, ?) "
        "ON CONFLICT(merchant_key) DO UPDATE SET category = excluded.category, updated_at = excluded.updated_at",
        (merchant_key, category, db.now_iso()))


# ---------- the config files

def set_budget(config_dir: Path, limits: dict) -> dict[str, float]:
    """{category: dollars a month, or None to stop tracking it} into config/budget.json. Raises ValueError for a
    category that has no limit to set or an amount out of range, and then changes nothing."""
    return budget.save_limits(Path(config_dir), limits, set(budget.flexible_categories()))


def set_nickname(config_dir: Path, ident: str, nickname: str) -> bool:
    """What the person calls one of their accounts. True when it changed."""
    from . import simplefin
    path = Path(config_dir) / "accounts.json"
    accounts = simplefin.my_accounts(config_dir)
    row = next((a for a in accounts if a.get("id") == ident), None)
    if row is None or row.get("nickname") == nickname:
        return False
    row["nickname"] = nickname
    simplefin._write_json(path, {"accounts": accounts})
    return True


def set_card(config_dir: Path, ident: str, name: str, terms: dict) -> None:
    """A card's details (card_terms) into config/cards.json. What it owes is the sync's to fill in and is left as it
    is; "full balance" autopay pays what it owes now."""
    from . import simplefin
    path = Path(config_dir) / "cards.json"
    cards = simplefin._read_json(path, {}) or {}
    entries = cards.setdefault("cards", [])
    entry = next((c for c in entries if c.get("account_id") == ident), None)
    if entry is None:
        entry = {"account_id": ident, "name": name}
        entries.append(entry)
    terms = dict(terms)
    entry.pop("terms_unknown", None)
    entry.pop("autopay_unknown", None)
    if terms.pop("autopay_full", False):
        terms["autopay_amount"] = round(max(float(entry.get("balance") or 0), 0), 2) or None
    entry.update(terms)
    simplefin._write_json(path, cards)


# ---------- card details, checked

def plain_name(name) -> str:
    """No case, no extra spaces, and no "�" from a name written before those were taken out."""
    return " ".join(str(name).replace("�", "").lower().split())


def named(names: dict[str, str], asked: dict, what: str, also: dict[str, str] | None = None) -> dict[str, object]:
    """{an account's id: what was asked for it}, from {an account's name: what was asked}. also: {a name an account
    had before its nickname: its id}, which still finds it. Refused for a name no account has: leaving the wrong
    account in is worse than answering nothing."""
    by_name: dict[str, list[str]] = {}
    for ident, name in names.items():
        by_name.setdefault(plain_name(name), []).append(ident)
    for name, ident in (also or {}).items():
        if ident in names:
            by_name.setdefault(plain_name(name), []).append(ident)
    out = {}
    for name, value in asked.items():
        found = by_name.get(plain_name(name))
        if not found:
            raise Refused(f"No account is called \"{str(name)[:80]}\", so nothing was read. To {what}, use a name "
                          "exactly as it is written here: " + "; ".join(sorted(names.values())) + ".")
        for ident in found:
            out[ident] = value
    return out


def when(value, what: str) -> date:
    """A day written YYYY-MM-DD, or Refused."""
    try:
        if isinstance(value, str) and len(value.strip()) == 10:
            return date.fromisoformat(value.strip())
    except ValueError:
        pass
    raise Refused(f"{what} must be a day written YYYY-MM-DD, such as 2026-12-18.")


def amount(value, what: str, most: float) -> float:
    """A number from 0 to most, or Refused."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= most:
        raise Refused(f"{what} must be a number from 0 to {most:,.0f}.")
    return round(float(value), 2)


def card_terms(credit: dict[str, str], bank: dict[str, str], given, also: dict[str, str] | None = None) -> dict[str, dict]:
    """{account id: the cards.json fields for it} from what the person said about each card, by its name:
    {card name: {due_date, minimum, credit_limit, apr, autopay, pay_from}}. credit, bank: the cards' and bank
    accounts' names by their ids. Refused for anything that cannot be used as it was given, so that a mistyped date
    never quietly leaves a card out."""
    if given is None:
        return {}
    if not isinstance(given, dict) or len(given) > 50:
        raise Refused("cards must give each card's details by its name: {card name: {due_date, minimum, credit_limit, "
                      "apr, autopay, pay_from}}.")
    out = {}
    for ident, said in named(credit, given, "give a card's details", also).items():
        name = credit[ident]
        if not isinstance(said, dict) or not said or set(said) - set(CARD_FIELDS):
            raise Refused(f"The details for {name} can be: " + ", ".join(CARD_FIELDS) + ".")
        terms: dict = {"terms_unknown": False}
        if "due_date" in said:
            terms["due_date"] = when(said["due_date"], f"{name}'s due_date").isoformat()
        for key, field, most in (("minimum", "minimum_due", 1e6), ("credit_limit", "credit_line", 1e7), ("apr", "purchase_apr", 100)):
            if key in said:
                terms[field] = amount(said[key], f"{name}'s {key}", most)
        auto = said.get("autopay")
        word = auto.strip().lower() if isinstance(auto, str) else None
        if auto is None:
            terms["autopay_unknown"] = True           # not "no autopay": nobody said
        elif word == "none":
            terms["autopay_amount"] = None
        elif word == "minimum":
            if "minimum_due" not in terms:
                raise Refused(f"Autopay pays the minimum on {name}: give its minimum too.")
            terms["autopay_amount"] = terms["minimum_due"]
        elif word == "full balance":
            terms["autopay_full"] = True              # what it owes, once that is known (set_card, or the connector's sync)
        elif isinstance(auto, str):
            raise Refused(f"{name}'s autopay must be an amount in dollars, or one of: " + ", ".join(AUTOPAY_WORDS) + ".")
        else:
            terms["autopay_amount"] = amount(auto, f"{name}'s autopay", 1e6) or None
        pays = terms.get("autopay_amount") or terms.get("autopay_full") or terms.get("minimum_due")
        if pays and "due_date" not in terms:
            raise Refused(f"Give {name}'s due_date too: its payment is put on the calendar on that day.")
        if terms.get("autopay_amount") or terms.get("autopay_full"):
            terms["autopay_date"] = terms["due_date"]
        if "pay_from" in said:
            if not isinstance(said["pay_from"], str):
                raise Refused(f"{name}'s pay_from must be a bank account's name.")
            terms["pay_from"] = next(iter(named(bank, {said["pay_from"]: True}, f"pay {name} from", also)))
        elif pays and len(bank) == 1:
            terms["pay_from"] = next(iter(bank))
        elif pays:
            raise Refused(f"Say which bank account pays {name} (pay_from), by its name: " + "; ".join(sorted(bank.values())) + ".")
        out[ident] = terms
    return out
