"""Money Check remembering a person's choices (finlib/connector_settings.py, the save_my_settings, save_from_screens
and forget_me tools in finlib/connector.py) and the computer bringing them in (finlib/settings_import.py). The bank
is the made-up one in tests/phone_bank.py, and the database a stand-in in memory: nothing is sent anywhere."""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

import phone_bank  # noqa: E402
from finlib import connector, connector_settings, db, locked_box, screens_page, settings_import  # noqa: E402
from test_connector import KEY, KEY_WRITTEN, SHOWN, Case, unpacked  # noqa: E402
from test_connector_answers import OTHER_KEY, section  # noqa: E402

try:
    import cryptography  # noqa: F401
    LOCKS = True
except ImportError:
    LOCKS = False

SECRET = "a made-up server secret for these tests only"
ACCESS = connector.access_from(KEY)
NEEDS = unittest.skipUnless(LOCKS, "the cryptography package is not installed: pip install -r connector/requirements.txt")


class Memory(Case):
    def setUp(self):
        super().setUp()
        self.store = locked_box.Kept()
        patch = mock.patch.object(connector, "BOX", locked_box.Box(self.store, SECRET))
        patch.start()
        self.addCleanup(patch.stop)

    def saved(self) -> dict | None:
        return connector.BOX.read(ACCESS)

    def full(self, name, args=None, key=KEY, **more):
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                       "params": {"name": name, "arguments": args or {}}}, key=key, **more)
        self.assertEqual(status, 200)
        return out["result"]


class NotSetUp(Case):
    def test_without_a_box_nothing_is_saved_and_it_says_so(self):
        with mock.patch.object(connector, "BOX", None):
            text, wrong = self.call("save_my_settings", {"budgets": {"Groceries": 300}})
            self.assertTrue(wrong)
            self.assertIn("not set up on this copy", text)
            text, wrong = self.call("forget_me")
            self.assertFalse(wrong)
            self.assertIn("saved nothing", text)
            text, wrong = self.call("check_my_money")
            self.assertFalse(wrong)
            self.assertNotIn("SAVED CHOICES", text)
            self.assertNotIn("Your saved choices", self.send("GET", "/")[2].decode())


class Tools(Case):
    def test_the_tools_and_who_may_call_them(self):
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tools = {t["name"]: t for t in out["result"]["tools"]}
        self.assertEqual(sorted(tools), ["check_my_money", "daily_check", "find_payments", "forget_me", "list_my_accounts",
                                         "save_from_screens", "save_my_settings", "try_a_payment"])
        self.assertEqual(tools["save_from_screens"]["_meta"]["ui"]["visibility"], ["app"], "the screens' own, not Claude's")
        self.assertTrue(tools["forget_me"]["annotations"]["destructiveHint"])
        self.assertFalse(tools["save_my_settings"]["annotations"]["readOnlyHint"])
        self.assertIn("never the balances or the list of transactions", tools["save_my_settings"]["description"])


