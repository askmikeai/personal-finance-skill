"""Accounts made from what SimpleFIN lists (finlib/accounts_setup.py), and the look at what a sync brought in.

Run with:  python3 -m unittest tests.test_accounts_setup   (every name and number in here is invented)
"""
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import phone_bank  # noqa: E402
from finlib import accounts_setup, config, db, look, look_page, simplefin  # noqa: E402


def listed(**changes) -> dict:
    """One account as simplefin.status() lists it."""
    return {"id": "A1", "org": "Example Bank", "name": "Everyday Checking", "currency": "USD", "account": None, **changes}


class Guess(unittest.TestCase):
    def test_the_kind_is_guessed_from_the_accounts_name(self):
        for name, kind in (("Everyday Checking ...1111", "bank"), ("WAY2SAVE SAVINGS", "bank"), ("Rewards Card", "credit"),
                           ("Quicksilver", "credit"), ("Platinum Checking", "bank"), ("Cash Rewards Visa", "credit"),
                           ("Individual - TOD", "brokerage"), ("Brokerage Account", "brokerage"), ("Cash", "bank"), ("", "bank"),
                           (None, "bank"), ("Apple Card", "credit")):
            self.assertEqual(accounts_setup.guess_type({"name": name}), kind, name)

    def test_retirement_and_stock_accounts_are_investments_even_with_savings_in_the_name(self):
        for name in ("EXAMPLE CORP 401(K) SAVINGS AND INVESTMENT PLAN (1234)", "Rollover IRA (1234)", "Roth IRA",
                     "EXAMPLE ESPP (1234)", "RESTRICTED STOCK (1234)", "403(b) Plan", "401k", "Example Pension Plan"):
            self.assertEqual(accounts_setup.guess_type({"name": name, "org": "Example Investments"}), "brokerage", name)
        for name in ("Miramar Savings", "Spirit Checking", "Individual Checking", "Savings 4010"):
            self.assertEqual(accounts_setup.guess_type({"name": name, "org": "Example Investments"}), "bank", name)

    def test_where_the_name_says_nothing_the_banks_name_is_asked(self):
        for name, org, kind in (("Pat", "Apple Card (Updated Monthly)", "credit"), ("Account", "Example Investments", "brokerage"),
                                ("Cash", "Cash App", "bank"), ("Pat", "", "bank"), ("Everyday Checking", "Example Card Services", "bank"),
                                ("Rewards Visa", "Example Investments", "credit")):
            self.assertEqual(accounts_setup.guess_type({"name": name, "org": org}), kind, (name, org))

    def test_the_banks_name_goes_in_front_unless_it_is_already_there(self):
        self.assertEqual(accounts_setup.label("Example Bank", "Everyday Checking"), "Example Bank Everyday Checking")
        self.assertEqual(accounts_setup.label("Apple", "Apple Card"), "Apple Card")
        self.assertEqual(accounts_setup.label("EXAMPLE BANK", "Example Bank Savings"), "Example Bank Savings")
        self.assertEqual(accounts_setup.label("", "Savings"), "Savings")
        self.assertEqual(accounts_setup.label("Example Bank", ""), "Example Bank Account")
        self.assertEqual(accounts_setup.label(None, None), "Account")


class Propose(unittest.TestCase):
    def test_a_new_account_gets_a_guess_and_a_settled_one_keeps_what_was_said(self):
        mine = [{"id": "sf-1", "name": "Example Bank Old Card", "type": "bank"}]
        rows = accounts_setup.propose([listed(), listed(id="A2", name="Rewards Card"), listed(id="A3", name="Old Card", account="sf-1"),
                                       listed(id="A4", name="Left out", account="skip"), listed(id="A5", name="Trip Fund", currency="EUR"),
                                       listed(id="A6", name="Gone", account="sf-9"), listed(id="A7", name="Odd", currency="")], mine)
        self.assertEqual([(r["sf"], r["kind"], r["settled"], r["left_out"], r["usd"]) for r in rows],
                         [("A1", "bank", False, False, True), ("A2", "credit", False, False, True), ("A3", "bank", True, False, True),
                          ("A4", "skip", False, True, True),       # left out earlier: not being read, and still theirs to add
                          ("A5", "skip", False, False, False),
                          ("A6", "bank", False, False, True),      # matched to an account that is no longer here: asked about again
                          ("A7", "skip", False, False, False)])
        self.assertEqual(rows[0]["name"], "Example Bank Everyday Checking")
        self.assertEqual(rows[0]["org"], "Example Bank")


