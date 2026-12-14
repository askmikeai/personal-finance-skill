"""Money and dates are written one way (finlib/words.py), and every door writes them through it."""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fin  # noqa: E402
from finlib import actions, brief, connector_answers, counseling, look, look_page, words  # noqa: E402


class Words(unittest.TestCase):
    def test_money(self):
        self.assertEqual(words.money(123450), "$1,234.50")
        self.assertEqual(words.money(-1200), "-$12.00")
        self.assertEqual(words.money(0, sign=True), "$0.00", "nothing is neither more nor less")
        self.assertEqual(words.money(500, sign=True), "+$5.00")
        self.assertEqual(words.money(-123450, whole=True), "-$1,234")     # Python rounds a half to the even dollar
        self.assertEqual(words.whole(99999), "$1,000")

    def test_dates(self):
        self.assertEqual(words.day("2026-12-01"), "Dec 1, 2026")
        self.assertEqual(words.weekday("2026-12-01"), "Tue, Dec 1, 2026")
        today = date(2026, 12, 1)
        self.assertEqual([words.near_day(d, today) for d in ("2026-12-01", "2026-12-02", "2026-12-09")],
                         ["Today", "Tomorrow", "Wed, Dec 9"])

    def test_every_door_writes_through_it(self):
        for mine in (fin.money, brief.money, look.money, connector_answers.dollars):
            self.assertIs(mine, words.money)
        for mine in (look._whole, look_page._whole):
            self.assertIs(mine, words.whole)
        self.assertIs(look._day, words.day)
        self.assertIs(connector_answers.day, words.day)
        self.assertIs(brief.day, words.near_day)
        for amount in (-123456, 0, 98765):
            self.assertEqual(actions.money(amount, exact=True), words.money(amount))
            self.assertEqual(counseling._money(amount), words.whole(amount))


if __name__ == "__main__":
    unittest.main()
