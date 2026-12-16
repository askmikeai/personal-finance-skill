"""Money Check's answers besides the money check itself: find_payments, try_a_payment, the card details a person
gives (cards), the FORECAST section of a money check, and the few minutes a read is kept in memory (connector._Hold).

Everything runs against the made-up bank in phone_bank.py, through the same requests Claude sends."""
from __future__ import annotations

import base64
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import phone_bank  # noqa: E402
from finlib import connector, connector_answers  # noqa: E402
from test_connector import DIGITS, KEY, Case, unpacked  # noqa: E402

RAW = sorted({t["description"] for a in phone_bank.payload()["accounts"] for t in a["transactions"]
              if re.search(r"[#*0-9]", t["description"])})       # the bank's own wording, which is never passed on
OTHER_KEY = "Basic " + base64.b64encode(b"made-up-user:another-made-up-password").decode("ascii")


def section(text: str, title: str) -> list[str]:
    """The lines of one == SECTION == of an answer."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"== {title} =="))
    out = []
    for line in lines[start + 1:]:
        if line.startswith("== ") or not line.strip():
            break
        out.append(line)
    return out


class FindPayments(Case):
    def test_a_shop_is_found_however_its_name_is_typed_and_totalled(self):
        for words in ("trader joes", "Trader Joe's", "TRADER  joe"):
            text, wrong = self.call("find_payments", {"words": words})
            self.assertFalse(wrong, text)
            self.assertTrue(text.startswith("PAYMENTS FOUND: 11 of the 245 transactions in this read, Sep 6, 2026 to "
                                            "Nov 30, 2026."), text[:200])
            self.assertEqual(section(text, "BY PAYEE"), ["- Trader Joe's: 11 payments, $697.08 out"])
            rows = section(text, "EACH PAYMENT")
            self.assertEqual(len(rows), 11)
            self.assertTrue(all(" · Trader Joe's · -$" in row for row in rows), rows)
            self.assertEqual(rows[0], "- Nov 30, 2026 · Trader Joe's · -$79.50 · Bank of America Card · Groceries")
        self.assertEqual(section(text, "BY MONTH"), ["- Sep 2026: 3 payments, $158.05 out",
                                                     "- Oct 2026: 3 payments, $243.02 out",
                                                     "- Nov 2026: 5 payments, $296.01 out"])

    def test_the_filters_all_apply_together(self):
        text, wrong = self.call("find_payments", {"types": ["spending"], "direction": "out", "from": "2026-11-01",
                                                  "to": "2026-11-15", "at_least": 20, "at_most": 100})
        self.assertFalse(wrong, text)
        self.assertIn('Searched for: from Nov 1, 2026; to Nov 15, 2026; at least $20.00; at most $100.00; spending only; '
                      'money out only.', text)
        rows = section(text, "EACH PAYMENT")
        self.assertTrue(rows)
        for row in rows:
            when, _payee, amount, _account, _category = row[2:].split(" · ")
            self.assertRegex(when, r"^Nov ([1-9]|1[0-5]), 2026$")
            cents = round(float(amount.lstrip("-+$").replace(",", "")) * 100)
            self.assertTrue(amount.startswith("-") and 2000 <= cents <= 10000, row)
        text, _ = self.call("find_payments", {"category": "groceries"})
        self.assertTrue(all(row.endswith(" · Groceries") for row in section(text, "EACH PAYMENT")))
        text, _ = self.call("find_payments", {"types": ["income"]})
        self.assertTrue(all(" · +$" in row for row in section(text, "EACH PAYMENT")))

    def test_one_account_by_its_name_and_a_name_no_account_has(self):
        text, wrong = self.call("find_payments", {"account": "bank of america card"})
        self.assertFalse(wrong, text)
        rows = section(text, "EACH PAYMENT")
        self.assertTrue(rows and all(" · Bank of America Card · " in row for row in rows))
        text, wrong = self.call("find_payments", {"account": "My savings"})
        self.assertTrue(wrong)
        self.assertIn('No account is called "My savings"', text)
        self.assertIn("Capital One Card (1)", text)

    def test_nothing_found_says_what_there_is(self):
        text, wrong = self.call("find_payments", {"words": "llama rental"})
        self.assertFalse(wrong)
        self.assertIn("PAYMENTS FOUND: 0 of the 245", text)
        self.assertIn("Nothing matches. Categories in this read: ", text)
        self.assertIn("Groceries", text)

    def test_two_hundred_are_listed_and_all_are_totalled(self):
        text, wrong = self.call("find_payments", {})
        self.assertFalse(wrong)
        self.assertEqual(len([row for row in section(text, "EACH PAYMENT") if row.startswith("- ")]), 200)
        self.assertIn("(These are the newest 200 of 245. The totals above count all of them.", text)
        counted = sum(int(re.match(r"- [^:]+: (\d+) payments?", line).group(1)) for line in section(text, "BY MONTH"))
        self.assertEqual(counted, 245)

    def test_no_account_number_raw_wording_or_person_unless_asked(self):
        text, wrong = self.call("find_payments", {})
        self.assertFalse(wrong)
        for raw in RAW:
            self.assertNotIn(raw, text)
        for digits in DIGITS:
            self.assertNotIn(digits, text)
        self.assertNotIn("Jordan", text)
        self.assertNotIn("JORDAN", text)
        text, _ = self.call("find_payments", {"words": "zelle"})
        self.assertTrue(section(text, "EACH PAYMENT"))
        self.assertTrue(all(" · Zelle to a person · " in row for row in section(text, "EACH PAYMENT")))
        text, _ = self.call("find_payments", {"words": "zelle", "people": True})
        self.assertIn("Jordan Lee", text)
        self.assertNotIn("a person ·", text)

    def test_a_wrong_filter_is_refused_before_anything_is_asked(self):
        for args, says in (({"from": "12/01/2026"}, "from must be a day written YYYY-MM-DD"),
                           ({"from": "2026-12-01", "to": "2026-11-01"}, "from must be on or before to"),
                           ({"types": ["food"]}, "types must be a list of: spending, income, transfers, investing"),
                           ({"direction": "sideways"}, "direction must be one of: out, in, both"),
                           ({"at_least": -5}, "at_least must be a number from 0"),
                           ({"words": 7}, "words must be text"),
                           ({"leave_out": "Wells Fargo Card"}, "leave_out must be a list of account names")):
            text, wrong = self.call("find_payments", args)
            self.assertTrue(wrong, args)
            self.assertIn(says, text)
        self.assertEqual(self.asked, [], "a wrong filter costs none of SimpleFIN's requests")

    def test_an_account_left_out_stays_out(self):
        text, wrong = self.call("find_payments", {"leave_out": ["Bank of America Card"]})
        self.assertFalse(wrong, text)
        self.assertNotIn("Bank of America Card", text)
        self.assertNotIn("Trader Joe's", text, "its payments are all on the card that was left out")

    def test_the_answer_is_text_only(self):
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                       "params": {"name": "find_payments", "arguments": {"words": "netflix"}}})
        self.assertEqual(status, 200)
        self.assertNotIn("_meta", out["result"])


class TryAPayment(Case):
    def test_a_payment_that_fits(self):
        text, wrong = self.call("try_a_payment", {"amount": 1500, "date": "2026-12-10", "label": "new laptop"})
        self.assertFalse(wrong, text)
        self.assertTrue(text.startswith("WHAT IF: $1,500.00 goes out of Wells Fargo Checking on Thu, Dec 10, 2026 "
                                        "(new laptop).\nIn short: With it, Wells Fargo Checking is expected to stay above "
                                        "$0 through Mon, Feb 1, 2027."), text[:300])
        self.assertIn("AVAILABLE TO SPEND until payday on Tue, Dec 15, 2026, before everyday spending: $5,006.88 now, "
                      "$3,506.88 with it.", text)
        self.assertIn("- Lowest expected balance: $4,096.89 on Sun, Dec 13, 2026 now; $2,596.89 on Sun, Dec 13, 2026 "
                      "with it.", text)
        self.assertIn("- First day below $0: none now; none with it.", text)

    def test_a_monthly_payment_that_does_not(self):
        text, wrong = self.call("try_a_payment", {"amount": 4800, "date": "2026-12-10", "monthly": True})
        self.assertFalse(wrong, text)
        self.assertIn("on Thu, Dec 10, 2026, then the same day each month.", text)
        self.assertIn("In short: With it, Wells Fargo Checking is expected to go below $0 on Thu, Dec 10, 2026; "
                      "without it, it isn't.", text)
        self.assertIn("- First day below $0: none now; Thu, Dec 10, 2026 with it.", text)
        once, _ = self.call("try_a_payment", {"amount": 4800, "date": "2026-12-10"})
        low = lambda t: re.search(r"Lowest expected balance: .*? now; (-?\$[\d,.]+)", t).group(1)
        self.assertNotEqual(low(once), low(text), "every month costs more than once")

    def test_the_money_check_itself_is_not_changed_by_a_try(self):
        before, _ = self.call("check_my_money")
        self.call("try_a_payment", {"amount": 900, "date": "2026-12-04"})
        after, _ = self.call("check_my_money")
        self.assertEqual(section(before, "FORECAST"), section(after, "FORECAST"))

    def test_what_cannot_be_tried(self):
        for args, says in (({"amount": 50, "account": "Capital One Card (1)"},
                            "Capital One Card (1) is not a bank account with a forecast"),
                           ({"amount": 50, "date": "2026-11-20"}, "try_a_payment looks ahead"),
                           ({"amount": 50, "date": "2027-06-01"}, "The forecast reaches Feb 1, 2027"),
                           ({"amount": 0}, "amount must be the payment in dollars, more than 0"),
                           ({"amount": True}, "amount must be the payment in dollars"),
                           ({}, "amount must be the payment in dollars")):
            text, wrong = self.call("try_a_payment", args)
            self.assertTrue(wrong, args)
            self.assertIn(says, text)

    def test_monthly_days_keep_to_each_month(self):
        from datetime import date
        self.assertEqual(connector_answers.monthly(date(2027, 1, 31), date(2027, 4, 30)),
                         [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)])
        self.assertEqual(connector_answers.monthly(date(2026, 12, 10), date(2026, 12, 9)), [])


class Cards(Case):
    DETAILS = {"Capital One Card (1)": {"due_date": "2026-12-08", "minimum": 35, "autopay": "minimum", "apr": 24.99,
                                        "credit_limit": 3000}}

    def screens(self, args=None) -> dict:
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                       "params": {"name": "check_my_money", "arguments": args or {}}})
        self.assertEqual(status, 200)
        self.assertFalse(out["result"]["isError"], out["result"]["content"][0]["text"])
        return out["result"]

    def test_what_the_person_says_goes_into_the_cards_and_the_forecast(self):
        plain = unpacked(self.screens())
        given = unpacked(self.screens({"cards": self.DETAILS}))
        card = next(c for c in given["health"]["cards"] if c["name"] == "Capital One Card (1)")
        self.assertEqual((card["terms_unknown"], card["minimum_cents"], card["apr"], card["limit_cents"],
                          card["autopay_cents"], card["due_date"]), (False, 3500, 24.99, 300000, 3500, "2026-12-08"))
        payment = [e for e in given["health"]["bills"]["events"] if e["name"] == "Capital One Card (1) payment"]
        self.assertEqual([(e["date"], e["amount_cents"]) for e in payment][:2], [("2026-12-08", -3500), ("2027-01-08", -3500)])
        self.assertEqual({given["accounts"][[a["id"] for a in given["accounts"]].index(e["account_id"])]["name"]
                          for e in payment}, {"Wells Fargo Checking"}, "the only bank account pays it")
        before = plain["health"]["spend"]["periods"][0]["available_cents"]
        self.assertEqual(given["health"]["spend"]["periods"][0]["available_cents"], before - 3500)
        other = next(c for c in given["health"]["cards"] if c["name"] == "Capital One Card (2)")
        self.assertTrue(other["terms_unknown"], "a card nothing was said about stays unknown")
        text = self.screens({"cards": self.DETAILS})["content"][0]["text"]
        self.assertIn("except what the person gave (cards)", text)

    def test_autopay_nobody_mentioned_is_unknown_not_off(self):
        given = unpacked(self.screens({"cards": {"Capital One Card (1)": {"apr": 24.99}}}))
        card = next(c for c in given["health"]["cards"] if c["name"] == "Capital One Card (1)")
        self.assertTrue(card["autopay_unknown"])
        self.assertNotIn("No autopay", [f["text"] for f in card["flags"]])
        self.assertFalse([a for a in given["health"]["actions"] if a["id"].startswith("autopay:")])
        # and it is a setting the program knows, not one it warns about on the screens
        self.assertFalse([w for w in given["health"]["data_quality"]["warnings"] if "autopay_unknown" in w],
                         given["health"]["data_quality"]["warnings"])
        said_none = unpacked(self.screens({"cards": {"Capital One Card (1)": {"apr": 24.99, "autopay": "none"}}}))
        card = next(c for c in said_none["health"]["cards"] if c["name"] == "Capital One Card (1)")
        self.assertIn("No autopay", [f["text"] for f in card["flags"]], "said to be off, it is off")

    def test_full_balance_autopay_pays_what_is_owed(self):
        given = unpacked(self.screens({"cards": {"Capital One Card (1)": {"due_date": "2026-12-08", "autopay": "full balance"}}}))
        payment = [e for e in given["health"]["bills"]["events"] if e["name"] == "Capital One Card (1) payment"]
        self.assertEqual((payment[0]["date"], payment[0]["amount_cents"]), ("2026-12-08", -25000))

    def test_details_that_cannot_be_used_are_refused(self):
        for cards, says in (({"Visa": {"apr": 20}}, 'No account is called "Visa"'),
                            ({"Wells Fargo Checking": {"apr": 20}}, 'No account is called "Wells Fargo Checking"'),
                            ({"Capital One Card (1)": {"due_date": "Dec 8"}}, "due_date must be a day written YYYY-MM-DD"),
                            ({"Capital One Card (1)": {"autopay": "sometimes"}}, "autopay must be an amount in dollars"),
                            ({"Capital One Card (1)": {"minimum": 35}}, "Give Capital One Card (1)'s due_date too"),
                            ({"Capital One Card (1)": {"autopay": "minimum", "due_date": "2026-12-08"}}, "give its minimum too"),
                            ({"Capital One Card (1)": {"color": "blue"}}, "The details for Capital One Card (1) can be"),
                            ({"Capital One Card (1)": {"apr": 250}}, "apr must be a number from 0 to 100"),
                            ({"Capital One Card (1)": {"apr": 20, "pay_from": "Capital One Card (2)"}},
                             'No account is called "Capital One Card (2)"'),
                            ("all of them", "cards must give each card's details by its name")):
            text, wrong = self.call("check_my_money", {"cards": cards})
            self.assertTrue(wrong, cards)
            self.assertIn(says, text)

    def test_try_a_payment_counts_the_cards_too(self):
        plain, _ = self.call("try_a_payment", {"amount": 100, "date": "2026-12-10"})
        given, _ = self.call("try_a_payment", {"amount": 100, "date": "2026-12-10", "cards": self.DETAILS})
        now = lambda t: re.search(r"before everyday spending: (\$[\d,.]+) now", t).group(1)
        self.assertEqual((now(plain), now(given)), ("$5,006.88", "$4,971.88"))


class Forecast(Case):
    def test_a_money_check_says_the_forecast_in_words(self):
        text, wrong = self.call("check_my_money")
        self.assertFalse(wrong, text)
        lines = section(text, "FORECAST")
        self.assertTrue(lines[0].startswith("- Available to spend until payday on Tue, Dec 15, 2026: $5,006.88."), lines)
        self.assertIn("- Wells Fargo Checking, to Feb 1, 2027: lowest expected balance $4,096.89 on Sun, Dec 13, 2026 "
                      "($2,360.52 if spending runs heavy); first day below $0: none.", lines)
        self.assertTrue(any(line.startswith("- LIMIT: ") for line in lines))
        self.assertLess(text.index("== FORECAST =="), text.index("== WORTH A SECOND LOOK =="))

    def test_without_balances_there_is_no_forecast(self):
        text, wrong = self.call("check_my_money", {"balances": False})
        self.assertFalse(wrong, text)
        self.assertNotIn("== FORECAST ==", text)

    def test_claude_is_told_which_tool_answers_what(self):
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                       "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                  "clientInfo": {"name": "test", "version": "1"}}}, key="")
        said = out["result"]["instructions"]
        for words in ("find_payments", "try_a_payment", "pass what they say as cards; never guess them",
                      "Pass the same leave_out and kinds on every call", "up to 10 minutes"):
            self.assertIn(words, said)
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, key="")
        tools = {t["name"]: t for t in out["result"]["tools"]}
        self.assertEqual(tools["try_a_payment"]["inputSchema"]["required"], ["amount"])
        self.assertTrue(all(tools[name]["annotations"]["readOnlyHint"]
                            for name in ("check_my_money", "find_payments", "try_a_payment", "list_my_accounts")))
        self.assertTrue(all("resourceUri" not in t.get("_meta", {}).get("ui", {}) for name, t in tools.items()
                            if name != "check_my_money"), "only the money check has screens")


class Kept(Case):
    """One read is reused from memory for a few minutes, for its own key only, and leaves nothing on the disk once
    the answer is out."""

    def setUp(self):
        super().setUp()
        self.held()
        hold = connector._Hold()
        patch = mock.patch.object(connector, "HOLD", hold)
        patch.start()
        self.addCleanup(patch.stop)
        self.hold = hold

    def test_follow_up_questions_cost_no_more_requests(self):
        self.call("check_my_money")
        self.assertEqual(len(self.asked), 3)
        for name, args in (("find_payments", {"words": "netflix"}), ("try_a_payment", {"amount": 20}),
                           ("check_my_money", {"leave_out": ["PNC Card"]}), ("list_my_accounts", {})):
            text, wrong = self.call(name, args)
            self.assertFalse(wrong, text)
        self.assertEqual(len(self.asked), 3, "all answered from the read already made")
        self.assertEqual(self.folders(), [], "and nothing was left on the disk")

    def test_it_is_let_go_after_ten_minutes(self):
        self.call("check_my_money")
        self.clock[0] += connector.HOLD_SECONDS - 1
        self.call("find_payments")
        self.assertEqual(len(self.asked), 3)
        self.clock[0] += 2
        self.call("find_payments")
        self.assertEqual(len(self.asked), 6, "asked again once the ten minutes were up")
        self.assertEqual(len(self.hold), 1)
        self.clock[0] += connector.HOLD_SECONDS
        self.assertEqual(len(self.hold), 0, "nothing kept after that")

    def test_another_key_never_gets_this_keys_read(self):
        self.call("check_my_money")
        text, wrong = self.call("find_payments", key=OTHER_KEY)
        self.assertTrue(wrong, "the made-up bank turns that key away: the kept read was not handed to it")
        self.assertEqual(self.asked[-1][0].split("@")[0].split(":")[-1], "another-made-up-password")
        self.assertNotIn("Trader Joe", text)

    def test_it_is_filed_under_a_scramble_of_the_key(self):
        self.call("list_my_accounts")
        names = list(self.hold._kept)
        self.assertEqual(len(names), 1)
        self.assertRegex(names[0], r"^[0-9a-f]{64}$")
        login = KEY.split()[1]
        for part in (login, base64.b64decode(login).decode(), phone_bank.PASSWORD, phone_bank.USER):
            self.assertNotIn(part, names[0])
        self.assertNotEqual(connector._Hold()._name(phone_bank.KEY), self.hold._name(phone_bank.KEY),
                            "each running copy scrambles with a secret of its own")

    def test_it_holds_so_many_people_at_most(self):
        hold = connector._Hold(people=2)
        for n in range(3):
            hold.put(f"https://user{n}:pw@{connector.HOST}/simplefin", (None, None, True), {"n": n})
        self.assertEqual(len(hold), 2)
        self.assertIsNone(hold.get(f"https://user0:pw@{connector.HOST}/simplefin", (None, None, True)), "the oldest went")
        kept = hold.get(f"https://user2:pw@{connector.HOST}/simplefin", (None, None, True))
        kept["n"] = 99
        self.assertEqual(hold.get(f"https://user2:pw@{connector.HOST}/simplefin", (None, None, True)), {"n": 2},
                         "what is handed out is a copy")


if __name__ == "__main__":
    unittest.main()
