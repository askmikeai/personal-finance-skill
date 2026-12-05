"""One-time provenance upgrades use only invented ledgers in temporary databases."""
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from finlib import db


class ProvenanceMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "ledger.db"
        with closing(sqlite3.connect(self.path)) as conn:
            conn.executescript(db.SCHEMA)
            conn.execute("INSERT INTO accounts(id, name, type) VALUES('checking', 'Example Checking', 'bank')")
            conn.commit()

    def add_transaction(self, conn, uid, source_file):
        return conn.execute(
            "INSERT INTO transactions(uid, account_id, date, description, merchant, merchant_key, "
            "amount_cents, category, kind, source_file) VALUES(?, 'checking', '2026-11-01', "
            "'Example Shop', 'Example Shop', 'example-shop', -1200, 'Other', 'spend', ?)",
            (uid, source_file)).lastrowid

    def test_upgrade_from_main_adopts_csv_and_manual_rows_without_guessing_bank_ids(self):
        with closing(sqlite3.connect(self.path)) as conn:
            csv = self.add_transaction(conn, "csv-old", "checking/old.csv")
            manual = self.add_transaction(conn, "manual-old", None)
            self.add_transaction(conn, "bank-old", "simplefin:remote")
            conn.execute("DROP TABLE source_matches")
            conn.execute("DROP TABLE transaction_sources")
            conn.commit()
        with closing(db.connect(self.path)) as conn:
            self.assertEqual([tuple(row) for row in conn.execute(
                "SELECT * FROM transaction_sources ORDER BY source_uid")],
                [("csv:csv-old", csv, "csv", "checking"), ("csv:manual-old", manual, "csv", "checking")])
            self.assertEqual(db.get_meta(conn, db.PROVENANCE_MIGRATION), "1")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 3)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_matches").fetchone()[0], 0)

    def test_intermediate_schema_keeps_aliases_and_backfills_their_links(self):
        with closing(sqlite3.connect(self.path)) as conn:
            row = self.add_transaction(conn, "paired", "checking/old.csv")
            sources = [("csv:paired", row, "csv", "original-account"),
                       ("csv:corrected-alias", row, "csv", "original-account"),
                       ("sf:scoped-bank", row, "simplefin", "scoped-connection")]
            conn.executemany("INSERT INTO transaction_sources VALUES(?, ?, ?, ?)", sources)
            conn.execute("DROP TABLE source_matches")
            conn.commit()
        with closing(db.connect(self.path)) as conn:
            self.assertEqual([tuple(row) for row in conn.execute(
                "SELECT * FROM transaction_sources ORDER BY source_uid")], sorted(sources))
            self.assertEqual([tuple(row) for row in conn.execute(
                "SELECT * FROM source_matches ORDER BY csv_source_uid")],
                [("sf:scoped-bank", "csv:corrected-alias"), ("sf:scoped-bank", "csv:paired")])

    def test_existing_remap_links_between_separate_rows_are_preserved(self):
        with closing(sqlite3.connect(self.path)) as conn:
            csv = self.add_transaction(conn, "original", "checking/old.csv")
            bank = self.add_transaction(conn, "remapped", "simplefin:remote")
            conn.executemany("INSERT INTO transaction_sources VALUES(?, ?, ?, ?)",
                             [("csv:original", csv, "csv", "checking"),
                              ("sf:remapped", bank, "simplefin", "scoped-connection")])
            conn.execute("INSERT INTO source_matches VALUES('sf:remapped', 'csv:original')")
            conn.commit()
        with closing(db.connect(self.path)) as conn:
            self.assertEqual([tuple(row) for row in conn.execute("SELECT * FROM source_matches")],
                             [("sf:remapped", "csv:original")])

    def test_reconnect_does_not_scan_ledger_or_provenance_or_write_data(self):
        with closing(db.connect(self.path)):
            pass
        real_connect = sqlite3.connect
        statements = []

        def guarded_connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            conn.set_trace_callback(statements.append)
            conn.set_authorizer(lambda action, table, *unused: sqlite3.SQLITE_DENY
                                if action == sqlite3.SQLITE_READ and table in
                                {"transactions", "transaction_sources", "source_matches"} else sqlite3.SQLITE_OK)
            return conn

        with patch("finlib.db.sqlite3.connect", guarded_connect), closing(db.connect(self.path)) as conn:
            self.assertEqual(conn.total_changes, 0)
            self.assertFalse(conn.in_transaction)
        self.assertFalse(any(sql.startswith(("BEGIN", "INSERT", "UPDATE", "DELETE", "COMMIT")) for sql in statements))

    def test_failed_backfill_rolls_back_sources_and_marker_then_retries(self):
        with closing(sqlite3.connect(self.path)) as conn:
            row = self.add_transaction(conn, "paired", "checking/old.csv")
            conn.execute("INSERT INTO transaction_sources VALUES('sf:paired', ?, 'simplefin', 'scoped')", (row,))
            conn.executescript("CREATE TRIGGER reject_match BEFORE INSERT ON source_matches BEGIN "
                               "SELECT RAISE(ABORT, 'synthetic migration failure'); END;")
            conn.commit()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic migration failure"):
            db.connect(self.path)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT source_uid FROM transaction_sources").fetchall(), [("sf:paired",)])
            self.assertEqual(conn.execute("SELECT value FROM meta WHERE key = ?", (db.PROVENANCE_MIGRATION,)).fetchall(), [])
            conn.execute("DROP TRIGGER reject_match")
            conn.commit()
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(db.get_meta(conn, db.PROVENANCE_MIGRATION), "1")
            self.assertEqual([tuple(row) for row in conn.execute("SELECT * FROM source_matches")],
                             [("sf:paired", "csv:paired")])

    def test_concurrent_first_connections_run_backfills_once(self):
        with closing(sqlite3.connect(self.path)) as conn:
            self.add_transaction(conn, "csv-old", "checking/old.csv")
            conn.commit()
        barrier = threading.Barrier(2)
        real_connect = sqlite3.connect
        statements = []

        def concurrent_connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            waited = False

            def trace(sql):
                nonlocal waited
                statements.append(sql)
                if not waited and sql.startswith("SELECT value FROM meta WHERE key"):
                    waited = True
                    barrier.wait(timeout=5)

            conn.set_trace_callback(trace)
            return conn

        def upgrade():
            with closing(db.connect(self.path)) as conn:
                return db.get_meta(conn, db.PROVENANCE_MIGRATION), conn.execute(
                    "SELECT COUNT(*) FROM transaction_sources").fetchone()[0]

        with patch("finlib.db.sqlite3.connect", concurrent_connect), ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: upgrade(), range(2)))
        self.assertFalse(barrier.broken)
        self.assertEqual(results, [("1", 1), ("1", 1)])
        self.assertEqual(sum(sql.startswith("INSERT OR IGNORE INTO transaction_sources") for sql in statements), 1)
        self.assertEqual(sum(sql.startswith("INSERT OR IGNORE INTO source_matches") for sql in statements), 1)


if __name__ == "__main__":
    unittest.main()
