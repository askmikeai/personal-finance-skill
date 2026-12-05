"""Issuer repayment labels must infer signs without treating merchant payments as repayments."""
import tempfile
import unittest
from pathlib import Path

from finlib.parsers import UnknownFormat, parse_file


class PaymentWordingTests(unittest.TestCase):
    labels = (
        "AUTOPAY PAYMENT - THANK YOU",
        "INTERNET PAYMENT - THANK YOU",
        "ONLINE PAYMENT",
        "ELECTRONIC PAYMENT RECEIVED",
    )

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "statement.csv"

    def parse(self, *rows, amount_sign=None):
        self.path.write_text("Date,Description,Amount\n" + "\n".join(rows) + "\n", encoding="utf-8")
        return parse_file(self.path, "credit", amount_sign=amount_sign)[1]

    def test_additional_issuer_labels_infer_both_sign_conventions(self):
        for label in self.labels:
            for multiplier in (1, -1):
                with self.subTest(label=label, multiplier=multiplier):
                    rows = self.parse(
                        f"2026-11-01,{label},{120 * multiplier}",
                        f"2026-11-02,Example Grocery,{-35 * multiplier}",
                    )
                    self.assertEqual([row.amount_cents for row in rows], [12000, -3500])

    def test_additional_labels_with_conflicting_signs_need_explicit_convention(self):
        for label in self.labels:
            with self.subTest(label=label):
                rows = (f"2026-11-01,{label},120", "2026-11-02,Payment,-90",
                        "2026-11-03,Example Grocery,35")
                with self.assertRaisesRegex(UnknownFormat, "amount sign is ambiguous"):
                    self.parse(*rows)
                self.assertEqual([row.amount_cents for row in self.parse(*rows, amount_sign=-1)],
                                 [-12000, 9000, -3500])

    def test_merchant_and_peer_payment_labels_do_not_infer_signs(self):
        for label in ("ONLINE PAYMENT TO JORDAN", "INTERNET PAYMENT TO EXAMPLE STORE",
                      "ELECTRONIC PAYMENT TO CASEY", "AUTOPAY PAYMENT TO EXAMPLE UTILITY",
                      "VENMO ONLINE PAYMENT", "EXAMPLE STORE AUTOPAY PAYMENT"):
            with self.subTest(label=label), self.assertRaisesRegex(UnknownFormat, "amount sign is ambiguous"):
                self.parse(f"2026-11-01,{label},120", "2026-11-02,Example Grocery,35")

    def test_refunded_or_reversed_repayments_do_not_infer_signs(self):
        for label in self.labels:
            for suffix in ("REFUND", "REFUNDED", "REVERSAL", "REVERSED", "RETURNED"):
                with self.subTest(label=label, suffix=suffix), self.assertRaisesRegex(
                        UnknownFormat, "amount sign is ambiguous"):
                    self.parse(f"2026-11-01,{label} {suffix},120", "2026-11-02,Example Grocery,35")


if __name__ == "__main__":
    unittest.main()
