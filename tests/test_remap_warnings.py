"""App warnings use account names without exposing internal ids; all data is invented."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import fin
from finlib import config, db, importer, report, simplefin


class RemapWarningNames(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = self.root / "config"
        self.cfg.mkdir()
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.ident = "internal-checking-key"
        self.accounts = [
            {"id": self.ident, "name": "Household Checking", "type": "bank", "folder": "Checking"},
            {"id": "other-key", "name": "Rainy Day Savings", "type": "bank", "folder": "Savings"},
        ]
        self.write("accounts.json", {"accounts": self.accounts})
        self.write("cards.json", {"cards": []})
        importer.sync_accounts(self.conn, self.accounts, self.root / "inbox")

    def write(self, filename, value):
        (self.cfg / filename).write_text(json.dumps(value), encoding="utf-8")

    def test_legacy_warning_uses_current_account_name_in_status_and_report(self):
        self.write("balances.json", {"accounts": {self.ident: 80}, "remap_warnings": {
            self.ident: self.ident + ": Confirm the saved balance after the account remap."}})
        with patch.object(simplefin, "is_connected", return_value=False):
            messages = simplefin.status(self.conn, self.root / "data", self.cfg)["messages"]
        expected = "Household Checking: Confirm the saved balance after the account remap."
        self.assertEqual(messages, [{"source": "app", "code": "account.remap", "msg": expected}])
        quality = report.build(self.conn, config_dir=self.cfg)["health"]["data_quality"]
        self.assertIn(expected, quality["warnings"])
        self.assertNotIn(self.ident + ": Confirm the saved balance after the account remap.", quality["warnings"])
        self.assertEqual(quality["status"], "unknown")
        self.accounts[0]["name"] = "Renamed Checking"
        self.write("accounts.json", {"accounts": self.accounts})
        self.assertTrue(simplefin._remap_messages(self.cfg)[0]["msg"].startswith("Renamed Checking:"))

    def test_new_warning_is_stored_without_id_and_renders_a_readable_name(self):
        self.write("balances.json", {"accounts": {self.ident: 80}})
        account = {"id": "remote", "source_identity": "sf:synthetic", "name": "Example Bank",
                   "balance_cents": 10000, "available_cents": 10000,
                   "balance_date": "2026-12-03T09:00:00", "pending": []}
        simplefin._apply_balances(self.cfg, [(account, self.accounts[1], {"previous_account": self.ident})], date(2026, 12, 3))
        balances = json.loads((self.cfg / "balances.json").read_text(encoding="utf-8"))
        self.assertNotIn(self.ident, balances["remap_warnings"][self.ident])
        message = simplefin._remap_messages(self.cfg)[0]
        self.assertEqual(message["source"], "app")
        self.assertTrue(message["msg"].startswith("Household Checking:"))

    def test_removed_account_uses_readable_fallback_without_internal_id(self):
        messages = config.remap_warnings({"removed-id": "removed-id: Confirm the saved balance."}, [])
        self.assertEqual(messages, ["Previously matched account: Confirm the saved balance."])

    def test_sync_cli_distinguishes_app_notices_from_provider_messages(self):
        result = {"skipped": False, "added": 1, "accounts": 1, "already_here": 0, "unmatched": 0,
                  "messages": [{"source": "app", "code": "account.remap", "msg": "Household Checking needs confirmation."},
                               {"source": "simplefin", "code": "con.auth", "msg": "Example Bank needs a sign-in."}]}
        output = io.StringIO()
        with patch.object(fin, "ROOT", self.root), patch.object(simplefin, "is_connected", return_value=True), \
                patch.object(simplefin, "sync", return_value=result), redirect_stdout(output):
            fin.cmd_sync(SimpleNamespace(force=False))
        self.assertIn("WARNING: Household Checking needs confirmation.", output.getvalue())
        self.assertIn("SimpleFIN says: Example Bank needs a sign-in.", output.getvalue())
        self.assertNotIn("SimpleFIN says: Household", output.getvalue())


if __name__ == "__main__":
    unittest.main()
