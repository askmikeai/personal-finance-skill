"""The connector for Claude (finlib/connector.py), against a made-up bank. Nothing here reaches a network.

Every account, payee and amount comes from the demo (tests/phone_bank.py). The login and token are made up."""
import base64
import io
import json
import shutil
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import phone_bank  # noqa: E402
from finlib import connector, simplefin  # noqa: E402
from finlib.simplefin import SimpleFinError  # noqa: E402

KEY = phone_bank.LOGIN                       # "Basic " + the made-up login: what a person gives Claude
SECRETS = (phone_bank.PASSWORD, phone_bank.USER, phone_bank.KEY, phone_bank.TOKEN, "MADE-UP-TOKEN",
           KEY, KEY.split()[1], "in-memory")
DIGITS = ("1234", "2345", "4821", "7710", "5678")     # the made-up accounts' last digits
ASKS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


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
        self.assertEqual(result["capabilities"], {"tools": {"listChanged": False}})
        self.assertEqual(result["serverInfo"]["name"], "money-check")
        self.assertIn("read-only", result["instructions"])
        self.assertIn("Never ask the person for their SimpleFIN key", result["instructions"])
        self.assertNotIn("Mcp-Session-Id", head, "no sessions: every request stands alone")
        status, _head, out = self.rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}, key="")
        self.assertEqual((status, out), (202, None))
        status, _head, out = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}, key="")
        tools = {tool["name"]: tool for tool in out["result"]["tools"]}
        self.assertEqual(sorted(tools), ["check_my_money", "list_my_accounts"])
        for tool in tools.values():
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertIs(tool["inputSchema"]["additionalProperties"], False)
            self.assertEqual((tool["annotations"]["readOnlyHint"], tool["annotations"]["destructiveHint"]), (True, False),
                             "every tool only reads")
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
        self.assertEqual(self.rpc({"jsonrpc": "2.0", "id": 1, "method": "resources/list"})[2]["result"], {"resources": []})
        self.assertEqual(self.rpc({"jsonrpc": "2.0", "id": 1, "method": "resources/templates/list"})[2]["result"], {"resourceTemplates": []})
        self.assertEqual(self.rpc({"jsonrpc": "2.0", "id": 1, "method": "sampling/createMessage"})[2]["error"]["code"], -32601)
        self.assertEqual(self.rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "send_money"}})[2]["error"]["code"], -32602)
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
        for line in ("- Wells Fargo Checking: bank account (a guess from its name). $1,750.00 available as of Dec 1, 2026.",
                     "- Capital One Card (1): credit card (a guess from its name). Owes $250.00 as of Dec 1, 2026.",
                     "- Capital One Card (2): credit card", "- Fidelity Brokerage: investment account (a guess from its name). Worth $6,140.00"):
            self.assertIn(line, text)
        self.assertEqual([(start, balances_only) for _access, start, _end, balances_only in self.asked], [(None, True)])

    def test_a_money_check_reads_the_last_months_in_three_requests(self):
        text, wrong = self.call("check_my_money")
        self.assertFalse(wrong, text)
        self.assertTrue(text.startswith("MONEY CHECK, read Dec 1, 2026\nRead just now through SimpleFIN by the Money Check connector"))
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

    def test_a_name_no_account_has_reads_nothing(self):
        text, wrong = self.call("check_my_money", {"leave_out": ["Wolf Bank"]})
        self.assertTrue(wrong)
        self.assertIn('No account is called "Wolf Bank", so nothing was read.', text)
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
                        {"Authorization": "Bearer " + bare}, {"Authorization": bare}, {"X-API-Key": KEY}, {"x-auth-token": bare}):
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
            # While SimpleFIN is being asked, the working folder exists. Nothing in it holds the login.
            for path in self.tmp.rglob("*"):
                if path.is_file():
                    seen.append(path.name)
                    self.assertNotIn(phone_bank.PASSWORD.encode(), path.read_bytes(), path.name)
            return self.fetcher(access, start, end, balances_only)

        with mock.patch.object(simplefin, "save_access", wraps=simplefin.save_access) as saved:
            text, wrong = self.call("check_my_money", fetcher=looking)
        self.assertFalse(wrong, text)
        self.assertEqual({call.args[1] for call in saved.call_args_list}, {connector.STAND_IN}, "only the stand-in is ever saved")
        self.assertIn(simplefin.ACCESS_FILE, seen, "the folder was looked into while it held the stand-in")
        self.assertEqual(self.folders(), [], "the working folder is removed before the answer goes out")

    def test_a_folder_left_by_a_request_that_died_is_cleared_by_the_next(self):
        import os
        import time
        old, new = self.tmp / "money-check-old", self.tmp / "money-check-new"
        for folder in (old, new):
            (folder / "data").mkdir(parents=True)
            (folder / "data" / "finances.db").write_text("left behind", encoding="utf-8")
        long_ago = time.time() - connector.STALE - 60
        os.utime(old, (long_ago, long_ago))
        self.call("list_my_accounts")
        self.assertEqual(self.folders(), ["money-check-new"], "one still being worked in is left alone")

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
        for secret in (*SECRETS, *DIGITS, *ids, "ACT-", "sf-1", "conn_id", "Traceback", "finances.db", str(self.tmp)):
            self.assertNotIn(secret, said, secret)


