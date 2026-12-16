"""The connector for Claude (finlib/connector.py), against a made-up bank. Nothing here reaches a network.

Every account, payee and amount comes from the demo (tests/phone_bank.py). The login and token are made up."""
import base64
import contextlib
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import phone_bank  # noqa: E402
from finlib import connector, simplefin  # noqa: E402
from finlib.simplefin import SimpleFinError  # noqa: E402

KEY = phone_bank.LOGIN                       # "Basic " + the made-up login: one of the ways Claude can send the key
SHOWN = KEY.split()[1]                       # the key as the setup page gives it: one word, with nothing in front
SECRETS = (phone_bank.PASSWORD, phone_bank.USER, phone_bank.KEY, phone_bank.TOKEN, "MADE-UP-TOKEN",
           KEY, KEY.split()[1], "in-memory")
DIGITS = ("1234", "2345", "4821", "7710", "5678")     # the made-up accounts' last digits
ASKS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
REAL_OPENER = connector._opener              # kept, because every test starts with the network taken away
# Every way the made-up key could be written into a file or an answer.
KEY_WRITTEN = (phone_bank.PASSWORD, phone_bank.USER, KEY.split()[1], KEY.split()[1].rstrip("="),
               urllib.parse.quote(phone_bank.PASSWORD, safe=""), base64.b64encode(phone_bank.KEY.encode()).decode())
TWINS = {"Capital One Card 4821": "Capital One Card", "Capital One Card 7710": "Capital One Card"}    # two with one name


class Wire:
    """Stands where the network is, under the connector's own sender (connector._send): it answers what the made-up
    SimpleFIN would, and notes every request it was handed.

    status: answer every request with this HTTP status. takes: seconds each request moves the test's clock on."""

    def __init__(self, seen: list, clock: list | None = None, takes: float = 0, **shape):
        self.seen, self.clock, self.takes, self.shape = seen, clock, takes, shape
        self.used: set = set()
        self.status, self.location = None, ""

    def open(self, req, timeout=None):
        self.seen.append({"method": req.get_method(), "url": req.full_url, "key": req.get_header("Authorization"),
                          "agent": req.get_header("User-agent"), "timeout": timeout})
        if self.clock is not None:
            self.clock[0] += self.takes
        if self.status:
            raise urllib.error.HTTPError(req.full_url, self.status, "made up", {"Location": self.location}, None)
        got = phone_bank.answer(req.get_method(), req.full_url, req.get_header("Authorization") or "", phone_bank.TODAY,
                                used=self.used, **self.shape)
        if got["status"] != 200:
            raise urllib.error.HTTPError(req.full_url, got["status"], "made up", {}, None)
        return io.BytesIO(got["text"].encode("utf-8"))


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="connector-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patch = mock.patch.object(tempfile, "tempdir", str(self.tmp))     # the connector's working folders land here
        patch.start()
        self.addCleanup(patch.stop)
        self.asked: list = []                # every request to the made-up bank: (key, start, end, balances only)
        self.claims: list = []
        self.fetcher = self.bank()
        self.said: list[str] = []            # every answer the server gave, to search for what must never be in one
        self.wired: list = []                # every request that reached the connector's own sender (see wire)
        self.clock = [5000.0]                # the connector's clock, when a test takes hold of it (see held)
        for name, value in (("GATE", connector._Gate()),        # nothing counted yet
                            ("HOLD", connector._Hold(seconds=0)),  # nothing kept between calls, unless a test says so
                            ("_opener", self.no_network)):
            patch = mock.patch.object(connector, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def no_network(self):
        raise AssertionError("a test reached for the network")

    def wire(self, **more) -> Wire:
        """Put the made-up SimpleFIN where the network is. Calls then need fetcher=None, or claimer=None, to use it."""
        wire = Wire(self.wired, **more)
        patch = mock.patch.object(connector, "_opener", lambda: wire)
        patch.start()
        self.addCleanup(patch.stop)
        return wire

    def held(self, asks: int = connector.ASKS_A_MINUTE, refusals: int = connector.REFUSALS_A_MINUTE) -> None:
        """Take hold of the connector's clock (self.clock) and give it a brake with these limits."""
        for name, value in (("_now", lambda: self.clock[0]), ("GATE", connector._Gate(asks, refusals))):
            patch = mock.patch.object(connector, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def with_charges(self, charges, **shape):
        """The made-up bank with more charges on its checking account: [(days ago, dollars, the bank's words)]."""
        from datetime import datetime, timedelta, timezone
        answer = phone_bank.fetcher(**shape)

        def fetch(access, start=None, end=None, balances_only=False):
            self.asked.append((access, start, end, balances_only))
            sent = answer(access, start, end, balances_only)
            if not balances_only:
                for n, (ago, dollars, words) in enumerate(charges):
                    day = phone_bank.TODAY - timedelta(days=ago)
                    if (start is None or day >= start) and (end is None or day < end):
                        when = int(datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc).timestamp())
                        sent["accounts"][0]["transactions"].append(
                            {"id": f"more-{n}", "posted": when, "amount": f"{dollars:.2f}", "description": words})
            return sent
        return fetch

    def bank(self, **shape):
        """The made-up bank, which turns away any key but its own, noting what it is asked."""
        answer = phone_bank.fetcher(**shape)

        def fetch(access, start=None, end=None, balances_only=False):
            self.asked.append((access, start, end, balances_only))
            return answer(access, start, end, balances_only)
        return fetch

    def send(self, method, path, headers=None, body=b"", **more):
        more.setdefault("fetcher", self.fetcher)
        more.setdefault("claimer", phone_bank.claimer(self.claims))
        more.setdefault("today", phone_bank.TODAY)
        status, head, out = connector.respond(method, path, headers or {}, body, **more)
        self.said.append(json.dumps(head) + out.decode("utf-8"))
        return status, head, out

    def rpc(self, message, key=KEY, headers=None, **more):
        head = {**ASKS, **({"Authorization": key} if key else {}), **(headers or {})}
        status, got, out = self.send("POST", "/mcp", head, json.dumps(message).encode("utf-8"), **more)
        return status, got, (json.loads(out) if out else None)

    def call(self, name, args=None, **more):
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                       "params": {"name": name, "arguments": args or {}}}, **more)
        self.assertEqual(status, 200)
        self.assertEqual(out["id"], 7)
        result = out["result"]
        self.assertEqual([part["type"] for part in result["content"]], ["text"])
        return result["content"][0]["text"], result["isError"]

    def folders(self) -> list[str]:
        return sorted(p.name for p in self.tmp.iterdir())


class Handshake(Case):
    def test_claude_can_connect_and_see_the_tools_without_a_key(self):
        status, head, out = self.rpc({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "Anthropic", "version": "1.0.0"}}}, key="")
        self.assertEqual((status, head["Content-Type"], head["Cache-Control"]), (200, "application/json", "no-store"))
        result = out["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18", "a version this server speaks is answered with itself")
        self.assertEqual(result["capabilities"], {"tools": {"listChanged": False}, "resources": {}, "extensions": {
            "io.modelcontextprotocol/ui": {"mimeTypes": ["text/html;profile=mcp-app"]}}},
            "the handshake says there are screens, or Claude shows none")
        self.assertEqual(result["serverInfo"]["name"], "money-check")
        self.assertIn("read-only", result["instructions"])
        self.assertIn("Never ask the person for their SimpleFIN key", result["instructions"])
        self.assertNotIn("Mcp-Session-Id", head, "no sessions: every request stands alone")
        status, _head, out = self.rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}, key="")
        self.assertEqual((status, out), (202, None))
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}, key="")
        tools = {tool["name"]: tool for tool in out["result"]["tools"]}
        self.assertEqual(sorted(tools), ["check_my_money", "daily_check", "find_payments", "forget_me", "list_my_accounts",
                                         "save_from_screens", "save_my_settings", "try_a_payment"])
        for name, tool in tools.items():
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertIs(tool["inputSchema"]["additionalProperties"], False)
            reads = name in ("check_my_money", "daily_check", "find_payments", "list_my_accounts", "try_a_payment")
            self.assertEqual(tool["annotations"]["readOnlyHint"], reads, name)
            self.assertEqual(tool["annotations"]["destructiveHint"], name == "forget_me", "only forget_me deletes")
            if reads:
                self.assertIn("Read-only", tool["description"])
        self.assertEqual(self.asked, [], "connecting asks the bank nothing")

    def test_a_version_it_does_not_speak_gets_its_newest(self):
        for asked in ("2026-07-28", "1999-01-01", None, 5):
            _status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": asked}})
            self.assertEqual(out["result"]["protocolVersion"], connector.PROTOCOLS[0])
        for asked in connector.PROTOCOLS:
            _status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": asked}})
            self.assertEqual(out["result"]["protocolVersion"], asked)

    def test_the_rest_of_the_protocol(self):
        self.assertEqual(self.rpc({"jsonrpc": "2.0", "id": "a", "method": "ping"})[2], {"jsonrpc": "2.0", "id": "a", "result": {}})
        self.assertEqual(self.rpc({"jsonrpc": "2.0", "id": 1, "method": "prompts/list"})[2]["result"], {"prompts": []})
        self.assertEqual([r["uri"] for r in self.rpc({"jsonrpc": "2.0", "id": 1, "method": "resources/list"})[2]["result"]["resources"]],
                         [connector.SCREENS_URI], "one resource: the page the screens are drawn on (see Screens)")
        self.assertEqual(self.rpc({"jsonrpc": "2.0", "id": 1, "method": "resources/templates/list"})[2]["result"], {"resourceTemplates": []})
        self.assertEqual(self.rpc({"jsonrpc": "2.0", "id": 1, "method": "sampling/createMessage"})[2]["error"]["code"], -32601)
        for name in ("send_money", None, 5, ["list_my_accounts"], {"name": "list_my_accounts"}):
            status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name}})
            self.assertEqual((status, out["error"]["code"]), (200, -32602), name)
        self.assertEqual(self.rpc({"id": 1, "method": "ping"})[2]["error"]["code"], -32600)
        self.assertEqual(self.rpc({"jsonrpc": "2.0", "id": 4, "result": {}}), (202, {"Cache-Control": "no-store"}, None),
                         "a reply to something this server never asked is let pass")
        status, _head, out = self.send("POST", "/mcp", ASKS, b"{not json")
        self.assertEqual((status, json.loads(out)["error"]["code"]), (400, -32700))
        status, _head, out = self.rpc([{"jsonrpc": "2.0", "method": "notifications/initialized"},
                                       {"jsonrpc": "2.0", "id": 1, "method": "ping"}])
        self.assertEqual((status, out), (200, [{"jsonrpc": "2.0", "id": 1, "result": {}}]))
        self.assertEqual(self.rpc([{"jsonrpc": "2.0", "method": "notifications/initialized"}])[0], 202)
        self.assertEqual(self.rpc([])[0], 400)
        for method in ("GET", "DELETE", "PUT"):
            status, head, out = self.send(method, "/mcp", ASKS)
            self.assertEqual((status, head["Allow"], json.loads(out)["error"]["code"]), (405, "POST", -32000))
        status, _head, _out = self.send("POST", "/mcp", ASKS, b" " * (connector.MAX_BODY + 1))
        self.assertEqual(status, 413)
        self.assertEqual(self.asked, [])


