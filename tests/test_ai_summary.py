"""The summary for an AI chat (finlib/ai_summary.py): the pieces that can be tested without a bank.

tests/test_phone.py (BankSummary) tests the whole of it, from the made-up bank to the clipboard."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from finlib import ai_summary  # noqa: E402


class AccountNames(unittest.TestCase):
    def test_an_account_number_is_taken_off_however_the_bank_wrote_it(self):
        for name, plain in (("EVERYDAY CHECKING ...4520", "EVERYDAY CHECKING"),
                            ("Active Cash Visa Signature Card …7843", "Active Cash Visa Signature Card"),
                            ("Wells Fargo Checking 1234", "Wells Fargo Checking"),
                            ("Checking (4520)", "Checking"), ("Savings x4520", "Savings"), ("Savings ****4520", "Savings"),
                            ("Card #9911", "Card"), ("Individual - TOD 5640", "Individual - TOD"),
                            ("Max 4520", "Max"), ("Apple Card", "Apple Card"), ("Rollover 401k", "Rollover 401k"),
                            ("360 Performance Savings 1234", "Performance Savings"), ("12345678", "Account"), ("", "Account")):
            self.assertEqual(ai_summary.plain_account(name), plain, name)

    def test_two_that_come_out_alike_get_a_number_each(self):
        names = ai_summary.account_names([{"id": "a", "name": "Card 1111"}, {"id": "b", "name": "Card 2222"}, {"id": "c", "name": "Checking 3333"}])
        self.assertEqual(names, {"a": "Card (1)", "b": "Card (2)", "c": "Checking"})


class People(unittest.TestCase):
    def test_a_payment_to_a_person_loses_the_name_and_keeps_its_place(self):
        found = {"other_regular": [{"name": "Zelle to Jordan Lee"}, {"name": "Venmo Sam Q. Public"}],
                 "merchants": [{"name": "Zelle to Jordan Lee"}, {"name": "Cash App from Pat O'Neil · Checking"}, {"name": "Whole Foods"}],
                 "subscriptions": [{"name": "Netflix"}, {"name": "Apple Cash"}, {"name": "Cash App"}]}
        self.assertEqual(ai_summary.people_names(found),
                         {"Zelle to Jordan Lee": "Zelle to a person (1)", "Venmo Sam Q. Public": "Venmo to a person (2)",
                          "Cash App from Pat O'Neil · Checking": "Cash App from a person (3) · Checking",
                          "Cash App from Pat O'Neil": "Cash App from a person (3)"})

    def test_one_person_needs_no_number(self):
        self.assertEqual(ai_summary.people_names({"bills": [{"name": "Zelle to Jordan Lee"}]}), {"Zelle to Jordan Lee": "Zelle to a person"})


if __name__ == "__main__":
    unittest.main()