@NEEDS
class Saving(Memory):
    def test_each_kind_of_choice_is_kept_and_used_in_the_next_call(self):
        text, wrong = self.call("save_my_settings", {
            "leave_out": ["PNC Card"], "nicknames": {"Wells Fargo Checking": "Everyday checking"},
            "kinds": {"Fidelity Brokerage": "bank"}, "subscriptions": {"Netflix": "keep", "Hulu": "cancel"},
            "categories": {"Trader Joe's": "Dining"}, "budgets": {"Groceries": 300},
            "cards": {"Capital One Card (1)": {"due_date": "2026-12-20", "minimum": 35, "apr": 24.99, "autopay": "minimum",
                                               "pay_from": "Wells Fargo Checking"}}})
        self.assertFalse(wrong, text)
        self.assertIn("SAVED by Money Check", text)
        self.assertIn("the balances and the list of transactions are never part of the saved choices", text)
        kept = self.saved()
        self.assertEqual(sorted(kept), ["accounts", "budgets", "cards", "categories", "saved_on", "subscriptions", "v"])
        self.assertEqual(kept["budgets"], {"Groceries": 300.0})
        self.assertTrue(all(k.endswith(">>") and "|account:<<ACT-" in k for k in kept["subscriptions"]), kept["subscriptions"])
        self.assertEqual(kept["cards"][next(iter(kept["cards"]))]["pay_from"], "<<ACT-0>>", "kept by SimpleFIN's own ids")
        # a later chat: nothing passed, all of it used
        result = self.full("check_my_money")
        text, data = result["content"][0]["text"], unpacked(result)
        accounts = text[text.index("== ACCOUNTS"):text.index("\n\n", text.index("== ACCOUNTS"))]
        self.assertNotIn("PNC Card", accounts, "left out without being asked again")
        self.assertIn("Everyday checking", accounts)
        self.assertIn("== YOUR SAVED CHOICES ==", text)
        self.assertIn("- Everyday checking is a nickname for Wells Fargo Checking.", text)
        self.assertEqual({s["name"].split(" ·")[0]: s["status"] for s in data["recurring"]
                          if s["name"].startswith(("Netflix", "Hulu"))}, {"Netflix": "keep", "Hulu": "cancel"})
        groceries = next(r for r in data["health"]["budget"]["rows"] if r["category"] == "Groceries")
        self.assertEqual(groceries["limit_cents"], 30000)
        self.assertEqual({t["category"] for t in data["transactions"] if t["merchant"] == "Trader Joe's"}, {"Dining"})
        card = next(c for c in data["health"]["cards"] if c["name"] == "Capital One Card (1)")
        self.assertEqual((card["due_date"], card["minimum_cents"], card["apr"], card["apr_estimated"]),
                         ("2026-12-20", 3500, 24.99, False))
        # the old name still finds a renamed account
        text, wrong = self.call("try_a_payment", {"amount": 25, "account": "Wells Fargo Checking"})
        self.assertFalse(wrong, text)

    def test_the_account_list_says_what_a_check_will_do(self):
        before, wrong = self.call("list_my_accounts")
        self.assertFalse(wrong, before)
        self.assertNotIn("as you saved", before)
        said, wrong = self.call("save_my_settings", {
            "leave_out": ["PNC Card"], "nicknames": {"Wells Fargo Checking": "Everyday checking"},
            "kinds": {"Fidelity Brokerage": "bank"}})
        self.assertFalse(wrong, said)
        text, wrong = self.call("list_my_accounts")
        self.assertFalse(wrong, text)
        line = {row.split(":")[0][2:]: row for row in text.splitlines() if row.startswith("- ")}
        self.assertIn("LEFT OUT of money checks, as you saved", line["PNC Card"])
        self.assertIn("bank account (as you saved)", line["Fidelity Brokerage"])
        self.assertIn("the bank's is Wells Fargo Checking", line["Everyday checking"])
        self.assertNotIn("- Wells Fargo Checking:", text)
        self.assertIn("(a guess from its names)", line["Capital One Card (1)"], "nothing was said about this one")
        other, _wrong = self.call("list_my_accounts", key=OTHER_KEY)
        self.assertNotIn("as you saved", other, "another key's list knows nothing of these choices")

    def test_a_request_is_used_whole_or_not_at_all(self):
        self.call("save_my_settings", {"budgets": {"Groceries": 300}})
        before = self.saved()
        for bad in ({"budgets": {"Dining": 50}, "leave_out": ["No Such Bank"]},
                    {"subscriptions": {"Netflix": "keep", "Not A Real Service": "cancel"}},
                    {"categories": {"Trader Joe's": "Not a category"}},
                    {"budgets": {"Groceries": -5}}, {"kinds": {"PNC Card": "piggy bank"}},
                    {"nicknames": {"PNC Card": "x" * 61}}, {"nicknames": {"PNC Card": "Apple Card"}},
                    {"cards": {"Wells Fargo Checking": {"minimum": 10}}}, {"todos": {"Not a to-do": "done"}}, {}):
            text, wrong = self.call("save_my_settings", bad)
            self.assertTrue(wrong, f"{bad}: {text}")
            self.assertIn("nothing was saved" if bad else "Nothing was given", text.lower() if bad else text)
            self.assertEqual(self.saved(), before, bad)
        text, wrong = self.call("save_my_settings", {"leave_out": ["No Such Bank"]})
        self.assertIn("Wells Fargo Checking", text, "it lists the names it knows")

    def test_undoing_choices(self):
        self.call("save_my_settings", {"leave_out": ["PNC Card"], "subscriptions": {"Netflix": "keep"},
                                       "budgets": {"Groceries": 300}, "nicknames": {"PNC Card": "Old card"}})
        text, wrong = self.call("save_my_settings", {"include": ["Old card"], "subscriptions": {"Netflix": "undecided"},
                                                     "budgets": {"Groceries": None}, "nicknames": {"Old card": ""}})
        self.assertFalse(wrong, text)
        kept = self.saved()
        self.assertNotIn("subscriptions", kept)
        self.assertNotIn("budgets", kept)
        self.assertNotIn("accounts", kept, "nothing left about any account")
        accounts = self.call("check_my_money")[0]
        self.assertIn("- PNC Card:", accounts)

    def test_to_dos_done_and_put_off(self):
        result = self.full("check_my_money")
        text, data = result["content"][0]["text"], unpacked(result)
        self.assertIn("== TO DO ==", text, "Claude can name a to-do")
        first = data["health"]["actions"][0]
        self.assertIn(f"- {first['title']}", text)
        text, wrong = self.call("save_my_settings", {"todos": {first["title"]: "done"}})
        self.assertFalse(wrong, text)
        data = unpacked(self.full("check_my_money"))
        self.assertNotIn(first["id"], [a["id"] for a in data["health"]["actions"]], "done: off the list")
        self.assertIn(first["id"], [a["id"] for a in data["health"]["actions_hidden"]], "with its Undo")
        self.call("save_my_settings", {"todos": {first["title"]: "undo"}})
        data = unpacked(self.full("check_my_money"))
        self.assertIn(first["id"], [a["id"] for a in data["health"]["actions"]], "back on the list")
        self.call("save_my_settings", {"todos": {first["title"]: "later"}})
        self.assertNotIn(first["id"], [a["id"] for a in unpacked(self.full("check_my_money"))["health"]["actions"]])
        later = unpacked(self.full("check_my_money", today=phone_bank.TODAY + timedelta(days=1)))
        self.assertIn(first["id"], [a["id"] for a in later["health"]["actions"]], "put off until tomorrow, then back")

    def test_whats_new_since_the_last_check(self):
        self.call("save_my_settings", {"budgets": {"Groceries": 300}})
        self.assertNotIn("last_check", self.saved(), "a save is not a check")
        first = self.call("check_my_money", today=phone_bank.TODAY - timedelta(days=10))[0]
        self.assertNotIn("NEW SINCE", first)
        self.assertEqual(self.saved()["last_check"], (phone_bank.TODAY - timedelta(days=10)).isoformat())
        later = self.call("check_my_money")[0]
        self.assertIn("== NEW SINCE YOUR LAST CHECK ON ", later)
        self.assertRegex(later, r"- \d+ transactions? dated after it: \$[\d,.]+ out, \$[\d,.]+ in\. The biggest:")
        self.assertEqual(self.saved()["last_check"], phone_bank.TODAY.isoformat())

    def test_one_key_never_sees_anothers_choices(self):
        self.call("save_my_settings", {"budgets": {"Groceries": 300}})
        self.assertIsNone(connector.BOX.read(connector.access_from(OTHER_KEY)))
        self.assertEqual(len(self.store.records), 1)
        text, wrong = self.call("forget_me", key=OTHER_KEY)
        self.assertIn("nothing to delete", text)
        self.assertEqual(self.saved()["budgets"], {"Groceries": 300.0}, "another key's forget_me leaves it")

    def test_a_save_that_lands_during_a_check_is_not_lost(self):
        self.call("save_my_settings", {"budgets": {"Groceries": 300}})
        real_sync = connector.simplefin.sync

        def sync_while_a_tap_lands(*args, **kwargs):
            out = real_sync(*args, **kwargs)
            if not getattr(sync_while_a_tap_lands, "done", False):
                sync_while_a_tap_lands.done = True
                record = connector.BOX.read(ACCESS)
                record["budgets"]["Dining"] = 50.0
                connector.BOX.write(ACCESS, record)       # what another call saved in the middle of this one
            return out
        with mock.patch.object(connector.simplefin, "sync", sync_while_a_tap_lands):
            self.call("check_my_money", today=phone_bank.TODAY + timedelta(days=1))
        self.assertEqual(self.saved()["budgets"], {"Groceries": 300.0, "Dining": 50.0})
        self.assertEqual(self.saved()["last_check"], (phone_bank.TODAY + timedelta(days=1)).isoformat())

    def test_forget_me(self):
        self.call("save_my_settings", {"budgets": {"Groceries": 300}})
        text, wrong = self.call("forget_me")
        self.assertFalse(wrong)
        self.assertIn("deleted", text)
        self.assertIn(connector.HELD_STILL, text, "and it says what it does not delete: a read still in memory")
        self.assertEqual(self.store.records, {})
        self.assertNotIn("SAVED CHOICES", self.call("check_my_money")[0])
        self.assertEqual(self.store.records, {}, "a check makes no record of its own")

    def test_no_key_or_choice_in_the_database_or_the_answers(self):
        self.call("save_my_settings", {"budgets": {"Groceries": 300}, "subscriptions": {"Netflix": "keep"}})
        stored = json.dumps(self.store.records)
        for word in (*KEY_WRITTEN, "Groceries", "Netflix", "netflix"):
            self.assertNotIn(word, stored, word)
        for answer in self.said:
            for word in KEY_WRITTEN:
                self.assertNotIn(word, answer)

    def test_account_ids_hold_whatever_is_left_out(self):
        data = unpacked(self.full("check_my_money"))
        before = {s["name"]: s["key"] for s in data["recurring"]}
        data = unpacked(self.full("check_my_money", {"leave_out": ["Wells Fargo Checking", "Wells Fargo Card"]}))
        after = {s["name"]: s["key"] for s in data["recurring"]}
        self.assertTrue(after and all(before[name] == key for name, key in after.items()), "a choice stays with its account")

    def test_the_database_down_still_answers_a_check(self):
        self.call("save_my_settings", {"budgets": {"Groceries": 300}})

        def down(*args):
            raise locked_box.Unavailable("The database for saved choices did not answer.")
        with mock.patch.object(self.store, "get", down), mock.patch.object(self.store, "put", down):
            text, wrong = self.call("check_my_money")
            self.assertFalse(wrong)
            self.assertIn("Saved choices could not be read just now, so this answer does not use them, and an account "
                          "saved as left out is in it like any other: The database for saved choices did not answer.", text)
            text, wrong = self.call("save_my_settings", {"budgets": {"Dining": 50}})
            self.assertTrue(wrong)
            self.assertIn("The database for saved choices did not answer. Nothing was saved.", text)
        with mock.patch.object(self.store, "put", down):
            text, wrong = self.call("save_my_settings", {"budgets": {"Dining": 50}})
            self.assertTrue(wrong)
            self.assertIn("did not answer. It may not have been saved: a money check lists what is saved.", text)
        with mock.patch.object(self.store, "drop", down):
            text, wrong = self.call("forget_me")
            self.assertTrue(wrong)
            self.assertIn("did not answer. It may not have been deleted. Try again in a minute.", text)
        self.assertIsNotNone(self.saved(), "and what was saved is still there")


