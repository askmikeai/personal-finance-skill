"""python3 fin.py settings-export: this computer's choices, written as the file Money Check takes.

The other direction from fin.py settings-import. The file is in the form Money Check keeps (finlib/connector_settings.py,
version 1) and is uploaded on Money Check's setup page ("Upload my saved choices"), so that Claude on a phone starts
from what was already decided here: keep or cancel, to-dos done or put off, category fixes, budget limits, card
details, nicknames, and accounts set to skip.

Accounts are named by SimpleFIN's own ids, which config/simplefin_map.json holds, so a choice about an account that
is not matched to SimpleFIN cannot be carried, and is counted in what this says. The file holds no balance and no
payment: a card whose autopay pays what it owes is written as "full balance", never as the amount."""
from __future__ import annotations

import json
import re
from contextlib import closing
from datetime import date
from pathlib import Path

from . import budget, categorize, choices, connector_settings, db, report, simplefin

FILE = "money-check-saved-choices.json"


def _ids(mine: dict) -> re.Pattern | None:
    """Finds one of this computer's account ids inside a to-do's id."""
    if not mine:
        return None
    return re.compile(r"(?<![A-Za-z0-9_-])(" + "|".join(re.escape(i) for i in sorted(mine, key=len, reverse=True))
                      + r")(?![A-Za-z0-9_-])")


def build(*, config_dir: Path, db_path: Path, today: date | None = None) -> tuple[dict, list[str]]:
    """This computer's choices in Money Check's kept form, and a line for each kind of choice that could not be
    carried."""
    today = today or date.today()
    day = today.isoformat()
    config_dir = Path(config_dir)
    mine = {a["id"]: a for a in simplefin.my_accounts(config_dir)}
    sf_of, skipped = {}, []
    for sf, match in simplefin.load_map(config_dir).items():
        ident = match.get("account") if isinstance(match, dict) else None
        if ident in mine:
            sf_of.setdefault(ident, sf)
        elif ident == "skip":
            skipped.append(sf)
    finder = _ids(mine)
    saved: dict = connector_settings.empty()
    notes: list[str] = []
    lost = 0

    def token(ident) -> str | None:
        return f"<<{sf_of[ident]}>>" if ident in sf_of else None

    def carried(text: str) -> str | None:
        """A to-do's id with this computer's account ids written as SimpleFIN's. None when it names an account that
        is not matched to SimpleFIN."""
        if finder is None:
            return text
        missing = []

        def swap(m):
            found = token(m.group(1))
            if found is None:
                missing.append(m.group(1))
            return found or m.group(0)
        out = finder.sub(swap, text)
        return None if missing else out

    accounts = {sf: {"left_out": True} for sf in skipped}
    for ident, sf in sf_of.items():
        nick = " ".join(str(mine[ident].get("nickname") or "").split())[:connector_settings.MOST_NAME]
        if nick and connector_settings.plain(nick):
            accounts[sf] = {"nickname": nick}
    with closing(db.connect(db_path)) as conn:
        names = {r["merchant_key"]: r["merchant"] for r in conn.execute(
            "SELECT merchant_key, MAX(merchant) AS merchant FROM transactions GROUP BY merchant_key")}
        subs = {}
        for row in conn.execute("SELECT stream_key, status, updated_at FROM recurring_status"):
            if row["status"] not in report.STATUSES or row["status"] == "review":
                continue
            kept_key = connector_settings.portable_stream(row["stream_key"], sf_of)
            if kept_key is None or len(kept_key) > connector_settings.MOST_KEY:
                lost += 1
                continue
            payee = row["stream_key"].rpartition(connector_settings.STREAM)[0]
            subs[kept_key] = {"status": row["status"], "name": str(names.get(payee) or payee)[:connector_settings.MOST_NAME],
                              "on": str(row["updated_at"] or day)[:10]}
        todos = {}
        for row in conn.execute("SELECT id, status, until, data, updated_at FROM action_status"):
            if row["status"] not in choices.TODO_STATUSES:
                continue
            if row["status"] == "later" and (row["until"] or "") <= day:
                continue
            kept_id = carried(row["id"])
            if kept_id is None or len(kept_id) > connector_settings.MOST_KEY:
                lost += 1
                continue
            try:
                info = json.loads(row["data"] or "{}")
            except ValueError:
                info = {}
            info = info if isinstance(info, dict) else {}
            entry = {"status": row["status"], "title": str(info.get("title") or "")[:200],
                     "on": str(row["updated_at"] or day)[:10], "until": row["until"] if row["status"] == "later" else None}
            frm, to, cents = token(info.get("from")), token(info.get("to")), info.get("amount_cents")
            if info.get("type") == "transfer" and frm and to and frm != to and type(cents) is int and 0 < cents < 1_000_000_000:
                entry["transfer"] = {"from": frm, "to": to, "amount_cents": cents, "date": str(info.get("date") or day)[:10]}
            todos[kept_id] = entry
        fixes = {r["merchant_key"]: {"category": r["category"],
                                     "name": str(names.get(r["merchant_key"]) or r["merchant_key"])[:connector_settings.MOST_NAME]}
                 for r in conn.execute("SELECT merchant_key, category FROM merchant_rules")
                 if r["category"] in categorize.CATEGORY_GROUPS and 0 < len(r["merchant_key"]) <= 200}
    limits = {c: cents / 100 for c, cents in budget.load_limits(config_dir).items() if c in budget.flexible_categories()}
    cards, left = _cards(config_dir, mine, sf_of)
    notes += left
    for part, found in (("accounts", accounts), ("cards", cards), ("subscriptions", subs), ("todos", todos),
                        ("categories", fixes), ("budgets", limits)):
        if found:
            saved[part] = found
    if len(saved) > 1:
        saved["saved_on"] = day
    if lost:
        notes.append(f"{lost} choice{'s are' if lost != 1 else ' is'} about accounts not matched to SimpleFIN here, so "
                     "not in the file. Match them on the dashboard first to carry them.")
    return saved, notes


