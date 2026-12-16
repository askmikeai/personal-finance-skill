"""Briefing attribution for synthetic provider and dashboard sync notices."""
import unittest
from datetime import date, datetime

from finlib import brief


class SyncMessageAttribution(unittest.TestCase):
    def render(self, messages, quality_warnings=None):
        data = {"accounts": [], "health": {"balances": {}, "bills": {"events": []}}}
        if quality_warnings is not None:
            data["health"]["data_quality"] = {"status": "unknown", "warnings": quality_warnings}
        sync = {"connected": True, "last_sync": "2026-12-03T09:00:00", "messages": messages}
        return brief.render(data, sync, [], None, date(2026, 12, 3), datetime(2026, 12, 3, 10))

    def test_app_notices_are_warnings_without_provider_attribution(self):
        for code, message in (
                ("account.remap", "Example checking: confirm the balance after changing this account's match."),
                ("account.currency", "Example savings: EUR is not supported; this account was skipped.")):
            with self.subTest(code=code):
                rendered = self.render([{"source": "app", "code": code, "msg": message}])
                self.assertIn("WARNING: " + message, rendered)
                self.assertNotIn("SimpleFIN says:", rendered)

    def test_provider_and_legacy_messages_keep_provider_attribution(self):
        message = "Authentication failed for Example Bank"
        for entry in ({"source": "simplefin", "code": "con.auth", "msg": message},
                      {"code": "con.auth", "msg": message}, message):
            with self.subTest(entry=entry):
                self.assertIn("WARNING, SimpleFIN says: " + message, self.render([entry]))

    def test_mixed_notices_preserve_each_source_and_message(self):
        rendered = self.render([
            {"source": "app", "code": "account.remap", "msg": "Example checking needs a balance review."},
            {"source": "simplefin", "code": "con.auth", "msg": "Example Bank needs a sign-in."},
        ])
        self.assertIn("WARNING: Example checking needs a balance review.", rendered)
        self.assertIn("WARNING, SimpleFIN says: Example Bank needs a sign-in.", rendered)

    def test_app_only_currency_notice_marks_the_assessment_incomplete(self):
        message = "Example savings: EUR is not supported; this account was skipped."
        rendered = self.render([{"source": "app", "code": "account.currency", "msg": message}])
        self.assertEqual(rendered.count("WARNING: " + message), 1)
        self.assertIn("Assessment incomplete: because of the warnings above, these estimates can be off or miss "
                      "something, and so can any verdict drawn from them.", rendered)

    def test_app_notice_already_in_data_quality_is_only_reported_once(self):
        message = "Example savings: EUR is not supported; this account was skipped."
        rendered = self.render([{"source": "app", "code": "account.currency", "msg": message}], [message])
        self.assertEqual(rendered.count(message), 1)
        self.assertEqual(rendered.count("Assessment incomplete:"), 1)
        self.assertNotIn("SimpleFIN says:", rendered)


if __name__ == "__main__":
    unittest.main()
