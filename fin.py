#!/usr/bin/env python3
"""Your finances, kept on this computer.

  python3 fin.py look FILES    a quick look at CSV exports with no setup: recurring charges, fees, spending
  python3 fin.py import        load new CSV exports from inbox/ into data/finances.db
  python3 fin.py serve         open the dashboard at http://127.0.0.1:8765
  python3 fin.py recurring     list recurring charges in the terminal
  python3 fin.py connect       connect your banks through SimpleFIN (you paste a setup token)
  python3 fin.py sync          pull new transactions and balances from SimpleFIN
  python3 fin.py brief         print today's briefing: balances, what comes out, what to do, what's new
  python3 fin.py cancel-guide  write every recurring charge and how to cancel it to reports/
  python3 fin.py counseling-prep  write a one-page worksheet for a credit counseling session to reports/
  python3 fin.py demo          build fake demo data, then: python3 fin.py serve --demo

The only internet connection is SimpleFIN bank sync, and only once you connect it. No packages to install: plain Python 3.
"""
from __future__ import annotations

import argparse
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from finlib import brief, cancel_guide, counseling, db, demo as demo_data, health, importer, look, look_page, report, server, simplefin, words  # noqa: E402
from finlib.config import ConfigError  # noqa: E402

NO_DATA = ("No transactions yet, so there is nothing to report. To bring your bank data in:\n"
           "  - connect your banks: python3 fin.py connect (or the Settings page of the dashboard: python3 fin.py serve), then python3 fin.py sync\n"
           "  - or put CSV exports in the folders under inbox/ and run: python3 fin.py import\n"
           "Either way, list your accounts in config/accounts.json first. The README section \"Set up config/\" shows how.")


def paths(demo: bool) -> dict[str, Path]:
    """The demo keeps its own account list, so it runs before (and apart from) your own config/."""
    if demo:
        return {"db": ROOT / "data" / "demo.db", "inbox": ROOT / "demo" / "inbox", "rules": ROOT / "demo" / "rules.json",
                "accounts": ROOT / "demo" / "accounts.json"}
    return {"db": ROOT / "data" / "finances.db", "inbox": ROOT / "inbox", "rules": ROOT / "config" / "rules.json",
            "accounts": ROOT / "config" / "accounts.json"}


money = words.money


def run_import(demo: bool) -> None:
    p = paths(demo)
    if not p["accounts"].is_file():
        if demo:
            sys.exit("No demo data yet. Run: python3 fin.py demo")
        # config/ can exist already (connecting bank sync makes it): then the examples are copied into it, not beside it
        copy = "cp -n config.example/*.json config/" if (ROOT / "config").is_dir() else "cp -r config.example config"
        sys.exit("There is no config/accounts.json yet. Copy the examples, then list your own accounts in it "
                 f"(the README section \"Set up config/\" explains each file):\n  {copy}")
    with closing(db.connect(p["db"])) as conn:
        results = importer.import_inbox(conn, p["inbox"], p["accounts"], p["rules"])
        if not results:
            print(f"No CSV files found. Put your exports in the folders under {p['inbox']}/")
        for r in results:
            if r["status"] == "imported":
                span = f"{r['from']} to {r['to']}" if r.get("from") else "no rows"
                print(f"  added {r['added']:>5} of {r['rows']:>5} rows  {r['file']}  ({r['format']}, {span})")
            elif r["status"] == "already imported":
                print(f"  skipped (already imported)   {r['file']}")
            else:
                print(f"  COULD NOT READ  {r['file']}\n    {r['error']}")
        total = conn.execute("SELECT COUNT(*) AS n, MIN(date) AS a, MAX(date) AS b FROM transactions").fetchone()
        print(f"\n{total['n']} transactions in the database" + (f", {total['a']} to {total['b']}." if total["n"] else "."))


