"""The no-setup quick look (python3 fin.py look) and the skill ZIP built from it.

Run with:  python3 -m unittest tests.test_look   (every name and number in here is invented)
"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finlib import demo, look, look_page, spending  # noqa: E402
from finlib.categorize import classify  # noqa: E402
from finlib.parsers import UnknownFormat, parse_file, parse_generic, read_rows  # noqa: E402

TODAY = date(2026, 12, 8)
MONTHS = [(2026, m) for m in range(6, 12)]   # June to November 2026


def write(folder: Path, name: str, text: str) -> Path:
    p = folder / name
    p.write_text(text, encoding="utf-8")
    return p


# Shopping lands on a different day for a different amount each month, the way it does in real files.
SHOP_DAY = {6: 9, 7: 22, 8: 6, 9: 19, 10: 11, 11: 24}
SHOP_DOLLARS = {6: 46, 7: 81, 8: 33, 9: 67, 10: 52, 11: 94}
NOODLE_DAY = {6: 21, 7: 8, 8: 27, 9: 12, 10: 26, 11: 7}
NOODLE_DOLLARS = {6: 26, 7: 41, 8: 18, 9: 35, 10: 22, 11: 47}


def card_rows(purchase_sign: int = 1, payments: bool = True, months=MONTHS) -> str:
    """A card export with one amount column. purchase_sign=1 lists purchases as positive numbers."""
    lines = ["Date,Description,Amount"]
    for y, m in months:
        lines.append(f"{m:02d}/03/{y},TUNEBOX MUSIC,{10.13 * purchase_sign:.2f}")
        lines.append(f"{m:02d}/{SHOP_DAY[m]:02d}/{y},HARBOR GROCER #12,{(SHOP_DOLLARS[m] + 0.37) * purchase_sign:.2f}")
        lines.append(f"{m:02d}/{NOODLE_DAY[m]:02d}/{y},LANTERN NOODLE HOUSE,{(NOODLE_DOLLARS[m] + 0.61) * purchase_sign:.2f}")
        if payments:
            lines.append(f"{m:02d}/15/{y},ONLINE PAYMENT - THANK YOU,{-137 * purchase_sign:.2f}")
    return "\n".join(lines) + "\n"


def bank_rows(months=MONTHS) -> str:
    """A bank export: pay comes in, a monthly charge and some shopping go out."""
    lines = ["Date,Description,Amount,Balance"]
    for y, m in months:
        lines.append(f"{m:02d}/01/{y},ACME STUDIO PAYROLL,2100.00,")
        lines.append(f"{m:02d}/05/{y},PAPERTRAIL NOTES,-12.62,")
        lines.append(f"{m:02d}/{SHOP_DAY[m]:02d}/{y},HARBOR GROCER #12,-{SHOP_DOLLARS[m]}.25,")
        lines.append(f"{m:02d}/28/{y},RIVERBEND HARDWARE,-{NOODLE_DOLLARS[m]}.79,")
    return "\n".join(lines) + "\n"


BANK_SPENT = sum(1262 + SHOP_DOLLARS[m] * 100 + 25 + NOODLE_DOLLARS[m] * 100 + 79 for _, m in MONTHS)
CARD_SPENT = sum(1013 + SHOP_DOLLARS[m] * 100 + 37 + NOODLE_DOLLARS[m] * 100 + 61 for _, m in MONTHS)
CARD_PAID = 13700 * len(MONTHS)


class Folder(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tmp = Path(self.temp.name)

    def look(self, *names, **options) -> dict:
        return look.run([str(self.tmp / n) for n in names], today=TODAY, **options)

    @staticmethod
    def account(found: dict, file_name: str) -> dict:
        return next(a for a in found["accounts"] if file_name in a["files"])


class ReadingFiles(Folder):
    def test_card_with_positive_purchases_is_read_as_a_card_and_turned_around(self):
        write(self.tmp, "activity.csv", card_rows(purchase_sign=1))
        found = self.look("activity.csv")
        card = self.account(found, "activity.csv")
        self.assertEqual(card["kind"], "credit")
        self.assertEqual(card["spent_cents"], CARD_SPENT)
        self.assertEqual(card["moved_cents"], CARD_PAID)                # its own payments are not spending
        self.assertEqual(card["came_in_cents"], 0)
        self.assertEqual(card["notes"], [])
        self.assertFalse(card["weak"])

    def test_card_with_negative_purchases_gives_the_same_answer(self):
        write(self.tmp, "activity.csv", card_rows(purchase_sign=-1))
        card = self.account(self.look("activity.csv"), "activity.csv")
        self.assertEqual(card["kind"], "credit")
        self.assertEqual(card["spent_cents"], CARD_SPENT)
        self.assertEqual(card["moved_cents"], CARD_PAID)

    def test_bank_file_is_read_as_a_bank_account_with_money_in(self):
        write(self.tmp, "checking.csv", bank_rows())
        found = self.look("checking.csv")
        bank = self.account(found, "checking.csv")
        self.assertEqual(bank["kind"], "bank")
        self.assertEqual(bank["came_in_cents"], 210000 * len(MONTHS))
        self.assertEqual(bank["spent_cents"], BANK_SPENT)
        self.assertEqual(found["income_average_cents"], 210000)
        self.assertEqual(found["full_months"], [f"{y}-{m:02d}" for y, m in MONTHS])
        self.assertEqual(found["average_cents"], round(BANK_SPENT / len(MONTHS)))

    def test_a_monthly_charge_is_found_and_listed_with_its_account(self):
        write(self.tmp, "checking.csv", bank_rows())
        found = self.look("checking.csv")
        regular = found["subscriptions"] + found["bills"] + found["other_regular"]
        notes = next(s for s in regular if s["name"].upper().startswith("PAPERTRAIL"))
        self.assertEqual((notes["typical_cents"], notes["cadence"]), (1262, "Monthly"))
        self.assertEqual([found["names"][a] for a in notes["accounts"]], ["Checking (checking.csv)"])
        text = look.render(found)
        self.assertIn("ALL REGULAR CHARGES TOGETHER", text)
        self.assertIn("$12.62 monthly = $151.44 a year", text)

    def test_no_payment_lines_means_a_stated_guess_and_an_option_to_turn_it_around(self):
        write(self.tmp, "storecard.csv", card_rows(purchase_sign=1, payments=False))
        found = self.look("storecard.csv")
        card = self.account(found, "storecard.csv")
        self.assertEqual(card["kind"], "credit")
        self.assertGreater(card["spent_cents"], 0)
        self.assertEqual(len(card["notes"]), 1)
        self.assertIn('--spending-negative "storecard.csv"', card["notes"][0])
        self.assertIn("(all of them are)", card["notes"][0])
        self.assertIn("GUESS:", look.render(found))

        told = self.account(self.look("storecard.csv", spending_positive=["storecard.csv"]), "storecard.csv")
        self.assertEqual(told["notes"], [])
        self.assertEqual(told["spent_cents"], card["spent_cents"])

        other_way = self.account(self.look("storecard.csv", spending_negative=["storecard.csv"]), "storecard.csv")
        self.assertEqual(other_way["spent_cents"], -card["spent_cents"])    # every purchase now reads as a refund

    def test_the_person_can_say_what_a_file_is(self):
        write(self.tmp, "activity.csv", card_rows(purchase_sign=-1, payments=False))
        guessed = self.account(self.look("activity.csv"), "activity.csv")
        self.assertEqual(guessed["kind"], "bank")
        self.assertTrue(guessed["weak"])                # nothing in the file says card, and the answer says so
        self.assertIn('--card "activity.csv"', look.render(self.look("activity.csv")))

        told = self.account(self.look("activity.csv", card=["activity.csv"], spending_negative=["activity.csv"]), "activity.csv")
        self.assertEqual((told["kind"], told["weak"], told["why"]), ("credit", False, "you said so"))

    def test_an_option_naming_a_file_that_was_not_given_is_refused(self):
        write(self.tmp, "activity.csv", card_rows())
        with self.assertRaises(ValueError) as caught:
            self.look("activity.csv", card=["other.csv"])
        self.assertIn('--card "other.csv" does not match', str(caught.exception))

    def test_an_investment_export_is_left_out_unless_the_person_says_it_is_a_bank_account(self):
        write(self.tmp, "checking.csv", bank_rows())
        write(self.tmp, "brokerage.csv", "Date,Description,Amount\n"
              "06/02/2026,YOU BOUGHT NORTHWIND INDEX FUND,-275.00\n06/20/2026,DIVIDEND RECEIVED NORTHWIND INDEX FUND,4.13\n"
              "07/02/2026,YOU BOUGHT NORTHWIND INDEX FUND,-275.00\n08/03/2026,YOU BOUGHT NORTHWIND INDEX FUND,-275.00\n")
        found = self.look("checking.csv", "brokerage.csv")
        self.assertEqual([a["files"] for a in found["accounts"]], [["checking.csv"]])
        self.assertEqual(found["left_out"][0]["file"], "brokerage.csv")
        self.assertIn('--bank "brokerage.csv"', found["left_out"][0]["reason"])
        told = self.look("checking.csv", "brokerage.csv", bank=["brokerage.csv"])
        self.assertEqual(len(told["accounts"]), 2)

    def test_files_that_cannot_be_read_are_named_with_the_reason(self):
        write(self.tmp, "checking.csv", bank_rows())
        write(self.tmp, "notes.csv", "just some words\nand more words\n")
        write(self.tmp, "statement.pdf", "%PDF-1.4 not really")
        found = self.look("checking.csv", "notes.csv", "statement.pdf", "missing.csv")
        self.assertEqual([item["file"] for item in found["left_out"]], ["notes.csv"])
        self.assertIn("could not be read", found["left_out"][0]["reason"])
        self.assertTrue(any(n.startswith("statement.pdf: not a CSV file, so it was not read.") for n in found["notes"]))
        self.assertTrue(any("missing.csv" in n and "no such file" in n for n in found["notes"]))
        text = look.render(found)
        self.assertIn("LEFT OUT: notes.csv", text)
        self.assertIn("NOTE: statement.pdf", text)

    def test_two_files_of_one_account_that_fail_while_loading_are_both_named(self):
        """Each file is read once to see what it is and again to load it. A failure the second time names the right files."""
        write(self.tmp, "checking-jun-aug.csv", bank_rows(MONTHS[:3]))
        write(self.tmp, "checking-sep-nov.csv", bank_rows(MONTHS[3:]))
        write(self.tmp, "card.csv", card_rows())
        as_planned = self.look("checking-jun-aug.csv", "checking-sep-nov.csv", "card.csv")
        self.assertEqual(sorted(len(a["files"]) for a in as_planned["accounts"]), [1, 2])
        real = look.importer.parse_file

        def failing(path, *args, **options):
            if "checking" in path.name:
                raise UnknownFormat("made to fail")
            return real(path, *args, **options)

        with mock.patch.object(look.importer, "parse_file", failing):
            found = self.look("checking-jun-aug.csv", "checking-sep-nov.csv", "card.csv")
        self.assertEqual([a["files"] for a in found["accounts"]], [["card.csv"]])
        self.assertEqual(sorted(item["file"] for item in found["left_out"]), ["checking-jun-aug.csv", "checking-sep-nov.csv"])
        self.assertTrue(all("could not be read: made to fail" in item["reason"] for item in found["left_out"]))

    def test_statements_in_a_folder_are_named_not_skipped_in_silence(self):
        write(self.tmp, "checking.csv", bank_rows())
        write(self.tmp, "Card Statement October.pdf", "%PDF-1.4 not really")
        write(self.tmp, "Card Statement November.pdf", "%PDF-1.4 not really either")
        write(self.tmp, "money-look.html", "<p>a page from an earlier run</p>")
        found = look.run([str(self.tmp)], today=TODAY)
        self.assertEqual(found["notes"], [n for n in found["notes"] if n.startswith(
            "Card Statement November.pdf, Card Statement October.pdf: not CSV files, so they were not read.")])
        self.assertEqual(len(found["notes"]), 1)
        self.assertIn("- NOTE: Card Statement November.pdf", look.render(found))

    def test_a_file_named_only_in_an_option_is_read_too(self):
        write(self.tmp, "checking.csv", bank_rows())
        write(self.tmp, "storecard.csv", card_rows(payments=False))
        found = look.run([str(self.tmp / "checking.csv")], card=[str(self.tmp / "storecard.csv")], today=TODAY)
        self.assertEqual(sorted(f for a in found["accounts"] for f in a["files"]), ["checking.csv", "storecard.csv"])
        self.assertEqual(found["notes"], [])
        with self.assertRaises(ValueError) as caught:
            self.look("checking.csv", card=["nowhere.csv"])
        self.assertIn("does not match any of the files given", str(caught.exception))

    def test_a_sign_option_that_contradicts_the_cards_own_payments_is_called_out(self):
        write(self.tmp, "activity.csv", card_rows(purchase_sign=1))      # purchases positive, payments negative
        right = self.look("activity.csv")
        self.assertFalse(any("wrong way round" in w for w in right["warnings"]))
        wrong = self.look("activity.csv", spending_negative=["activity.csv"])
        warning = next(w for w in wrong["warnings"] if "wrong way round" in w)
        self.assertIn("ONLINE PAYMENT - THANK YOU", warning)
        self.assertIn('--spending-positive "activity.csv"', warning)

    def test_spending_below_zero_is_called_out(self):
        write(self.tmp, "storecard.csv", card_rows(purchase_sign=1, payments=False))
        wrong = self.look("storecard.csv", spending_negative=["storecard.csv"])
        self.assertLess(self.account(wrong, "storecard.csv")["spent_cents"], 0)
        warning = next(w for w in wrong["warnings"] if "below zero" in w)
        self.assertIn('--spending-positive "storecard.csv"', warning)

    def test_nothing_readable_stops_with_the_reasons(self):
        write(self.tmp, "notes.csv", "just some words\n")
        with self.assertRaises(ValueError) as caught:
            self.look("notes.csv", "statement.pdf")
        self.assertIn("There was nothing to read.", str(caught.exception))
        self.assertIn("notes.csv", str(caught.exception))

    def test_a_folder_means_every_csv_in_it(self):
        write(self.tmp, "checking.csv", bank_rows())
        write(self.tmp, "activity.csv", card_rows())
        write(self.tmp, "readme.txt", "not a csv")
        found = look.run([str(self.tmp)], today=TODAY)
        self.assertEqual(sorted(f for a in found["accounts"] for f in a["files"]), ["activity.csv", "checking.csv"])

    def test_the_look_leaves_nothing_behind_and_does_not_touch_the_files(self):
        original = card_rows()
        write(self.tmp, "activity.csv", original)
        with tempfile.TemporaryDirectory() as scratch:      # its own, so another run on this machine cannot be mistaken for it
            with mock.patch.object(tempfile, "tempdir", scratch):
                self.look("activity.csv")
            self.assertEqual(list(Path(scratch).iterdir()), [])
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["activity.csv"])
        self.assertEqual((self.tmp / "activity.csv").read_text(encoding="utf-8"), original)


    def test_a_file_with_a_very_long_name_is_read_and_nothing_of_it_is_left_behind(self):
        # The look copies each file under its number and its own name, into a folder named after the account, and an
        # account with nothing else to go by is named after its file. Neither name may outgrow what a folder can hold.
        name = "q" * 236 + ".csv"    # 240 bytes: near the longest name a computer's folders take
        try:
            write(self.tmp, name, card_rows())
        except OSError:
            self.skipTest("this computer's folders do not take a name that long")
        with tempfile.TemporaryDirectory() as scratch:
            found = look.run([str(self.tmp / name)], today=TODAY, work_dir=Path(scratch) / "work")
            self.assertEqual([p.name for p in (Path(scratch) / "work").iterdir()], [], "the copies were made where asked, and removed")
        self.assertEqual(found["accounts"][0]["files"], [name])
        self.assertLessEqual(len(found["accounts"][0]["id"]), 84)
        for stem in ("q" * 400, "\u6f22" * 200, "\U0001d518" * 200, "plain"):
            copied = look._copy_name(7, stem)
            self.assertLessEqual(len(copied.encode("utf-8")), 255)
            self.assertRegex(copied, r"^007-.*\.csv$")
        self.assertEqual(look._copy_name(7, "plain"), "007-plain.csv")


class WhichFilesAreOneAccount(Folder):
    def test_two_exports_of_one_account_that_overlap_are_counted_once(self):
        write(self.tmp, "summer.csv", card_rows(months=[(2026, m) for m in (6, 7, 8, 9)]))
        write(self.tmp, "autumn.csv", card_rows(months=[(2026, m) for m in (8, 9, 10, 11)]))
        found = self.look("summer.csv", "autumn.csv")
        self.assertEqual(len(found["accounts"]), 1)
        self.assertEqual(found["accounts"][0]["files"], ["summer.csv", "autumn.csv"])
        self.assertEqual(found["transactions"], 4 * len(MONTHS))        # August and September are not doubled

    def test_separate_keeps_every_file_as_its_own_account(self):
        write(self.tmp, "summer.csv", card_rows(months=[(2026, m) for m in (6, 7, 8, 9)]))
        write(self.tmp, "autumn.csv", card_rows(months=[(2026, m) for m in (8, 9, 10, 11)]))
        self.assertEqual(len(self.look("summer.csv", "autumn.csv", separate=True)["accounts"]), 2)

    def test_the_same_layout_with_different_last_four_digits_is_two_accounts(self):
        # The rows are the same on purpose: the digits in the file names are what keeps the two cards apart.
        write(self.tmp, "card_2204.csv", card_rows())
        write(self.tmp, "card_7310.csv", card_rows() + "11/25/2026,PINE ST MARKET,8.40\n")
        found = self.look("card_2204.csv", "card_7310.csv")
        self.assertEqual(len(found["accounts"]), 2)
        self.assertEqual(found["transactions"], 2 * 4 * len(MONTHS) + 1)

    def test_a_year_in_a_file_name_is_not_taken_for_account_digits(self):
        write(self.tmp, "export_2026.csv", card_rows(months=[(2026, m) for m in (6, 7, 8)]))
        write(self.tmp, "export_2025.csv", card_rows(months=[(2025, m) for m in (6, 7, 8)]))
        self.assertEqual(len(self.look("export_2026.csv", "export_2025.csv")["accounts"]), 1)

    def test_two_accounts_with_the_same_layout_and_different_rows_stay_apart(self):
        write(self.tmp, "alpha.csv", card_rows())
        write(self.tmp, "beta.csv", card_rows().replace("TUNEBOX MUSIC", "CLOUDSHELF STORAGE").replace("HARBOR GROCER #12", "PINE ST MARKET")
              .replace("LANTERN NOODLE HOUSE", "RIVERBEND CAFE").replace("-137.00", "-95.00"))
        self.assertEqual(len(self.look("alpha.csv", "beta.csv")["accounts"]), 2)

    def test_monthly_files_with_the_same_name_pattern_are_one_account(self):
        for y, m in MONTHS:
            write(self.tmp, f"Card Transactions - {date(y, m, 1):%B %Y}.csv", card_rows(months=[(y, m)]))
        found = look.run([str(self.tmp)], today=TODAY)
        self.assertEqual(len(found["accounts"]), 1)
        self.assertEqual(len(found["accounts"][0]["files"]), len(MONTHS))

    def test_the_same_file_given_twice_is_read_once(self):
        write(self.tmp, "activity.csv", card_rows())
        write(self.tmp, "activity (1).csv", card_rows())
        found = self.look("activity.csv", "activity (1).csv")
        self.assertEqual(found["transactions"], 4 * len(MONTHS))
        self.assertTrue(any("the same file as activity.csv" in n for n in found["notes"]))


class Warnings(Folder):
    def test_a_short_history_says_the_list_is_probably_short(self):
        write(self.tmp, "activity.csv", card_rows(months=[(2026, 10), (2026, 11)]))
        found = self.look("activity.csv")
        self.assertTrue(any("cover only" in w for w in found["warnings"]))

    def test_a_card_alone_says_money_in_is_not_shown(self):
        write(self.tmp, "activity.csv", card_rows())
        found = self.look("activity.csv")
        self.assertIsNone(found["income_average_cents"])
        self.assertTrue(any("no bank account file" in w for w in found["warnings"]))

    def test_card_payments_from_the_bank_with_no_card_file_are_called_out(self):
        rows = bank_rows().rstrip("\n").split("\n")
        rows += [f"{m:02d}/22/{y},CHASE CREDIT CRD AUTOPAY,-640.00," for y, m in MONTHS]
        write(self.tmp, "checking.csv", "\n".join(rows) + "\n")
        found = self.look("checking.csv")
        self.assertTrue(any("credit cards that are not in these files" in w for w in found["warnings"]))
        self.assertIn("$3,840.00", next(w for w in found["warnings"] if "not in these files" in w))

    def test_months_only_partly_covered_are_not_averaged(self):
        text = "Date,Description,Amount,Balance\n" + "".join(
            f"{d},HARBOR GROCER #12,-31.17,\n" for d in
            ["09/20/2026", "09/27/2026", "10/02/2026", "10/09/2026", "10/16/2026", "10/23/2026", "10/30/2026",
             "11/02/2026", "11/06/2026", "11/09/2026", "11/11/2026"])
        write(self.tmp, "checking.csv", text)
        found = self.look("checking.csv")
        self.assertEqual(found["full_months"], ["2026-10"])
        self.assertEqual(found["average_cents"], 5 * 3117)
        self.assertEqual([(m["month"], m["full"]) for m in found["months"]],
                         [("2026-09", False), ("2026-10", True), ("2026-11", False)])
        self.assertIn("Sep 2026 $62 (part)", look.render(found))


class WhatGetsListed(Folder):
    """What counts as a regular payment, and which of them are called out."""

    def setUp(self):
        super().setUp()
        drift = {6: "11.21", 7: "11.34", 8: "11.29", 9: "11.18", 10: "11.29", 11: "11.40"}    # billed in another currency
        tune = {6: "9.13", 7: "9.13", 8: "9.13", 9: "10.13", 10: "10.13", 11: "10.13"}
        first, second = ["Date,Description,Amount"], ["Date,Description,Amount"]
        for y, m in MONTHS:
            first += [f"{m:02d}/03/{y},TUNEBOX MUSIC,{tune[m]}", f"{m:02d}/07/{y},FERNWEH CLOUD GMBH,{drift[m]}",
                      f"{m:02d}/12/{y},PAPERTRAIL NOTES,12.62", f"{m:02d}/15/{y},ONLINE PAYMENT - THANK YOU,-137.00"]
            second += [f"{m:02d}/04/{y},TUNEBOX MUSIC,{tune[m]}", f"{m:02d}/13/{y},PAPERTRAIL NOTES,4.62",
                       f"{m:02d}/16/{y},ONLINE PAYMENT - THANK YOU,-95.00"]
        day = date(2026, 9, 28)
        while day <= date(2026, 11, 23):      # the same grocery shop every Monday: a habit, not a subscription
            first.append(f"{day:%m/%d/%Y},TRADER JOE S #552,43.19")
            day += timedelta(days=7)
        write(self.tmp, "card_2204.csv", "\n".join(first) + "\n")
        write(self.tmp, "card_7310.csv", "\n".join(second) + "\n")
        self.found = look.run([str(self.tmp)], today=TODAY)
        self.flags = [f["text"] for f in self.found["flags"]]

    def test_a_weekly_shop_is_spending_but_not_a_regular_payment(self):
        listed = [s["name"] for key in ("subscriptions", "bills", "other_regular", "possible", "stopped") for s in self.found[key]]
        self.assertEqual(sorted(listed), ["Fernweh Cloud Gmbh", "Papertrail Notes", "Papertrail Notes", "Tunebox Music", "Tunebox Music"])
        self.assertTrue(any(m["name"] == "Trader Joe's" for m in self.found["merchants"]))
        self.assertNotIn("Trader Joe", " ".join(self.flags))

    def test_a_price_that_only_drifts_is_not_called_a_rise(self):
        self.assertNotIn("Fernweh", " ".join(self.flags))

    def test_a_real_rise_is_said_once_even_on_two_accounts(self):
        self.assertEqual([f for f in self.flags if "went up" in f], ["Tunebox Music went up from $9.13 to $10.13 on Sep 4, 2026."])

    def test_two_accounts_are_flagged_only_when_an_unknown_payee_charges_both_the_same(self):
        twice = [f for f in self.flags if "more than one account" in f]
        self.assertEqual(twice, ["Tunebox Music is charging more than one account (Card (card_2204.csv), Card (card_7310.csv))."])

    def test_unknown_payees_charged_the_same_each_time_count_as_subscriptions(self):
        subs = self.found["subscriptions"]
        self.assertEqual(sorted(s["name"] for s in subs),
                         ["Fernweh Cloud Gmbh", "Papertrail Notes", "Papertrail Notes", "Tunebox Music", "Tunebox Music"])
        self.assertTrue(all(s["unnamed"] for s in subs))
        self.assertEqual(self.found["other_regular"], [])
        month = sum(s["per_month_cents"] for s in subs)
        text = look.render(self.found)
        self.assertIn(f"== SUBSCRIPTIONS: 5, {look.money(month)} a month, {look.money(month * 12)} a year ==", text)
        self.assertIn("NOT KNOWN BY NAME (all of them)", text)
        html = look_page.render(self.found)
        self.assertIn("Subscriptions found", html)
        self.assertIn(f"5 subscriptions: {look.money(month)} a month, {look.money(month * 12)} a year.", html)
        self.assertIn("This program does not know them by name.", html)
        self.assertIn("<h3>Not known by name</h3>", html)
        self.assertLess(html.index("Worth a second look"), html.index("<h2>Subscriptions</h2>"))

    def test_a_named_subscription_comes_first_and_the_guessed_ones_are_marked(self):
        text = (self.tmp / "card_2204.csv").read_text(encoding="utf-8").replace("PAPERTRAIL NOTES", "NETFLIX.COM")
        write(self.tmp, "card_2204.csv", text)
        found = look.run([str(self.tmp)], today=TODAY)
        self.assertEqual([(s["name"], s["unnamed"]) for s in found["subscriptions"]][0], ("Netflix", False))
        self.assertEqual(sum(s["unnamed"] for s in found["subscriptions"]), 4)
        self.assertIn("NOT KNOWN BY NAME (4 of the 5)", look.render(found))
        html = look_page.render(found)
        self.assertIn("4 of them are counted for taking the same amount on a schedule", html)
        self.assertLess(html.index('<span class="name">Netflix</span>'), html.index("<h3>Not known by name</h3>"))

    def test_what_the_person_says_a_payee_is_overrides_the_guess(self):
        write(self.tmp, "rules.json", '{"rules": [{"match": "PAPERTRAIL", "category": "Other"}, '
                                      '{"match": "TUNEBOX", "name": "Tunebox", "category": "Streaming & Media"}]}')
        found = look.run([str(self.tmp)], rules=str(self.tmp / "rules.json"), today=TODAY)
        self.assertEqual([(s["name"], s["unnamed"]) for s in found["subscriptions"]],
                         [("Tunebox", False), ("Tunebox", False), ("Fernweh Cloud Gmbh", True)])
        self.assertEqual([s["name"] for s in found["other_regular"]], ["Papertrail Notes", "Papertrail Notes"])

    def test_one_service_spelled_two_ways_on_two_cards_is_flagged(self):
        rows = ["Date,Description,Amount"] + [f"{m:02d}/08/{y},OWLBOOK AUDIO,10.13" for y, m in MONTHS]
        rows += [f"{m:02d}/15/{y},ONLINE PAYMENT - THANK YOU,-95.00" for y, m in MONTHS]
        other = ["Date,Description,Amount"] + [f"{m:02d}/09/{y},OWLBOOK AUDIO OWLBOOK.EXAMPLE WA,10.13" for y, m in MONTHS]
        other += [f"{m:02d}/16/{y},ONLINE PAYMENT - THANK YOU,-95.00" for y, m in MONTHS]
        folder = self.tmp / "two"
        folder.mkdir()
        write(folder, "card_5512.csv", "\n".join(rows) + "\n")
        write(folder, "card_6630.csv", "\n".join(other) + "\n")
        flags = [f["text"] for f in look.run([str(folder)], today=TODAY)["flags"]]
        self.assertEqual(len([f for f in flags if "look like one service charging two accounts: $10.13 on each" in f]), 1, flags)

    def test_a_few_visits_to_an_unknown_shop_are_spending_not_a_regular_payment(self):
        rows = ["Date,Description,Amount"]
        for m, dollars in ((9, "61.18"), (10, "74.92"), (11, "58.33")):
            rows += [f"{m:02d}/05/2026,GREENLEAF SUPPLY CO,{dollars}", f"{m:02d}/03/2026,TUNEBOX MUSIC,10.13",
                     f"{m:02d}/15/2026,ONLINE PAYMENT - THANK YOU,-95.00"]
        folder = self.tmp / "thin"
        folder.mkdir()
        write(folder, "card_5512.csv", "\n".join(rows) + "\n")
        found = look.run([str(folder)], today=TODAY)
        listed = [s["name"] for key in ("subscriptions", "bills", "other_regular", "possible", "stopped") for s in found[key]]
        self.assertEqual(listed, ["Tunebox Music"])
        self.assertTrue(any(m["name"].startswith("Greenleaf") for m in found["merchants"]))

    def test_a_charge_the_files_should_show_and_do_not_is_said_plainly(self):
        rows = ["Date,Description,Amount"] + [f"{m:02d}/03/2026,TUNEBOX MUSIC,10.13" for m in range(6, 11)]    # none in November
        rows += [f"11/{d:02d}/2026,HARBOR GROCER #12,{20 + d}.37" for d in (4, 10)] + ["11/15/2026,ONLINE PAYMENT - THANK YOU,-137.00"]
        write(self.tmp, "late.csv", "\n".join(rows) + "\n")
        text = look.render(self.look("late.csv"))
        self.assertIn("Last charged Oct 3, 2026, was due again about Nov 2, 2026 and is not in these files.", text)

    def test_nothing_on_a_schedule_says_none(self):
        write(self.tmp, "once.csv", "Date,Description,Amount\n06/03/2026,RIVERBEND HARDWARE,-18.17\n09/14/2026,PINE ST MARKET,-7.63\n")
        html = look_page.render(look.run([str(self.tmp / "once.csv")], today=TODAY))
        self.assertIn('<p class="figure">None</p>', html)

    def test_files_that_end_before_the_next_charge_do_not_promise_it(self):
        self.assertIn("Last charged Nov 12, 2026, next about Dec 12, 2026.", look.render(self.found))
        # Due before today but after the file's last day: not late, the file just stops first.
        self.assertIn("Last charged Nov 3, 2026, due again about Dec 3, 2026, after these files end.", look.render(self.found))
        late = look.run([str(self.tmp)], today=date(2027, 3, 1))
        self.assertNotIn("next about", look.render(late))
        self.assertNotIn("Next about", look_page.render(late))
        self.assertIn("Last charged Nov 12", look_page.render(late))


class NotSubscriptions(Folder):
    """Regular payments that are listed, but not counted as subscriptions."""

    def setUp(self):
        super().setUp()
        supply = {6: "58.33", 7: "71.92", 8: "64.18", 9: "61.07", 10: "74.92", 11: "66.41"}
        lines = ["Date,Description,Amount,Balance"]
        for y, m in MONTHS:
            lines += [f"{m:02d}/01/{y},ACME STUDIO PAYROLL,2100.00,",
                      f"{m:02d}/02/{y},Zelle payment to Dana Brooks Conf# abc{m}44,-905.00,",    # a person
                      f"{m:02d}/03/{y},KESTREL HOLDINGS LLC,-1453.00,",                            # too big to guess at
                      f"{m:02d}/05/{y},GREENLEAF SUPPLY CO,-{supply[m]},"]                        # a different amount each time
        write(self.tmp, "checking.csv", "\n".join(lines) + "\n")
        self.found = self.look("checking.csv")

    def test_a_person_a_big_payment_and_a_changing_amount_stay_out_of_the_subscriptions(self):
        self.assertEqual(self.found["subscriptions"], [])
        self.assertEqual({s["name"].split()[0] for s in self.found["other_regular"]}, {"Zelle", "Kestrel", "Greenleaf"})
        text = look.render(self.found)
        self.assertNotIn("== SUBSCRIPTIONS", text)
        self.assertIn("== OTHER REGULAR PAYMENTS: 3,", text)
        self.assertIn("- Greenleaf Supply Co: about $", text)

    def test_rent_named_by_a_rule_is_a_bill_with_no_dashboard_note(self):
        write(self.tmp, "rules.json", '{"rules": [{"match": "DANA BROOKS", "name": "Rent", "category": "Rent"}]}')
        found = self.look("checking.csv", rules=str(self.tmp / "rules.json"))
        self.assertEqual([s["name"] for s in found["bills"]], ["Rent"])
        text = look.render(found)
        self.assertIn("== BILLS: 1, $905.00 a month", text)
        self.assertNotIn("calendar", text.split("== WHAT THIS LOOK CANNOT SEE ==")[0])
        self.assertNotIn("How to lower it", look_page.render(found))

    def test_the_headline_is_then_the_regular_payments_not_none(self):
        html = look_page.render(self.found)
        self.assertIn("Regular payments found", html)
        self.assertIn("3 regular payments:", html)
        self.assertIn("None of them looks like a subscription", html)
        self.assertNotIn(">None<", html)


class RulesFile(Folder):
    """The file where the person says what a payee is. In a chat nobody sees a rule being skipped, so the look says it."""

    def setUp(self):
        super().setUp()
        lines = ["Date,Description,Amount,Balance"]
        for y, m in MONTHS:
            lines += [f"{m:02d}/01/{y},ACME STUDIO PAYROLL,2100.00,",
                      f"{m:02d}/02/{y},Zelle payment to Dana Brooks Conf# abc{m}44,-905.00,",
                      f"{m:02d}/05/{y},PAPERTRAIL NOTES,-12.62,"]
        write(self.tmp, "checking.csv", "\n".join(lines) + "\n")

    def rules(self, text: str) -> dict:
        write(self.tmp, "rules.json", text)
        return self.look("checking.csv", rules=str(self.tmp / "rules.json"))

    def test_a_rule_that_cannot_work_is_named(self):
        found = self.rules('{"rules": [{"match": "PAPERTRAIL", "category": "Subscription"}, {"name": "Rent", "category": "Rent"}, '
                           '{"match": "DANA BROOKS", "name": "Rent"}, "PAPERTRAIL"]}')
        notes = [n for n in found["notes"] if n.startswith("Rules file")]
        self.assertEqual(len(notes), 4, notes)
        self.assertIn('rule 1 ("PAPERTRAIL"): "Subscription" is not a category this program knows, so it was skipped. '
                      "The categories: Rent, Insurance,", notes[0])
        self.assertIn('rule 2: it has no "match"', notes[1])
        self.assertIn('rule 3 ("DANA BROOKS"): it has no "category", so it was skipped.', notes[2])
        self.assertEqual(sum("The categories:" in n for n in notes), 1)
        self.assertEqual(found["bills"], [])                                   # none of them was used
        self.assertIn("- NOTE: Rules file, rule 1", look.render(found))
        self.assertIn("Rules file, rule 1", look_page.render(found))

    def test_a_category_in_other_letters_and_a_bare_list_both_work(self):
        found = self.rules('[{"match": "dana brooks", "name": "Rent", "category": "rent"}]')
        self.assertEqual([(s["name"], s["category"]) for s in found["bills"]], [("Rent", "Rent")])
        self.assertEqual(found["notes"], [])

    def test_a_rule_that_changes_nothing_says_so(self):
        found = self.rules('{"rules": [{"match": "PAPERTRAIL", "category": "Shopping"}, {"match": "SQ *GREENHOUSE", "category": "Dining"}, '
                           '{"match": "PAPERTRAIL NOTES", "category": "Apps & Software"}]}')
        notes = found["notes"]
        self.assertEqual(len(notes), 2, notes)
        self.assertIn('rule 2 ("SQ *GREENHOUSE"): no transaction in these files matches it', notes[0])
        self.assertIn('rule 3 ("PAPERTRAIL NOTES"): it changed nothing, because an earlier rule', notes[1])
        self.assertEqual([s["name"] for s in found["subscriptions"]], [])       # the first rule said it is shopping
        self.assertIn("Papertrail Notes", [s["name"] for s in found["other_regular"]])

    def test_a_rule_written_for_one_account_of_the_dashboard_is_used_for_every_file(self):
        found = self.rules('{"rules": [{"match": "DANA BROOKS", "name": "Rent", "category": "Rent", "account": "main-checking"}]}')
        self.assertEqual([s["name"] for s in found["bills"]], ["Rent"])
        self.assertEqual(len(found["notes"]), 1)
        self.assertIn("it names an account", found["notes"][0])

    def test_a_file_that_is_not_json_stops_with_the_shape_it_needs(self):
        for text in ('{"rules": [{"match": "PAPERTRAIL", "category": "Other"}', '{"match": "PAPERTRAIL", "category": "Other"}', "7"):
            with self.subTest(text=text), self.assertRaises(ValueError) as stopped:
                self.rules(text)
            self.assertIn('--rules "rules.json"', str(stopped.exception))
            self.assertIn('{"rules": [{"match":', str(stopped.exception))


class CardPaymentsFromTheBank(Folder):
    """A payment to a card from a bank this program has no name for must not be counted as spending."""

    def files(self, paid_as: str = "HARBORLINE VISA ONLINE PAYMENT", paid_in=MONTHS, card_months=MONTHS) -> dict:
        bank = ["Date,Description,Amount,Balance"]
        for y, m in MONTHS:
            bank += [f"{m:02d}/01/{y},ACME STUDIO PAYROLL,2100.00,", f"{m:02d}/20/{y},RIVERBEND HARDWARE,-{NOODLE_DOLLARS[m]}.79,"]
            if (y, m) in paid_in:
                bank.append(f"{m:02d}/16/{y},{paid_as},-137.00,")
        write(self.tmp, "checking.csv", "\n".join(bank) + "\n")
        write(self.tmp, "harborline-card-8841.csv", card_rows(purchase_sign=-1, months=card_months))
        return self.look("checking.csv", "harborline-card-8841.csv")

    def test_the_same_amount_arriving_on_the_card_makes_it_a_card_payment(self):
        found = self.files()
        bank = self.account(found, "checking.csv")
        self.assertEqual(bank["moved_cents"], 6 * 13700)
        self.assertEqual(bank["spent_cents"], sum(NOODLE_DOLLARS[m] * 100 + 79 for _, m in MONTHS))
        self.assertIn("6 payments, $822.00", bank["matched"][0])
        self.assertIn("MATCHED: \"Harborline Visa Online\"", look.render(found))
        regular = found["subscriptions"] + found["bills"] + found["other_regular"]
        self.assertFalse(any("Harborline" in s["name"] for s in regular))
        self.assertFalse(any("not in these files" in w for w in found["warnings"]))
        self.assertIn("Matched as card payments", look_page.render(found))

    def test_a_card_file_that_starts_later_still_settles_the_earlier_payments(self):
        found = self.files(card_months=MONTHS[3:])
        self.assertEqual(self.account(found, "checking.csv")["moved_cents"], 6 * 13700)
        self.assertTrue(any("months a card's file does not cover" in w for w in found["warnings"]))

    def test_the_card_is_named_after_its_file(self):
        self.assertEqual(self.account(self.files(), "harborline-card-8841.csv")["name"], "Harborline card ...8841")

    def test_one_match_needs_the_bank_line_to_read_like_a_payment(self):
        chance = self.files(paid_as="KESTREL HOLDINGS LLC", paid_in=MONTHS[:1])
        self.assertEqual(self.account(chance, "checking.csv")["matched"], [])
        self.assertEqual(self.account(chance, "checking.csv")["moved_cents"], 0)
        worded = self.files(paid_in=MONTHS[:1])
        self.assertIn("1 payment, $137.00", self.account(worded, "checking.csv")["matched"][0])

    def test_a_person_paid_the_same_amount_is_not_a_card_payment(self):
        found = self.files(paid_as="Zelle payment to Dana Brooks Conf# abc244")
        self.assertEqual(self.account(found, "checking.csv")["matched"], [])


class PayeeNames(unittest.TestCase):
    def test_a_name_that_only_ends_in_ting_is_not_a_phone_bill(self):
        for text in ("BLUE HARBOR HOSTING", "KESTREL CONSULTING LLC", "PINE ST PRINTING"):
            self.assertNotEqual(classify(text, -1203, "card", "credit")[2], "Phone", text)
        self.assertEqual(classify("TING MOBILE 855-846-4389", -2503, "card", "credit")[2], "Phone")

    def test_cloud_storage_is_not_filed_with_storage_units(self):
        self.assertNotEqual(classify("LANTERN CLOUD STORAGE 2TB", -443, "card", "credit")[2], "Home")
        self.assertEqual(classify("PUBLIC STORAGE 0123", -9003, "card", "credit")[2], "Home")

    def test_a_person_paid_by_zelle_keeps_their_name_whatever_follows_it(self):
        for text in ("Zelle payment to Dana Brooks Conf# abc244",
                     'Zelle payment to Dana Brooks for "June rent"; Conf# abc657',
                     "ZELLE TO DANA BROOKS ON 06/01 REF # PP04417720",
                     "Zelle payment to Dana Brooks 120064261"):
            self.assertEqual(classify(text, -90000, "checking", "bank")[0], "Zelle to Dana Brooks", text)
        self.assertEqual(classify("Zelle payment from Morgan Avery Conf# xyz901", 4003, "checking", "bank")[0], "Zelle from Morgan Avery")


class Helpers(unittest.TestCase):
    def test_full_months_need_the_first_and_the_last_days(self):
        self.assertEqual(spending.full_months([("2026-06-01", "2026-08-31")]), ["2026-06", "2026-07", "2026-08"])
        self.assertEqual(spending.full_months([("2026-06-10", "2026-08-20")]), ["2026-07"])
        self.assertEqual(spending.full_months([("2026-06-01", "2026-08-31"), ("2026-07-02", "2026-09-30")]), ["2026-07", "2026-08"])
        self.assertEqual(spending.full_months([("2026-06-01", "2026-06-30"), ("2026-08-01", "2026-08-31")]), [])
        self.assertEqual(spending.full_months([]), [])

    def test_an_account_quiet_at_either_end_still_covers_the_month(self):
        spans = [("2026-06-01", "2026-11-30"), ("2026-06-09", "2026-11-20"), ("2026-08-15", "2026-10-02")]
        self.assertEqual(spending.stretch(spans, "2026-06-01", "2026-11-30"),
                         [("2026-06-01", "2026-11-30"), ("2026-06-01", "2026-11-30"), ("2026-08-15", "2026-10-02")])

    def test_words(self):
        self.assertEqual([look.times(n) for n in (1, 2, 3)], ["once", "twice", "3 times"])
        self.assertEqual(look.money(-123456), "-$1,234.56")
        self.assertEqual(look_page._near("2026-12-17", "2026-12-08"), "Dec 17")
        self.assertEqual(look_page._near("2025-12-17", "2026-12-08"), "Dec 17, 2025")

    def test_last_four_digits_come_from_the_part_of_the_name_that_says_so(self):
        def digits(name: str) -> str | None:
            return look._last4(look.Source(path=Path(name), name=name), [[""]])
        self.assertEqual(digits("harborline-card-8841.csv"), "8841")
        self.assertEqual(digits("harborline-0926-card-8841.csv"), "8841")       # 0926 is a statement month
        self.assertEqual(digits("chase-card-4417-2026-09.csv"), "4417")
        self.assertEqual(digits("statement 0926 5512.csv"), "5512")
        self.assertEqual(digits("export 1234.csv"), "1234")                       # the only group, even though it reads as a date
        self.assertIsNone(digits("activity 2026.csv"))

    def test_name_token_ignores_dates_but_not_account_numbers_in_words(self):
        self.assertEqual(look._name_token("Card Transactions - November 2026 (1)"), "card transactions")
        self.assertEqual(look._name_token("2026-12-01_transaction_download"), "transaction download")
        self.assertEqual(look._name_token("Checking1"), "checking1")


class DirectionColumn(Folder):
    """Banks that write every amount as a positive number and say Debit or Credit beside it."""

    HEADER = "Account Number,Transaction Description,Transaction Date,Transaction Type,Transaction Amount,Balance\n"

    def test_debit_rows_become_money_out(self):
        p = write(self.tmp, "360Checking.csv", self.HEADER
                  + "1234,Deposit from ACME STUDIO PAYROLL,06/01/2026,Credit,2100.00,3100.00\n"
                  + "1234,Debit Card Purchase - HARBOR GROCER,06/04/2026,Debit,54.12,3045.88\n"
                  + "1234,Withdrawal to PAPERTRAIL NOTES,06/05/2026,Debit,12.62,3033.26\n")
        fmt, rows = parse_file(p, "bank")
        self.assertEqual(fmt, "generic")
        self.assertEqual([r.amount_cents for r in rows], [210000, -5412, -1262])
        self.assertTrue(parse_generic(read_rows(p))[1])         # the file settles the sign, so no setting overrides it
        self.assertEqual([r.amount_cents for r in parse_file(p, "bank", amount_sign=-1)[1]], [210000, -5412, -1262])
        self.assertEqual([r.amount_cents for r in parse_file(p, "credit")[1]], [210000, -5412, -1262])

    def test_amounts_that_are_already_signed_are_left_alone(self):
        p = write(self.tmp, "signed.csv", self.HEADER
                  + "1234,Deposit from ACME STUDIO PAYROLL,06/01/2026,Credit,2100.00,3100.00\n"
                  + "1234,Debit Card Purchase - HARBOR GROCER,06/04/2026,Debit,-54.12,3045.88\n")
        self.assertEqual([r.amount_cents for r in parse_file(p, "bank")[1]], [210000, -5412])
        self.assertFalse(parse_generic(read_rows(p))[1])

    def test_a_type_column_with_other_words_changes_nothing(self):
        p = write(self.tmp, "card.csv", "Transaction Date,Post Date,Description,Category,Type,Amount,Memo\n"
                  "06/03/2026,06/04/2026,TUNEBOX MUSIC,Entertainment,Sale,-10.13,\n"
                  "06/15/2026,06/15/2026,Payment Thank You-Mobile,,Payment,137.00,\n")
        self.assertEqual([r.amount_cents for r in parse_file(p, "credit")[1]], [-1013, 13700])
        self.assertFalse(parse_generic(read_rows(p))[1])

    def test_one_row_without_the_word_means_the_column_does_not_decide(self):
        p = write(self.tmp, "mixed.csv", self.HEADER
                  + "1234,Deposit from ACME STUDIO PAYROLL,06/01/2026,Credit,2100.00,3100.00\n"
                  + "1234,Debit Card Purchase - HARBOR GROCER,06/04/2026,,54.12,3045.88\n")
        self.assertEqual([r.amount_cents for r in parse_file(p, "bank")[1]], [210000, 5412])
        self.assertFalse(parse_generic(read_rows(p))[1])

    def test_the_look_reads_such_a_file_as_a_bank_account(self):
        lines = [self.HEADER.strip()]
        for y, m in MONTHS:
            lines.append(f"1234,Deposit from ACME STUDIO PAYROLL,{m:02d}/01/{y},Credit,2100.00,0.00")
            lines.append(f"1234,Withdrawal to PAPERTRAIL NOTES,{m:02d}/05/{y},Debit,12.62,0.00")
            lines.append(f"1234,Debit Card Purchase - HARBOR GROCER,{m:02d}/{SHOP_DAY[m]:02d}/{y},Debit,{SHOP_DOLLARS[m]}.25,0.00")
        write(self.tmp, "360Checking...1234.csv", "\n".join(lines) + "\n")
        bank = self.account(self.look("360Checking...1234.csv"), "360Checking...1234.csv")
        self.assertEqual((bank["kind"], bank["name"]), ("bank", "Capital One checking ...1234"))
        self.assertEqual(bank["came_in_cents"], 210000 * len(MONTHS))
        self.assertEqual(bank["spent_cents"], sum(1262 + SHOP_DOLLARS[m] * 100 + 25 for _, m in MONTHS))
        self.assertEqual(bank["notes"], [])


class BalanceLines(Folder):
    """A statement export that starts with a summary and a 'Beginning balance' row with no amount."""

    TOP = ("Description,,Summary Amt.\nBeginning balance as of 06/01/2026,,\"1,000.00\"\nTotal credits,,\"2,100.00\"\n"
           "Total debits,,\"-66.74\"\nEnding balance as of 06/30/2026,,\"3,033.26\"\n\nDate,Description,Amount,Running Bal.\n")

    def test_the_balance_row_is_not_a_transaction_and_does_not_reject_the_file(self):
        p = write(self.tmp, "stmt.csv", self.TOP
                  + "06/01/2026,Beginning balance as of 06/01/2026,,\"1,000.00\"\n"
                  + "06/02/2026,ACME STUDIO DES:PAYROLL,\"2,100.00\",\"3,100.00\"\n"
                  + "06/04/2026,HARBOR GROCER 06/03 PURCHASE,-54.12,\"3,045.88\"\n"
                  + "06/05/2026,PAPERTRAIL NOTES,-12.62,\"3,033.26\"\n")
        fmt, rows = parse_file(p, "bank")
        self.assertEqual(fmt, "generic")
        self.assertEqual([(r.date, r.amount_cents) for r in rows],
                         [("2026-06-02", 210000), ("2026-06-04", -5412), ("2026-06-05", -1262)])

    def test_any_other_row_without_an_amount_still_rejects_the_whole_file(self):
        p = write(self.tmp, "stmt.csv", self.TOP
                  + "06/01/2026,Beginning balance as of 06/01/2026,,\"1,000.00\"\n"
                  + "06/02/2026,ACME STUDIO DES:PAYROLL,\"2,100.00\",\"3,100.00\"\n"
                  + "06/04/2026,HARBOR GROCER 06/03 PURCHASE,,\"3,045.88\"\n")
        with self.assertRaises(UnknownFormat) as caught:
            parse_file(p, "bank")
        self.assertIn("invalid or missing amount", str(caught.exception))

    def test_a_balance_row_that_carries_an_amount_is_still_checked(self):
        p = write(self.tmp, "stmt.csv", "Date,Description,Amount\n06/01/2026,Beginning balance as of 06/01/2026,abc\n"
                  "06/02/2026,ACME STUDIO DES:PAYROLL,\"2,100.00\"\n")
        with self.assertRaises(UnknownFormat):
            parse_file(p, "bank")


class Page(Folder):
    def page(self) -> tuple[dict, str]:
        write(self.tmp, "checking.csv", bank_rows())
        write(self.tmp, "activity.csv", card_rows())
        found = self.look("checking.csv", "activity.csv")
        return found, look_page.render(found)

    def test_the_page_is_one_file_with_nothing_fetched_and_no_scripts(self):
        _, html = self.page()
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn('name="viewport"', html)
        for tag in ("<script", "<link", "<img", "<iframe", "@import", "url("):
            self.assertNotIn(tag, html)
        self.assertNotIn("Demo: made-up files", html)
        self.assertIn("Demo: made-up files", look_page.render(self.page()[0], demo=True))

    def test_the_page_shows_the_same_figures_as_the_text(self):
        found, html = self.page()
        text = look.render(found)
        self.assertIn(look.money(found["average_cents"]), text)
        self.assertIn(look_page._whole(found["average_cents"]), html)
        for s in found["subscriptions"] + found["bills"] + found["other_regular"]:
            self.assertIn(look.money(s["typical_cents"]), html)
            self.assertIn(look.money(s["typical_cents"]), text)

    def test_one_leftover_category_keeps_its_name(self):
        found, _ = self.page()
        found["categories"] = [{"name": f"Kind {n}", "group": "Everyday", "cents": 9000 - n} for n in range(1, 10)]
        nine = look_page.render(found)
        self.assertIn("Kind 9", nine)
        self.assertNotIn("Everything else", nine)
        found["categories"].append({"name": "Kind 10", "group": "Everyday", "cents": 100})
        ten = look_page.render(found)
        self.assertIn("Everything else", ten)
        self.assertNotIn("Kind 9", ten)

    def test_text_from_a_file_cannot_become_markup(self):
        rows = bank_rows().replace("PAPERTRAIL NOTES", "<b>PAPER</b> & <script>alert(1)</script> CO")
        write(self.tmp, "checking.csv", rows)
        write(self.tmp, "odd & name.csv", card_rows())      # a name every system allows
        found = look.run([str(self.tmp)], today=TODAY)
        html = look_page.render(found)
        self.assertNotIn("<script", html)
        self.assertNotIn("<b>", html.lower())
        self.assertIn("&lt;b&gt;paper&lt;/b&gt; &amp;", html.lower())
        self.assertNotIn("odd & name", html)
        self.assertIn("odd &amp; name.csv", html)

    def test_a_link_from_the_cancel_guide_opens_safely(self):
        rows = bank_rows().replace("PAPERTRAIL NOTES", "NETFLIX.COM")
        write(self.tmp, "checking.csv", rows)
        found = self.look("checking.csv")
        html = look_page.render(found)
        self.assertIn("How to cancel", html)
        self.assertIn('rel="noopener noreferrer"', html)
        self.assertIn('href="https://www.netflix.com/cancelplan"', html)


class Demo(Folder):
    """The made-up year of files the dashboard demo uses, read with no account list at all."""

    @classmethod
    def setUpClass(cls):
        cls.files = tempfile.TemporaryDirectory()
        folder = Path(cls.files.name)
        demo.write_csvs(folder, demo.build_events())
        cls.found = look.run(sorted(str(f) for f in folder.rglob("*.csv")), today=TODAY)

    @classmethod
    def tearDownClass(cls):
        cls.files.cleanup()

    def test_every_file_is_read_and_sorted_into_the_right_accounts(self):
        found = self.found
        self.assertEqual(found["left_out"], [])
        self.assertEqual(found["notes"], [])
        self.assertEqual(Counter(a["kind"] for a in found["accounts"]), {"credit": 6, "bank": 1, "brokerage": 1})
        names = {a["name"] for a in found["accounts"]}
        self.assertLessEqual({"Apple Card", "Wells Fargo checking", "Wells Fargo card", "Capital One card ...4821",
                              "Capital One card ...7710", "PNC card ...5678", "Fidelity investments"}, names)
        apple = next(a for a in found["accounts"] if a["name"] == "Apple Card")
        self.assertEqual(len(apple["files"]), 12)
        self.assertFalse(any(a["weak"] or a["notes"] for a in found["accounts"]))

    def test_cards_count_purchases_as_spending_and_payments_as_moved(self):
        for a in self.found["accounts"]:
            if a["kind"] == "credit":
                self.assertGreater(a["spent_cents"], 0, a["name"])
                self.assertGreater(a["moved_cents"], 0, a["name"])
                self.assertEqual(a["came_in_cents"], 0, a["name"])

    def test_subscriptions_bills_and_flags_are_found(self):
        found = self.found
        subs = {s["name"] for s in found["subscriptions"]}
        self.assertLessEqual({"Netflix", "Hulu", "Spotify", "Dropbox"}, subs)
        self.assertLessEqual({"Xfinity", "GEICO"}, {s["name"] for s in found["bills"]})
        self.assertEqual({f["kind"] for f in found["flags"]}, {"double", "price", "twice", "overlap"})
        self.assertGreater(found["fees_total_cents"], 0)
        self.assertEqual(len(found["full_months"]), 12)
        self.assertEqual(found["income_average_cents"], 680000)

    def test_both_outputs_render(self):
        text = look.render(self.found)
        for heading in ("QUICK LOOK, made Dec 8, 2026", "== ACCOUNTS ==", "== SUBSCRIPTIONS:", "== BILLS:",
                        "== WORTH A SECOND LOOK ==", "== SPENDING ==", "== WHAT THIS LOOK CANNOT SEE =="):
            self.assertIn(heading, text)
        html = look_page.render(self.found, demo=True)
        self.assertIn("A quick look at your money", html)
        self.assertEqual(html.count("<section"), html.count("</section>"))
        self.assertEqual(html.count("<details>"), html.count("</details>"))


class CommandLine(Folder):
    def run_fin(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROOT / "fin.py"), "look", *args], cwd=self.tmp,
                              capture_output=True, text=True, encoding="utf-8", timeout=120)

    def test_no_files_explains_what_to_give_it(self):
        out = self.run_fin()
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("Give it the CSV files you exported", out.stderr)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_demo_prints_the_look_and_writes_one_page(self):
        out = self.run_fin("--demo")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith("DEMO: these are made-up files"))
        self.assertIn("== SUBSCRIPTIONS:", out.stdout)
        self.assertIn("ALL REGULAR CHARGES TOGETHER", out.stdout)
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["money-look.html"])
        self.assertIn("Demo: made-up files", (self.tmp / "money-look.html").read_text(encoding="utf-8"))

    def test_prints_through_a_pipe_that_is_not_utf8(self):
        """A pipe on Windows takes only Western European letters unless told otherwise. Payee names can hold others."""
        write(self.tmp, "checking.csv", bank_rows().replace("PAPERTRAIL NOTES", "ŁÓDŹ NOTES"))
        out = subprocess.run([sys.executable, str(ROOT / "fin.py"), "look", "checking.csv", "--no-page"], cwd=self.tmp,
                             capture_output=True, text=True, encoding="utf-8", timeout=120,
                             env={**os.environ, "PYTHONIOENCODING": "cp1252"})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("Łódź Notes: $12.62 monthly", out.stdout)

    def test_a_file_can_be_given_in_an_option_alone(self):
        write(self.tmp, "storecard.csv", card_rows(payments=False))
        out = self.run_fin("--card", "storecard.csv", "--spending-positive", "storecard.csv", "--no-page")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("Read 1 file as 1 account", out.stdout)
        self.assertNotIn("GUESS:", out.stdout)

    def test_page_path_and_no_page(self):
        write(self.tmp, "checking.csv", bank_rows())
        out = self.run_fin("checking.csv", "--page", str(self.tmp / "out" / "look.html"))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue((self.tmp / "out" / "look.html").is_file())
        out = self.run_fin("checking.csv", "--no-page")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("PAGE:", out.stdout)
        self.assertFalse((self.tmp / "money-look.html").exists())

    def test_a_broken_rules_file_is_a_plain_message_not_a_traceback(self):
        write(self.tmp, "checking.csv", bank_rows())
        write(self.tmp, "rules.json", '{"rules": [')
        out = self.run_fin("checking.csv", "--rules", str(self.tmp / "rules.json"), "--no-page")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("could not be read as JSON", out.stderr)
        self.assertNotIn("Traceback", out.stderr)

    def test_a_wrong_option_is_a_plain_message_not_a_traceback(self):
        write(self.tmp, "checking.csv", bank_rows())
        out = self.run_fin("checking.csv", "--card", "other.csv")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("does not match any of the files given", out.stderr)
        self.assertNotIn("Traceback", out.stderr)


def load_builder():
    spec = importlib.util.spec_from_file_location("build_zip", ROOT / "skills" / "build_zip.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SkillZip(Folder):
    def test_the_skill_file_fits_the_limits_the_apps_apply(self):
        builder = load_builder()
        text = (ROOT / "skills" / "money-look" / "SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(builder.problems(text), [])
        self.assertLess(len(text.splitlines()), 500)
        self.assertTrue(builder.problems(text.replace("name: money-look", "name: Money Look")))
        self.assertTrue(builder.problems(text.replace("description: ", "description: " + "x" * 200)))
        self.assertTrue(builder.problems("# no front matter\n"))

    def test_the_zip_has_one_folder_named_after_the_skill_and_builds_the_same_twice(self):
        builder = load_builder()
        first = builder.build(self.tmp / "a").read_bytes()
        second = builder.build(self.tmp / "b").read_bytes()
        self.assertEqual(first, second)
        with zipfile.ZipFile(self.tmp / "a" / "money-look.zip") as z:
            names = z.namelist()
        self.assertTrue(all(n.startswith("money-look/") for n in names))
        self.assertIn("money-look/SKILL.md", names)
        self.assertIn("money-look/scripts/fin.py", names)
        self.assertIn("money-look/scripts/finlib/look.py", names)
        self.assertFalse(any("__pycache__" in n or n.endswith((".csv", ".db", ".json")) for n in names))

    def test_the_program_inside_the_zip_runs_away_from_the_repository(self):
        builder = load_builder()
        with zipfile.ZipFile(builder.build(self.tmp / "zip")) as z:
            z.extractall(self.tmp / "installed")
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        out = subprocess.run([sys.executable, str(self.tmp / "installed" / "money-look" / "scripts" / "fin.py"),
                              "look", "--demo", "--page", str(elsewhere / "money-look.html")],
                             cwd=elsewhere, capture_output=True, text=True, encoding="utf-8", timeout=120,
                             env={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": "", "PATH": "",
                                  "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", ""),
                                  "TEMP": tempfile.gettempdir(), "TMP": tempfile.gettempdir(), "TMPDIR": tempfile.gettempdir()})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("== SUBSCRIPTIONS:", out.stdout)
        self.assertTrue((elsewhere / "money-look.html").is_file())


if __name__ == "__main__":
    unittest.main()
