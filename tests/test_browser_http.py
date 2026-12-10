"""SimpleFIN from inside a web browser (finlib/browser_http.py), with a made-up browser.

Run with:  python3 -m unittest tests.test_browser_http   (no request leaves this computer; every key is invented)
"""
import base64
import sys
import unittest
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finlib import browser_http, simplefin  # noqa: E402
from finlib.simplefin import SimpleFinError  # noqa: E402

HOST = "https://beta-bridge.simplefin.org"
USER, PASSWORD = "made-up-user", "made-up-password-9f3"
ACCESS = f"https://{USER}:{PASSWORD}@beta-bridge.simplefin.org/simplefin"
CLAIM = HOST + "/simplefin/claim/MADE-UP-TOKEN-7c1"
TOKEN = base64.b64encode(CLAIM.encode()).decode()
SECRETS = (PASSWORD, "MADE-UP-TOKEN-7c1", USER)


class Browser:
    """Stands in for the browser's XMLHttpRequest and writes down everything asked of it."""

    def __init__(self, status=200, text="", landed=None, fail=None):
        self.status, self.responseText, self.landed, self.fail = status, text, landed, fail
        self.asked: list[tuple] = []
        self.made = 0

    def __call__(self):    # the factory: one request object per call
        self.made += 1
        return self

    def open(self, method, url, wait_in_background):
        self.asked.append(("open", method, url, wait_in_background))
        self.responseURL = url if self.landed is None else self.landed

    def setRequestHeader(self, name, value):
        self.asked.append(("header", name, value))

    def send(self, *body):
        self.asked.append(("send", *body))
        if self.fail:
            raise self.fail


def as_browser(url: str):
    """How a browser reads an address, near enough for these tests."""
    parts = urllib.parse.urlsplit(url)
    return url, parts.scheme + ":", parts.hostname or "", parts.username or "", parts.password or ""


def send(request, browser, parse=as_browser):
    return browser_http.send(request, 30, xhr_factory=browser, parse_url=parse)


def rules_on(case: unittest.TestCase, value=True) -> None:
    """Say what the page's check of its own rules found, for one test."""
    patcher = mock.patch.object(browser_http, "_rules_on", value)
    patcher.start()
    case.addCleanup(patcher.stop)