def cmd_recurring(args) -> None:
    with closing(db.connect(paths(args.demo)["db"])) as conn:
        data = report.build(conn, demo=args.demo)
    names = {a["id"]: a["name"] for a in data["accounts"]}
    by_key = {s["key"]: s for s in data["recurring"]}
    found, count, month = data["regular"], 0, 0
    # the dashboard's own lists and totals (finlib/regular.py), so the terminal and the Subscriptions tab agree
    for part, title in (("subscriptions", "Subscriptions"), ("bills", "Bills"), ("other_regular", "Other regular payments")):
        if not found[part]:
            continue
        total = found["totals"][part]
        print(f"{title + ': ' + str(total['count']):38} {'How often':14} {'Amount':>10} {'Per year':>11}  Charged to")
        for s in (by_key[key] for key in found[part]):
            print(f"{s['name'][:38]:38} {s['cadence']:14} {money(s['typical_cents']):>10} {money(s['per_year_cents']):>11}  "
                  f"{', '.join(names.get(a, a) for a in s['accounts'])}")
        print(f"{'':38} {'':14} {money(total['per_month_cents']):>10} a month\n")
        count, month = count + total["count"], month + total["per_month_cents"]
    print(f"{count} regular charges: {money(month)} a month, {money(month * 12)} a year.")


def cmd_connect(args) -> None:
    import getpass
    if not simplefin.my_accounts(ROOT / "config"):
        print("Note: config/accounts.json lists no accounts yet. You can connect now, but each bank account has to be matched to one of\n"
              "yours before anything is imported, so list your accounts next (README, \"Set up config/\").")
    token = getpass.getpass("Paste your SimpleFIN setup token (it stays hidden), then press Return: ")
    try:
        out = simplefin.connect(ROOT / "data", ROOT / "config", token)
    except simplefin.SimpleFinError as e:
        sys.exit(str(e))
    print(f"Connected. SimpleFIN shows {out['accounts']} accounts. Open the dashboard to match them to yours, then sync.")
    for m in out["messages"]:
        print("WARNING:" if m.get("source") == "app" else "SimpleFIN says:", m["msg"])


def cmd_sync(args) -> None:
    p = paths(False)
    if not simplefin.is_connected(ROOT / "data"):
        sys.exit("Not connected to SimpleFIN yet. To connect: python3 fin.py connect, or the Settings page of the dashboard. "
                 "(Bank sync is optional: CSV imports work without it.)")
    try:
        with closing(db.connect(p["db"])) as conn:
            out = simplefin.sync(conn, ROOT / "data", ROOT / "config", p["rules"], force=args.force)
    except simplefin.SimpleFinError as e:
        sys.exit(str(e))
    if out.get("skipped"):
        print(out["reason"])
        return
    print(f"{out['added']} new transactions from {out['accounts']} accounts ({out['already_here']} were already here).")
    if out.get("history_loaded"):
        print(f"Brought in the older history (up to {simplefin.MAX_SYNC_DAYS} days) of {out['history_loaded']} newly linked account(s).")
    if out.get("declined"):
        print(f"Left out {out['declined']} declined card tries (Cash App lists them as if they went through).")
    if out["unmatched"]:
        print(f"{out['unmatched']} bank accounts still need matching in the dashboard.")
    for m in out["messages"]:
        print("WARNING:" if m.get("source") == "app" else "SimpleFIN says:", m["msg"])


def cmd_brief(args) -> None:
    """Print the day's briefing. It remembers the newest transaction it has shown, so the next one can say
    what is new; --peek leaves that marker alone."""
    from datetime import date, datetime
    with closing(db.connect(paths(False)["db"])) as conn:
        data = report.build(conn, config_dir=ROOT / "config")
        if not data["transactions"]:        # first run: say what to do next instead of printing an empty briefing
            print(NO_DATA)
            return
        seen = db.get_meta(conn, "brief_seen_txn_id")
        today = date.today()
        new = brief.new_transactions(conn, int(seen) if seen else None, today)
        print(brief.render(data, simplefin.status(conn, ROOT / "data", ROOT / "config"), new,
                           db.get_meta(conn, "brief_seen_at"), today, datetime.now()), end="")
        if not args.peek:
            newest = conn.execute("SELECT COALESCE(MAX(id), 0) AS n FROM transactions").fetchone()["n"]
            db.set_meta(conn, "brief_seen_txn_id", str(newest))
            db.set_meta(conn, "brief_seen_at", db.now_iso())
            conn.commit()


