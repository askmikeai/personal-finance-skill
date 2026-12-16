"""The daily_check tool (finlib/connector.py): the computer's daily money check (finlib/brief.py, which the
money-check skill reads) answered through the connector, with its verdict worked out from the skill's list. Made-up
bank only (tests/phone_bank.py)."""
from __future__ import annotations

import json
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import phone_bank  # noqa: E402
from finlib import brief, connector  # noqa: E402
from test_connector import DIGITS, KEY_WRITTEN, Case, unpacked  # noqa: E402
from test_connector_answers import section  # noqa: E402
from test_connector_memory import NEEDS, Memory  # noqa: E402

TODAY = phone_bank.TODAY
SECTIONS = ("VERDICT", "BANK ACCOUNTS", "AVAILABLE TO SPEND", "EVERYDAY SPENDING", "CARDS", "TO DO",
            "ON YOUR CARDS, NEXT 7 DAYS", "NEW SINCE THE LAST CHECK", "WHAT THIS LEAVES OUT")


class DailyCheck(Case):
    def test_it_answers_with_the_computers_briefing_and_a_verdict_first(self):
        text, wrong = self.call("daily_check")
        self.assertFalse(wrong, text)
        at = [text.index(f"== {title}") for title in SECTIONS]
        self.assertEqual(at, sorted(at), "the verdict first, then the briefing in the computer's order")
        self.assertEqual(section(text, "VERDICT (lead the answer with it)")[0],
                         "Nothing needs you today.")
        self.assertIn("Before the next paycheck (Tue, Dec 15, +$3,400.00): $143.12 is scheduled to come out, which leaves "
                      "$1,606.88, not counting pay that is not in the balances yet.", text)
        self.assertIn("It usually runs about $65.47 a day; with it, and counting pay that is not in the balances yet, the "
                      "accounts together would be at about $4,096.89 the day before payday.", text)
        self.assertIn("Wells Fargo Checking: $1,750.00", text)
        self.assertIn("of which $310.00 is cash", text)
        self.assertRegex(text, r"Last 14 days: \$[\d,.]+ a day")
        self.assertIn("Past due: none.", text)
        self.assertIn("Dated today or tomorrow: nothing.", text)
        self.assertIn("(first check: the last three days)", text)
        self.assertIn("Trader Joe's", text)

    def test_it_keeps_what_the_screens_keep_private(self):
        text, wrong = self.call("daily_check")
        self.assertFalse(wrong, text)
        for digits in DIGITS:
            self.assertNotIn(digits, text)
        for secret in KEY_WRITTEN:
            self.assertNotIn(secret, text)
        self.assertNotIn("/reports/", text, "a computer's own files are not offered as buttons")

    def test_an_investment_accounts_number_is_not_sent(self):
        bank = self.bank(rename={"Fidelity Brokerage": "Fidelity Brokerage (9876)"})
        text, wrong = self.call("daily_check", fetcher=bank)
        self.assertFalse(wrong, text)
        self.assertIn("Fidelity Brokerage: $6,140.00, of which $310.00 is cash", text)
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                       "params": {"name": "check_my_money", "arguments": {}}}, fetcher=bank)
        self.assertNotIn("9876", json.dumps(unpacked(out["result"])), "nor on the screens")
        self.assertNotIn("9876", out["result"]["content"][0]["text"])

    def test_a_fee_is_spotted_from_the_banks_words_which_are_not_sent(self):
        bank = self.with_charges([(1, -35.00, "OVERDRAFT FEE FOR ITEM REF 99881234")])
        text, wrong = self.call("daily_check", fetcher=bank)
        self.assertFalse(wrong, text)
        verdict = section(text, "VERDICT (lead the answer with it)")
        self.assertEqual(verdict[0], "1 thing today:", text)
        self.assertTrue(verdict[1].startswith("- Fee or returned payment: "), verdict)
        self.assertIn("-$35.00", verdict[1])
        self.assertIn("FEE OR RETURNED PAYMENT, mention it", text)
        self.assertNotIn("99881234", text, "the bank's own wording stays in the read")

    def test_claude_is_told_when_to_use_it_and_how_to_answer(self):
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                       "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                  "clientInfo": {"name": "test", "version": "1"}}}, key="")
        said = out["result"]["instructions"]
        for words in ("daily_check answers \"do I need to do anything today?\"", "lead with the verdict",
                      "at most three to-dos"):
            self.assertIn(words, said)
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, key="")
        tool = {t["name"]: t for t in out["result"]["tools"]}["daily_check"]
        self.assertTrue(tool["annotations"]["readOnlyHint"])
        self.assertIn("peek", tool["inputSchema"]["properties"])

    def test_buttons(self):
        self.assertEqual(connector._button({"label": "Open NFCC", "url": "https://www.nfcc.org/"})["url"],
                         "https://www.nfcc.org/")
        self.assertEqual(connector._button({"label": "Open the calendar", "url": "#calendar"})["url"],
                         "the screens that come with a check_my_money answer, where the chat can show them")
        self.assertIsNone(connector._button({"label": "Open your prep sheet", "url": "/reports/x.md"}))


