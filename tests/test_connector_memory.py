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
from finlib import budget, choices, connector, connector_settings, db, locked_box, settings_export, settings_import  # noqa: E402
from test_connector import KEY, KEY_WRITTEN, SHOWN, Case, unpacked  # noqa: E402
from test_connector_answers import OTHER_KEY  # noqa: E402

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
            self.assertIn("kept nothing", text)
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
        self.assertIn("never balances or payments", tools["save_my_settings"]["description"])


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
        self.assertIn("never balances or payments", text)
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

    def test_a_limit_the_dashboard_would_not_take_is_refused_and_never_stops_a_check(self):
        self.assertEqual(connector_settings.MOST_LIMIT, budget.MAX_LIMIT)
        text, wrong = self.call("save_my_settings", {"budgets": {"Groceries": budget.MAX_LIMIT + 1}})
        self.assertTrue(wrong, text)
        self.assertIsNone(self.saved())
        connector.BOX.write(ACCESS, {"v": 1, "budgets": {"Groceries": budget.MAX_LIMIT + 1, "Dining": 250.0}})   # kept before the rule
        result = self.full("check_my_money")
        self.assertFalse(result["isError"], result["content"][0]["text"][:300])
        limits = {r["category"]: r.get("limit_cents") for r in unpacked(result)["health"]["budget"]["rows"]}
        self.assertEqual((limits["Dining"], limits.get("Groceries")), (25000, None))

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
            raise locked_box.Unavailable("The database for saved choices did not answer. Nothing was saved or read.")
        with mock.patch.object(self.store, "get", down), mock.patch.object(self.store, "put", down):
            text, wrong = self.call("check_my_money")
            self.assertFalse(wrong)
            self.assertIn("Saved choices could not be read just now", text)
            text, wrong = self.call("save_my_settings", {"budgets": {"Dining": 50}})
            self.assertTrue(wrong)
            self.assertIn("did not answer", text)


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
        self.assertIn("Money Check keeps only your choices, locked with your own key. It never keeps your balances or payments.", page)
        self.assertIn('action="/settings/download"', page)
        status, head, out = self.post("/settings/download", f"key={SHOWN}")
        self.assertIn("keeps nothing for this key yet", out.decode())
        self.call("save_my_settings", {"budgets": {"Groceries": 300}})
        status, head, out = self.post("/settings/download", f"key={SHOWN}")
        self.assertEqual((status, head["Content-Type"]), (200, "application/json; charset=utf-8"))
        self.assertIn("attachment", head["Content-Disposition"])
        self.assertEqual(head["Cache-Control"], "no-store")
        sent = json.loads(out)
        self.assertEqual((sent["money_check_settings"], sent["saved"]["budgets"]), (1, {"Groceries": 300.0}))
        self.assertIn("Tick the box", self.post("/settings/forget", f"key={SHOWN}")[2].decode())
        self.assertIsNotNone(self.saved())
        self.assertIn("Deleted everything", self.post("/settings/forget", f"key={SHOWN}&sure=yes")[2].decode())
        self.assertIsNone(self.saved())

    def test_refused_from_another_site_or_without_a_key(self):
        self.call("save_my_settings", {"budgets": {"Groceries": 300}})
        status, head, out = self.post("/settings/forget", f"key={SHOWN}&sure=yes", site="cross-site")
        self.assertEqual(status, 403)
        self.assertIsNotNone(self.saved())
        for body in ("key=", "key=not-a-key", f"key={phone_bank.TOKEN}"):
            self.assertIn("not a Money Check key", self.post("/settings/download", body)[2].decode())
        self.assertEqual(self.send("GET", "/settings/download")[0], 303)


