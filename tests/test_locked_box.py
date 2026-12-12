"""finlib/locked_box.py: each person's saved choices, locked with their own key. Everything here is made up, and the
database is a stand-in (locked_box.Kept) or a fake one: nothing is sent anywhere."""
from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from finlib import locked_box  # noqa: E402

try:
    import cryptography  # noqa: F401
    LOCKS = True
except ImportError:
    LOCKS = False

SECRET = "a made-up server secret, long enough to be used"
ALICE = "https://made-up-alice:alice-password@beta-bridge.simplefin.org/simplefin"
BOB = "https://made-up-bob:bob-password@beta-bridge.simplefin.org/simplefin"
CHOICES = {"v": 1, "budgets": {"Groceries": 300.0}, "subscriptions": {"netflix|account:<<ACT-2>>": {"status": "keep",
                                                                                                    "name": "Netflix"}}}


@unittest.skipUnless(LOCKS, "the cryptography package is not installed: pip install -r connector/requirements.txt")
class Locked(unittest.TestCase):
    def setUp(self):
        self.store = locked_box.Kept()
        self.box = locked_box.Box(self.store, SECRET)

    def test_what_is_saved_comes_back(self):
        self.assertIsNone(self.box.read(ALICE), "nothing is saved until something is")
        self.box.write(ALICE, CHOICES)
        self.assertEqual(self.box.read(ALICE), CHOICES)

    def test_the_database_holds_nothing_readable(self):
        self.box.write(ALICE, CHOICES)
        (name, (value, seconds)), = self.store.records.items()
        for word in ("made-up-alice", "alice-password", "Groceries", "netflix", "Netflix", "keep", "300"):
            self.assertNotIn(word, name + value, word)
        self.assertTrue(name.startswith("mc1:") and len(name) == 4 + 64, name)
        self.assertTrue(value.startswith("v1."))

    def test_without_the_servers_secret_it_does_not_open(self):
        self.box.write(ALICE, CHOICES)
        other = locked_box.Box(self.store, SECRET + " changed")
        self.assertIsNone(other.read(ALICE), "another secret files it under another name")
        stolen = dict(self.store.records)
        thief = locked_box.Box(locked_box.Kept(), SECRET + " changed")
        thief._store.records = {thief.name(ALICE): stolen[self.box.name(ALICE)]}
        self.assertIsNone(thief.read(ALICE), "and with the right name but the wrong secret, it does not open")

    def test_two_keys_never_see_each_others_choices(self):
        self.box.write(ALICE, CHOICES)
        self.assertIsNone(self.box.read(BOB))
        self.box.write(BOB, {"v": 1, "budgets": {"Dining": 50.0}})
        self.assertEqual(self.box.read(ALICE), CHOICES)
        self.assertEqual(self.box.read(BOB), {"v": 1, "budgets": {"Dining": 50.0}})
        self.assertEqual(len(self.store.records), 2)

    def test_a_record_copied_under_another_name_does_not_open(self):
        self.box.write(ALICE, CHOICES)
        self.store.records[self.box.name(BOB)] = self.store.records[self.box.name(ALICE)]
        self.assertIsNone(self.box.read(BOB), "the name is bound into the lock")

    def test_a_damaged_record_counts_as_nothing_saved(self):
        self.box.write(ALICE, CHOICES)
        name = self.box.name(ALICE)
        value, seconds = self.store.records[name]
        for broken in (value[:-2] + ("A" if value[-2] != "A" else "B") + value[-1], "v1.", "v2." + value[3:], "nonsense", ""):
            self.store.records[name] = (broken, seconds)
            self.assertIsNone(self.box.read(ALICE), broken[:12])

    def test_forget_deletes_it(self):
        self.box.write(ALICE, CHOICES)
        self.box.write(BOB, CHOICES)
        self.assertTrue(self.box.forget(ALICE))
        self.assertIsNone(self.box.read(ALICE))
        self.assertFalse(self.box.forget(ALICE), "nothing left to delete")
        self.assertEqual(self.box.read(BOB), CHOICES, "only that key's")

    def test_at_most_64_kb_and_gone_after_13_months_unsaved(self):
        with self.assertRaises(ValueError):
            self.box.write(ALICE, {"v": 1, "note": "x" * (64 * 1024)})
        self.assertEqual(self.store.records, {}, "nothing kept of a record too big")
        self.box.write(ALICE, CHOICES)
        (_value, seconds), = self.store.records.values()
        self.assertEqual(seconds, 396 * 24 * 3600)

    def test_every_save_is_locked_afresh(self):
        self.box.write(ALICE, CHOICES)
        first = self.store.records[self.box.name(ALICE)][0]
        self.box.write(ALICE, CHOICES)
        self.assertNotEqual(self.store.records[self.box.name(ALICE)][0], first, "a new nonce each time")