@NEEDS
class FromTheScreens(Memory):
    def test_a_tap_is_saved_and_the_screens_drawn_again(self):
        data = unpacked(self.full("check_my_money"))
        self.assertTrue(data["chat"]["saving"])
        netflix = next(s for s in data["recurring"] if s["name"].startswith("Netflix"))
        self.assertEqual(netflix["status"], "review")
        result = self.full("save_from_screens", {"path": "/api/status", "body": {"key": netflix["key"], "status": "keep"},
                                                 "asked": data["chat"]["asked"]})
        self.assertFalse(result["isError"], result["content"][0]["text"])
        again = unpacked(result)
        self.assertEqual(next(s for s in again["recurring"] if s["key"] == netflix["key"])["status"], "keep")
        self.assertEqual(list(self.saved()["subscriptions"].values())[0]["status"], "keep")

    def test_what_the_chat_left_out_stays_out_after_a_tap(self):
        data = unpacked(self.full("check_my_money", {"leave_out": ["PNC Card"]}))
        self.assertEqual(data["chat"]["asked"]["leave_out"], ["PNC Card"])
        netflix = next(s for s in data["recurring"] if s["name"].startswith("Netflix"))
        again = unpacked(self.full("save_from_screens", {"path": "/api/status", "body": {"key": netflix["key"], "status": "cancel"},
                                                         "asked": data["chat"]["asked"]}))
        self.assertNotIn("PNC Card", [a["name"] for a in again["accounts"]])
        self.assertNotIn("accounts", self.saved(), "for that chat only: not saved")

    def test_each_kind_of_tap(self):
        data = unpacked(self.full("check_my_money"))
        asked = data["chat"]["asked"]
        act = data["health"]["actions"][0]
        merchant = next(t for t in data["transactions"] if t["merchant"] == "Trader Joe's")["merchant_key"]
        for path, body in (("/api/action", {"id": act["id"], "status": "done", "title": act["title"], "transfer": None}),
                           ("/api/budget", {"limits": {"Groceries": 250}}),
                           ("/api/category", {"merchant_key": merchant, "category": "Dining"})):
            result = self.full("save_from_screens", {"path": path, "body": body, "asked": asked})
            self.assertFalse(result["isError"], f"{path}: {result['content'][0]['text']}")
        kept = self.saved()
        self.assertEqual(list(kept["todos"].values())[0]["status"], "done")
        self.assertEqual(kept["budgets"], {"Groceries": 250.0})
        self.assertEqual(kept["categories"][merchant]["category"], "Dining")

    def test_what_the_screens_cannot_save(self):
        for path, body in (("/api/settings", {}), ("/api/status", {"key": "", "status": "keep"}),
                           ("/api/status", {"key": "nothing|account:sf-1", "status": "keep"}),
                           ("/api/action", {"id": "x", "status": "maybe"})):
            result = self.full("save_from_screens", {"path": path, "body": body})
            self.assertTrue(result["isError"], path)
        self.assertIsNone(self.saved())


