"""Currency isolation during bank sync; all accounts and amounts are synthetic."""
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from finlib import db, simplefin


TODAY = date(2026, 12, 3)
POSTED = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())
BALANCE_TIME = int(datetime(2026, 12, 3, tzinfo=timezone.utc).timestamp())
UNSUPPORTED = ("EUR", "CAD", "", "https://example.test/points")


def feed_account(account_id, currency="USD", amount="-12.34", balance="250.00"):
    return {"id": account_id, "conn_id": "synthetic-connection", "name": "Example " + account_id,
            "currency": currency, "balance": balance, "available-balance": balance,
            "balance-date": BALANCE_TIME,
            "transactions": [{"id": "purchase", "posted": POSTED, "amount": amount,
                              "description": "Example Books"}]}


class CurrencySyncIsolation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = self.root / "config"
        self.data = self.root / "data"
        self.cfg.mkdir()
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.write("cards.json", {"cards": []})
        self.write("balances.json", {"accounts": {}})
        for name, value in (("load_access", "synthetic-offline-connection"), ("is_connected", True)):
            guard = patch.object(simplefin, name, return_value=value)
            guard.start()
            self.addCleanup(guard.stop)

    def write(self, name, value):
        (self.cfg / name).write_text(json.dumps(value), encoding="utf-8")

    def read(self, name):
        return json.loads((self.cfg / name).read_text(encoding="utf-8"))

    def configure(self, account_ids):
        self.write("accounts.json", {"accounts": [
            {"id": key, "name": "Local " + key, "type": "bank", "folder": key} for key in account_ids]})
        simplefin.save_map(self.cfg, {key: {"account": key} for key in account_ids})

    def sync(self, accounts):
        return simplefin.sync(self.conn, self.data, self.cfg, self.cfg / "rules.json", today=TODAY,
                              fetcher=lambda *args: {"accounts": accounts})

    def next_fetch(self, accounts):
        # Exercise another local processing pass without making any bank request.
        self.conn.execute("DELETE FROM meta WHERE key = 'simplefin_last_sync'")
        return self.sync(accounts)

    def status(self):
        return simplefin.status(self.conn, self.data, self.cfg)

    def currency_messages(self, result):
        return [message for message in result["messages"] if message.get("code") == "account.currency"]

    def assert_currency_warnings(self, result, count):
        messages = self.currency_messages(result)
        self.assertEqual(len(messages), count)
        for message in messages:
            self.assertEqual(message["source"], "app")
            self.assertIn("USD", message["msg"])
            self.assertNotIn("https://", message["msg"])
            self.assertNotIn("example.test", message["msg"])
        return messages

    def test_mixed_currencies_only_import_usd_and_preserve_skipped_balances(self):
        foreign_ids = ["foreign-" + str(index) for index in range(len(UNSUPPORTED))]
        self.configure(["usd", *foreign_ids])
        previous = {
            "accounts": {key: 78.9 for key in foreign_ids},
            "posted": {key: 80 for key in foreign_ids},
            "as_of_by_account": {key: "2026-11-30T10:00:00" for key in foreign_ids},
            "source_by_account": {key: {"source": "you"} for key in foreign_ids},
            "pending": [{"account_id": key, "date": "2026-11-30", "amount_cents": -110,
                         "description": "Earlier pending item"} for key in foreign_ids],
        }
        self.write("balances.json", previous)
        result = self.sync([feed_account("usd"), *[
            feed_account(key, currency) for key, currency in zip(foreign_ids, UNSUPPORTED)]])
        self.assertEqual((result["accounts"], result["added"], result["unmatched"]), (1, 1, 0))
        self.assertIs(type(result["skipped_accounts"]), int)
        self.assertEqual(result["skipped_accounts"], len(UNSUPPORTED))
        self.assert_currency_warnings(result, len(UNSUPPORTED))
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT account_id, amount_cents FROM transactions")], [("usd", -1234)])
        balances = self.read("balances.json")
        self.assertEqual(balances["accounts"]["usd"], 250)
        for field in ("accounts", "posted", "as_of_by_account", "source_by_account"):
            self.assertEqual({key: balances[field][key] for key in foreign_ids}, previous[field])
        self.assertEqual(balances["pending"], previous["pending"])
        self.assert_currency_warnings(self.status(), len(UNSUPPORTED))

    def test_all_unsupported_does_not_mark_a_successful_import_or_write_balances(self):
        account_ids = ["foreign-" + str(index) for index in range(len(UNSUPPORTED))]
        self.configure(account_ids)
        before = {name: (self.cfg / name).read_bytes() for name in ("balances.json", "cards.json")}
        result = self.sync([feed_account(key, currency) for key, currency in zip(account_ids, UNSUPPORTED)])
        self.assertEqual((result["accounts"], result["added"], result["already_here"], result["unmatched"]), (0, 0, 0, 0))
        self.assertEqual(result["skipped_accounts"], len(UNSUPPORTED))
        self.assertIsNone(db.get_meta(self.conn, "simplefin_synced_once"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 0)
        for name, contents in before.items():
            self.assertEqual((self.cfg / name).read_bytes(), contents)
        self.assert_currency_warnings(result, len(UNSUPPORTED))

    def test_currency_change_blocks_corrections_and_remap_but_updates_usd(self):
        self.configure(["usd", "foreign", "target"])
        self.sync([feed_account("usd"), feed_account("foreign")])
        old_rows = [tuple(row) for row in self.conn.execute(
            "SELECT * FROM transactions WHERE account_id = 'foreign'")]
        old_sources = [tuple(row) for row in self.conn.execute(
            "SELECT * FROM transaction_sources WHERE transaction_id IN "
            "(SELECT id FROM transactions WHERE account_id = 'foreign')")]
        old_balances = self.read("balances.json")
        # A remap is pending, but unsupported currency must not move its history.
        simplefin.set_matches(self.cfg, {"foreign": "target", "target": "skip"})
        unsupported = feed_account("foreign", "EUR", amount="-999.00", balance="9999.00")
        unsupported["transactions"].append({"id": "new", "posted": POSTED, "amount": "-20.00",
                                             "description": "A new foreign purchase"})
        result = self.next_fetch([feed_account("usd", amount="-23.45", balance="350.00"), unsupported])
        self.assertEqual((result["accounts"], result["already_here"], result["skipped_accounts"]), (1, 1, 1))
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT * FROM transactions WHERE account_id = 'foreign'")], old_rows)
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT * FROM transaction_sources WHERE transaction_id IN "
            "(SELECT id FROM transactions WHERE account_id = 'foreign')")], old_sources)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions WHERE account_id = 'target'").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT amount_cents FROM transactions WHERE account_id = 'usd'").fetchone()[0], -2345)
        balances = self.read("balances.json")
        for field in ("accounts", "posted", "as_of_by_account", "source_by_account"):
            self.assertEqual(balances[field]["foreign"], old_balances[field]["foreign"])
        self.assertNotIn("target", balances["accounts"])
        self.assertEqual(balances["accounts"]["usd"], 350)
        mapping = simplefin.load_map(self.cfg)
        entry = next(value for value in mapping.values() if value.get("source_id") == "foreign")
        self.assertEqual(entry["previous_account"], "foreign")

    def test_currency_warning_survives_throttle_and_clears_after_mapping_skip(self):
        self.configure(["usd", "foreign"])
        self.sync([feed_account("usd"), feed_account("foreign", "EUR")])
        fetcher = Mock(side_effect=AssertionError("A throttled check must not fetch"))
        skipped = simplefin.sync(self.conn, self.data, self.cfg, self.cfg / "rules.json", today=TODAY, fetcher=fetcher)
        self.assertTrue(skipped["skipped"])
        fetcher.assert_not_called()
        self.assert_currency_warnings(self.status(), 1)
        simplefin.set_matches(self.cfg, {"foreign": "skip"})
        self.assert_currency_warnings(self.status(), 0)

    def test_skipped_card_retains_its_balance_date_provenance_and_terms(self):
        self.configure(["usd", "foreign"])
        accounts = self.read("accounts.json")
        accounts["accounts"][1]["type"] = "credit"
        self.write("accounts.json", accounts)
        self.write("cards.json", {"cards": [{"account_id": "foreign", "purchase_apr": 19,
                                             "minimum": 25, "limit": 2500}]})
        self.sync([feed_account("usd"), feed_account("foreign", balance="300.00")])
        old_card = self.read("cards.json")["cards"][0]
        result = self.next_fetch([feed_account("usd", balance="350.00"),
                                  feed_account("foreign", "CAD", balance="9999.00")])
        self.assertEqual((result["accounts"], result["skipped_accounts"]), (1, 1))
        self.assertEqual(self.read("cards.json")["cards"][0], old_card)
        self.assertEqual(self.read("balances.json")["accounts"]["usd"], 350)

    def test_changed_rules_only_recategorize_successfully_processed_accounts(self):
        self.configure(["usd", "foreign"])
        self.sync([feed_account("usd"), feed_account("foreign")])
        old_foreign = [tuple(row) for row in self.conn.execute(
            "SELECT * FROM transactions WHERE account_id = 'foreign'")]
        self.write("rules.json", {"rules": [{"match": "Example Books", "name": "Renamed Bookshop",
                                              "category": "Shopping"}]})
        result = self.next_fetch([feed_account("usd"), feed_account("foreign", "EUR")])
        self.assertEqual((result["accounts"], result["skipped_accounts"]), (1, 1))
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT * FROM transactions WHERE account_id = 'foreign'")], old_foreign)
        self.assertEqual(tuple(self.conn.execute(
            "SELECT merchant, merchant_key, category, kind FROM transactions WHERE account_id = 'usd'").fetchone()),
            ("Renamed Bookshop", "renamed-bookshop", "Shopping", "spend"))

    def test_all_unsupported_preserves_existing_rows_when_rules_change(self):
        self.configure(["first", "second"])
        self.sync([feed_account("first"), feed_account("second")])
        old_rows = [tuple(row) for row in self.conn.execute("SELECT * FROM transactions ORDER BY id")]
        self.write("rules.json", {"rules": [{"match": "Example Books", "name": "Renamed Bookshop",
                                              "category": "Shopping"}]})
        result = self.next_fetch([feed_account("first", "EUR"), feed_account("second", "CAD")])
        self.assertEqual((result["accounts"], result["skipped_accounts"]), (0, 2))
        self.assertEqual([tuple(row) for row in self.conn.execute("SELECT * FROM transactions ORDER BY id")], old_rows)

    def test_currency_warning_clears_after_a_later_usd_fetch(self):
        self.configure(["usd", "foreign"])
        self.sync([feed_account("usd"), feed_account("foreign", "CAD")])
        result = self.next_fetch([feed_account("usd"), feed_account("foreign")])
        self.assertEqual((result["accounts"], result["skipped_accounts"]), (2, 0))
        self.assert_currency_warnings(result, 0)
        self.assert_currency_warnings(self.status(), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 2)

    def test_direct_import_still_rejects_every_unsupported_currency(self):
        self.conn.execute("INSERT INTO accounts(id, name, type) VALUES('foreign', 'Example foreign', 'bank')")
        for currency in UNSUPPORTED:
            with self.subTest(currency=currency):
                account = simplefin.normalize({"accounts": [feed_account("foreign", currency)]})[0][0]
                with self.assertRaises(simplefin.SimpleFinError):
                    simplefin.import_account(self.conn, "foreign", account, {}, TODAY)
                self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
