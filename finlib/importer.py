"""Load CSV exports from inbox/<account folder>/ into the database. Safe to run again and again."""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from . import db
from .categorize import classify, load_user_rules, slug
from .parsers import RawTxn, UnknownFormat, parse_file


def load_accounts(config_path: str | Path) -> list[dict]:
    return json.loads(Path(config_path).read_text())["accounts"]


def sync_accounts(conn, accounts: list[dict], inbox: Path) -> dict[str, dict]:
    """Register configured accounts, plus any extra folder found in the inbox (treated as a bank account)."""
    by_folder = {a["folder"]: a for a in accounts}
    if inbox.exists():
        for d in sorted(p for p in inbox.iterdir() if p.is_dir() and not p.name.startswith(".")):
            if d.name not in by_folder:
                by_folder[d.name] = {"folder": d.name, "id": slug(d.name), "name": d.name,
                                     "institution": "", "type": "bank"}
    for a in by_folder.values():
        conn.execute(
            "INSERT INTO accounts(id, name, institution, type, folder) VALUES(?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET name = excluded.name, institution = excluded.institution, "
            "type = excluded.type, folder = excluded.folder",
            (a["id"], a["name"], a.get("institution", ""), a["type"], a["folder"]),
        )
    return by_folder


MATCH_DAYS = 4  # the same amount this many days apart, once from a CSV and once from bank sync, is one transaction


def take_match(pool: dict[int, list[date]], amount_cents: int, d: date) -> bool:
    """If the pool holds a row with this amount within MATCH_DAYS of d, remove it and say so."""
    candidates = pool.get(amount_cents) or []
    hit = min(candidates, key=lambda c: abs((c - d).days), default=None)
    if hit is not None and abs((hit - d).days) <= MATCH_DAYS:
        candidates.remove(hit)
        return True
    return False


def insert_transactions(conn, account_id: str, txns: list[RawTxn], source: str) -> int:
    """Insert rows, skipping ones already stored. Identical rows in one file (two $5 coffees the
    same day) are kept apart by counting them, so re-importing an overlapping export adds nothing.
    Rows that bank sync (SimpleFIN) already brought in are skipped too."""
    seen: Counter = Counter()
    added = 0
    synced: dict[int, list[date]] = defaultdict(list)
    for r in conn.execute("SELECT date, amount_cents FROM transactions WHERE account_id = ? AND source_file LIKE 'simplefin:%'",
                          (account_id,)):
        synced[r["amount_cents"]].append(date.fromisoformat(r["date"]))
    for t in txns:
        base = f"{account_id}|{t.date}|{t.amount_cents}|{' '.join(t.description.upper().split())}"
        seen[base] += 1
        uid = hashlib.sha1(f"{base}|{seen[base]}".encode()).hexdigest()
        if conn.execute("SELECT 1 FROM transactions WHERE uid = ?", (uid,)).fetchone():
            continue
        if synced and take_match(synced, t.amount_cents, date.fromisoformat(t.date)):
            continue
        cur = conn.execute(
            "INSERT OR IGNORE INTO transactions(uid, account_id, date, description, merchant, merchant_key, "
            "amount_cents, bank_category, bank_type, merchant_hint, hint_kind, category, kind, source_file) "
            "VALUES(?, ?, ?, ?, '', '', ?, ?, ?, ?, ?, 'Other', 'spend', ?)",
            (uid, account_id, t.date, t.description, t.amount_cents, t.bank_category, t.bank_type,
             t.merchant_hint, t.hint_kind, source),
        )
        added += cur.rowcount
    return added


def recategorize(conn, rules_path: str | Path) -> None:
    """Re-run every rule over every transaction, so rule changes apply to old rows too."""
    rules = load_user_rules(rules_path)
    overrides = {r["merchant_key"]: r["category"] for r in conn.execute("SELECT merchant_key, category FROM merchant_rules")}
    types = {r["id"]: r["type"] for r in conn.execute("SELECT id, type FROM accounts")}
    updates = []
    for r in conn.execute("SELECT id, account_id, description, amount_cents, bank_category, bank_type, "
                          "merchant_hint, hint_kind FROM transactions"):
        merchant, key, category, kind = classify(
            r["description"], r["amount_cents"], r["account_id"], types.get(r["account_id"], "bank"),
            bank_category=r["bank_category"], bank_type=r["bank_type"], merchant_hint=r["merchant_hint"],
            hint_kind=r["hint_kind"], user_rules=rules, overrides=overrides)
        updates.append((merchant, key, category, kind, r["id"]))
    conn.executemany("UPDATE transactions SET merchant = ?, merchant_key = ?, category = ?, kind = ? WHERE id = ?", updates)


def import_inbox(conn, inbox: str | Path, accounts_config: str | Path, rules_path: str | Path) -> list[dict]:
    inbox = Path(inbox)
    by_folder = sync_accounts(conn, load_accounts(accounts_config), inbox)
    report = []
    for folder, acct in by_folder.items():
        d = inbox / folder
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if f.suffix.lower() != ".csv" or f.name.startswith("."):
                continue
            rel = f"{folder}/{f.name}"
            digest = hashlib.sha256(f.read_bytes()).hexdigest()
            if conn.execute("SELECT 1 FROM imports WHERE file_hash = ?", (digest,)).fetchone():
                report.append({"file": rel, "status": "already imported"})
                continue
            try:
                fmt, txns = parse_file(f, acct["type"])
            except UnknownFormat as e:
                report.append({"file": rel, "status": "error", "error": str(e)})
                continue
            added = insert_transactions(conn, acct["id"], txns, rel)
            conn.execute("INSERT INTO imports(file_hash, path, account_id, format, rows, added, imported_at) "
                         "VALUES(?, ?, ?, ?, ?, ?, ?)", (digest, rel, acct["id"], fmt, len(txns), added, db.now_iso()))
            dates = sorted(t.date for t in txns)
            report.append({"file": rel, "status": "imported", "format": fmt, "rows": len(txns), "added": added,
                           "from": dates[0] if dates else None, "to": dates[-1] if dates else None})
    recategorize(conn, rules_path)
    db.set_meta(conn, "last_import", db.now_iso())
    conn.commit()
    return report
