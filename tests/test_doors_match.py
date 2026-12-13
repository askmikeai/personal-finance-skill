"""One made-up bank, asked through every door: the figures the doors share must be the same figures.

The doors:
  the computer   bank sync into a folder of its own, then report.build (what the dashboard draws) and brief.render
                 (what `fin.py brief` prints for the daily check)
  the look       look.from_synced on that same database, and look.run on CSV files of the same days
  Money Check    the connector's check_my_money text, the screens' data that comes with it, and find_payments

The bank is the one in phone_bank.py with a few more charges, chosen because each is read differently when a door
does its own counting: a restaurant that takes the same amount every month (regular, not a subscription), a payee the
program has no name for that takes the same small amount every month (a subscription "not known by name"), and a
payment from checking to a card at a bank the program does not know, which shows as that card's payment a few days
later. Every name and amount is made up."""
from __future__ import annotations

import json
import re
import sys
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import phone_bank  # noqa: E402
from finlib import accounts_setup, brief, connector, db, demo, locked_box, look, report, simplefin  # noqa: E402
from test_connector import Case, unpacked  # noqa: E402

TODAY = phone_bank.TODAY
# (which of demo.ACCOUNTS, days ago, dollars, the bank's words)
MORE = [(0, 80, -41.37, "LUCKY LLAMA TAQUERIA 0412"), (0, 50, -41.37, "LUCKY LLAMA TAQUERIA 0412"),
        (0, 20, -41.37, "LUCKY LLAMA TAQUERIA 0412"),
        (0, 78, -12.62, "PAPERTRAIL NOTES"), (0, 48, -12.62, "PAPERTRAIL NOTES"), (0, 18, -12.62, "PAPERTRAIL NOTES"),
        (0, 40, -333.33, "HARBORLINE CARD SVCS EPAY"), (5, 38, 333.33, "PAYMENT THANK YOU")]
HISTORY = simplefin.MAX_SYNC_DAYS       # how far back a first bank sync reaches


def cents(text: str) -> int:
    """'$1,234.50' as 123450."""
    return round(float(re.sub(r"[^0-9.]", "", text)) * 100)


def bank():
    """The made-up bank with the charges in MORE."""
    answer = phone_bank.fetcher()

    def fetch(access, start=None, end=None, balances_only=False):
        sent = answer(access, start, end, balances_only)
        if not balances_only:
            for n, (which, ago, dollars, words) in enumerate(MORE):
                day = TODAY - timedelta(days=ago)
                if (start is None or day >= start) and (end is None or day < end):
                    when = int(datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc).timestamp())
                    sent["accounts"][which]["transactions"].append(
                        {"id": f"more-{n}", "posted": when, "amount": f"{dollars:.2f}", "description": words})
        return sent
    return fetch


def heading(text: str, title: str) -> tuple[int, int] | None:
    """(how many, cents a month) from a line like '== SUBSCRIPTIONS: 18, $234.49 a month, ... =='."""
    found = re.search(rf"^== {title}: (\d+), (\$[\d,.]+) a month", text, re.M)
    return (int(found.group(1)), cents(found.group(2))) if found else None


def part(data: dict, name: str) -> list[dict]:
    """One of the engine's lists of regular charges (finlib/regular.py) in report.build's data, as the charges."""
    by_key = {s["key"]: s for s in data["recurring"]}
    return [by_key[key] for key in data["regular"][name]]


def counted_as_spending(text: str) -> int:
    """The ACCOUNTS section's 'Counted as spending $x' lines, added up."""
    return sum(cents(m) for m in re.findall(r"Counted as spending (-?\$[\d,.]+)", text))