class Save(unittest.TestCase):
    def setUp(self):
        self.cfg = Path(tempfile.mkdtemp(prefix="accounts-setup-"))
        self.addCleanup(shutil.rmtree, self.cfg, ignore_errors=True)

    def rows(self, *accounts) -> list[dict]:
        return accounts_setup.propose(list(accounts), simplefin.my_accounts(self.cfg))

    def saved(self) -> dict:
        return {key: entry.get("account") for key, entry in simplefin.load_map(self.cfg).items()}

    def test_each_wanted_account_is_made_and_matched_and_the_rest_are_left_out(self):
        rows = self.rows(listed(), listed(id="A2", name="Rewards Card"), listed(id="A3", name="Trip Fund", currency="EUR"),
                         listed(id="A4", name="Brokerage"))
        read = accounts_setup.save(self.cfg, rows, {"A2": "credit", "A3": "bank", "A4": "skip"})
        self.assertEqual(read, 2)
        accounts = json.loads((self.cfg / "accounts.json").read_text(encoding="utf-8"))
        self.assertEqual(accounts, {"accounts": [
            {"id": "sf-1", "name": "Example Bank Everyday Checking", "institution": "Example Bank", "type": "bank", "folder": "sf-1"},
            {"id": "sf-2", "name": "Example Bank Rewards Card", "institution": "Example Bank", "type": "credit", "folder": "sf-2"}]})
        config.validate("accounts.json", accounts)    # the computer version reads the same file
        self.assertEqual(sorted(self.saved().values()), ["sf-1", "sf-2", "skip", "skip"])

    def test_numbers_go_on_from_the_accounts_already_made(self):
        accounts_setup.save(self.cfg, self.rows(listed(), listed(id="A2", name="Rewards Card")), {})
        before = simplefin.my_accounts(self.cfg)
        listed_now = [{**listed(), "account": "sf-1"}, {**listed(id="A2", name="Rewards Card"), "account": "sf-2"}, listed(id="A3", name="Savings")]
        rows = accounts_setup.propose(listed_now, before)
        self.assertEqual(accounts_setup.save(self.cfg, rows, {"A1": "credit", "A2": "skip", "A3": "bank"}), 1, "one account was made")
        after = simplefin.my_accounts(self.cfg)
        self.assertEqual(after[:2], before, "what was settled is not touched, whatever the screen sends back")
        self.assertEqual((after[2]["id"], after[2]["type"]), ("sf-3", "bank"))

    def test_an_account_left_out_can_be_added_later_and_its_history_is_asked_for(self):
        accounts_setup.save(self.cfg, self.rows(listed(), listed(id="A2", name="Rewards Card")), {"A2": "skip"})
        self.assertEqual(self.saved(), {"A1": "sf-1", "A2": "skip"})
        now = [{**listed(), "account": "sf-1"}, {**listed(id="A2", name="Rewards Card"), "account": "skip"}]
        rows = accounts_setup.propose(now, simplefin.my_accounts(self.cfg))
        self.assertEqual([(r["kind"], r["settled"], r["left_out"]) for r in rows], [("bank", True, False), ("skip", False, True)])
        # Left as it is, nothing is made and nothing written down changes.
        before = (self.cfg / "simplefin_map.json").read_bytes()
        self.assertEqual(accounts_setup.save(self.cfg, rows, {}), 0)
        self.assertEqual(accounts_setup.save(self.cfg, rows, {"A2": "skip"}), 0)
        self.assertEqual((self.cfg / "simplefin_map.json").read_bytes(), before)
        # Added, it becomes an account of the kind chosen, and the next sync brings its older history too.
        self.assertEqual(accounts_setup.save(self.cfg, rows, {"A2": "credit"}), 1)
        self.assertEqual(self.saved(), {"A1": "sf-1", "A2": "sf-2"})
        self.assertEqual(simplefin.my_accounts(self.cfg)[1]["type"], "credit")
        self.assertTrue(simplefin.load_map(self.cfg)["A2"]["load_history"])

    def test_a_choice_that_is_not_a_kind_leaves_the_account_out(self):
        rows = self.rows(listed(), listed(id="A2", name="Rewards Card"))
        self.assertEqual(accounts_setup.save(self.cfg, rows, {"A1": "<script>", "A2": "savings"}), 0)
        self.assertEqual(simplefin.my_accounts(self.cfg), [])
        self.assertEqual(set(self.saved().values()), {"skip"})

    def test_nothing_chosen_keeps_the_guesses(self):
        self.assertEqual(accounts_setup.save(self.cfg, self.rows(listed(), listed(id="A2", name="Rewards Card")), {}), 2)
        self.assertEqual([a["type"] for a in simplefin.my_accounts(self.cfg)], ["bank", "credit"])


