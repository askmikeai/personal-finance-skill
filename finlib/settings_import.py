"""python3 fin.py settings-import FILE: the choices saved by Money Check in Claude, put into this computer's dashboard.

The file comes from Money Check's setup page ("Download my saved choices"). It names accounts by SimpleFIN's own ids,
and config/simplefin_map.json says which of this computer's accounts each one is. Keep or cancel, to-dos done or put
off, category fixes, budget limits, card details and nicknames are written where the dashboard keeps its own. A
keep-or-cancel or to-do choice made here on a later day than the one in the file stays; the file's category fixes,
budget limits, card details and nicknames are written over this computer's. Accounts left out and account kinds are only listed: this
computer decides those in its own account matching. The file holds no balances and no list of transactions; a
to-do marked done can hold a transfer's amount."""
from __future__ import annotations

import json
from contextlib import closing
from datetime import date
from pathlib import Path

from . import budget, categorize, connector_settings, db, importer, report, simplefin

MOST_BYTES = 256 * 1024


class NotSettings(ValueError):
    """The file is not one Money Check wrote."""


def read(path: Path) -> dict:
    """The saved choices in a downloaded file."""
    try:
        if Path(path).stat().st_size > MOST_BYTES:
            raise NotSettings(f"{path} is too big to be a file of saved choices from Money Check.")
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NotSettings(f"{path} could not be read: {exc}") from None
    if not isinstance(data, dict) or data.get("money_check_settings") != 1 or not isinstance(data.get("saved"), dict):
        raise NotSettings(f"{path} is not a file of saved choices from Money Check.")
    return data["saved"]


def _newer(on, before) -> bool:
    """Whether a choice made on day on replaces one saved here at before (an ISO time, or None)."""
    return not before or str(on or "")[:10] >= str(before)[:10]


def run(saved: dict, *, config_dir: Path, db_path: Path, rules_path: Path, today: date | None = None,
        write: bool = True) -> list[str]:
    """Put saved into this computer's dashboard; with write=False only say what would change. Returns a line for
    each change, and for each choice that could not be used here."""
    today = today or date.today()
    config_dir = Path(config_dir)
    mine = {a["id"]: a for a in simplefin.my_accounts(config_dir)}
    here = {}
    for sf, match in simplefin.load_map(config_dir).items():
        ident = match.get("account") if isinstance(match, dict) else None
        if ident in mine:
            here[sf] = ident
    would = "" if write else "Would: "
    out, elsewhere = [], 0

    def name(sf: str) -> str:
        return mine[here[sf]].get("nickname") or mine[here[sf]]["name"]

    with closing(db.connect(db_path)) as conn:
        stamp = db.now_iso()
        for key, v in (saved.get("subscriptions") or {}).items():
            local = connector_settings.local_stream(key, here)
            if not local or not isinstance(v, dict) or v.get("status") not in report.STATUSES:
                elsewhere += 1
                continue
            row = conn.execute("SELECT status, updated_at FROM recurring_status WHERE stream_key = ?", (local,)).fetchone()
            if row and row["status"] == v["status"]:
                continue
            if not _newer(v.get("on"), row["updated_at"] if row else None):
                out.append(f"Kept this computer's newer choice for {v.get('name') or 'a subscription'}.")
                continue
            if write:
                conn.execute("INSERT OR REPLACE INTO recurring_status(stream_key, status, note, updated_at) VALUES(?, ?, ?, ?)",
                             (local, v["status"], None, stamp))
            out.append(f"{would}{v.get('name') or 'A subscription'}: {v['status']}.")
        for aid, v in (saved.get("todos") or {}).items():
            local = connector_settings.local(aid, here)
            if not local or not isinstance(v, dict) or v.get("status") not in ("done", "later"):
                elsewhere += 1
                continue
            if v["status"] == "later" and (v.get("until") or "") <= today.isoformat():
                continue
            row = conn.execute("SELECT status, updated_at FROM action_status WHERE id = ?", (local,)).fetchone()
            if row and row["status"] == v["status"]:
                continue
            if not _newer(v.get("on"), row["updated_at"] if row else None):
                continue
            info = {"title": str(v.get("title") or "")[:200]}
            moved = v.get("transfer")
            if isinstance(moved, dict):
                frm, to = connector_settings.local(str(moved.get("from", "")), here), connector_settings.local(str(moved.get("to", "")), here)
                if frm and to:
                    info.update({"type": "transfer", "from": frm, "to": to,
                                 "amount_cents": int(moved.get("amount_cents") or 0), "date": moved.get("date")})
            if write:
                conn.execute("INSERT OR REPLACE INTO action_status(id, status, until, data, updated_at) VALUES(?, ?, ?, ?, ?)",
                             (local, v["status"], v.get("until"), json.dumps(info), stamp))
            out.append(f"{would}To-do \"{info['title'] or local}\": {'done' if v['status'] == 'done' else 'put off'}.")
        fixed = 0
        for key, v in (saved.get("categories") or {}).items():
            if not isinstance(v, dict) or v.get("category") not in categorize.CATEGORY_GROUPS:
                continue
            row = conn.execute("SELECT category FROM merchant_rules WHERE merchant_key = ?", (key,)).fetchone()
            if row and row["category"] == v["category"]:
                continue
            if write:
                conn.execute("INSERT OR REPLACE INTO merchant_rules(merchant_key, category, updated_at) VALUES(?, ?, ?)",
                             (key, v["category"], stamp))
            fixed += 1
            out.append(f"{would}{v.get('name') or key} counts as {v['category']}.")
        if write:
            if fixed:
                importer.recategorize(conn, rules_path)
            conn.commit()
    limits = {c: v for c, v in (saved.get("budgets") or {}).items()
              if c in budget.flexible_categories() and isinstance(v, (int, float)) and not isinstance(v, bool)}
    if limits:
        if write:
            budget.save_limits(config_dir, limits, set(budget.flexible_categories()))
        out.append(f"{would}Budget limits a month: " + "; ".join(f"{c} ${v:,.2f}" for c, v in sorted(limits.items())) + ".")
    out += _cards(saved, config_dir, mine, here, write, would)
    nicknamed = False
    for sf, a in (saved.get("accounts") or {}).items():
        if sf not in here or not isinstance(a, dict):
            continue
        if a.get("nickname") and mine[here[sf]].get("nickname") != a["nickname"]:
            out.append(f"{would}{mine[here[sf]]['name']} is called {a['nickname']}.")
            mine[here[sf]]["nickname"] = a["nickname"]
            nicknamed = True
        if a.get("left_out"):
            out.append(f"Left out on Money Check, still read here: {name(sf)}. To leave it out here too, set it to "
                       "skip in the dashboard's account matching.")
        if a.get("kind") and a["kind"] != mine[here[sf]].get("type"):
            out.append(f"Money Check reads {name(sf)} as {a['kind']}; this computer reads it as {mine[here[sf]].get('type')}.")
    if nicknamed and write:
        simplefin._write_json(config_dir / "accounts.json", {"accounts": list(mine.values())})
    if elsewhere:
        out.append(f"{elsewhere} choice{'s are' if elsewhere != 1 else ' is'} about accounts this computer does not have "
                   "matched to SimpleFIN, so left as they are.")
    return out


