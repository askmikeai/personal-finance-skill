"""Accounts for the phone page, made from what SimpleFIN lists.

On a computer a person writes config/accounts.json, and a matching screen says which SimpleFIN account is which of
theirs. The phone page has no such file to start from. Here each account SimpleFIN lists becomes one of the
person's accounts, of the kind they confirm on the screen, or is left out.

An account's kind is settled once it is being read. Its transactions are filed by that kind, so changing it later
means starting over ("Erase everything" on the phone page, then connecting again). An account that was left out
has no kind yet, so it can still be added later.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import simplefin

KINDS = ("bank", "credit", "brokerage")
SKIP = "skip"
ID = re.compile(r"sf-([0-9]{1,6})")
# Names that settle it before any other word does: a "401(k) Savings and Investment Plan" is not a savings account.
RETIREMENT_OR_STOCK = re.compile(r"(?<![a-z0-9])(?:401|403|457)\s?\(?[kb]\b"
                                 r"|\b(?:ira|roth|espp|rsu|restricted stock|stock plan|retirement|pension)\b")
MORE_WORDS = {"bank": (), "brokerage": ("investment",), "credit": ()}


def _kind_in(text: str) -> str | None:
    if RETIREMENT_OR_STOCK.search(text):
        return "brokerage"
    for kind in ("bank", "brokerage", "credit"):      # "Platinum Checking" is a bank account, so the bank's words go first
        if any(word in text for word in simplefin._TYPE_WORDS[kind] + MORE_WORDS[kind]):
            return kind
    return None


def guess_type(account: dict) -> str:
    """A first guess at what kind of account this is. The person confirms it before anything is read.

    The account's own name decides. Where it says nothing, as when a card is named after the person who holds it,
    the name of the bank or card it comes from is asked next ("Apple Card", "Example Investments")."""
    for text in (account.get("name"), account.get("org")):
        kind = _kind_in(str(text or "").lower())
        if kind:
            return kind
    return "bank"


def label(org: str, name: str) -> str:
    """What the account is called on the screens: the bank's name in front, unless the account's name already says it."""
    org, name = (org or "").strip(), (name or "").strip() or "Account"
    return name if not org or org.lower() in name.lower() else f"{org} {name}"


def propose(listed: list[dict], mine: list[dict]) -> list[dict]:
    """One row per account SimpleFIN lists, for the screen.

    listed: simplefin.status()["accounts"]. mine: the accounts already made here (simplefin.my_accounts).
    A row is "settled" when it is being read: "kind" is then what the person said it is, and stays that.
    A row is "left_out" when the person said earlier not to read it; they can still change their mind.
    An account that is new here gets a guess for them to confirm. Only US dollar accounts can be read."""
    types = {a["id"]: a["type"] for a in mine}
    rows = []
    for a in listed:
        usd = a.get("currency") == "USD"
        target = a.get("account")
        settled, left_out = target in types, target == SKIP
        kind = types[target] if settled else SKIP if left_out or not usd else guess_type(a)
        rows.append({"sf": str(a["id"]), "name": label(a.get("org", ""), a.get("name", "")), "usd": usd,
                     "currency": a.get("currency") or "", "kind": kind, "settled": settled, "left_out": left_out,
                     "org": (a.get("org") or "").strip()})
    return rows


def save(config_dir: Path, rows: list[dict], chosen: dict[str, str], ids: dict[str, str] | None = None) -> int:
    """Make an account here for each row the person wants read, and leave the others out.

    rows: what propose() returned. chosen: {a row's "sf": bank | credit | brokerage | skip}. A row with no choice
    keeps the kind it was shown with. Rows already settled are not touched. ids: {a row's "sf": the id to give its
    account here}, for a caller that needs the same id every time (the connector); by default the next free one.
    Returns how many accounts were made."""
    config_dir = Path(config_dir)
    accounts = simplefin.my_accounts(config_dir)
    taken = {a["id"] for a in accounts}
    numbers = [int(m.group(1)) for m in (ID.fullmatch(i) for i in taken) if m]
    following = max(numbers, default=0) + 1
    matches, made = {}, 0
    for row in rows:
        if row["settled"]:
            continue
        kind = chosen.get(row["sf"], row["kind"])
        if kind not in KINDS or not row["usd"]:
            if not row.get("left_out"):     # one left out earlier is already written down as that
                matches[row["sf"]] = SKIP
            continue
        ident = (ids or {}).get(row["sf"]) or f"sf-{following}"
        if ident == f"sf-{following}":
            following += 1
        made += 1
        accounts.append({"id": ident, "name": row["name"], "institution": row["org"], "type": kind, "folder": ident})
        matches[row["sf"]] = ident
    simplefin._write_json(config_dir / "accounts.json", {"accounts": accounts})
    if matches:
        simplefin.set_matches(config_dir, matches)
    return made