@NEEDS
class Upload(Memory):
    """The setup page's "Upload my saved choices": a file from a computer into what is kept for a key."""
    FILE = {"v": 1, "saved_on": "2026-11-30",
            "accounts": {"ACT-0": {"nickname": "Bills account"}, "ACT-77": {"left_out": True}},
            "subscriptions": {"netflix|account:<<ACT-2>>": {"status": "keep", "name": "Netflix", "on": "2026-11-30"}},
            "todos": {"calls:rates": {"status": "done", "title": "Ask for a lower rate", "on": "2026-11-30", "until": None}},
            "categories": {"trader joe's": {"category": "Dining", "name": "Trader Joe's"}},
            "budgets": {"Groceries": 300.0}}

    def upload(self, saved=None, *, key=SHOWN, site="same-origin", raw=None, wrap=True, **more):
        if raw is None:
            raw = json.dumps({"money_check_settings": 1, "made": "2026-11-30", "saved": self.FILE if saved is None else saved}
                             if wrap else saved).encode("utf-8")
        edge = "----made-up-form-edge"
        body = (f'--{edge}\r\nContent-Disposition: form-data; name="key"\r\n\r\n{key}\r\n'
                f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="choices.json"\r\n'
                "Content-Type: application/json\r\n\r\n").encode("utf-8") + raw + f"\r\n--{edge}--\r\n".encode("utf-8")
        status, _head, out = self.send("POST", "/settings/upload", {
            "host": "money.example", "sec-fetch-site": site, "content-type": f"multipart/form-data; boundary={edge}"}, body, **more)
        return status, out.decode("utf-8")

    def test_a_file_from_a_computer_is_kept_and_used(self):
        self.assertIn('action="/settings/upload"', self.send("GET", "/")[2].decode())
        status, page = self.upload()
        self.assertEqual(status, 200)
        self.assertIn("Saved 6 choices from the file.", page)
        self.assertIn("names 1 account SimpleFIN does not list for this key", page)
        kept = self.saved()
        self.assertEqual({part: kept[part] for part in connector_settings.PARTS if part in kept},
                         {part: self.FILE[part] for part in connector_settings.PARTS if part in self.FILE})
        self.assertEqual(kept["saved_on"], phone_bank.TODAY.isoformat())
        self.assertEqual([a for a in self.asked if a[0] == ACCESS][0][1:], (None, None, True), "one request, no transactions")
        text, wrong = self.call("check_my_money")
        self.assertFalse(wrong, text)
        self.assertIn("- Bills account is a nickname for Wells Fargo Checking.", text)
        self.assertIn("- Keep: Netflix.", text)
        status, page = self.upload()
        self.assertIn("Nothing in the file was new", page)

    def test_what_money_check_has_that_is_newer_stays(self):
        self.call("save_my_settings", {"subscriptions": {"Netflix": "cancel"}, "budgets": {"Groceries": 450}})   # on Dec 1
        key = next(iter(self.saved()["subscriptions"]))
        older = {"v": 1, "saved_on": "2026-11-30", "budgets": {"Groceries": 300.0, "Dining": 200.0},
                 "subscriptions": {key: {"status": "keep", "name": "Netflix", "on": "2026-11-30"}}}
        status, page = self.upload(older)
        self.assertIn("Saved 1 choice from the file. 2 were left as Money Check has them", page)
        kept = self.saved()
        self.assertEqual((kept["subscriptions"][key]["status"], kept["budgets"]), ("cancel", {"Groceries": 450.0, "Dining": 200.0}))
        newer = {**older, "saved_on": "2026-12-02", "subscriptions": {key: {"status": "keep", "name": "Netflix", "on": "2026-12-02"}}}
        self.upload(newer)
        kept = self.saved()
        self.assertEqual((kept["subscriptions"][key]["status"], kept["budgets"]["Groceries"]), ("keep", 300.0))

    def test_what_this_page_downloads_goes_back_in(self):
        self.call("save_my_settings", {
            "leave_out": ["PNC Card"], "kinds": {"Fidelity Brokerage": "bank"}, "subscriptions": {"Netflix": "keep"},
            "cards": {"Capital One Card (1)": {"due_date": "2026-12-20", "minimum": 35, "autopay": "minimum",
                                               "pay_from": "Wells Fargo Checking"}}})
        self.call("check_my_money")
        before = self.saved()
        sent = self.send("POST", "/settings/download", {"host": "money.example", "sec-fetch-site": "same-origin"},
                         f"key={SHOWN}".encode())[2]
        connector.BOX.forget(ACCESS)
        status, page = self.upload(raw=sent)
        self.assertIn("Saved 4 choices from the file.", page)
        after = self.saved()
        self.assertEqual({k: v for k, v in after.items() if k in connector_settings.PARTS},
                         {k: v for k, v in before.items() if k in connector_settings.PARTS})
        self.assertNotIn("last_check", after, "the days of the last checks are not taken from a file")

    def test_from_another_site_nothing_is_read(self):
        status, page = self.upload(site="cross-site")
        self.assertEqual(status, 403)
        self.assertIn("sent from another website", page)
        self.assertIsNone(self.saved())
        self.assertEqual(self.asked, [], "and SimpleFIN was not asked")

    def test_only_a_key_simplefin_knows_gets_a_record(self):
        for key in ("", "not-a-key", phone_bank.TOKEN):
            status, page = self.upload(key=key)
            self.assertIn("not a Money Check key", page)

        def turned_away(access, start=None, end=None, balances_only=False):
            from finlib.simplefin import SimpleFinError
            raise SimpleFinError("SimpleFIN did not accept this key.")
        status, page = self.upload(key=OTHER_KEY.split()[1], fetcher=turned_away)
        self.assertIn("SimpleFIN did not accept this key. Nothing was saved.", page)
        self.assertEqual(self.store.records, {}, "a made-up key leaves nothing in the database")

    def test_a_file_that_is_too_big_is_turned_away(self):
        big = {"v": 1, "todos": {f"calls:{n}": {"status": "done", "title": "x" * 190, "on": "2026-11-30", "until": None}
                                 for n in range(260)}}
        size = len(json.dumps({"money_check_settings": 1, "made": "2026-11-30", "saved": big}))
        self.assertTrue(connector.MAX_UPLOAD < size < connector.MAX_UPLOAD_BODY - 1000, size)   # the file's own limit, not the request's
        status, page = self.upload(big)
        self.assertEqual(status, 413)
        self.assertIsNone(self.saved())
        self.assertEqual(self.asked, [], "turned away before SimpleFIN is asked")
        status, _head, _out = self.send("POST", "/settings/upload", {"host": "money.example", "sec-fetch-site": "same-origin"},
                                        b" " * (connector.MAX_UPLOAD_BODY + 1))
        self.assertEqual(status, 413)
        status, _head, _out = self.send("POST", "/settings/download", {"host": "money.example", "sec-fetch-site": "same-origin"},
                                        b" " * (connector.MAX_BODY + 1))
        self.assertEqual(status, 413, "the bigger size is for the upload only")

    def test_only_choices_can_be_put_in(self):
        good = self.FILE
        wrong = [
            {**good, "balances": {"ACT-0": 1234.56}},
            {**good, "transactions": [{"date": "2026-11-20", "amount": -17.31, "description": "NETFLIX.COM"}]},
            {**good, "accounts": {"ACT-0": {"nickname": "Bills account", "balance": 1234.56}}},
            {**good, "cards": {"ACT-2": {"due_date": "2026-12-20", "balance": 250}}},
            {**good, "subscriptions": {"netflix|account:<<ACT-2>>": {"status": "keep", "name": "Netflix", "on": "2026-11-30",
                                                                    "charges": [17.31, 17.31]}}},
            {**good, "subscriptions": {"netflix": {"status": "keep", "name": "Netflix", "on": "2026-11-30"}}},
            {**good, "todos": {"calls:rates": {"status": "done", "title": "x", "on": "2026-11-30", "until": None, "why": "owes 250"}}},
            {**good, "todos": {"calls:rates": {"status": "done", "title": "x" * 201, "on": "2026-11-30", "until": None}}},
            {**good, "categories": {"trader joe's": {"category": "Made-up category", "name": "Trader Joe's"}}},
            {**good, "budgets": {"Groceries": 10 ** 9}},
            {**good, "budgets": {"Rent": 900}},
            {**good, "v": 2},
            {k: v for k, v in good.items() if k != "v"},
            ["not", "a", "form"],
        ]
        for n, saved in enumerate(wrong):
            status, page = self.upload(saved)
            self.assertEqual(status, 400, n)
            self.assertIn("so nothing was saved", page, n)
        for raw in (b"not json", b'{"money_check_settings": 1, "saved": {"v": 1, "budgets": {"Groceries": NaN}}}', b"\xff\xfe"):
            self.assertEqual(self.upload(raw=raw)[0], 400, raw)
        status, page = self.upload({"money_check_settings": 1, "saved": good, "history": []}, wrap=False)
        self.assertEqual(status, 400)
        self.assertIsNone(self.saved())
        self.assertEqual(self.asked, [], "a file that is turned away costs no request to SimpleFIN")

    def test_without_saving_set_up(self):
        with mock.patch.object(connector, "BOX", None):
            status, page = self.upload()
        self.assertIn("Saving choices is not set up", page)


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
        with db.connect(self.db) as conn:      # two payees this computer has payments from; the gym it has none from
            conn.executemany("INSERT INTO accounts(id, name, institution, type, folder) VALUES(?, ?, 'Made-up Bank', ?, ?)",
                             [("checking", "Everyday Checking", "bank", "checking"), ("visa", "Made-up Visa", "credit", "visa")])
            conn.executemany(
                "INSERT INTO transactions(uid, account_id, date, description, merchant, merchant_key, amount_cents, category, kind) "
                "VALUES(?, 'visa', '2026-11-20', ?, ?, ?, ?, ?, 'spend')",
                [("u1", "NETFLIX.COM", "Netflix", "netflix", -1731, "Subscriptions"),
                 ("u2", "MADE UP MARKET 12", "Made Up Market", "made up market", -4182, "Groceries")])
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


    def test_a_choice_about_a_payee_this_computer_does_not_have_is_said_not_written(self):
        saved = {"v": 1, "subscriptions": {"made up streaming|account:<<ACT-2>>": {"status": "cancel", "name": "Made Up Streaming", "on": "2026-12-10"}},
                 "categories": {"somewhere else": {"category": "Dining", "name": "Somewhere Else"}}}
        lines = settings_import.run(saved, config_dir=self.config, db_path=self.db, rules_path=self.rules)
        self.assertEqual(self.rows("SELECT * FROM recurring_status") + self.rows("SELECT * FROM merchant_rules"), [])
        self.assertEqual(len(lines), 1)
        self.assertIn("no payee by that name: Made Up Streaming; Somewhere Else.", lines[0])

    def test_a_note_written_here_stays_when_a_file_changes_the_choice(self):
        with sqlite3.connect(self.db) as conn:
            conn.execute("INSERT INTO recurring_status(stream_key, status, note, updated_at) VALUES(?, ?, ?, ?)",
                         ("netflix|account:visa", "cancel", "shared with a roommate", "2026-12-01T09:00:00"))
        settings_import.run(self.saved, config_dir=self.config, db_path=self.db, rules_path=self.rules)
        self.assertEqual(self.rows("SELECT status, note FROM recurring_status"), [("keep", "shared with a roommate")])

    def test_this_computers_choices_go_out_as_they_came_in(self):
        settings_import.run(self.saved, config_dir=self.config, db_path=self.db, rules_path=self.rules, today=phone_bank.TODAY)
        out, notes = settings_export.build(config_dir=self.config, db_path=self.db, today=phone_bank.TODAY)
        self.assertEqual(notes, [])
        self.assertEqual(out["accounts"], {"ACT-0": {"nickname": "Bills account"}, "ACT-5": {"left_out": True}})
        self.assertEqual(out["cards"], self.saved["cards"])
        self.assertEqual({k: v["status"] for k, v in out["subscriptions"].items()}, {"netflix|account:<<ACT-2>>": "keep"})
        self.assertEqual(out["subscriptions"]["netflix|account:<<ACT-2>>"]["name"], "Netflix")
        self.assertEqual({k: (v["status"], v["title"]) for k, v in out["todos"].items()}, {"calls:rates": ("done", "Ask for a lower rate")})
        self.assertEqual(({k: v["category"] for k, v in out["categories"].items()}, out["budgets"]),
                         ({"made up market": "Dining"}, self.saved["budgets"]))
        from finlib import categorize
        checked = connector_settings.checked(out, set(categorize.CATEGORY_GROUPS), set(budget.flexible_categories()))
        self.assertEqual({p: checked.get(p) for p in connector_settings.PARTS}, {p: out.get(p) for p in connector_settings.PARTS},
                         "what the export writes is what the upload takes")
        path = settings_export.write(out, self.root / "out.json", phone_bank.TODAY)
        self.assertEqual(settings_import.read(path), out)
        self.assertTrue(any("Keep: Netflix" in line for line in settings_export.describe(out, self.config, phone_bank.TODAY)))

    def test_the_export_holds_no_balance_and_says_what_it_cannot_carry(self):
        accounts = json.loads((self.config / "accounts.json").read_text())["accounts"]
        accounts.append({"id": "store-card", "name": "Made-up Store Card", "institution": "Made-up Store", "type": "credit", "folder": "store"})
        (self.config / "accounts.json").write_text(json.dumps({"accounts": accounts}))
        (self.config / "cards.json").write_text(json.dumps({"cards": [
            {"account_id": "visa", "name": "Made-up Visa", "balance": 613.27, "credit_line": 4000, "due_date": "2026-12-20",
             "minimum_due": 35, "autopay_amount": 613.27, "autopay_date": "2026-12-20", "pay_from": "checking"},
            {"account_id": "store-card", "name": "Made-up Store Card", "balance": 88.4, "due_date": "2026-12-22", "minimum_due": 29,
             "autopay_amount": None, "pay_from": "checking"}]}))
        with db.connect(self.db) as conn:
            choices.set_subscription(conn, "netflix|account:store-card", "cancel")
            choices.set_subscription(conn, "netflix|account:visa|1731", "keep")
            choices.set_todo(conn, "minimum:store-card:2026-12-22", "done", title="Pay the store card")
            choices.set_todo(conn, "transfer:checking:visa:2026-12-15", "done", title="Move money",
                             transfer=choices.transfer_info("checking", "visa", 5000, "2026-12-01"))
            conn.commit()
        out, notes = settings_export.build(config_dir=self.config, db_path=self.db, today=phone_bank.TODAY)
        self.assertEqual(out["cards"], {"ACT-2": {"due_date": "2026-12-20", "minimum": 35, "credit_limit": 4000,
                                                   "autopay": "full balance", "pay_from": "<<ACT-0>>"}})
        self.assertEqual(list(out["subscriptions"]), ["netflix|account:<<ACT-2>>|1731"])
        self.assertEqual(out["todos"]["transfer:<<ACT-0>>:<<ACT-2>>:2026-12-15"]["transfer"],
                         {"from": "<<ACT-0>>", "to": "<<ACT-2>>", "amount_cents": 5000, "date": "2026-12-01"})
        text = json.dumps(out)
        for figure in ("613.27", "88.4", "17.31", "41.82", "store-card"):
            self.assertNotIn(figure, text)
        self.assertIn("Card details for Made-up Store Card are not in the file: it is not matched to SimpleFIN here.", notes)
        self.assertIn("2 choices are about accounts not matched to SimpleFIN here, so not in the file. Match them on the "
                      "dashboard first to carry them.", notes)
        back = settings_import.run(out, config_dir=self.config, db_path=self.db, rules_path=self.rules, today=phone_bank.TODAY)
        self.assertFalse([l for l in back if "Netflix" in l or "To-do" in l], back)