def _cards(saved: dict, config_dir: Path, mine: dict, here: dict, write: bool, would: str) -> list[str]:
    """Card details into config/cards.json, the way Money Check uses them (finlib/connector.py, _card_terms)."""
    from . import connector
    kept = {sf: v for sf, v in (saved.get("cards") or {}).items() if sf in here and isinstance(v, dict)}
    if not kept:
        return []
    credit = {i: a.get("nickname") or a["name"] for i, a in mine.items() if a.get("type") == "credit"}
    bank = {i: a.get("nickname") or a["name"] for i, a in mine.items() if a.get("type") == "bank"}
    path = config_dir / "cards.json"
    cards = simplefin._read_json(path, {}) or {}
    entries = cards.setdefault("cards", [])
    out = []
    for sf, said in kept.items():
        ident = here[sf]
        if ident not in credit:
            out.append(f"Card details for {credit.get(ident) or mine[ident]['name']} left out: it is not a credit card here.")
            continue
        said = dict(said)
        pay = said.get("pay_from")
        if isinstance(pay, str) and pay.startswith("<<"):
            said["pay_from"] = bank.get(here.get(pay[2:-2], ""), "")
            if not said["pay_from"]:
                said.pop("pay_from")
        try:
            terms = connector._card_terms(credit, bank, {credit[ident]: said}).get(ident, {})
        except connector.Problem as exc:
            out.append(f"Card details for {credit[ident]} left out: {exc}")
            continue
        entry = next((c for c in entries if c.get("account_id") == ident), None)
        if entry is None:
            entry = {"account_id": ident, "name": mine[ident]["name"]}
            entries.append(entry)
        entry.pop("terms_unknown", None)
        if terms.pop("autopay_full", False):
            terms["autopay_amount"] = round(max(float(entry.get("balance") or 0), 0), 2) or None
        entry.update(terms)
        out.append(f"{would}Card details for {credit[ident]}: " + ", ".join(sorted(k for k in said if k != "pay_from")) + ".")
    if write and out:
        simplefin._write_json(path, cards)
    return out