class Send(unittest.TestCase):
    def setUp(self):
        rules_on(self)

    def test_the_setup_token_goes_as_a_bare_post(self):
        # Anything more (a header, a body) and the browser first asks SimpleFIN's leave, which SimpleFIN refuses.
        browser = Browser(text=ACCESS)
        request = urllib.request.Request(CLAIM, data=b"", method="POST", headers={"Content-Length": "0"})
        self.assertEqual(send(request, browser), ACCESS.encode())
        self.assertEqual(browser.asked, [("open", "POST", CLAIM, False), ("send",)])

    def test_reading_accounts_sends_the_login_and_no_other_header(self):
        browser = Browser(text='{"accounts": []}')
        request = urllib.request.Request(HOST + "/simplefin/accounts?version=2",
                                         headers={"Authorization": "Basic bWFkZS11cA==", "Accept": "application/json", "User-Agent": "x"})
        self.assertEqual(send(request, browser), b'{"accounts": []}')
        self.assertEqual(browser.asked, [("open", "GET", HOST + "/simplefin/accounts?version=2", False),
                                         ("header", "Authorization", "Basic bWFkZS11cA=="), ("send",)])
        self.assertEqual(browser.timeout, 30_000)

    def test_only_simplefin_over_https_is_ever_asked(self):
        for url in ("http://beta-bridge.simplefin.org/simplefin/accounts", "https://simplefin.org.example.com/x",
                    "https://example.com/simplefin.org", "ftp://beta-bridge.simplefin.org/x", "https://beta-bridge.simplefin.org.evil.example/"):
            browser = Browser()
            with self.assertRaises(SimpleFinError) as caught:
                send(urllib.request.Request(url), browser)
            self.assertEqual(str(caught.exception), browser_http.NOT_SIMPLEFIN)
            self.assertEqual(browser.made, 0, url)

    def test_the_login_never_travels_inside_the_address(self):
        browser = Browser()
        with self.assertRaises(SimpleFinError) as caught:
            send(urllib.request.Request(ACCESS + "/accounts"), browser)
        self.assertEqual(str(caught.exception), browser_http.NOT_SIMPLEFIN)
        self.assertEqual(browser.made, 0)

    def test_an_address_the_browser_reads_differently_is_refused(self):
        # Python and the browser do not always agree on where an address points. If they differ, nothing is sent.
        def elsewhere(url):
            return url, "https:", "evil.example", "", ""

        def other_simplefin(url):
            return url, "https:", "other.simplefin.org", "", ""

        def cannot(url):
            raise ValueError("Invalid URL: " + url)

        for parse in (elsewhere, other_simplefin, cannot):
            browser = Browser()
            with self.assertRaises(SimpleFinError) as caught:
                send(urllib.request.Request(CLAIM, data=b"", method="POST"), browser, parse)
            self.assertEqual(str(caught.exception), browser_http.NOT_SIMPLEFIN)
            self.assertEqual(browser.made, 0)

    def test_only_reading_and_claiming_are_possible(self):
        for method in ("PUT", "DELETE", "PATCH"):
            browser = Browser()
            with self.assertRaises(SimpleFinError):
                send(urllib.request.Request(HOST + "/simplefin/accounts", method=method), browser)
            self.assertEqual(browser.made, 0)

    def test_what_simplefin_refuses_is_said_in_its_usual_words(self):
        for status, words in ((403, "SimpleFIN refused the connection."), (402, "SimpleFIN says payment is required."),
                              (500, "SimpleFIN returned an error (code 500)."), (404, "SimpleFIN returned an error (code 404).")):
            with self.assertRaises(SimpleFinError) as caught:
                send(urllib.request.Request(HOST + "/simplefin/accounts"), Browser(status=status, text="secret body"))
            self.assertIn(words, str(caught.exception))
            self.assertNotIn("secret body", str(caught.exception))

    def test_no_answer_at_all_is_a_connection_problem(self):
        with self.assertRaises(SimpleFinError) as caught:
            send(urllib.request.Request(HOST + "/simplefin/accounts"), Browser(status=0))
        self.assertEqual(str(caught.exception), browser_http.UNREACHABLE)

    def test_an_error_never_carries_the_key(self):
        # A browser's own error text can quote the address, and the address of a claim is the token.
        loud = RuntimeError(f"NetworkError: failed to load {CLAIM} with Basic {PASSWORD} for {USER}")
        for request in (urllib.request.Request(CLAIM, data=b"", method="POST"),
                        urllib.request.Request(HOST + "/simplefin/accounts", headers={"Authorization": "Basic " + PASSWORD})):
            with self.assertRaises(SimpleFinError) as caught:
                send(request, Browser(fail=loud))
            self.assertEqual(str(caught.exception), browser_http.UNREACHABLE)
            self.assertIsNone(caught.exception.__cause__)
            self.assertTrue(caught.exception.__suppress_context__)
            for secret in SECRETS:
                self.assertNotIn(secret, str(caught.exception))

    def test_an_answer_from_somewhere_else_is_thrown_away(self):
        for landed in ("https://evil.example/simplefin/accounts", "http://beta-bridge.simplefin.org/simplefin/accounts", "not an address"):
            def parse(url):
                if url == "not an address":
                    raise ValueError(url)
                return as_browser(url)

            with self.assertRaises(SimpleFinError) as caught:
                send(urllib.request.Request(HOST + "/simplefin/accounts"), Browser(text=ACCESS, landed=landed), parse)
            self.assertEqual(str(caught.exception), browser_http.MOVED, landed)
        # The usual forward, from bridge.simplefin.org to beta-bridge.simplefin.org, is fine.
        browser = Browser(text="{}", landed=HOST + "/simplefin/accounts")
        self.assertEqual(send(urllib.request.Request("https://bridge.simplefin.org/simplefin/accounts"), browser), b"{}")

    def test_an_answer_too_large_to_be_real_is_refused(self):
        with mock.patch.object(browser_http, "LIMIT", 10):
            with self.assertRaises(SimpleFinError):
                send(urllib.request.Request(HOST + "/simplefin/accounts"), Browser(text="x" * 11))

    def test_a_browser_that_refuses_a_time_limit_still_works(self):
        class Strict(Browser):
            @property
            def timeout(self):
                return 0

            @timeout.setter
            def timeout(self, value):
                raise RuntimeError("InvalidAccessError")

        self.assertEqual(send(urllib.request.Request(HOST + "/simplefin/accounts"), Strict(text="{}")), b"{}")