@NEEDS
class SetupPage(Memory):
    def post(self, path, body, site="same-origin"):
        return self.send("POST", path, {"host": "money.example", "sec-fetch-site": site}, body.encode("utf-8"))

    def test_download_and_delete_with_the_key(self):
        page = self.send("GET", "/")[2].decode()
        self.assertIn("the days of your last two money checks, locked with your own key. Your balances and your list of "
                      "transactions are never part of your saved choices.", page)
        self.assertIn('action="/settings/download"', page)
        status, head, out = self.post("/settings/download", f"key={SHOWN}")
        self.assertIn("has saved nothing for this key yet", out.decode())
        self.call("save_my_settings", {"budgets": {"Groceries": 300}})
        status, head, out = self.post("/settings/download", f"key={SHOWN}")
        self.assertEqual((status, head["Content-Type"]), (200, "application/json; charset=utf-8"))
        self.assertIn("attachment", head["Content-Disposition"])
        self.assertEqual(head["Cache-Control"], "no-store")
        sent = json.loads(out)
        self.assertEqual((sent["money_check_settings"], sent["saved"]["budgets"]), (1, {"Groceries": 300.0}))
        self.assertIn("Tick the box", self.post("/settings/forget", f"key={SHOWN}")[2].decode())
        self.assertIsNotNone(self.saved())
        said = self.post("/settings/forget", f"key={SHOWN}&sure=yes")[2].decode()
        self.assertIn("Deleted everything Money Check saved for this key.", said)
        self.assertIn("Deleting does not reach a read of your banks still in Money Check", said,
                      "and it says what Delete does not reach: a read still in memory")
        self.assertIsNone(self.saved())

    def test_refused_from_another_site_or_without_a_key(self):
        self.call("save_my_settings", {"budgets": {"Groceries": 300}})
        status, head, out = self.post("/settings/forget", f"key={SHOWN}&sure=yes", site="cross-site")
        self.assertEqual(status, 403)
        self.assertIsNotNone(self.saved())
        for body in ("key=", "key=not-a-key", f"key={phone_bank.TOKEN}"):
            self.assertIn("not a Money Check key", self.post("/settings/download", body)[2].decode())
        self.assertEqual(self.send("GET", "/settings/download")[0], 303)