class Dashboard(unittest.TestCase):
    """The same choices through finlib/choices.py, as the dashboard's own buttons make them."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="choices-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.conn = db.connect(self.root / "finances.db")
        self.addCleanup(self.conn.close)

    def test_one_way_to_write_each_choice(self):
        choices.set_subscription(self.conn, "netflix|account:visa", "cancel", "shared with a roommate")
        choices.set_subscription(self.conn, "netflix|account:visa", "keep")
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT status, note FROM recurring_status")],
                         [("keep", "shared with a roommate")])
        choices.set_todo(self.conn, "calls:rates", "later", title="Ask for a lower rate", today=phone_bank.TODAY)
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT status, until FROM action_status")],
                         [("later", (phone_bank.TODAY + timedelta(days=1)).isoformat())])
        choices.set_todo(self.conn, "calls:rates", "done", title="Ask for a lower rate")
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT status, until FROM action_status")], [("done", None)])
        choices.set_todo(self.conn, "calls:rates", "undo")
        self.assertEqual(list(self.conn.execute("SELECT * FROM action_status")), [])
        with self.assertRaises(choices.Refused):
            choices.set_todo(self.conn, "calls:rates", "someday")
        choices.set_category(self.conn, "made up market", "Dining")
        choices.set_category(self.conn, "made up market", "Groceries")
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT merchant_key, category FROM merchant_rules")],
                         [("made up market", "Groceries")])

    def test_nothing_else_writes_them(self):
        """finlib/choices.py is the one place: no other file of the program writes these tables."""
        import re
        writes = re.compile(r"(INSERT\s+(OR\s+REPLACE\s+)?INTO|UPDATE|DELETE\s+FROM)\s+(recurring_status|action_status|merchant_rules)\b", re.I)
        found = sorted(f.name for f in (Path(__file__).resolve().parents[1] / "finlib").glob("*.py")
                       if f.name != "choices.py" and writes.search(f.read_text(encoding="utf-8")))
        self.assertEqual(found, [])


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
        self.assertEqual(connector_settings.portable_stream("netflix|account:sf-3|1731", sf_of), "netflix|account:<<ACT-2>>|1731",
                         "a payee that bills one account at two prices")
        self.assertEqual(connector_settings.local_stream("netflix|account:<<ACT-2>>|1731", local_of), "netflix|account:sf-3|1731")


if __name__ == "__main__":
    unittest.main()