class Setup(unittest.TestCase):
    def test_a_short_secret_is_refused(self):
        with self.assertRaises(locked_box.Unavailable):
            locked_box.Box(locked_box.Kept(), "too short")

    def test_saving_is_off_unless_all_three_are_set(self):
        url, token = "https://made-up-db.upstash.io", "made-up-token"
        self.assertIsNone(locked_box.from_env({}))
        self.assertIsNone(locked_box.from_env({"MONEY_CHECK_SECRET": SECRET, "KV_REST_API_URL": url}))
        self.assertIsNone(locked_box.from_env({"KV_REST_API_URL": url, "KV_REST_API_TOKEN": token}))
        self.assertIsNone(locked_box.from_env({"MONEY_CHECK_SECRET": "short", "KV_REST_API_URL": url, "KV_REST_API_TOKEN": token}))
        self.assertIsInstance(locked_box.from_env({"MONEY_CHECK_SECRET": SECRET, "KV_REST_API_URL": url,
                                                   "KV_REST_API_TOKEN": token}), locked_box.Box)
        self.assertIsInstance(locked_box.from_env({"MONEY_CHECK_SECRET": SECRET, "UPSTASH_REDIS_REST_URL": url,
                                                   "UPSTASH_REDIS_REST_TOKEN": token}), locked_box.Box)

    def test_only_an_upstash_address_over_https(self):
        for url in ("http://made-up-db.upstash.io", "https://made-up-db.example.com", "https://user:pw@made-up-db.upstash.io",
                    "https://upstash.io.example.com", "", "not an address"):
            with self.assertRaises(locked_box.Unavailable, msg=url):
                locked_box.Upstash(url, "made-up-token")
        with self.assertRaises(locked_box.Unavailable):
            locked_box.Upstash("https://made-up-db.upstash.io", "")


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Database(unittest.TestCase):
    """What goes to Upstash, one command a request, and how what comes back is read."""

    def setUp(self):
        self.db = locked_box.Upstash("https://made-up-db.upstash.io/ignored-path", "made-up-token")
        self.sent = []
        self.reply = {"result": "OK"}

        def opened(request, timeout=None):
            self.sent.append((request.full_url, request.get_method(), dict(request.header_items()),
                              json.loads(request.data.decode("utf-8")), timeout))
            if isinstance(self.reply, Exception):
                raise self.reply
            return Answer(json.dumps(self.reply).encode("utf-8"))
        self.db._open = mock.Mock(open=opened)

    def test_commands(self):
        self.db.put("mc1:abc", "v1.xyz", 99)
        url, method, headers, command, timeout = self.sent[-1]
        self.assertEqual((url, method, command, timeout), ("https://made-up-db.upstash.io", "POST",
                                                           ["SET", "mc1:abc", "v1.xyz", "EX", "99"], locked_box.WAIT))
        self.assertEqual(headers["Authorization"], "Bearer made-up-token")
        self.reply = {"result": "v1.xyz"}
        self.assertEqual(self.db.get("mc1:abc"), "v1.xyz")
        self.reply = {"result": None}
        self.assertIsNone(self.db.get("mc1:abc"))
        self.reply = {"result": 1}
        self.assertTrue(self.db.drop("mc1:abc"))
        self.assertEqual(self.sent[-1][3], ["DEL", "mc1:abc"])

    def test_trouble_says_so_without_the_token(self):
        for reply in ({"error": "WRONGPASS made-up-token"}, urllib.error.URLError("down"), OSError("reset"), ["not", "a", "dict"]):
            self.reply = reply
            with self.assertRaises(locked_box.Unavailable) as caught:
                self.db.get("mc1:abc")
            self.assertNotIn("made-up-token", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