class Installed(unittest.TestCase):
    """The whole path the phone page uses: simplefin's own functions, with the browser doing the sending."""

    def setUp(self):
        self.addCleanup(setattr, simplefin, "_browser_send", None)
        self.addCleanup(setattr, browser_http, "_rules_on", False)
        self.browser = Browser()
        for name, stand_in in (("_browser_request", self.browser), ("_browser_url", as_browser)):
            patcher = mock.patch.object(browser_http, name, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_nothing_changes_on_a_computer_until_it_is_installed(self):
        self.assertIsNone(simplefin._browser_send)
        browser_http.install(True)
        self.assertIs(simplefin._browser_send, browser_http.send)

    def test_connect_then_read_through_the_browser(self):
        browser_http.install(True)
        self.browser.responseText = ACCESS
        self.assertEqual(simplefin.claim(TOKEN), ACCESS)
        self.assertEqual(self.browser.asked, [("open", "POST", CLAIM, False), ("send",)])

        self.browser.asked.clear()
        self.browser.responseText = '{"accounts": [{"id": "made-up"}], "errlist": []}'
        self.assertEqual(simplefin.fetch(ACCESS, balances_only=True)["accounts"], [{"id": "made-up"}])
        opened, header, sent = self.browser.asked
        self.assertEqual(opened[:2], ("open", "GET"))
        self.assertTrue(opened[2].startswith(HOST + "/simplefin/accounts?version=2"))
        for secret in SECRETS:
            self.assertNotIn(secret, opened[2], "the login is not part of the address")
        self.assertEqual(header, ("header", "Authorization", "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()))
        self.assertEqual(sent, ("send",))

    def test_a_used_token_is_explained(self):
        browser_http.install(True)
        self.browser.status = 403
        with self.assertRaises(SimpleFinError) as caught:
            simplefin.claim(TOKEN)
        self.assertIn("already used", str(caught.exception))

    def test_the_computer_sender_is_not_touched_when_the_browser_one_is_in(self):
        browser_http.install(True)
        self.browser.responseText = "{}"
        with mock.patch.object(urllib.request, "build_opener", side_effect=AssertionError("the computer's sender was used")):
            self.assertEqual(simplefin.fetch(ACCESS), {})

    def test_nothing_is_sent_unless_the_page_found_its_rules_on(self):
        # The page checks at start-up that the browser applies its rules (phone/worker.mjs). Anything but a plain
        # yes, and neither the setup token nor the key leaves: the browser is never even asked.
        self.browser.responseText = ACCESS
        for found in ((), (False,), (None,), (1,), ("true",), ("yes",), ([True],)):
            browser_http.install(*found)
            for ask in (lambda: simplefin.claim(TOKEN), lambda: simplefin.fetch(ACCESS), lambda: simplefin.fetch(ACCESS, balances_only=True)):
                with self.assertRaises(SimpleFinError) as caught:
                    ask()
                self.assertEqual(str(caught.exception), browser_http.NO_RULES, found)
                for secret in SECRETS:
                    self.assertNotIn(secret, str(caught.exception))
            self.assertEqual((self.browser.made, self.browser.asked), (0, []), found)
        with mock.patch.object(urllib.request, "build_opener", side_effect=AssertionError("the computer's sender was used")):
            with self.assertRaises(SimpleFinError):
                simplefin.fetch(ACCESS)    # and it does not fall back to a sender the browser's rules would not cover

    def test_a_check_that_fails_later_switches_sending_off_again(self):
        browser_http.install(True)
        self.browser.responseText = ACCESS
        self.assertEqual(simplefin.claim(TOKEN), ACCESS)
        browser_http.install(False)
        self.browser.asked.clear()
        with self.assertRaises(SimpleFinError):
            simplefin.claim(TOKEN)
        self.assertEqual(self.browser.asked, [])


class Addresses(unittest.TestCase):
    """simplefin._checked, which both senders rely on."""

    def test_a_real_address_passes(self):
        self.assertEqual(simplefin._checked(ACCESS).hostname, "beta-bridge.simplefin.org")
        self.assertEqual(simplefin._checked(" https://bridge.simplefin.org/simplefin \n").hostname, "bridge.simplefin.org")

    def test_a_malformed_address_is_refused_in_plain_words_without_quoting_it(self):
        for bad in (f"https://evil.example\\@beta-bridge.simplefin.org/{PASSWORD}", f"https://us[er:{PASSWORD}@beta-bridge.simplefin.org/",
                    f"https://{USER}:{PASSWORD}@beta-bridge.simplefin.org:abc/simplefin", f"https://{USER}:{PASSWORD}@[bad/simplefin",
                    "http://beta-bridge.simplefin.org/", "https://simplefin.org.evil.example/", "not an address", ""):
            with self.assertRaises(SimpleFinError) as caught:
                simplefin._checked(bad)
            self.assertIn("doesn't look like a SimpleFIN address", str(caught.exception))
            for secret in SECRETS:
                self.assertNotIn(secret, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
