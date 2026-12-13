"""On a computer too, a request to SimpleFIN never follows an answer that points somewhere else (simplefin.NoRedirects).

Two servers on this computer: the first answers everything with "go to the second". The program's own opener is
used as it is, so this fails if a redirect is ever followed again. The login here is made up."""
from __future__ import annotations

import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from finlib import connector, simplefin  # noqa: E402

LOGIN = "Basic bWFkZS11cDpub3QtYS1yZWFsLWtleQ=="


class Redirects(unittest.TestCase):
    def setUp(self):
        self.reached: list = []
        reached = self.reached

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

        self.second = ThreadingHTTPServer(("127.0.0.1", 0), Second)
        self.status = status = [302]
        port = self.second.server_address[1]

        class First(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(status[0])
                self.send_header("Location", f"http://127.0.0.1:{port}/collect")
                self.send_header("Content-Length", "0")
                self.end_headers()
            do_POST = do_GET

            def log_message(self, *args):
                pass

        self.first = ThreadingHTTPServer(("127.0.0.1", 0), First)
        for server in (self.first, self.second):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

    def request(self, method, data):
        return urllib.request.Request(f"http://127.0.0.1:{self.first.server_address[1]}/simplefin/accounts", data=data,
                                      method=method, headers={"Authorization": LOGIN})

    def test_no_redirect_is_followed_and_the_login_goes_nowhere_else(self):
        for code in (301, 302, 303, 307, 308):
            self.status[0] = code
            for method, data in (("GET", None), ("POST", b"")):
                with self.assertRaises(urllib.error.HTTPError, msg=(code, method)) as caught:
                    simplefin.opener().open(self.request(method, data), timeout=10)
                self.assertEqual(caught.exception.code, code)
                caught.exception.close()
                # and through the sender the sync and the token trade use, in words safe to show
                with self.assertRaises(simplefin.SimpleFinError) as said:
                    simplefin._open(self.request(method, data), timeout=10)
                self.assertEqual(str(said.exception), simplefin.MOVED)
        self.assertEqual(self.reached, [], "the second server was never asked, so the login never went to it")

    def test_the_connector_holds_the_same_rule(self):
        self.assertIs(connector._opener, simplefin.opener)
        self.assertTrue(any(isinstance(h, simplefin.NoRedirects) for h in simplefin.opener().handlers))


if __name__ == "__main__":
    unittest.main()