def cmd_cancel_guide(args) -> None:
    with closing(db.connect(paths(False)["db"])) as conn:
        data = report.build(conn, config_dir=ROOT / "config")
    if not data["transactions"]:
        sys.exit(NO_DATA)
    out = cancel_guide.write_report(data, ROOT / "reports" / "recurring-charges-how-to-cancel.md",
                                    health.load_json(ROOT / "config" / "subscriptions_seen.json", {}))
    print(f"Wrote {out.relative_to(ROOT)}")


def cmd_counseling_prep(args) -> None:
    with closing(db.connect(paths(False)["db"])) as conn:
        data = report.build(conn, config_dir=ROOT / "config")
    if not data["transactions"]:
        sys.exit(NO_DATA)
    out = counseling.write_prep(data, ROOT / "reports" / counseling.FILE)
    print(f"Wrote {out.relative_to(ROOT)}")


def cmd_look(args) -> None:
    """No setup, nothing saved: read the CSV files named on the command line and say what is in them."""
    import shutil
    import tempfile
    # Cancel steps and bank text hold characters that a Windows pipe cannot take by default. Never fail to print them.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            if stream.isatty():
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")
    scratch = None
    inputs = list(args.files)
    try:
        if args.demo:
            scratch = Path(tempfile.mkdtemp(prefix="money-look-demo-"))
            demo_data.write_csvs(scratch, demo_data.build_events())
            inputs = sorted(str(f) for f in scratch.rglob("*.csv"))
        named_in_options = args.card + args.bank + args.invest + args.spending_positive + args.spending_negative
        if not inputs and not named_in_options:
            sys.exit("Give it the CSV files you exported from your bank or card, for example:\n"
                     "  python3 fin.py look ~/Downloads/checking.csv ~/Downloads/card.csv\n"
                     "To see what it does first, with made-up files:  python3 fin.py look --demo")
        try:
            found = look.run(inputs, card=args.card, bank=args.bank, invest=args.invest,
                             spending_positive=args.spending_positive, spending_negative=args.spending_negative,
                             separate=args.separate, rules=args.rules)
        except ValueError as exc:
            sys.exit(str(exc))
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)
    if args.demo:
        print("DEMO: these are made-up files, not anyone's accounts.\n")
    print(look.render(found), end="")
    if not args.no_page:
        page = Path(args.page).expanduser()
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(look_page.render(found, demo=args.demo), encoding="utf-8")
        print(f"\nPAGE: the same look as one page you can open in a browser or on a phone: {page}")


def cmd_settings_import(args) -> None:
    from finlib import settings_import
    p = paths(False)
    try:
        saved = settings_import.read(Path(args.file))
    except settings_import.NotSettings as exc:
        sys.exit(str(exc))
    lines = settings_import.run(saved, config_dir=ROOT / "config", db_path=p["db"], rules_path=p["rules"],
                                write=not args.dry_run)
    print("\n".join(lines) if lines else "Nothing to change: this dashboard already has these choices.")
    if args.dry_run:
        print("\nNothing was changed (--dry-run).")


def cmd_settings_export(args) -> None:
    from finlib import settings_export
    p = paths(False)
    saved, notes = settings_export.build(config_dir=ROOT / "config", db_path=p["db"])
    said = settings_export.describe(saved, ROOT / "config")
    if not said:
        print("\n".join(["This dashboard has no choices to carry yet, so no file was written.", *notes]))
        return
    out = settings_export.write(saved, Path(args.out).expanduser())
    print("\n".join([f"Wrote {out}: this dashboard's choices, with no balances or payments in it.", *said, *notes, "",
                     "To use them in Claude: open Money Check's setup page, and under \"Your saved choices\" paste "
                     "your key, choose this file and tap Upload."]))


def cmd_demo(args) -> None:
    demo_data.make_demo(ROOT)
    p = paths(True)
    if p["db"].exists():
        p["db"].unlink()
    print("Demo CSVs written to demo/inbox/. Importing them into data/demo.db:")
    run_import(True)
    print("\nNow run:  python3 fin.py serve --demo")