class SaysOnlyWhatIsSo(Case):
    """What Money Check said until December 15, 2026 that its code did not do. None of it may come back in anything a
    person or Claude is shown: the setup page, the instructions, the tools, the answers and the screens."""

    NOT_SO = ("never written to a disk", "never written anywhere", "writes none of it down", "then lets it go",
              "works only at SimpleFIN", "Works on the free Claude plan", "run your own copy", "keeps only",
              "never keeps your balances", "never balances or payments", "kept no balances", "kept in memory for up to",
              "keeps each read in its memory", "held only in its memory", "unused for 13 months",
              "Account numbers are never included", "every account number and", "keeps nothing", "kept nothing",
              "keeps for this key", "never stored", "doesn't store your balances", "the days you made them",
              "so nothing was read", "can only read:", "can only read.", "It is read-only: it cannot",
              "the token is used up", "When this answer comes with", "Choices tapped there are saved",
              "right now, so nothing was sent", "Nothing was changed", "within 10 minutes of another Money Check call",
              "Read-only: where", "the choices save_my_settings saved", "puts the downloaded file",
              "Account numbers are left out. ", "had saved nothing for this key",
              "do not conclude that nothing needs attention", "sees the money check as screens",
              "the money check's rules", "a VERDICT by its rules", "the way the computer's daily money check does")

    def post(self, path, body):
        return self.send("POST", path, {"host": "money.example", "sec-fetch-site": "same-origin"}, body.encode("utf-8"))

    def shown(self) -> str:
        init = self.rpc({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "Anthropic", "version": "1.0.0"}}},
            key="")[2]["result"]["instructions"]
        tools = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})[2]["result"]["tools"]
        return "\n".join([screens_page.FOOTER, self.send("GET", "/")[2].decode(), init,
                          *(t["description"] for t in tools), self.call("check_my_money")[0],
                          self.call("daily_check")[0], self.call("list_my_accounts")[0],
                          self.call("find_payments", {"account": "Wolf Bank"})[0],
                          self.call("forget_me")[0], self.call("forget_me")[0],
                          self.post("/settings/forget", f"key={SHOWN}&sure=yes")[2].decode(),
                          self.post("/settings/download", f"key={SHOWN}")[2].decode(),
                          *(getattr(connector, name) for name in ("BROKEN", "ELSEWHERE", "MOVED", "UNREACHED", "BUSY",
                                                                  "SLOW", "NOT_OUR_TOKEN"))])

    def test_without_saving(self):
        with mock.patch.object(connector, "BOX", None):
            said = self.shown()
            page = self.send("GET", "/")[2].decode()
        for words in self.NOT_SO:
            self.assertNotIn(words, said)
        self.assertIn("Made for the free Claude plan. Not yet tried on a free account.", said)
        self.assertIn("sits in a temporary working folder on the server, which is deleted before the answer goes out", said)
        self.assertIn("then drops it at its next read or when its server stops", said)
        self.assertIn(connector.NO_SAVING_PAGE, said)
        self.assertNotIn("saved choices", page.split("Who you are trusting")[1], "no saving, so no word of saved choices")

    @NEEDS
    def test_with_saving(self):
        with mock.patch.object(connector, "BOX", locked_box.Box(locked_box.Kept(), SECRET)):
            saved = self.call("save_my_settings", {"budgets": {"Groceries": 300}})[0]
            said = saved + self.shown()
        for words in self.NOT_SO:
            self.assertNotIn(words, said)
        self.assertIn("They delete themselves 13 months after your last save or money check (a check that only peeks "
                      "doesn't count).", said)
        self.assertIn(connector.HELD_STILL, said)
        self.assertIn("Money Check has nothing saved for this key, so there was nothing to delete.", said)
        self.assertIn("Money Check has saved nothing for this key yet.", said)
        self.assertIn('No account is called "Wolf Bank", so this was not answered.', said)
        self.assertIn("Switching it off at SimpleFIN stops new reads, though what was read in the last 10 minutes can "
                      "still be used, and the key still opens your saved choices until you delete them.", said)

    def test_what_a_money_check_says_it_leaves_out(self):
        left = section(self.call("check_my_money")[0], "WHAT THIS LEAVES OUT")
        self.assertIn("- The SimpleFIN key, and every account number in this text, except any SimpleFIN wrote into what "
                      "it says. An investment account's name in the data for the screens can still end in its last "
                      "digits.", left)
        self.assertTrue(any("This answer normally also carries the data for Money Check's screens, whether or not the "
                            "chat shows them: as many recent transactions as fit, and those pass through Anthropic with "
                            "the answer." in line for line in left))
        left = section(self.call("check_my_money", {"balances": False})[0], "WHAT THIS LEAVES OUT")
        self.assertIn("- The SimpleFIN key, and every account number, except any SimpleFIN wrote into what it says.",
                      left, "no screens come without balances")
        self.assertFalse(any("screens" in line for line in left))
        left = section(self.call("daily_check")[0], "WHAT THIS LEAVES OUT")
        self.assertIn("- The SimpleFIN key, account numbers and the bank's own wording of each transaction. An investment "
                      "account's name, as SimpleFIN sends it, can still end in its last digits, and what SimpleFIN says "
                      "is passed on as it wrote it.", left)