def _cards(config_dir: Path, mine: dict, sf_of: dict[str, str]) -> tuple[dict, list[str]]:
    """config/cards.json's details in the words Money Check takes them in, checked the way it checks them."""
    credit = {i: a["name"] for i, a in mine.items() if a.get("type") == "credit"}
    bank = {i: a["name"] for i, a in mine.items() if a.get("type") == "bank"}
    out, notes = {}, []
    for card in (simplefin._read_json(Path(config_dir) / "cards.json", {}) or {}).get("cards", []):
        ident = card.get("account_id")
        if ident not in credit or card.get("terms_unknown"):
            continue
        if ident not in sf_of:
            notes.append(f"Card details for {credit[ident]} are not in the file: it is not matched to SimpleFIN here.")
            continue
        said: dict = {}
        if card.get("due_date"):
            said["due_date"] = str(card["due_date"])[:10]
        for field, key in (("minimum_due", "minimum"), ("credit_line", "credit_limit"), ("purchase_apr", "apr")):
            if isinstance(card.get(field), (int, float)) and not isinstance(card[field], bool):
                said[key] = card[field]
        auto = card.get("autopay_amount")
        if card.get("autopay_unknown"):
            pass
        elif not auto:
            said["autopay"] = "none"
        elif auto == card.get("minimum_due"):
            said["autopay"] = "minimum"
        elif isinstance(card.get("balance"), (int, float)) and round(float(auto), 2) == round(float(card["balance"]), 2):
            said["autopay"] = "full balance"          # what it owes is the bank's to say, and is not written
        else:
            said["autopay"] = auto
        pays = card.get("pay_from")
        if pays in bank and pays in sf_of:
            said["pay_from"] = bank[pays]
        if not said:
            continue
        try:
            choices.card_terms(credit, bank, {credit[ident]: said})
        except choices.Refused as exc:
            notes.append(f"Card details for {credit[ident]} are not in the file: {exc}")
            continue
        if "pay_from" in said:
            said["pay_from"] = f"<<{sf_of[pays]}>>"
        out[sf_of[ident]] = said
    return out, notes


def write(saved: dict, path: Path, today: date | None = None) -> Path:
    """The file, as Money Check's setup page downloads and takes it."""
    path = Path(path)
    path.write_text(json.dumps({"money_check_settings": 1, "made": (today or date.today()).isoformat(), "saved": saved},
                               indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path


def describe(saved: dict, config_dir: Path, today: date | None = None) -> list[str]:
    """What is in the file, in the words Money Check says saved choices back in."""
    mine = {a["id"]: a for a in simplefin.my_accounts(config_dir)}
    names = {}
    for sf, match in simplefin.load_map(config_dir).items():
        ident = match.get("account") if isinstance(match, dict) else None
        if ident in mine:
            names[sf] = mine[ident]["name"]
        elif ident == "skip":
            names[sf] = "an account set to skip here"
    return connector_settings.describe(saved, names, today or date.today())