def main() -> None:
    parser = argparse.ArgumentParser(description="Personal finance database and dashboard (local only).")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, help_text in (("import", "load new CSV exports from inbox/"), ("serve", "run the dashboard"),
                            ("recurring", "list recurring charges"), ("demo", "build fake demo data"),
                            ("cancel-guide", "write reports/recurring-charges-how-to-cancel.md"),
                            ("counseling-prep", "write reports/credit-counseling-prep.md for a credit counseling session"),
                            ("connect", "connect your banks through SimpleFIN (asks for a setup token)"),
                            ("sync", "pull new transactions and balances from SimpleFIN"),
                            ("brief", "print today's briefing: balances, what comes out, what to do, what's new"),
                            ("settings-import", "bring in the choices saved by Money Check in Claude (a file from its setup page)"),
                            ("settings-export", "write this dashboard's choices as a file Money Check's setup page takes")):
        sp = sub.add_parser(name, help=help_text)
        if name == "sync":
            sp.add_argument("--force", action="store_true", help="sync even if the last sync was recent")
        if name == "brief":
            sp.add_argument("--peek", action="store_true", help="don't mark what's new as seen")
        if name == "settings-import":
            sp.add_argument("file", help="the file downloaded from Money Check's setup page")
            sp.add_argument("--dry-run", action="store_true", help="only say what would change")
        if name == "settings-export":
            sp.add_argument("--out", default="money-check-saved-choices.json", metavar="FILE",
                            help="where to write the file (default: money-check-saved-choices.json here)")
        if name not in ("demo", "cancel-guide", "counseling-prep", "connect", "sync", "brief", "settings-import", "settings-export"):
            sp.add_argument("--demo", action="store_true", help="use the fake demo data")
        if name == "serve":
            sp.add_argument("--port", type=int, default=8765)
    lp = sub.add_parser("look", help="a quick look at CSV exports with no setup: recurring charges, fees and spending",
                        description="Reads CSV files exported from a bank or card and reports recurring charges, fees and "
                                    "spending. No setup, and nothing is saved except the page it writes.")
    lp.add_argument("files", nargs="*", metavar="FILE", help="CSV files, or a folder of them")
    for flag, text in (("--card", "this file is a credit card"), ("--bank", "this file is a bank account"),
                       ("--invest", "this file is an investment account"),
                       ("--spending-positive", "in this file, purchases are the positive amounts"),
                       ("--spending-negative", "in this file, purchases are the negative amounts")):
        lp.add_argument(flag, action="append", default=[], metavar="FILE", help=text + " (repeat for more files)")
    lp.add_argument("--separate", action="store_true", help="treat every file as its own account")
    lp.add_argument("--rules", metavar="PATH", help="a JSON file that names a payee or sets its category: "
                    '{"rules": [{"match": "words from the bank\'s description", "name": "Rent", "category": "Rent"}]}')
    lp.add_argument("--page", default="money-look.html", metavar="PATH", help="where to write the page (default: money-look.html here)")
    lp.add_argument("--no-page", action="store_true", help="print the look only")
    lp.add_argument("--demo", action="store_true", help="look at made-up demo files instead of your own")
    args = parser.parse_args()
    if args.cmd == "look":
        cmd_look(args)
    elif args.cmd == "import":
        run_import(args.demo)
    elif args.cmd == "serve":
        p = paths(args.demo)
        server.serve(p["db"], p["rules"], ROOT / "dashboard", args.port, demo=args.demo, config_dir=ROOT / "config")
    elif args.cmd == "recurring":
        cmd_recurring(args)
    elif args.cmd == "demo":
        cmd_demo(args)
    elif args.cmd == "cancel-guide":
        cmd_cancel_guide(args)
    elif args.cmd == "counseling-prep":
        cmd_counseling_prep(args)
    elif args.cmd == "connect":
        cmd_connect(args)
    elif args.cmd == "sync":
        cmd_sync(args)
    elif args.cmd == "brief":
        cmd_brief(args)
    elif args.cmd == "settings-import":
        cmd_settings_import(args)
    elif args.cmd == "settings-export":
        cmd_settings_export(args)


if __name__ == "__main__":
    try:
        main()
    except ConfigError as exc:
        sys.exit(f"WARNING: Configuration error: {exc}. No reliable money assessment is available.")