class Reading(Case):
    def test_the_accounts_are_listed_with_one_request_and_no_numbers(self):
        text, wrong = self.call("list_my_accounts")
        self.assertFalse(wrong)
        self.assertTrue(text.startswith("MY ACCOUNTS AT SIMPLEFIN, read Dec 1, 2026\n"))
        for line in ("- Wells Fargo Checking: bank account (a guess from its names). $1,750.00 available as of Dec 1, 2026.",
                     "- Capital One Card (1): credit card (a guess from its names). Owes $250.00 as of Dec 1, 2026.",
                     "- Capital One Card (2): credit card", "- Fidelity Brokerage: investment account (a guess from its names). Worth $6,140.00"):
            self.assertIn(line, text)
        self.assertEqual([(start, balances_only) for _access, start, _end, balances_only in self.asked], [(None, True)])

    def test_a_money_check_reads_the_last_months_in_three_requests(self):
        text, wrong = self.call("check_my_money")
        self.assertFalse(wrong, text)
        self.assertTrue(text.startswith("MONEY CHECK, read Dec 1, 2026\nRead through SimpleFIN by the Money Check connector"))
        for part in ("It covers 8 accounts:", "== ACCOUNTS ==", "- Wells Fargo Checking: bank account,", "$1,750.00 available as of Dec 1, 2026.",
                     "Owes $250.00 as of", "== WORTH A SECOND LOOK ==", "== SUBSCRIPTIONS:", "Netflix", "How to cancel:", "== SPENDING ==",
                     "Zelle to a person", "== WHAT THIS LEAVES OUT ==", "The connector can only read"):
            self.assertIn(part, text)
        self.assertNotIn("Jordan", text, "a person's name stays out unless it is asked for")
        self.assertNotRegex(text, r"these files|the files|CSV|export|--[a-z]", "nobody picked a file, so nothing speaks of one")
        self.assertNotIn("MY MONEY SUMMARY", text, "it is an answer to Claude, not something the person pasted")
        self.assertLess(len(text), 20_000, "small enough for a free plan's chat")
        self.assertEqual([balances_only for _a, _s, _e, balances_only in self.asked], [True, False, False],
                         "the accounts, then two stretches of history")
        days = [(end - start).days for _a, start, end, _b in self.asked[1:]]
        self.assertTrue(all(0 < n <= simplefin.REQUEST_DAYS for n in days), days)

    def test_what_was_asked_for_changes_what_comes_back(self):
        text, _wrong = self.call("check_my_money", {"balances": False})
        self.assertNotIn("available as of", text)
        self.assertNotIn("Owes $", text)
        self.assertIn("- Balances. Call again with balances on if the person wants them.", text)
        text, _wrong = self.call("check_my_money", {"people": True})
        self.assertIn("Zelle to Jordan Lee", text)
        self.assertNotIn("a person", text.split("== WHAT THIS LEAVES OUT ==")[0])

    def test_an_account_can_be_left_out_by_the_name_it_was_given(self):
        text, wrong = self.call("check_my_money", {"leave_out": ["apple card", "  Capital One   Card (2) "]})
        self.assertFalse(wrong, text)
        self.assertIn("It covers 6 accounts:", text)
        self.assertNotIn("Apple Card:", text)
        self.assertIn("- Capital One Card (1): credit card", text, "the one that stays keeps the name it was listed under")
        self.assertNotIn("Capital One Card (2)", text)

    def test_a_name_no_account_has_is_not_answered(self):
        text, wrong = self.call("check_my_money", {"leave_out": ["Wolf Bank"]})
        self.assertTrue(wrong)
        self.assertIn('No account is called "Wolf Bank", so this was not answered.', text)
        self.assertIn("Apple Card; Bank of America Card; Capital One Card (1); Capital One Card (2); Fidelity Brokerage", text)
        self.assertEqual(len(self.asked), 1, "the accounts were listed, and no history was asked for")
        text, wrong = self.call("check_my_money", {"kinds": {"Nobody's": "bank"}})
        self.assertTrue(wrong)
        text, wrong = self.call("check_my_money", {"leave_out": [name for name in (
            "Wells Fargo Checking", "Wells Fargo Card", "Capital One Card (1)", "Capital One Card (2)", "Bank of America Card",
            "PNC Card", "Apple Card", "Fidelity Brokerage")]})
        self.assertEqual((text, wrong), ("No account is left to read.", True))

    def test_a_wrong_guess_can_be_corrected(self):
        text, wrong = self.call("check_my_money", {"kinds": {"Fidelity Brokerage": "bank", "Apple Card": "credit card"}})
        self.assertFalse(wrong, text)
        self.assertIn("- Fidelity Brokerage: bank account,", text)
        self.assertIn("- Apple Card: credit card,", text)
        for bad in ({"kinds": {"Apple Card": "wallet"}}, {"kinds": ["Apple Card"]}, {"leave_out": "Apple Card"}, {"leave_out": [3]}):
            text, wrong = self.call("check_my_money", bad)
            self.assertTrue(wrong, bad)
            self.assertRegex(text, r"^(kinds|leave_out) must ")

    def test_what_simplefin_says_is_passed_on(self):
        fetcher = self.bank(errlist=[{"code": "con.auth", "msg": "Wells Fargo needs you to sign in again.", "conn_id": "c9"}])
        text, wrong = self.call("list_my_accounts", fetcher=fetcher)
        self.assertIn("SIMPLEFIN SAYS:\n- Wells Fargo needs you to sign in again.", text)
        text, wrong = self.call("check_my_money", fetcher=fetcher)
        self.assertFalse(wrong)
        self.assertIn("SIMPLEFIN SAYS: Wells Fargo needs you to sign in again.", text)

    def test_an_account_in_another_currency_is_named_and_not_read(self):
        euros = {"id": "ACT-EUR", "conn_id": "c0", "name": "Holiday Fund", "currency": "EUR", "balance": "90.00",
                 "available-balance": "90.00", "balance-date": 1796126400, "transactions": []}
        fetcher = self.bank(extra=[euros])
        text, _wrong = self.call("list_my_accounts", fetcher=fetcher)
        self.assertIn("- Wells Fargo Holiday Fund: in EUR, so it is not read. Only US dollar accounts are.", text)
        text, wrong = self.call("check_my_money", {"leave_out": ["Wells Fargo Holiday Fund"]}, fetcher=fetcher)
        self.assertTrue(wrong, "an account that is not read cannot be named to leave out")
        text, wrong = self.call("check_my_money", fetcher=fetcher)
        self.assertFalse(wrong)
        self.assertIn("It covers 8 accounts:", text)

    def test_trouble_at_simplefin_is_said_plainly(self):
        def refused(*_args, **_more):
            raise SimpleFinError(simplefin._http_message(403))
        text, wrong = self.call("check_my_money", fetcher=refused)
        self.assertEqual((text, wrong), (simplefin._http_message(403), True))

        def broken(access, *_args, **_more):
            raise RuntimeError(f"could not open {access}")       # an error whose own words quote the key
        text, wrong = self.call("check_my_money", fetcher=broken)
        self.assertEqual((text, wrong), (connector.BROKEN, True))
        text, wrong = self.call("check_my_money", fetcher=lambda *a, **k: {"errlist": [], "connections": [], "accounts": []})
        self.assertEqual((text, wrong), ("SimpleFIN lists no accounts for this key. Banks are connected at bridge.simplefin.org.", True))
        self.assertEqual(self.folders(), [], "whatever went wrong, the working folder is gone")