class Setup(Case):
    ADDRESS = "https://money.example/mcp"

    def page(self, method="GET", path="/", body=b"", **more):
        more.setdefault("build", {"address": self.ADDRESS, "runs": "Example <b>Class</b>", "repo": "https://github.com/example/money",
                                  "commit": "0123456789abcdef0123"})
        status, head, out = self.send(method, path, {"Host": "money.example"}, body, **more)
        return status, head, out.decode("utf-8")

    def test_the_page_says_who_runs_it_and_runs_no_script(self):
        status, head, html = self.page()
        self.assertEqual((status, head["Content-Type"], head["Cache-Control"]), (200, "text/html; charset=utf-8", "no-store"))
        policy = head["Content-Security-Policy"]
        self.assertTrue(policy.startswith("default-src 'none'; style-src 'sha256-"))
        self.assertIn("form-action 'self'", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertNotIn("script-src", policy)
        self.assertNotIn("<script", html)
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
        self.assertIn(f'<input id="key" type="password" readonly value="{KEY}" aria-label="Your key">', html)
        self.assertEqual(html.count(KEY.split()[1]), 1, "the key is on the page once, in the box that hides it")
        link = ("https://claude.ai/customize/connectors?modal=add-custom-connector&amp;connectorName=Money%20Check"
                "&amp;connectorUrl=https%3A%2F%2Fmoney.example%2Fmcp")
        self.assertIn(f'<a class="btn" href="{link}" target="_blank" rel="noopener noreferrer">Add to Claude</a>', html)
        self.assertIn("<code>https://money.example/mcp</code>", html)
        self.assertIn("Never paste it into a chat.", html)
        policy = head["Content-Security-Policy"]
        self.assertRegex(policy, r"script-src 'sha256-[A-Za-z0-9+/=]+'$", "the one script is the copy button's, and only it can run")
        self.assertEqual(html.count("<script>"), 1)
        self.assertEqual(head["Cache-Control"], "no-store")
        self.assertEqual(self.folders(), [], "nothing is written anywhere")
        self.assertEqual(self.asked, [], "and the accounts are not read")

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
        for pasted in (phone_bank.KEY, "  " + phone_bank.KEY + "\n", KEY, "basic " + KEY.split()[1]):
            status, _head, html = self.page("POST", "/key", b"token=" + urllib.parse.quote(pasted).encode())
            self.assertEqual(status, 200, pasted)
            self.assertIn(f'<input id="key" type="password" readonly value="{KEY}" aria-label="Your key">', html)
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
                         "Basic " + base64.b64encode(b"us@er:p:w/").decode(), "a login is passed on as SimpleFIN wrote it")

    def test_other_addresses(self):
        self.assertEqual(self.page("GET", "/key")[:2], (303, {"Location": "/", "Cache-Control": "no-store"}))
        status, _head, html = self.page("GET", "/admin")
        self.assertEqual(status, 404)
        self.assertEqual(self.page("GET", "/?x=1")[0], 200)
        self.assertEqual(self.page("POST", "/")[0], 404)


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
        self.assertEqual(len(json.loads(out)["result"]["tools"]), 2)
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
        with mock.patch.object(simplefin, "fetch", self.fetcher):
            status, _head, out = self.ask("POST", "/mcp", body, authorization=KEY)
        result = json.loads(out)["result"]
        self.assertEqual((status, result["isError"]), ("200 OK", False))
        self.assertEqual([access for access, *_rest in self.asked], [phone_bank.KEY])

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
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["api", "build.json", "finlib", "public", "vercel.json"])
        self.assertEqual(sorted(p.name for p in (out / "finlib").iterdir()), sorted(p.name for p in (ROOT / "finlib").glob("*.py")))
        self.assertEqual((out / "finlib" / "connector.py").read_bytes(), (ROOT / "finlib" / "connector.py").read_bytes())
        self.assertEqual(json.loads((out / "vercel.json").read_text(encoding="utf-8"))["rewrites"],
                         [{"source": "/(.*)", "destination": "/api/index"}])
        self.assertEqual((out / "public" / "robots.txt").read_text(encoding="utf-8"), "User-agent: *\nDisallow: /\n")
        whole = b"".join(p.read_bytes() for p in out.rglob("*") if p.is_file())
        for secret in (phone_bank.PASSWORD.encode(), b"simplefin_access\n"):
            self.assertNotIn(secret, whole)
        # A second build into the same folder replaces the first, and anything else there is left alone.
        self.build.build(out, "https://money.example/mcp", "Someone Else", "https://github.com/example/money", "def456")
        self.assertEqual(json.loads((out / "build.json").read_text(encoding="utf-8"))["runs"], "Someone Else")

    def test_the_built_entry_answers_the_way_a_host_would_ask_it(self):
        import subprocess
        out = self.tmp / "out"
        self.build.build(out, "https://money.example/mcp", "Example Class", "https://github.com/example/money", "abc123")
        script = (
            "import importlib.util, io, json, sys\n"
            "spec = importlib.util.spec_from_file_location('entry', 'api/index.py')\n"
            "entry = importlib.util.module_from_spec(spec); spec.loader.exec_module(entry)\n"
            "def ask(method, path, body=b''):\n"
            "    env = {'REQUEST_METHOD': method, 'PATH_INFO': path, 'CONTENT_LENGTH': str(len(body)), 'wsgi.input': io.BytesIO(body), 'HTTP_HOST': 'x.example'}\n"
            "    got = {}\n"
            "    out = b''.join(entry.app(env, lambda s, h: got.update(status=s)))\n"
            "    return got['status'], out.decode('utf-8')\n"
            "status, text = ask('POST', '/mcp', json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}).encode())\n"
            "page = ask('GET', '/')[1]\n"
            "print(json.dumps({'status': status, 'tools': len(json.loads(text)['result']['tools']),\n"
            "                  'runs': 'run by Example Class.' in page, 'version': '(version abc123)' in page,\n"
            "                  'from': sys.modules['finlib.connector'].__file__}))\n")
        done = subprocess.run([sys.executable, "-I", "-c", script], cwd=out, capture_output=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        said = json.loads(done.stdout)
        self.assertEqual((said["status"], said["tools"], said["runs"], said["version"]), ("200 OK", 2, True, True))
        self.assertEqual(Path(said["from"]).resolve(), (out / "finlib" / "connector.py").resolve(), "it runs the copy in the folder")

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