class Synced(unittest.TestCase):
    """look.from_synced: the look at what bank sync brought in."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="synced-look-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.data, self.cfg = self.root / "data", self.root / "config"
        simplefin.save_access(self.data, phone_bank.KEY)
        simplefin.refresh_accounts(self.data, self.cfg, phone_bank.fetcher())
        with closing(db.connect(self.data / "finances.db")) as conn:
            state = simplefin.status(conn, self.data, self.cfg)
            accounts_setup.save(self.cfg, accounts_setup.propose(state["accounts"], []), {})
            simplefin.sync(conn, self.data, self.cfg, self.cfg / "rules.json", force=True, today=phone_bank.TODAY, fetcher=phone_bank.fetcher())
        self.mine = simplefin.my_accounts(self.cfg)

    def fingerprint(self) -> str:
        return hashlib.sha256((self.data / "finances.db").read_bytes()).hexdigest()

    def test_it_reads_the_saved_history_and_leaves_it_as_it_was(self):
        before = self.fingerprint()
        found = look.from_synced(self.data / "finances.db", self.mine, today=phone_bank.TODAY, work_dir=self.root / "work")
        self.assertEqual(self.fingerprint(), before, "the look marks card payments on a copy, never on what was saved")
        self.assertEqual(list((self.root / "work").iterdir()), [], "and the copy is gone when it is done")
        self.assertTrue(found["synced"])
        self.assertEqual(len(found["accounts"]), 8)
        self.assertGreater(len(found["subscriptions"]), 5)
        self.assertEqual({a["why"] for a in found["accounts"]}, {"you said so"})
        self.assertFalse(any(a["weak"] for a in found["accounts"]))

    def test_card_payments_it_finds_are_marked_on_the_copy_and_never_on_what_was_saved(self):
        # A bank that pays a card under a name the program does not know: the look works out that those are card
        # payments and marks them. That has to happen on its own copy. Without these two accounts nothing is marked,
        # and this test would pass whichever database the look wrote on.
        def day(text: str) -> int:
            return phone_bank._stamp(date.fromisoformat(text))

        paying = {"id": "ACT-PAYS", "conn_id": "c0", "name": "Riverbend Checking", "currency": "USD", "balance": "900.00",
                  "balance-date": day("2026-12-01"), "transactions": [
                      {"id": f"pays-{n}", "posted": day(when), "amount": "-137.00", "description": "HARBORLINE VISA ONLINE PAYMENT"}
                      for n, when in enumerate(("2026-10-16", "2026-11-16"))]}
        paid = {"id": "ACT-PAID", "conn_id": "c0", "name": "Harborline Visa Card", "currency": "USD", "balance": "-80.00",
                "balance-date": day("2026-12-01"), "transactions": [
                    {"id": f"paid-{n}", "posted": day(when), "amount": "137.00", "description": "ONLINE PAYMENT - THANK YOU"}
                    for n, when in enumerate(("2026-10-15", "2026-11-15"))]}
        data, cfg = self.root / "paying" / "data", self.root / "paying" / "config"
        bank = phone_bank.fetcher(extra=[paying, paid])
        simplefin.save_access(data, phone_bank.KEY)
        simplefin.refresh_accounts(data, cfg, bank)
        with closing(db.connect(data / "finances.db")) as conn:
            state = simplefin.status(conn, data, cfg)
            accounts_setup.save(cfg, accounts_setup.propose(state["accounts"], []), {})
            simplefin.sync(conn, data, cfg, cfg / "rules.json", force=True, today=phone_bank.TODAY, fetcher=bank)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM transactions WHERE description LIKE 'HARBORLINE VISA%' "
                                          "AND kind = 'spend'").fetchone()[0], 2, "as the bank sent them, they read as spending")
        before = hashlib.sha256((data / "finances.db").read_bytes()).hexdigest()
        found = look.from_synced(data / "finances.db", simplefin.my_accounts(cfg), today=phone_bank.TODAY, work_dir=self.root / "work")
        checking = next(a for a in found["accounts"] if a["name"].endswith("Riverbend Checking"))
        self.assertIn("2 payments, $274.00", checking["matched"][0], "the look did find and mark them")
        self.assertEqual(checking["moved_cents"], 2 * 13700)
        self.assertEqual(hashlib.sha256((data / "finances.db").read_bytes()).hexdigest(), before, "and what was saved is as it was")
        with closing(db.connect(data / "finances.db")) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM transactions WHERE description LIKE 'HARBORLINE VISA%' "
                                          "AND kind = 'spend'").fetchone()[0], 2)

    def test_its_page_speaks_of_accounts_and_history(self):
        found = look.from_synced(self.data / "finances.db", self.mine, today=phone_bank.TODAY)
        page = look_page.body(found, head=False)
        self.assertNotIn("<h1>", page)
        self.assertIn("from your bank", page)
        self.assertIn("Each account, and what it was taken to be.", page)
        self.assertIn("Accounts that are not connected, and anything older than the history your banks gave.", page)
        self.assertIn("This page only reads.", page)
        for phrase in ("these files", "the files", "Each file", "file was", "files it was given", "CSV"):
            self.assertNotIn(phrase, page)
        self.assertIn("<h1>A quick look at your money</h1>", look_page.body(found))
        self.assertIn("8 accounts,", look_page.body(found))

    def test_an_account_no_longer_listed_or_no_history_at_all_is_said_in_words(self):
        with self.assertRaisesRegex(ValueError, "an account this page no longer lists"):
            look.from_synced(self.data / "finances.db", self.mine[:3], today=phone_bank.TODAY)
        empty = self.root / "empty.db"
        db.connect(empty).close()
        with self.assertRaisesRegex(ValueError, "have not sent any transactions yet"):
            look.from_synced(empty, self.mine, today=phone_bank.TODAY)


if __name__ == "__main__":
    unittest.main()