def health(**more) -> dict:
    h = {"actions": [], "bank": {"accounts": []}, "cards": [], "balances": {"as_of_time": "2026-12-01T07:00:00"}}
    h.update(more)
    return {"health": h, "accounts": [{"id": "chk", "name": "Checking"}, {"id": "card", "name": "Card"}]}


class Verdict(unittest.TestCase):
    """brief.verdict, by the money-check skill's list of what needs the person today."""
    today = date(2026, 12, 1)
    now = datetime(2026, 12, 1, 9, 0)

    def verdict(self, data, sync=None, new=()):
        return brief.verdict(data, sync or {}, list(new), self.today, self.now)

    def test_nothing_due_names_the_next_deadline_urgent_first(self):
        out = self.verdict(health(actions=[
            {"title": "A chore", "due": "2026-12-04", "group": "spending"},
            {"title": "Move money to checking", "due": "2026-12-09", "group": "now"}]))
        self.assertEqual(out[1:], ["Nothing needs you today.", "Next, by Wed, Dec 9: Move money to checking."])

    def test_a_todo_dated_today_or_tomorrow(self):
        out = self.verdict(health(actions=[{"title": "Pay the phone bill", "due": "2026-12-02", "group": "now"},
                                           {"title": "Later thing", "due": "2026-12-03", "group": "now"}]))
        self.assertEqual(out[1:], ["1 thing today:", "- To do, by Tomorrow: Pay the phone bill."])

    def test_short_within_three_days_only(self):
        def short(on):
            return health(bank={"accounts": [{"id": "chk", "low": {
                "date": on, "balance_after_cents": -5380, "name": "Phone", "kind": "bill"}}]})
        out = self.verdict(short("2026-12-04"))
        self.assertEqual(out[1], "1 thing today:")
        self.assertEqual(out[2], "- SHORT: Checking would be at -$53.80 on Fri, Dec 4, after Phone.")
        self.assertEqual(self.verdict(short("2026-12-05"))[1], "Nothing needs you today.")

    def test_card_past_due_fee_old_data_and_a_bank_asking(self):
        out = self.verdict(
            health(cards=[{"name": "Card", "flags": [{"text": "Past due"}]}],
                   balances={"as_of_time": "2026-11-29T07:00:00"}),
            sync={"messages": [{"source": "simplefin", "msg": "Sign in again at Example Bank."},
                               {"source": "app", "msg": "Not about a bank."}]},
            new=[{"date": "2026-11-30", "merchant": "Overdraft Fee", "amount_cents": -3500, "account_id": "chk",
                  "category": "Fees & Interest", "description": "", "alarm": True},
                 {"date": "2026-11-30", "merchant": "Interest", "amount_cents": -1200, "account_id": "card",
                  "category": "Fees & Interest", "description": "INTEREST CHARGE"}])
        self.assertEqual(out[1], "4 things today:")
        self.assertEqual(out[2:], ["- Card past due: Card.",
                                   "- Fee or returned payment: Overdraft Fee -$35.00 on Checking, on Mon, Nov 30.",
                                   "- The bank data is more than a day and a half old: every balance may have moved.",
                                   "- A bank connection needs you: Sign in again at Example Bank."])


@NEEDS
class SinceTheLastCheck(Memory):
    def test_new_is_since_the_check_before_even_on_a_second_look_the_same_day(self):
        self.call("save_my_settings", {"budgets": {"Groceries": 300}})
        before = TODAY - timedelta(days=10)
        self.call("daily_check", today=before)
        self.assertEqual(self.saved()["last_check"], before.isoformat())
        first, wrong = self.call("daily_check")
        self.assertFalse(wrong, first)
        self.assertIn("== NEW SINCE THE LAST CHECK == (on Sat, Nov 21: what is dated after it)", first)
        self.assertEqual((self.saved()["last_check"], self.saved()["previous_check"]),
                         (TODAY.isoformat(), before.isoformat()))
        again, _ = self.call("daily_check")
        self.assertIn("(on Sat, Nov 21: what is dated after it)", again, "a second look today compares with the same")
        self.assertIn("YOUR SAVED CHOICES", again)

    def test_peek_leaves_the_marker(self):
        self.call("save_my_settings", {"budgets": {"Groceries": 300}})
        self.call("daily_check", {"peek": True})
        self.assertNotIn("last_check", self.saved())
        self.call("daily_check")
        self.assertEqual(self.saved()["last_check"], TODAY.isoformat())

    def test_a_check_alone_keeps_nothing(self):
        text, wrong = self.call("daily_check")
        self.assertFalse(wrong, text)
        self.assertIsNone(self.saved())
        self.assertIn("Nothing is saved for this person", text)


if __name__ == "__main__":
    unittest.main()