class Doors(Case):
    def setUp(self):
        super().setUp()
        self.fetcher = bank()

    # ---- the doors

    def computer(self) -> tuple[dict, str, Path, list[dict]]:
        """A folder of its own, synced from the bank: what report.build gives the dashboard, the daily briefing's
        text, the database, and the accounts."""
        root = self.tmp / "computer"
        config, data = root / "config", root / "data"
        config.mkdir(parents=True)
        data.mkdir()
        fetch = lambda access, start=None, end=None, balances_only=False: self.fetcher(  # noqa: E731
            phone_bank.KEY, start, end, balances_only)
        simplefin.save_access(data, phone_bank.KEY)
        simplefin.refresh_accounts(data, config, fetch)
        with closing(db.connect(data / "finances.db")) as conn:
            rows = accounts_setup.propose(simplefin.status(conn, data, config)["accounts"], [])
            accounts_setup.save(config, rows, {})
            mine = simplefin.my_accounts(config)
            # as Money Check starts out: every card is known, its terms are not
            (config / "cards.json").write_text(json.dumps({"cards": [
                {"account_id": a["id"], "name": a["name"], "terms_unknown": True} for a in mine if a["type"] == "credit"]}),
                encoding="utf-8")
            db.set_meta(conn, "simplefin_matches_changed", "1")
            conn.commit()
            simplefin.sync(conn, data, config, config / "rules.json", force=True, today=TODAY, fetcher=fetch)
            built = report.build(conn, config_dir=config, today=TODAY)
            said = brief.render(built, simplefin.status(conn, data, config), [], None, TODAY,
                                datetime(TODAY.year, TODAY.month, TODAY.day, 9, 0))
        return built, said, data / "finances.db", mine

    def files(self) -> dict:
        """The look at CSV exports of the same days."""
        folder = self.tmp / "exports"
        rows = [e for e in phone_bank.events(TODAY) if e[1] >= TODAY - timedelta(days=HISTORY)]
        rows += [(demo.ACCOUNTS[which]["folder"], TODAY - timedelta(days=ago), words, round(dollars * 100), {})
                 for which, ago, dollars, words in MORE]
        demo.write_csvs(folder, sorted(rows, key=lambda e: e[1]))
        return look.run(sorted(str(p) for p in folder.rglob("*.csv")), today=TODAY, work_dir=self.tmp / "look-work")

    def money_check(self, args: dict | None = None) -> tuple[str, dict]:
        """check_my_money: its text, and the data its screens draw."""
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                       "params": {"name": "check_my_money", "arguments": args or {}}})
        self.assertEqual(status, 200)
        result = out["result"]
        self.assertFalse(result["isError"], result["content"][0]["text"][:400])
        return result["content"][0]["text"], unpacked(result)

    # ---- what they must agree on

    def test_every_door_counts_the_same_transactions_as_spending(self):
        built, _said, database, mine = self.computer()
        text, screens = self.money_check()
        synced = look.from_synced(database, mine, today=TODAY, work_dir=self.tmp / "synced-work")
        files = self.files()
        found, wrong = self.call("find_payments", {"types": ["spending"]})
        self.assertFalse(wrong, found)

        def spent(rows):
            return sum(-t["amount_cents"] for t in rows if t["kind"] == "spend")
        doors = {
            "the computer": (len(built["transactions"]), spent(built["transactions"])),
            "Money Check's screens": (len(screens["transactions"]), spent(screens["transactions"])),
            "Money Check's text": (int(re.search(r": ([\d,]+) transactions, ", text).group(1).replace(",", "")),
                                   counted_as_spending(text)),
            "the look, synced": (synced["transactions"], sum(a["spent_cents"] for a in synced["accounts"])),
            "the look, files": (files["transactions"], sum(a["spent_cents"] for a in files["accounts"])),
            "find_payments": (int(re.search(r"of the ([\d,]+) transactions", found).group(1).replace(",", "")),
                              cents(re.search(r"Money out (\$[\d,.]+)", found).group(1))),
        }
        self.assertEqual(len(set(doors.values())), 1, doors)
        # the payment to a card at a bank the program has no name for is nobody's spending
        self.assertNotIn("Harborline", " ".join(t["merchant"] or "" for t in screens["transactions"] if t["kind"] == "spend"))

    def test_every_door_counts_the_same_subscriptions_and_bills(self):
        built, _said, database, mine = self.computer()
        text, screens = self.money_check()
        synced = look.from_synced(database, mine, today=TODAY, work_dir=self.tmp / "synced-work")
        files = self.files()

        def counted(rows):
            return len(rows), sum(s["per_month_cents"] for s in rows)
        for name, title in (("subscriptions", "SUBSCRIPTIONS"), ("bills", "BILLS")):
            doors = {
                "the computer": counted(part(built, name)),
                "Money Check's screens": counted(part(screens, name)),
                "Money Check's text": heading(text, title),
                "the look, synced": counted(synced[name]),
                "the look, files": counted(files[name]),
            }
            self.assertEqual(len(set(doors.values())), 1, (name, doors))
            # and the engine's own totals are those sums, so no door has to add them up
            self.assertEqual((built["regular"]["totals"][name]["count"], built["regular"]["totals"][name]["per_month_cents"]),
                             doors["the computer"])
        names = [s["name"] for s in part(built, "subscriptions")]
        self.assertIn("Papertrail Notes", names)            # not known by name, the same small amount every month
        self.assertNotIn("Lucky Llama Taqueria", names)     # a restaurant, however regular
        self.assertIn("Lucky Llama Taqueria", [s["name"] for s in part(built, "everyday")])

    def test_fees_and_spending_by_month_match(self):
        built, _said, database, mine = self.computer()
        _text, screens = self.money_check()
        synced = look.from_synced(database, mine, today=TODAY, work_dir=self.tmp / "synced-work")
        files = self.files()
        self.assertEqual({built["waste"]["fees_total_cents"], screens["waste"]["fees_total_cents"],
                          synced["fees_total_cents"], files["fees_total_cents"]}.__len__(), 1)
        months = [[(m["month"], m["cents"]) for m in door] for door in (
            built["spending"]["months"], screens["spending"]["months"], synced["months"], files["months"])]
        self.assertTrue(all(m == months[0] for m in months), months)
        self.assertEqual(built["spending"]["average_cents"], synced["average_cents"])
        self.assertEqual(built["spending"]["average_cents"], files["average_cents"])

    def test_the_computer_and_money_check_give_one_forecast_and_one_to_do_list(self):
        built, said, _database, _mine = self.computer()
        text, screens = self.money_check()
        mine, theirs = built["health"], screens["health"]
        self.assertEqual(mine["spend"]["periods"], theirs["spend"]["periods"])
        self.assertEqual([a["title"] for a in mine["actions"]], [a["title"] for a in theirs["actions"]])
        for ident, view in mine["projection"]["views"].items():
            self.assertEqual([(d["date"], d["expected_cents"], d["low_cents"]) for d in view["days"]],
                             [(d["date"], d["expected_cents"], d["low_cents"]) for d in theirs["projection"]["views"][ident]["days"]])
        available = mine["spend"]["periods"][0]["available_cents"]
        written = f"${available / 100:,.2f}"
        self.assertIn(f"so {written} available", said)                       # fin.py brief
        self.assertRegex(text, rf"Available to spend until [^:]+: {re.escape(written)}\.")     # check_my_money

    def test_a_cancelled_subscription_leaves_every_count(self):
        """Keep or cancel means one thing: what the screens leave out of the count, the text leaves out too."""
        store = mock.patch.object(connector, "BOX", locked_box.Box(locked_box.Kept(), "a made-up secret for this test only"))
        store.start()
        self.addCleanup(store.stop)
        before, _screens = self.money_check()
        count, month = heading(before, "SUBSCRIPTIONS")
        said, wrong = self.call("save_my_settings", {"subscriptions": {"Netflix": "cancel", "Hulu": "keep"}})
        self.assertFalse(wrong, said)
        text, screens = self.money_check()
        self.assertEqual(heading(text, "SUBSCRIPTIONS"), (count, month), "to cancel and keep are both still being paid")
        # the person cancelled Netflix and said Dropbox is not a subscription: the dashboard's own two buttons
        netflix = next(s for s in screens["recurring"] if s["name"] == "Netflix")
        dropbox = next(s for s in screens["recurring"] if s["name"] == "Dropbox")
        for key, status in ((netflix["key"], "canceled"), (dropbox["key"], "ignore")):
            said, wrong = self.call("save_from_screens", {"path": "/api/status", "body": {"key": key, "status": status},
                                                          "asked": {}})
            self.assertFalse(wrong, said)
        text, screens = self.money_check()
        gone = netflix["per_month_cents"] + dropbox["per_month_cents"]
        self.assertEqual(heading(text, "SUBSCRIPTIONS"), (count - 2, month - gone))
        totals = screens["regular"]["totals"]["subscriptions"]
        self.assertEqual((totals["count"], totals["per_month_cents"]), (count - 2, month - gone))
        self.assertNotIn("- Netflix:", text.split("== SUBSCRIPTIONS")[1].split("\n== ")[0])
        self.assertEqual([s["name"] for s in part(screens, "canceled")], ["Netflix"])
        self.assertEqual([s["name"] for s in part(screens, "ignored")], ["Dropbox"])


if __name__ == "__main__":
    unittest.main()