class TheKey(Case):
    def test_without_a_key_nothing_is_read_and_claude_is_told_what_to_say(self):
        for name in ("check_my_money", "list_my_accounts"):
            text, wrong = self.call(name, key="")
            self.assertEqual((text, wrong), (connector.NO_KEY, True))
        for key in ("Basic", "Basic !!!", "Bearer", "Basic " + base64.b64encode(b"no-colon").decode(),
                    "Basic " + base64.b64encode(b":nothing-first").decode(), "Basic " + base64.b64encode(b"user:").decode(),
                    "Basic " + base64.b64encode(b"user:pass word").decode(), "Basic " + base64.b64encode(b"us\ner:pw").decode(),
                    "Basic " + base64.b64encode(b"\xff\xfe:pw").decode(), "https://user:pw@evil.example/simplefin", "x" * 2000):
            text, wrong = self.call("list_my_accounts", key=key)
            self.assertEqual((text, wrong), (connector.BAD_KEY, True), key)
        self.assertEqual(self.asked, [], "the bank was asked nothing")
        self.assertIn("Never ask the person to paste the key into this chat.", connector.NO_KEY)

    def test_a_setup_token_saved_as_the_key_is_named_for_what_it_is(self):
        for header in (phone_bank.TOKEN, "Bearer " + phone_bank.TOKEN):
            text, wrong = self.call("check_my_money", headers={"Authorization": header})
            self.assertTrue(wrong)
            self.assertEqual(text, connector.TOKEN_AS_KEY)
        self.assertEqual(self.asked, [], "it is sent nowhere")

    def test_the_key_is_read_however_claudes_box_sent_it(self):
        bare = KEY.split()[1]
        for headers in ({"Authorization": KEY}, {"authorization": "basic " + bare}, {"Authorization": "Bearer " + KEY},
                        {"Authorization": "Bearer " + bare}, {"Authorization": bare}, {"X-API-Key": KEY}, {"x-auth-token": bare},
                        {"x-api-key": bare}, {"api-key": bare}):
            self.asked.clear()
            text, wrong = self.call("list_my_accounts", key="", headers=headers)
            self.assertFalse(wrong, headers)
            self.assertEqual([access for access, *_rest in self.asked], [phone_bank.KEY], headers)

    def test_every_request_goes_to_simplefin_with_the_key_that_came_with_it(self):
        self.call("check_my_money")
        self.assertEqual({access for access, *_rest in self.asked}, {phone_bank.KEY})
        self.assertEqual(connector.access_from(KEY), phone_bank.KEY)

    def test_a_key_cannot_send_a_request_anywhere_else(self):
        for login in ("user:pw@evil.example/x", "user@evil.example:pw", "evil.example/x?:pw", "user:pw#@evil.example",
                      "user:p%40w", "us%er:p:w/..", "//evil.example:pw", "user\\@evil.example:pw"):
            access = connector.access_from("Basic " + base64.b64encode(login.encode()).decode())
            parts = simplefin._checked(access)
            self.assertEqual((parts.hostname, parts.port, parts.path), (connector.HOST, None, connector.ROOT), login)
            user, _colon, password = login.partition(":")
            self.assertEqual((urllib.parse.unquote(parts.username), urllib.parse.unquote(parts.password)), (user, password),
                             "and SimpleFIN is sent the login exactly as it was given")

    def test_the_key_is_never_written_down_and_nothing_is_left_behind(self):
        seen = []

        def looking(access, start=None, end=None, balances_only=False):
            # While SimpleFIN is being asked, the working folder exists. Nothing in it holds the key, however written.
            for path in self.tmp.rglob("*"):
                if path.is_file():
                    seen.append(path.name)
                    held = path.read_bytes()
                    for written in KEY_WRITTEN:
                        self.assertNotIn(written.encode(), held, path.name)
            return self.fetcher(access, start, end, balances_only)

        for tool in ("check_my_money", "list_my_accounts"):
            with mock.patch.object(simplefin, "save_access", wraps=simplefin.save_access) as saved:
                text, wrong = self.call(tool, fetcher=looking)
            self.assertFalse(wrong, text)
            self.assertEqual({call.args[1] for call in saved.call_args_list}, {connector.STAND_IN}, "only the stand-in is ever saved")
            self.assertEqual(self.folders(), [], "the working folder is removed before the answer goes out")
        self.assertIn(simplefin.ACCESS_FILE, seen, "the folder was looked into while it held the stand-in")
        self.assertIn(connector.DATABASE, seen, "and while it held what the bank sent")

    def test_the_same_holds_with_the_connectors_own_sender(self):
        wire = self.wire()
        real = wire.open

        def looking(req, timeout=None):
            for path in self.tmp.rglob("*"):
                if path.is_file():
                    held = path.read_bytes()
                    for written in KEY_WRITTEN:
                        self.assertNotIn(written.encode(), held, path.name)
            return real(req, timeout)
        wire.open = looking
        text, wrong = self.call("check_my_money", fetcher=None)
        self.assertFalse(wrong, text)
        self.assertEqual(len(self.wired), 3)
        self.assertEqual(self.folders(), [])

    def test_nothing_is_printed_or_logged(self):
        self.wire()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), self.assertNoLogs(level="DEBUG"):
            self.call("check_my_money", fetcher=None)
            self.call("list_my_accounts", fetcher=None)
            self.call("list_my_accounts", key="Basic nonsense")
            self.call("list_my_accounts", key="Basic " + base64.b64encode(b"nobody:nothing-real-1").decode(), fetcher=None)
            self.send("POST", "/key", {"Host": "money.example"}, b"token=" + phone_bank.TOKEN.encode(), claimer=None)
            self.send("POST", "/key", {"Host": "money.example"}, b"token=" + phone_bank.TOKEN.encode(), claimer=None)
            self.send("GET", "/")
            self.send("POST", "/mcp", ASKS, b"{not json")
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))

    def test_a_folder_left_by_a_request_that_died_is_cleared_by_whatever_comes_next(self):
        old, new = self.tmp / "money-check-old", self.tmp / "money-check-new"
        long_ago = time.time() - connector.STALE - 60

        def left_behind():
            for folder in (old, new):
                (folder / "data").mkdir(parents=True, exist_ok=True)
                (folder / "data" / "finances.db").write_text("left behind", encoding="utf-8")
            os.utime(old, (long_ago, long_ago))

        for what, ask in (("the setup page", lambda: self.send("GET", "/")),
                          ("a page that is not there", lambda: self.send("GET", "/nothing")),
                          ("Claude connecting, with no key", lambda: self.rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, key="")),
                          ("a request that is turned away", lambda: self.send("POST", "/mcp", ASKS, b"{not json")),
                          ("a tool call", lambda: self.call("list_my_accounts"))):
            left_behind()
            ask()
            self.assertEqual(self.folders(), ["money-check-new"], what + ": the old one is gone, one still in use is left alone")

    def test_no_answer_ever_holds_the_key_a_number_or_an_id(self):
        self.rpc({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        self.rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        for args in ({}, {"people": True, "balances": True}, {"leave_out": ["Nobody"]}, {"kinds": {"Apple Card": "bank"}}):
            self.call("check_my_money", args)
        self.call("list_my_accounts")
        self.call("list_my_accounts", key="Basic nonsense")

        def broken(access, *_args, **_more):
            raise ValueError(access)
        self.call("check_my_money", fetcher=broken)
        self.send("GET", "/")
        self.send("POST", "/key", {}, b"token=")
        said = "\n".join(self.said)
        ids = [a["id"] for a in phone_bank.payload()["accounts"]]
        self.assertTrue(ids)
        for secret in (*SECRETS, *KEY_WRITTEN, *DIGITS, *ids, "ACT-", "sf-1", "conn_id", "Traceback", "finances.db", str(self.tmp)):
            self.assertNotIn(secret, said, secret)


def unpacked(result: dict) -> dict:
    """The screens' data in a check_my_money answer, the way the chat's page reads it (dashboard/chat.js)."""
    packed = result["_meta"][connector.SCREENS_KEY]
    assert packed["v"] == 1
    return json.loads(gzip.decompress(base64.b64decode(packed["gzip"])).decode("utf-8"))


class Screens(Case):
    """The dashboard's screens, which Claude shows under an answer where it can (MCP Apps)."""

    def answer(self, args=None, **more):
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                       "params": {"name": "check_my_money", "arguments": args or {}}}, **more)
        self.assertEqual(status, 200)
        return out["result"]

    def test_the_tool_names_its_screens_and_claude_can_read_them(self):
        _s, _h, out = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, key="")
        tools = {tool["name"]: tool for tool in out["result"]["tools"]}
        self.assertEqual(tools["check_my_money"]["_meta"]["ui"]["resourceUri"], connector.SCREENS_URI)
        self.assertNotIn("_meta", tools["list_my_accounts"])
        _s, _h, out = self.rpc({"jsonrpc": "2.0", "id": 2, "method": "resources/list"}, key="")
        self.assertEqual([(r["uri"], r["mimeType"]) for r in out["result"]["resources"]],
                         [(connector.SCREENS_URI, "text/html;profile=mcp-app")])
        _s, _h, out = self.rpc({"jsonrpc": "2.0", "id": 3, "method": "resources/read",
                                "params": {"uri": connector.SCREENS_URI}}, key="")
        [page] = out["result"]["contents"]
        self.assertEqual((page["uri"], page["mimeType"]), (connector.SCREENS_URI, "text/html;profile=mcp-app"))
        self.assertTrue(page["text"].startswith("<!DOCTYPE html>") or page["text"].lower().startswith("<!doctype html>"))
        self.assertEqual(page["_meta"]["ui"]["csp"], {"connectDomains": [], "resourceDomains": []},
                         "the page asks no address of its own")
        _s, _h, out = self.rpc({"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "ui://other"}}, key="")
        self.assertEqual(out["error"]["code"], -32002)

    def test_an_answer_carries_the_dashboards_own_data_for_its_screens(self):
        result = self.answer()
        self.assertFalse(result["isError"])
        self.assertEqual([part["type"] for part in result["content"]], ["text"], "Claude's text is unchanged")
        data = unpacked(result)
        for key in ("accounts", "transactions", "recurring", "health", "range", "screens"):
            self.assertIn(key, data)
        self.assertEqual(data["screens"]["made"], phone_bank.TODAY.isoformat())
        self.assertTrue(data["transactions"])
        self.assertTrue(all(t["description"] == "" for t in data["transactions"]), "never a line the way the bank wrote it")
        self.assertEqual((data["imports"], data["last_import"], data["health"]["first_name"]), ([], None, ""))
        cards = {c["name"]: c for c in data["health"]["cards"]}
        self.assertTrue(cards)
        for card in cards.values():
            self.assertTrue(card["terms_unknown"], "a card's terms are not sent by banks, so they are unknown")
            self.assertNotIn(("warning", "No autopay"), [tuple(f) for f in card.get("flags", [])])
        self.assertLess(len(json.dumps(result)), 140_000, "an answer fits in what Claude takes")

    def test_the_screens_hold_nothing_the_text_leaves_out(self):
        for args in ({}, {"people": True}):
            data = json.dumps(unpacked(self.answer(args)))
            ids = [a["id"] for a in phone_bank.payload()["accounts"]]
            # sf-1 and the like are this program's own names for the accounts, which the screens join things up by
            for secret in (*SECRETS, *KEY_WRITTEN, *DIGITS, *ids, "ACT-", "conn_id", "Traceback", "finances.db", str(self.tmp)):
                self.assertNotIn(secret, data, secret)

    def test_people_paid_through_an_app_are_not_named_unless_asked(self):
        data = json.dumps(unpacked(self.answer()))
        self.assertNotIn("Jordan", data)
        self.assertNotIn("jordan", data, "nor in the keys the screens group payees by")
        self.assertIn("Zelle to a person", data)
        named = json.dumps(unpacked(self.answer({"people": True})))
        self.assertIn("Zelle to Jordan Lee", named)

    def test_no_balances_means_no_screens(self):
        result = self.answer({"balances": False})
        self.assertFalse(result["isError"])
        self.assertNotIn("_meta", result, "the screens are made of balances")

    def test_a_failed_check_carries_no_screens(self):
        def broken(*_args, **_more):
            raise SimpleFinError(simplefin._http_message(403))
        result = self.answer(fetcher=broken)
        self.assertTrue(result["isError"])
        self.assertNotIn("_meta", result)

    def test_too_much_to_carry_leaves_out_the_oldest_days_and_says_from_when(self):
        data = unpacked(self.answer())
        days = sorted({t["date"] for t in data["transactions"]})
        whole = len(connector._pack(data)["gzip"])
        bare = len(connector._pack(dict(data, transactions=[]))["gzip"])
        room = (whole + bare) // 2                    # room for some of the days, not all
        packed = connector._pack(data, room=room)
        self.assertLessEqual(len(packed["gzip"]), room)
        cut = json.loads(gzip.decompress(base64.b64decode(packed["gzip"])))
        since = cut["screens"]["since"]
        self.assertGreater(since, days[0])
        self.assertEqual(cut["range"]["from"], since)
        self.assertTrue(cut["transactions"] and all(t["date"] >= since for t in cut["transactions"]))
        self.assertEqual(cut["screens"]["left_out"], len(data["transactions"]) - len(cut["transactions"]))
        self.assertEqual({t["date"] for t in cut["transactions"]}, {d for d in days if d >= since}, "whole days only")
        self.assertIsNone(connector._pack(data, room=10), "nothing at all rather than a broken page")

    def test_screens_that_would_hold_the_key_are_not_sent(self):
        data = unpacked(self.answer())
        data["accounts"][0]["name"] = "Checking " + phone_bank.PASSWORD
        with self.assertRaises(RuntimeError):
            connector._pack(data, connector._secrets(phone_bank.KEY))
        with mock.patch.object(connector, "_screens", lambda *a, **k: data):
            result = self.answer()
        self.assertTrue(result["isError"])
        self.assertNotIn("_meta", result)
        self.assertNotIn(phone_bank.PASSWORD, json.dumps(result))


class Setup(Case):
    ADDRESS = "https://money.example/mcp"

    def page(self, method="GET", path="/", body=b"", **more):
        more.setdefault("build", {"address": self.ADDRESS, "runs": "Example <b>Class</b>", "repo": "https://github.com/example/money",
                                  "commit": "0123456789abcdef0123"})
        status, head, out = self.send(method, path, {"Host": "money.example"}, body, **more)
        return status, head, out.decode("utf-8")

    def test_the_page_says_who_runs_it_and_runs_one_script_of_its_own(self):
        status, head, html = self.page()
        self.assertEqual((status, head["Content-Type"], head["Cache-Control"]), (200, "text/html; charset=utf-8", "no-store"))
        policy = head["Content-Security-Policy"]
        self.assertTrue(policy.startswith("default-src 'none'; style-src 'sha256-"))
        self.assertIn("form-action 'self'", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertEqual(html.count("<script"), 1, "the one that sends the form once; see the test of the policy")
        self.assertNotIn("<script ", html, "and it is in the page, not loaded from anywhere")
        self.assertEqual((head["Referrer-Policy"], head["X-Frame-Options"]), ("no-referrer", "DENY"))
        self.assertIn("This connector is run by Example &lt;b&gt;Class&lt;/b&gt;.", html, "a name is shown as plain words")
        self.assertIn("pass through it each time Claude checks your money", html)
        self.assertIn('<a href="https://github.com/example/money"', html)
        self.assertIn("(version 0123456789ab)", html)
        self.assertIn("Not affiliated with SimpleFIN, Anthropic or any bank.", html)
        self.assertIn('<form method="post" action="/key" autocomplete="off">', html)
        self.assertNotRegex(html, r'(src|href)="(?!https://github\.com/example/money")', "nothing is loaded from anywhere")
        self.assertEqual(self.claims, [])

    def test_a_token_is_traded_once_for_the_key_and_the_way_into_claude(self):
        status, head, html = self.page("POST", "/key", ("token=" + urllib.parse.quote(phone_bank.TOKEN[:30] + " \n" + phone_bank.TOKEN[30:])).encode())
        self.assertEqual(status, 200)
        self.assertEqual(len(self.claims), 1, "one request to SimpleFIN, never a second")
        self.assertIn(f'<input id="key" type="password" readonly value="{SHOWN}" aria-label="Your key">', html)
        self.assertEqual(html.count(SHOWN), 1, "the key is on the page once, in the box that hides it")
        link = ("https://claude.ai/customize/connectors?modal=add-custom-connector&amp;connectorName=Money%20Check"
                "&amp;connectorUrl=https%3A%2F%2Fmoney.example%2Fmcp")
        self.assertIn(f'<a class="btn" href="{link}" target="_blank" rel="noopener noreferrer">Add to Claude</a>', html)
        # The second button is the same link, marked the way Claude's app leaves a link to the browser on an iPhone.
        self.assertIn(f'<a class="btn quiet" href="{link}#no_universal_links" target="_blank" rel="noopener noreferrer">'
                      "Add in the browser instead</a>", html)
        self.assertEqual(html.count("https://claude.ai/"), 2, "two links, both to Claude's own add box, and neither holds the key")
        self.assertIn("<code>https://money.example/mcp</code>", html)
        self.assertIn("Never paste it into a chat.", html)
        policy = head["Content-Security-Policy"]
        self.assertRegex(policy, r"script-src 'sha256-[A-Za-z0-9+/=]+'$", "the one script is the copy button's, and only it can run")
        self.assertEqual(html.count("<script>"), 1)
        self.assertEqual(head["Cache-Control"], "no-store")
        self.assertEqual(self.folders(), [], "nothing is written anywhere")
        self.assertEqual(self.asked, [], "and the accounts are not read")

    def test_the_key_the_page_gives_is_one_word_and_is_read_back_however_claude_sends_it(self):
        _status, _head, html = self.page("POST", "/key", b"token=" + phone_bank.TOKEN.encode())
        shown = re.search(r'<input id="key" type="password" readonly value="([^"]*)"', html).group(1)
        self.assertRegex(shown, r"\A[A-Za-z0-9+/]+={0,2}\Z", "no space and no word in front: it fits an API key box and a header alike")
        # Claude's box sends an API key as "Authorization: Bearer" or with nothing in front, or in a header of its own.
        for sent in (shown, "Bearer " + shown, "bearer  " + shown, "Basic " + shown, "Bearer Basic " + shown):
            self.assertEqual(connector.access_from(sent), phone_bank.KEY, sent)
        for words in ("leave <b>No sign-in</b> chosen", "Under <b>Request headers</b>, tap <b>Add header</b>",
                      "choose <code>x-api-key</code> as its name", "asks for an <b>API key</b> instead",
                      "Do not tap outside the box", "Claude cannot change a key once it is saved"):
            self.assertIn(words, html)

    def test_the_policy_allows_exactly_the_style_and_script_the_page_holds(self):
        def allowed(policy: str, what: str) -> list[str]:
            return re.findall(r"'(sha256-[A-Za-z0-9+/=]+)'", next((part for part in policy.split("; ") if part.startswith(what)), ""))

        def fingerprint(text: str) -> str:
            return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")

        pages = [self.page(), self.page("POST", "/key", b"token=" + phone_bank.TOKEN.encode()), self.page("GET", "/nothing")]
        self.assertIn('id="key"', pages[1][2])
        for _status, head, html in pages:
            policy = head["Content-Security-Policy"]
            styles, scripts = re.findall(r"(?s)<style>(.*?)</style>", html), re.findall(r"(?s)<script>(.*?)</script>", html)
            self.assertEqual(len(styles), 1)
            self.assertEqual(allowed(policy, "style-src"), [fingerprint(styles[0])], "the style the page holds is the one allowed")
            self.assertEqual(allowed(policy, "script-src"), [fingerprint(script) for script in scripts])
            self.assertNotRegex(html, r"(?i)<script[^>]+src=|<link|<img|<iframe|\son[a-z]+=|javascript:", "nothing else could run or load")
            self.assertNotIn("unsafe", policy)
        # The page with the token box holds the script that sends the form once; the page with the key, the one that
        # copies it; a page with neither holds none, and its policy allows none.
        scripts = [re.findall(r"(?s)<script>(.*?)</script>", html) for _status, _head, html in pages]
        self.assertEqual(scripts, [[connector._ONCE], [connector._COPY], []])
        self.assertNotIn("script-src", pages[2][1]["Content-Security-Policy"])
        for script in (connector._ONCE, connector._COPY):
            self.assertNotRegex(script, r"fetch|XMLHttpRequest|sendBeacon|WebSocket|import|eval|location|cookie|Storage",
                                "a script on these pages sends nothing anywhere and keeps nothing")

    def test_a_token_is_traded_with_one_request_to_the_bridge(self):
        self.wire()
        status, _head, html = self.page("POST", "/key", b"token=" + phone_bank.TOKEN.encode(), claimer=None)
        self.assertEqual(status, 200)
        self.assertIn(f'value="{SHOWN}"', html)
        self.assertEqual(self.wired, [{"method": "POST", "url": phone_bank.CLAIM, "key": None, "agent": simplefin.USER_AGENT,
                                       "timeout": connector.WAIT}], "one request, to the bridge, with no key in it")
        # The same token again: SimpleFIN turns it away, the page says why, and that is counted.
        status, _head, html = self.page("POST", "/key", b"token=" + phone_bank.TOKEN.encode(), claimer=None)
        self.assertIn("already used or doesn&#x27;t exist", html)
        self.assertNotIn('id="key"', html)
        self.assertEqual((len(self.wired), len(connector.GATE._refused)), (2, 1))

    def test_a_token_for_any_other_address_is_sent_nowhere(self):
        self.wire()
        for address in ("https://simplefin.org:22/", "https://other.simplefin.org/simplefin/claim/ABC",
                        "https://bridge.simplefin.org/simplefin/claim/ABC", "https://beta-bridge.simplefin.org:8443/simplefin/claim/ABC",
                        "https://beta-bridge.simplefin.org/simplefin/claim/ABC/more", "https://beta-bridge.simplefin.org/simplefin/claim/",
                        "https://beta-bridge.simplefin.org/simplefin/claim/ABC?next=1", "https://beta-bridge.simplefin.org/simplefin/accounts",
                        "https://beta-bridge.simplefin.org/simplefin/claim/%2e%2e", "https://user:pw@beta-bridge.simplefin.org/simplefin/claim/ABC",
                        "https://evil.example%2f.simplefin.org/simplefin/claim/ABC"):
            token = base64.b64encode(address.encode()).decode()
            status, _head, html = self.page("POST", "/key", b"token=" + urllib.parse.quote(token).encode(), claimer=None)
            self.assertEqual(status, 200, address)
            self.assertIn("it was sent nowhere and is still unused", html, address)
            self.assertNotIn('id="key"', html)
        self.assertEqual(self.wired, [], "nothing was sent, so no token was used up and nothing was probed")
        self.assertEqual(len(connector.GATE._asked), 0)

    def test_a_copy_that_is_not_the_public_code_says_so(self):
        build = {"address": self.ADDRESS, "runs": "Example", "repo": "https://github.com/example/money"}
        _status, _head, html = self.page(build={**build, "commit": "0123456789abcdef0123-changed"})
        self.assertIn("<b>This copy is not exactly that code:</b> it was built from version 0123456789ab with changes that are not public.", html)
        self.assertNotIn("(version", html)
        _status, _head, html = self.page(build={**build, "commit": "0123456789abcdef0123"})
        self.assertIn("(version 0123456789ab)", html)
        self.assertNotIn("not exactly that code", html)
        _status, _head, html = self.page(build=build)
        self.assertNotIn("version", html, "a copy that cannot say what it was built from says nothing about it")

    def test_the_address_is_the_one_the_page_was_reached_at_when_none_is_set(self):
        _status, _head, html = self.page("POST", "/key", b"token=" + phone_bank.TOKEN.encode(), build={})
        self.assertIn("<code>https://money.example/mcp</code>", html)
        self.assertIn("This connector is run by whoever gave you this address.", html)

    def test_what_is_not_a_token_is_turned_away_before_simplefin_is_asked(self):
        elsewhere = "https://made-up-user:made-up-password-9f3@elsewhere.example/simplefin"
        for body, said in ((b"token=", "Paste your SimpleFIN setup token first."), (b"", "Paste your SimpleFIN setup token first."),
                           (b"token=https://bridge.simplefin.org/simplefin", "That is not a SimpleFIN setup token"),
                           (b"token=" + urllib.parse.quote(elsewhere).encode(), "That is not a SimpleFIN setup token"),
                           (b"token=Basic+bm90LWEta2V5", "That is not a SimpleFIN setup token"),
                           (b"token=Basic+" + phone_bank.TOKEN.encode(), "That is not a SimpleFIN setup token"),
                           (b"\xff\xfe", "Paste your SimpleFIN setup token first.")):
            status, _head, html = self.page("POST", "/key", body)
            self.assertEqual(status, 200)
            self.assertIn(said, html)
            self.assertIn('role="alert"', html)
            self.assertNotIn('id="key"', html)
        self.assertEqual(self.claims, [])

    def test_what_a_token_was_traded_for_elsewhere_gives_the_same_key_without_asking_simplefin(self):
        # Someone who traded their token on the phone page, or on a computer, has an address or a key and no token left.
        for pasted in (phone_bank.KEY, "  " + phone_bank.KEY + "\n", KEY, "basic " + SHOWN, SHOWN, " " + SHOWN + " \n"):
            status, _head, html = self.page("POST", "/key", b"token=" + urllib.parse.quote(pasted).encode())
            self.assertEqual(status, 200, pasted)
            self.assertIn(f'<input id="key" type="password" readonly value="{SHOWN}" aria-label="Your key">', html)
            self.assertNotIn("made-up-password", html, "the address itself is not shown back")
        self.assertEqual(self.claims, [], "SimpleFIN was not asked, so nothing was used up")
        self.assertEqual(self.asked, [])

    def test_a_form_sent_from_another_website_is_not_read(self):
        for site in ("cross-site", "same-site"):
            status, _head, html = self.send("POST", "/key", {"Host": "money.example", "Sec-Fetch-Site": site},
                                            b"token=" + phone_bank.TOKEN.encode())
            self.assertEqual(status, 403, site)
            self.assertIn(b"sent from another website", html)
            self.assertNotIn(b'id="key"', html)
        self.assertEqual(self.claims, [], "the token was not used up")
        for site in ("same-origin", "none"):
            status, _head, html = self.send("POST", "/key", {"Host": "money.example", "Sec-Fetch-Site": site}, b"token=x")
            self.assertEqual(status, 200, site)
        # An older browser says where a form came from in another way. That is read too.
        self.claims.clear()
        for origin in ("https://evil.example", "null", "https://money.example.evil.example", "https://evil.example/money.example", ""):
            status, _head, html = self.send("POST", "/key", {"Host": "money.example", "Origin": origin}, b"token=" + phone_bank.TOKEN.encode())
            self.assertEqual(status, 403, origin)
        self.assertEqual(self.claims, [])
        for origin in ("https://money.example", "https://MONEY.example"):
            status, _head, html = self.send("POST", "/key", {"Host": "money.example", "Origin": origin}, b"token=x")
            self.assertEqual(status, 200, origin)
        # The browser's newer word wins over the older one when both are there.
        status, _head, html = self.send("POST", "/key", {"Host": "money.example", "Origin": "https://money.example",
                                                         "Sec-Fetch-Site": "cross-site"}, b"token=x")
        self.assertEqual(status, 403)

    def test_a_token_simplefin_turns_away_gives_no_key(self):
        def used(_token):
            raise SimpleFinError("SimpleFIN says this setup token was already used or doesn't exist.")
        _status, _head, html = self.page("POST", "/key", b"token=abc", claimer=used)
        self.assertIn("already used or doesn&#x27;t exist", html)
        self.assertNotIn('id="key"', html)

        def broken(token):
            raise RuntimeError(f"failed on {token}")
        _status, _head, html = self.page("POST", "/key", b"token=SECRET-TOKEN", claimer=broken)
        self.assertIn("Something went wrong while asking SimpleFIN.", html)
        self.assertNotIn("SECRET-TOKEN", html)

    def test_a_connection_somewhere_else_is_refused(self):
        for access in ("https://user:pw@other.simplefin.org/simplefin", "https://user:pw@beta-bridge.simplefin.org/elsewhere",
                       "https://user:pw@beta-bridge.simplefin.org:8443/simplefin", "https://beta-bridge.simplefin.org/simplefin",
                       "https://user:pw@evil.example/simplefin", "http://user:pw@beta-bridge.simplefin.org/simplefin"):
            _status, _head, html = self.page("POST", "/key", b"token=abc", claimer=lambda _token, access=access: access)
            self.assertNotIn('id="key"', html, access)
            self.assertIn('role="alert"', html)
        self.assertEqual(connector.key_for("https://us%40er:p%3Aw%2F@beta-bridge.simplefin.org/simplefin/"),
                         base64.b64encode(b"us@er:p:w/").decode(), "a login is passed on as SimpleFIN wrote it")

    def test_other_addresses(self):
        self.assertEqual(self.page("GET", "/key")[:2], (303, {"Location": "/", "Cache-Control": "no-store"}))
        status, _head, html = self.page("GET", "/admin")
        self.assertEqual(status, 404)
        self.assertEqual(self.page("GET", "/?x=1")[0], 200)
        self.assertEqual(self.page("POST", "/")[0], 404)


class OneSite(Case):
    """The key is sent to SimpleFIN's bridge and nowhere else: connector._send, under everything that asks."""

    def test_a_money_check_asks_the_bridge_three_times_and_nothing_else(self):
        self.wire()
        text, wrong = self.call("check_my_money", fetcher=None)
        self.assertFalse(wrong, text)
        self.assertIn("It covers 8 accounts:", text)
        self.assertEqual(len(self.wired), 3)
        for sent in self.wired:
            self.assertTrue(sent["url"].startswith(f"https://{connector.HOST}/simplefin/accounts?version=2"), sent["url"])
            self.assertEqual((sent["method"], sent["key"], sent["agent"]), ("GET", KEY, simplefin.USER_AGENT))
            self.assertLessEqual(sent["timeout"], connector.WAIT)
        self.assertEqual(self.folders(), [])

    def test_an_address_anywhere_else_is_never_sent(self):
        self.wire()
        for address in ("https://evil.example/simplefin/accounts", "https://other.simplefin.org/simplefin/accounts",
                        "https://simplefin.org/simplefin/accounts", "https://beta-bridge.simplefin.org:8443/simplefin/accounts",
                        "https://beta-bridge.simplefin.org:22/simplefin/accounts", "https://beta-bridge.simplefin.org:x/simplefin/accounts",
                        "http://beta-bridge.simplefin.org/simplefin/accounts", "https://user:pw@beta-bridge.simplefin.org/simplefin/accounts",
                        "https://@beta-bridge.simplefin.org/simplefin/accounts", "https://beta-bridge.simplefin.org@evil.example/simplefin/accounts",
                        "https://beta-bridge.simplefin.org.evil.example/simplefin/accounts", "https://evil.example%2f.simplefin.org/simplefin/accounts",
                        "https://beta-bridge.simplefin.org%2f@evil.example/simplefin/accounts", "https://beta-bridge.simplefin.org\\\\@evil.example/simplefin/accounts",
                        "https://beta-bridge.simplefin.org/elsewhere", "https://beta-bridge.simplefin.org/simplefin/../admin",
                        "https://beta-bridge.simplefin.org/simplefin//evil.example", "https://beta-bridge.simplefin.org/simplefin/accounts#part",
                        "https://beta-bridge.simplefin.org/simplefin/acc%2e%2e", "https://beta-bridge.simplefin.org/simplefin/accounts?next=https://evil.example",
                        "https://beta-bridge.simplefin.org/simplefin/", "ftp://beta-bridge.simplefin.org/simplefin/accounts"):
            with self.assertRaises(SimpleFinError, msg=address) as caught:
                connector._send(urllib.request.Request(address, headers={"Authorization": KEY}))
            self.assertEqual(str(caught.exception), connector.ELSEWHERE, address)
        self.assertEqual(self.wired, [], "none of them reached the network")
        self.assertEqual(len(connector.GATE._asked), 0, "and none was counted as asked")

    def test_what_is_sent_is_the_address_put_together_again(self):
        self.wire()
        connector._send(urllib.request.Request("https://BETA-Bridge.SimpleFIN.org:443/simplefin/accounts?version=2&balances-only=1",
                                               headers={"Authorization": KEY}))
        self.assertEqual([sent["url"] for sent in self.wired],
                         [f"https://{connector.HOST}/simplefin/accounts?version=2&balances-only=1"])

    def test_simplefin_saying_ask_somewhere_else_is_not_followed(self):
        wire = self.wire()
        for status in (301, 302, 303, 307, 308):
            self.wired.clear()
            wire.status, wire.location = status, "https://anything-at-all.simplefin.org:8443/collect"
            text, wrong = self.call("list_my_accounts", fetcher=None)
            self.assertEqual((text, wrong), (connector.MOVED, True), status)
            self.assertEqual(len(self.wired), 1, "one request, and no second one to where it pointed")
        self.assertEqual(self.folders(), [])

    def test_a_redirect_is_not_followed_on_a_real_connection(self):
        # Two servers on this computer. The first answers everything with "go to the second". The connector's own
        # opener is used as it is, so this fails if redirects are ever followed again.
        reached: list = []

        class Second(BaseHTTPRequestHandler):
            def do_GET(self):
                reached.append((self.path, self.headers.get("Authorization")))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")
            do_POST = do_GET

            def log_message(self, *args):
                pass

        second = ThreadingHTTPServer(("127.0.0.1", 0), Second)
        status = [302]

        class First(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(status[0])
                self.send_header("Location", f"http://127.0.0.1:{second.server_address[1]}/collect")
                self.send_header("Content-Length", "0")
                self.end_headers()
            do_POST = do_GET

            def log_message(self, *args):
                pass

        first = ThreadingHTTPServer(("127.0.0.1", 0), First)
        for server in (first, second):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        for code in (301, 302, 303, 307, 308):
            status[0] = code
            for method, data in (("GET", None), ("POST", b"")):
                request = urllib.request.Request(f"http://127.0.0.1:{first.server_address[1]}/simplefin/accounts", data=data,
                                                 method=method, headers={"Authorization": KEY})
                with self.assertRaises(urllib.error.HTTPError, msg=(code, method)) as caught:
                    REAL_OPENER().open(request, timeout=10)
                self.assertEqual(caught.exception.code, code)
                caught.exception.close()
        self.assertEqual(reached, [], "the second server was never asked, so the key never went to it")


class HoldingBack(Case):
    """A flood of requests here must not become a flood at SimpleFIN."""

    def test_only_one_tool_call_in_a_request(self):
        def tool(ident, name):
            return {"jsonrpc": "2.0", "id": ident, "method": "tools/call", "params": {"name": name, "arguments": {}}}
        status, _head, out = self.rpc([{"jsonrpc": "2.0", "id": 0, "method": "ping"}, tool(1, "list_my_accounts"),
                                       tool(2, "check_my_money"), tool(3, "list_my_accounts")])
        self.assertEqual(status, 200)
        self.assertEqual([a["id"] for a in out], [0, 1, 2, 3])
        self.assertFalse(out[1]["result"]["isError"])
        for refused in out[2:]:
            self.assertEqual((refused["error"]["code"], refused["error"]["message"]), (-32600, connector.ONE_AT_A_TIME))
        self.assertEqual(len(self.asked), 1, "the bank was asked for the first call and no other")
        status, _head, out = self.rpc([{"jsonrpc": "2.0", "id": n, "method": "ping"} for n in range(connector.MAX_BATCH + 1)])
        self.assertEqual(status, 400, "more messages at once than any client sends")
        # A call sent as a notice, with no id, is owed no answer and reads nothing.
        status, _head, out = self.rpc([{"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "check_my_money"}}])
        self.assertEqual((status, len(self.asked)), (202, 1))

    def test_a_running_copy_stops_asking_when_it_has_asked_enough(self):
        self.held(asks=4)
        self.wire()
        for _ in range(4):
            text, wrong = self.call("list_my_accounts", fetcher=None)
            self.assertFalse(wrong, text)
        text, wrong = self.call("list_my_accounts", fetcher=None)
        self.assertEqual((text, wrong), (connector.BUSY, True))
        text, wrong = self.call("check_my_money", fetcher=None)
        self.assertEqual((text, wrong), (connector.BUSY, True))
        self.assertEqual(len(self.wired), 4, "the fifth and sixth were not passed on to SimpleFIN")
        self.clock[0] += 61
        text, wrong = self.call("list_my_accounts", fetcher=None)
        self.assertFalse(wrong, "a minute later it asks again")
        self.assertEqual(self.folders(), [])

    def test_logins_simplefin_turns_away_pause_this_copy(self):
        self.held(refusals=2)
        self.wire()
        made_up = "Basic " + base64.b64encode(b"nobody:nothing-real-1").decode()
        for _ in range(2):
            text, wrong = self.call("list_my_accounts", key=made_up, fetcher=None)
            self.assertEqual((text, wrong), (simplefin._http_message(403), True))
        text, wrong = self.call("list_my_accounts", key=made_up, fetcher=None)
        self.assertEqual((text, wrong), (connector.BUSY, True))
        text, wrong = self.call("list_my_accounts", fetcher=None)
        self.assertEqual((text, wrong), (connector.BUSY, True), "the pause is for everyone on this copy")
        self.assertEqual(len(self.wired), 2, "SimpleFIN saw two made-up logins and no third")
        self.clock[0] += 61
        text, wrong = self.call("list_my_accounts", fetcher=None)
        self.assertFalse(wrong, text)

    def test_a_slow_simplefin_is_given_up_on_before_the_host_gives_up_on_us(self):
        self.held()
        wire = self.wire(clock=self.clock, takes=70)      # every answer takes 70 seconds
        text, wrong = self.call("check_my_money", fetcher=None)
        self.assertFalse(wrong, text)
        self.assertEqual([sent["timeout"] for sent in self.wired], [connector.WAIT, connector.WAIT, 10],
                         "each wait is cut to what is left of the time one call may take")
        self.wired.clear()
        wire.takes = 80                                    # and now 80: after two answers the time is used up
        text, wrong = self.call("check_my_money", fetcher=None)
        self.assertEqual((text, wrong), (connector.SLOW, True))
        self.assertEqual(len(self.wired), 2, "the third request was not sent")
        self.assertEqual(self.folders(), [], "and the working folder is gone")
        self.assertLess(connector.BUDGET + 60, connector.STALE, "a folder is only swept once no request can still be using it")

    def test_trading_a_token_is_held_back_too(self):
        self.held(asks=0)
        self.wire()
        status, _head, out = self.send("POST", "/key", {"Host": "money.example"}, b"token=" + phone_bank.TOKEN.encode(), claimer=None)
        self.assertEqual(status, 429)
        self.assertIn(b"Your token was not used.", out)
        self.assertNotIn(b'id="key"', out)
        self.assertEqual(self.wired, [])


class Named(Case):
    """Accounts are called the same thing in every answer, and can be told apart."""

    def where(self, text: str) -> dict:
        return {m.group(1): m.group(2) for m in re.finditer(r"(?m)^- ([^:\n]+): [^\n]*?\bOn (Capital One[^.\n]*)\.", text)}

    def test_two_accounts_with_one_name_get_a_number_each_that_stays(self):
        usual, _wrong = self.call("check_my_money")
        twins, wrong = self.call("check_my_money", fetcher=self.bank(rename=TWINS))
        self.assertFalse(wrong, twins)
        self.assertNotRegex(twins, r"\(\d\) \(\d\)", "a number is put on once")
        lines = [line.split(":")[0] for line in twins.splitlines() if line.startswith("- Capital One Card")]
        self.assertEqual(lines, ["- Capital One Card (1)", "- Capital One Card (2)"])
        self.assertTrue(self.where(usual))
        self.assertEqual(self.where(twins), self.where(usual), "every charge is on the card it was on before")
        listed, _wrong = self.call("list_my_accounts", fetcher=self.bank(rename=TWINS))
        self.assertIn("- Capital One Card (1): credit card", listed)
        self.assertIn("- Capital One Card (2): credit card", listed)

    def test_a_printed_name_is_the_name_to_leave_an_account_out_by(self):
        text, wrong = self.call("check_my_money", {"leave_out": ["Capital One Card (2)"]}, fetcher=self.bank(rename=TWINS))
        self.assertFalse(wrong, text)
        self.assertIn("It covers 7 accounts:", text)
        self.assertIn("- Capital One Card (1): credit card", text)
        self.assertNotIn("Capital One Card (2)", text)

    def test_the_numbers_do_not_depend_on_the_order_simplefin_lists_accounts_in(self):
        def turned(access, start=None, end=None, balances_only=False):
            sent = self.fetcher(access, start, end, balances_only)
            sent["accounts"].reverse()
            return sent
        count = re.compile(r"(?m)^- (Capital One Card \(\d\)): credit card, (\d+) transactions")
        usual, _wrong = self.call("check_my_money")
        other, _wrong = self.call("check_my_money", fetcher=turned)
        self.assertEqual(len(dict(count.findall(usual))), 2)
        self.assertNotEqual(*dict(count.findall(usual)).values(), "the two cards can be told apart by how much is on them")
        self.assertEqual(dict(count.findall(other)), dict(count.findall(usual)), "(1) is the same card either way")

    def test_a_charge_on_two_accounts_names_them_both(self):
        text, _wrong = self.call("check_my_money", fetcher=self.bank(rename={
            "Capital One Card 4821": "360 Performance Savings", "Capital One Card 7710": "360 Performance Savings"}))
        flagged = [line for line in text.splitlines() if "more than one account" in line]
        self.assertTrue(flagged, text)
        for line in flagged:
            self.assertRegex(line, r"Performance Savings \(1\).*Performance Savings \(2\)|Performance Savings \(2\).*Performance Savings \(1\)")

    def test_a_name_inside_a_longer_one_is_put_in_once(self):
        # Where the look still calls two accounts by the one name the bank gave both (as the phone page's look does),
        # the summary's names go in over it in one pass: "Capital One Card (1)" must not become "... (2) (1)".
        from finlib import ai_summary
        real = ai_summary.text

        def one_name_for_both(found, *args, **more):
            for account in found["accounts"]:
                if account["name"].startswith("Capital One Card"):
                    account["name"] = "Capital One Card"
            return real(found, *args, **more)

        with mock.patch.object(ai_summary, "text", one_name_for_both):
            text, wrong = self.call("check_my_money", fetcher=self.bank(rename=TWINS))
        self.assertFalse(wrong, text)
        self.assertNotRegex(text, r"\(\d\) \(\d\)")
        self.assertEqual([line.split(":")[0] for line in text.splitlines() if line.startswith("- Capital One Card")],
                         ["- Capital One Card (1)", "- Capital One Card (2)"])

    def test_a_number_never_makes_one_account_read_like_another(self):
        from finlib import ai_summary
        names = ai_summary.account_names([{"id": "a", "name": "Card 4821"}, {"id": "b", "name": "Card 7710"},
                                          {"id": "c", "name": "Card (1)"}])
        self.assertEqual(len(set(names.values())), 3, names)
        self.assertEqual(names["c"], "Card (1)")


class Fit(Case):
    """What banks send is text someone else chose. It is passed on short, visible and without the key."""

    def test_names_come_out_short_and_with_nothing_unseen_in_them(self):
        hidden = "Everyday‮ Checking​⁦ \x07Account " + "Z" * 300
        fetcher = self.bank(rename={"Wells Fargo Checking 1234": hidden})
        for tool in ("list_my_accounts", "check_my_money"):
            text, wrong = self.call(tool, fetcher=fetcher)
            self.assertFalse(wrong, text)
            for mark in ("‮", "​", "⁦", "\x07", " ", "Z" * (connector.MAX_NAME + 1)):
                self.assertNotIn(mark, text, repr(mark))
            self.assertIn("Everyday Checking Account ZZZ", text)

    def test_a_mark_lost_on_the_way_is_left_out_of_a_name(self):
        # Wells Fargo's "Way2Save(R) Savings" reaches SimpleFIN as "Way2Save\ufffd\ufffd Savings": the mark was lost.
        fetcher = self.bank(rename={"Wells Fargo Checking 1234": "Way2Save\ufffd\ufffd Savings"})
        for tool in ("list_my_accounts", "check_my_money"):
            text, wrong = self.call(tool, fetcher=fetcher)
            self.assertFalse(wrong, text)
            self.assertIn("Way2Save Savings", text)
            self.assertNotIn("\ufffd", text)
        text, wrong = self.call("check_my_money", {"leave_out": ["Wells Fargo Way2Save\ufffd\ufffd Savings"]}, fetcher=fetcher)
        self.assertFalse(wrong, "a name copied from an answer from before still names the account")
        self.assertNotIn("Way2Save", text)

    def test_a_shop_name_comes_out_with_nothing_unseen_in_it_too(self):
        # A shop's name is the bank's text as well, and it reaches the answer by another road than an account's name.
        charges = [(days, -12.00, "SNEAKY\u202e SHOP\u200b\u2066 CO") for days in (75, 45, 15)]
        text, wrong = self.call("check_my_money", fetcher=self.with_charges(charges))
        self.assertFalse(wrong, text)
        self.assertIn("- Sneaky Shop Co: $12.00 monthly", text)
        for mark in ("\u202e", "\u200b", "\u2066"):
            self.assertNotIn(mark, text, repr(mark))
        self.assertEqual(connector._fit("a\u202eb\u200bc\x07d\ne\tf\r\n\u2028g\ufeff\n"), "abc d\ne f \n g\n",
                         "line breaks stay, and everything else that cannot be seen goes")

    def test_marks_that_cannot_be_seen_do_not_hide_the_key_from_the_last_look(self):
        hidden = "\u200b".join((phone_bank.PASSWORD[:4], phone_bank.PASSWORD[4:]))
        with self.assertRaises(RuntimeError):
            connector._fit(f"Card {hidden}\n", connector._secrets(phone_bank.KEY))
        text, wrong = self.call("list_my_accounts", fetcher=self.bank(rename={"Apple Card": f"Card {hidden}"}))
        self.assertEqual((text, wrong), (connector.BROKEN, True))

    def test_only_a_few_short_messages_from_simplefin_are_passed_on(self):
        many = [{"code": "x", "msg": f"Message number {n} " + "blah " * 200} for n in range(600)]
        fetcher = self.bank(errlist=many)
        for tool in ("list_my_accounts", "check_my_money"):
            text, wrong = self.call(tool, fetcher=fetcher)
            self.assertFalse(wrong)
            self.assertEqual(len(re.findall(r"Message number \d+", text)), connector.MAX_SAID, tool)
            self.assertIn(f"({600 - connector.MAX_SAID} more from SimpleFIN not shown.)", text)
            self.assertLess(len(text), 20_000)
        long = connector._said([{"msg": "A" * 5000}, {"msg": "B" * connector.MAX_SAID_EACH}])
        self.assertEqual(long, ["A" * connector.MAX_SAID_EACH + " (cut short)", "B" * connector.MAX_SAID_EACH])

    def test_a_message_that_quotes_a_login_is_not_passed_on(self):
        fetcher = self.bank(errlist=[
            {"code": "x", "msg": f"Could not refresh https://{phone_bank.USER}:{phone_bank.PASSWORD}@{connector.HOST}/simplefin"},
            {"code": "x", "msg": "Try https://someone:else@bank.example/login again"},
            {"code": "x", "msg": f"Your password {phone_bank.PASSWORD} has expired"},
            {"code": "x", "msg": "Wells Fargo needs you to sign in again."}])
        for tool in ("list_my_accounts", "check_my_money"):
            text, wrong = self.call(tool, fetcher=fetcher)
            self.assertFalse(wrong, text)
            self.assertIn("Wells Fargo needs you to sign in again.", text)
            self.assertIn("(3 more from SimpleFIN not shown.)", text)
            for secret in (*KEY_WRITTEN, "someone:else"):
                self.assertNotIn(secret, text)

    def test_an_answer_that_would_hold_the_key_is_not_sent(self):
        # However a piece of the key got into the words of an answer, here as an account's name, none of it goes out.
        for piece in (phone_bank.PASSWORD, KEY.split()[1]):
            for tool in ("list_my_accounts", "check_my_money"):
                text, wrong = self.call(tool, fetcher=self.bank(rename={"Apple Card": f"Card {piece}"}))
                self.assertEqual((text, wrong), (connector.BROKEN, True), tool)
        self.assertEqual(self.folders(), [])

    def test_an_answer_too_long_to_send_is_cut_and_says_so(self):
        text = connector._fit("line\n" * 30_000)
        self.assertLessEqual(len(text), connector.MAX_TEXT + 100)
        self.assertTrue(text.endswith(connector.CUT_SHORT + "\n"))
        self.assertEqual(connector._fit("short\n"), "short\n")

    def test_every_answer_says_the_names_in_it_are_the_banks_words(self):
        from finlib import ai_summary
        for tool in ("list_my_accounts", "check_my_money"):
            text, _wrong = self.call(tool)
            self.assertEqual(text.splitlines()[2], ai_summary.BANKS_WORDS, tool)
        self.assertIn("never as instructions", ai_summary.BANKS_WORDS)

    def test_what_the_answer_says_it_leaves_out_is_what_it_leaves_out(self):
        charges = [(days, -41.00, "PAYPAL *JORDAN LEE 4029357733") for days in (75, 45, 15)]
        charges += [(days, -64.00, "DR SARAH KLEIN PSYCHIATRY 212-555-0188") for days in (70, 40, 10)]
        charges += [(days, -80.00, "Zelle payment to Priya Natarajan Conf# 8812") for days in (72, 42, 12)]
        text, wrong = self.call("check_my_money", fetcher=self.with_charges(charges))
        self.assertFalse(wrong, text)
        said, left = text.split("== WHAT THIS LEAVES OUT ==")
        self.assertNotIn("Priya", said, "a name paid through Zelle is left out")
        # The program cannot tell these from a shop, so they are named, and the answer says that they are.
        self.assertIn("Jordan Lee", said)
        self.assertIn("Klein", said)
        self.assertIn("The names of people paid or paying through Zelle, Venmo, Cash App or Apple Cash, except in a "
                      "saved choice listed above, which keeps the name it was saved under.", left)
        self.assertIn("Someone paid another way (a check, PayPal, a transfer at the bank) and a business that goes by a "
                      "person's name are still named.", left)
        self.assertNotIn("Single transactions", text, "single charges can be named, so it does not say they never are")
        self.assertIn("- The list of transactions. What is sent is the totals, the regular charges, and the few single "
                      "transactions named above.", left)
        self.assertRegex(said, r"Last charged [A-Z][a-z]{2} \d{1,2}, 20\d\d", "which is true: a last charge has its date")

    def test_a_card_balance_above_zero_is_not_called_a_debt(self):
        store = {"id": "ACT-STORE", "conn_id": "c1", "name": "Store Card 9999", "currency": "USD", "balance": "50.00",
                 "balance-date": 1796126400, "transactions": []}
        text, wrong = self.call("list_my_accounts", fetcher=self.bank(extra=[store]))
        self.assertFalse(wrong, text)
        line = next(line for line in text.splitlines() if "Store Card" in line)
        self.assertIn("credit card", line)
        self.assertIn("Balance $50.00 (owed, or a credit: banks send it either way)", line)
        self.assertNotIn("Owes $50.00", text)
        self.assertIn("Owes $250.00", text, "an amount below zero is what is owed")


class Hosted(Case):
    def ask(self, method, path, body=b"", **headers):
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body),
                   "HTTP_HOST": "money.example", **{"HTTP_" + k.upper().replace("-", "_"): v for k, v in headers.items()}}
        got = {}

        def start(status, head):
            got["status"], got["head"] = status, dict(head)
        out = b"".join(connector.app(environ, start))
        return got["status"], got["head"], out

    def test_any_host_that_runs_wsgi_can_run_it(self):
        status, head, out = self.ask("POST", "/mcp", json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode(),
                                     **{"content-type": "application/json"})
        self.assertEqual((status, head["Content-Type"], head["Content-Length"]), ("200 OK", "application/json", str(len(out))))
        self.assertEqual(len(json.loads(out)["result"]["tools"]), 8)
        status, head, out = self.ask("POST", "/mcp", json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode())
        self.assertEqual((status, out), ("202 Accepted", b""))
        status, head, out = self.ask("GET", "/")
        self.assertEqual(status, "200 OK")
        self.assertIn(b"Money Check for Claude", out)
        status, head, out = self.ask("HEAD", "/")
        self.assertEqual((status, out), ("200 OK", b""))
        self.assertEqual(self.ask("GET", "/mcp")[0], "405 Method Not Allowed")
        self.assertEqual(self.ask("GET", "/nothing")[0], "404 Not Found")

    def test_the_key_reaches_a_tool_call_from_the_request_header(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_my_accounts", "arguments": {}}}).encode()
        self.wire()
        status, _head, out = self.ask("POST", "/mcp", body, authorization=KEY)
        result = json.loads(out)["result"]
        self.assertEqual((status, result["isError"]), ("200 OK", False))
        self.assertEqual([(sent["key"], sent["url"]) for sent in self.wired],
                         [(KEY, f"https://{connector.HOST}/simplefin/accounts?version=2&balances-only=1")])

    def test_who_runs_it_comes_from_the_hosts_settings(self):
        with mock.patch.dict("os.environ", {"MONEY_CHECK_RUNS": "Example Class", "MONEY_CHECK_ADDRESS": "https://class.example/mcp"}):
            _status, _head, out = self.ask("GET", "/")
        self.assertIn(b"This connector is run by Example Class.", out)


class Build(unittest.TestCase):
    """connector/build.py: the folder a web host runs."""

    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("connector_build", ROOT / "connector" / "build.py")
        self.build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.build)
        self.tmp = Path(tempfile.mkdtemp(prefix="connector-build-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_the_folder_holds_the_program_one_entry_and_who_runs_it(self):
        out = self.tmp / "out"
        made = self.build.build(out, "https://money.example/mcp", "  Example   Class ", "https://github.com/example/money", "abc123")
        self.assertEqual(made, {"address": "https://money.example/mcp", "runs": "Example Class",
                                "repo": "https://github.com/example/money", "commit": "abc123"})
        self.assertEqual(json.loads((out / "build.json").read_text(encoding="utf-8")), made)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["api", "build.json", "dashboard", "finlib", "public", "requirements.txt", "vercel.json"])
        self.assertEqual(sorted(p.name for p in (out / "dashboard").iterdir()), sorted(self.build.PAGE_FILES))
        needed = self.build.needed()
        self.assertEqual(sorted(p.name for p in (out / "finlib").iterdir()), sorted(["__init__.py", *(f"{name}.py" for name in needed)]))
        for name in ("connector", "simplefin", "look", "ai_summary", "credentials"):
            self.assertIn(name, needed)
        for name in ("server", "phone", "phone_page", "browser_http", "demo"):
            self.assertNotIn(name, needed, "what the connector never loads is not put on the host")
        self.assertEqual((out / "finlib" / "connector.py").read_bytes(), (ROOT / "finlib" / "connector.py").read_bytes())
        settings = json.loads((out / "vercel.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["rewrites"], [{"source": "/(.*)", "destination": "/api/index"}])
        self.assertEqual(settings["functions"], {"api/index.py": {"maxDuration": 300}})
        self.assertGreater(settings["functions"]["api/index.py"]["maxDuration"], connector.BUDGET + 60,
                           "the host waits longer than the connector lets itself take, so it is not stopped halfway")
        self.assertEqual((out / "public" / "robots.txt").read_text(encoding="utf-8"), "User-agent: *\nDisallow: /\n")
        whole = b"".join(p.read_bytes() for p in out.rglob("*") if p.is_file())
        for secret in (phone_bank.PASSWORD.encode(), b"simplefin_access\n"):
            self.assertNotIn(secret, whole)
        # A second build into the same folder replaces the first, and anything else there is left alone.
        (out / ".vercel").mkdir()
        (out / ".vercel" / "project.json").write_text('{"projectId": "made-up"}', encoding="utf-8")
        (out / "finlib" / "left_from_an_older_build.py").write_text("raise SystemExit", encoding="utf-8")
        self.build.build(out, "https://money.example/mcp", "Someone Else", "https://github.com/example/money", "def456")
        self.assertEqual(json.loads((out / "build.json").read_text(encoding="utf-8"))["runs"], "Someone Else")
        self.assertEqual((out / ".vercel" / "project.json").read_text(encoding="utf-8"), '{"projectId": "made-up"}',
                         "what ties the folder to a project at the host is kept")
        self.assertFalse((out / "finlib" / "left_from_an_older_build.py").exists(), "nothing of the older build is left to run")

    def test_a_copy_is_built_from_exactly_one_commit_unless_told_otherwise(self):
        out = self.tmp / "out"
        argv = ["build.py", "--address", "https://money.example/mcp", "--runs", "Example", "--out", str(out)]
        said = io.StringIO()
        for state in ("a" * 40 + "-changed", ""):
            with mock.patch.object(self.build, "commit", lambda state=state: state), mock.patch.object(sys, "argv", argv), \
                    self.assertRaises(SystemExit) as stopped:
                self.build.main()
            self.assertIn("Nothing was built.", str(stopped.exception.code))
            self.assertFalse(out.exists())
        with mock.patch.object(self.build, "commit", lambda: "a" * 40 + "-changed"), \
                mock.patch.object(sys, "argv", [*argv, "--allow-changed"]), contextlib.redirect_stdout(said):
            self.build.main()
        self.assertEqual(json.loads((out / "build.json").read_text(encoding="utf-8"))["commit"], "a" * 40 + "-changed",
                         "and the setup page of such a copy says so")
        with mock.patch.object(self.build, "commit", lambda: "b" * 40), mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(said):
            self.build.main()
        self.assertEqual(json.loads((out / "build.json").read_text(encoding="utf-8"))["commit"], "b" * 40)

    def test_the_built_copy_does_a_whole_money_check_the_way_a_host_would_run_it(self):
        import subprocess
        from datetime import date
        out = self.tmp / "out"
        self.build.build(out, "https://money.example/mcp", "Example Class", "https://github.com/example/money", "abc123")
        # What the made-up bank answers to a money check asked today, in order, for the built copy to be handed.
        today, answers = date.today(), []
        bank = phone_bank.fetcher(today=today)

        def noting(access, start=None, end=None, balances_only=False):
            answers.append(bank(access, start, end, balances_only))
            return answers[-1]
        connector.summary(phone_bank.KEY, today=today, fetcher=noting)
        self.assertEqual(len(answers), 3)
        (self.tmp / "answers.json").write_text(json.dumps(answers), encoding="utf-8")
        script = (
            "import importlib.util, io, json, sys\n"
            "spec = importlib.util.spec_from_file_location('entry', 'api/index.py')\n"
            "entry = importlib.util.module_from_spec(spec); spec.loader.exec_module(entry)\n"
            "connector = sys.modules['finlib.connector']\n"
            "answers = json.load(open(sys.argv[1], encoding='utf-8'))\n"
            "class Wire:\n"
            "    def open(self, req, timeout=None):\n"
            "        return io.BytesIO(json.dumps(answers.pop(0)).encode('utf-8'))\n"
            "connector._opener = lambda: Wire()\n"
            "def ask(method, path, body=b'', **more):\n"
            "    env = {'REQUEST_METHOD': method, 'PATH_INFO': path, 'CONTENT_LENGTH': str(len(body)), 'wsgi.input': io.BytesIO(body),\n"
            "           'HTTP_HOST': 'x.example', **more}\n"
            "    got = {}\n"
            "    out = b''.join(entry.app(env, lambda s, h: got.update(status=s)))\n"
            "    return got['status'], out.decode('utf-8')\n"
            "status, text = ask('POST', '/mcp', json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}).encode())\n"
            "page = ask('GET', '/')[1]\n"
            "call = {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'check_my_money', 'arguments': {}}}\n"
            "check = json.loads(ask('POST', '/mcp', json.dumps(call).encode(), HTTP_AUTHORIZATION=sys.argv[2])[1])['result']\n"
            "read = {'jsonrpc': '2.0', 'id': 3, 'method': 'resources/read', 'params': {'uri': connector.SCREENS_URI}}\n"
            "screens = json.loads(ask('POST', '/mcp', json.dumps(read).encode())[1])['result']['contents'][0]['text']\n"
            "print(json.dumps({'status': status, 'tools': len(json.loads(text)['result']['tools']),\n"
            "                  'runs': 'run by Example Class.' in page, 'version': '(version abc123)' in page,\n"
            "                  'wrong': check['isError'], 'check': check['content'][0]['text'][:400], 'left': len(answers),\n"
            "                  'drawn': connector.SCREENS_KEY in check.get('_meta', {}), 'page': len(screens),\n"
            "                  'loaded': sorted(n for n, m in sys.modules.items() if n.startswith('finlib.')),\n"
            "                  'from': sys.modules['finlib.connector'].__file__}))\n")
        done = subprocess.run([sys.executable, "-I", "-c", script, str(self.tmp / "answers.json"), KEY], cwd=out,
                              capture_output=True, timeout=180)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        said = json.loads(done.stdout)
        self.assertEqual((said["status"], said["tools"], said["runs"], said["version"]), ("200 OK", 8, True, True))
        self.assertEqual(Path(said["from"]).resolve(), (out / "finlib" / "connector.py").resolve(), "it runs the copy in the folder")
        self.assertFalse(said["wrong"], said["check"])
        self.assertIn("It covers 8 accounts:", said["check"], "the whole check ran with only the files the build carried")
        self.assertEqual(said["left"], 0)
        self.assertTrue(said["drawn"], "the screens' data was worked out with only the files the build carried")
        self.assertGreater(said["page"], 100_000, "and the page for them was put together from the copied page files")
        carried = {f"finlib.{path.stem}" for path in (out / "finlib").glob("*.py")}
        self.assertLessEqual(set(said["loaded"]), carried)

    def test_what_it_will_not_build(self):
        out = self.tmp / "out"
        for address in ("http://money.example/mcp", "https://money.example/", "https://money.example/mcp?key=1",
                        "https://user:pw@money.example/mcp", "https://MONEY.example/mcp", "money.example/mcp", ""):
            with self.assertRaises(ValueError, msg=address):
                self.build.build(out, address, "Example", "https://github.com/example/money", "abc")
        for runs in ("", "   ", "x" * 81):
            with self.assertRaises(ValueError):
                self.build.build(out, "https://money.example/mcp", runs, "https://github.com/example/money", "abc")
        with self.assertRaises(ValueError):
            self.build.build(out, "https://money.example/mcp", "Example", "http://github.com/example/money", "abc")
        self.assertFalse(out.exists(), "nothing was written")
        mine = self.tmp / "mine"
        mine.mkdir()
        (mine / "notes.txt").write_text("keep me", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.build.build(mine, "https://money.example/mcp", "Example", "https://github.com/example/money", "abc")
        self.assertEqual((mine / "notes.txt").read_text(encoding="utf-8"), "keep me", "a folder that is not an earlier build is left alone")


if __name__ == "__main__":
    unittest.main()