class Computer(unittest.TestCase):
    """fin.py settings-import: a downloaded file into a computer's own dashboard, in a made-up computer folder."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="settings-import-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.config = self.root / "config"
        self.config.mkdir()
        (self.config / "accounts.json").write_text(json.dumps({"accounts": [
            {"id": "checking", "name": "Everyday Checking", "institution": "Made-up Bank", "type": "bank", "folder": "checking"},
            {"id": "visa", "name": "Made-up Visa", "institution": "Made-up Bank", "type": "credit", "folder": "visa"}]}))
        (self.config / "simplefin_map.json").write_text(json.dumps({"accounts": {
            "ACT-0": {"account": "checking"}, "ACT-2": {"account": "visa"}, "ACT-5": {"account": "skip"}}}))
        self.db = self.root / "finances.db"
        with db.connect(self.db) as conn:
            conn.commit()
        self.rules = self.config / "rules.json"
        self.saved = {
            "v": 1,
            "accounts": {"ACT-0": {"nickname": "Bills account"}, "ACT-5": {"left_out": True}},
            "cards": {"ACT-2": {"due_date": "2026-12-20", "minimum": 35, "apr": 24.99, "autopay": "minimum", "pay_from": "<<ACT-0>>"}},
            "subscriptions": {"netflix|account:<<ACT-2>>": {"status": "keep", "name": "Netflix", "on": "2026-12-10"},
                              "gym|account:<<ACT-9>>": {"status": "cancel", "name": "Gym", "on": "2026-12-10"}},
            "todos": {"calls:rates": {"status": "done", "title": "Ask for a lower rate", "on": "2026-12-10", "until": None}},
            "categories": {"made up market": {"category": "Dining", "name": "Made Up Market"}},
            "budgets": {"Groceries": 300.0}}

    def rows(self, sql):
        with sqlite3.connect(self.db) as conn:
            return conn.execute(sql).fetchall()

    def test_a_file_from_the_setup_page(self):
        path = self.root / "money-check-saved-choices.json"
        path.write_text(json.dumps({"money_check_settings": 1, "saved": self.saved}))
        self.assertEqual(settings_import.read(path), self.saved)
        for wrong in ({"saved": {}}, {"money_check_settings": 2, "saved": {}}, ["no"]):
            path.write_text(json.dumps(wrong))
            with self.assertRaises(settings_import.NotSettings):
                settings_import.read(path)

    def test_a_dry_run_changes_nothing(self):
        lines = settings_import.run(self.saved, config_dir=self.config, db_path=self.db, rules_path=self.rules, write=False)
        self.assertTrue(lines and all(l.startswith(("Would: ", "Left out on Money Check", "1 choice")) for l in lines), lines)
        self.assertEqual(self.rows("SELECT * FROM recurring_status"), [])
        self.assertFalse((self.config / "cards.json").exists())
        self.assertFalse((self.config / "budget.json").exists())

    def test_choices_go_where_the_dashboard_keeps_its_own(self):
        lines = settings_import.run(self.saved, config_dir=self.config, db_path=self.db, rules_path=self.rules,
                                    today=phone_bank.TODAY)
        self.assertEqual(self.rows("SELECT stream_key, status FROM recurring_status"), [("netflix|account:visa", "keep")])
        self.assertEqual([r[:2] for r in self.rows("SELECT id, status FROM action_status")], [("calls:rates", "done")])
        self.assertEqual(self.rows("SELECT merchant_key, category FROM merchant_rules"), [("made up market", "Dining")])
        self.assertEqual(json.loads((self.config / "budget.json").read_text())["limits"], {"Groceries": 300.0})
        card = json.loads((self.config / "cards.json").read_text())["cards"][0]
        self.assertEqual((card["account_id"], card["due_date"], card["minimum_due"], card["purchase_apr"], card["autopay_amount"]),
                         ("visa", "2026-12-20", 35.0, 24.99, 35.0))
        self.assertFalse(card.get("terms_unknown"), "known now")
        names = {a["id"]: a.get("nickname") for a in json.loads((self.config / "accounts.json").read_text())["accounts"]}
        self.assertEqual(names, {"checking": "Bills account", "visa": None})
        self.assertIn("1 choice is about accounts this computer does not have matched to SimpleFIN, so left as they are.", lines)
        again = settings_import.run(self.saved, config_dir=self.config, db_path=self.db, rules_path=self.rules,
                                    today=phone_bank.TODAY)
        self.assertFalse([l for l in again if l.startswith(("Netflix", "To-do", "Made Up Market"))], again)

    def test_a_newer_choice_made_here_stays(self):
        with sqlite3.connect(self.db) as conn:
            conn.execute("INSERT INTO recurring_status(stream_key, status, note, updated_at) VALUES(?, ?, ?, ?)",
                         ("netflix|account:visa", "cancel", None, "2026-12-11T09:00:00"))
        lines = settings_import.run(self.saved, config_dir=self.config, db_path=self.db, rules_path=self.rules)
        self.assertEqual(self.rows("SELECT status FROM recurring_status"), [("cancel",)])
        self.assertIn("Kept this computer's newer choice for Netflix.", lines)


class Keys(unittest.TestCase):
    """How choices name accounts: by SimpleFIN's own ids, so they hold from one read to the next."""

    def test_portable_and_back(self):
        sf_of, local_of = {"sf-3": "ACT-2", "sf-10": "ACT-9"}, {"ACT-2": "sf-3", "ACT-9": "sf-10"}
        self.assertEqual(connector_settings.portable_stream("netflix|account:sf-3", sf_of), "netflix|account:<<ACT-2>>")
        self.assertEqual(connector_settings.local_stream("netflix|account:<<ACT-2>>", local_of), "netflix|account:sf-3")
        self.assertIsNone(connector_settings.portable_stream("netflix|account:sf-4", sf_of))
        self.assertIsNone(connector_settings.local_stream("netflix|account:<<ACT-7>>", local_of))
        self.assertEqual(connector_settings.portable_stream("sf-3 cafe|account:sf-3", sf_of), "sf-3 cafe|account:<<ACT-2>>",
                         "only the account part")
        self.assertEqual(connector_settings.portable("transfer:sf-10:sf-3:2026-12-15", sf_of), "transfer:<<ACT-9>>:<<ACT-2>>:2026-12-15")
        self.assertEqual(connector_settings.local("transfer:<<ACT-9>>:<<ACT-2>>:2026-12-15", local_of), "transfer:sf-10:sf-3:2026-12-15")
        self.assertIsNone(connector_settings.local("minimum:<<ACT-7>>:2026-12-15", local_of))


if __name__ == "__main__":
    unittest.main()
