"""A local server for trying and testing the phone page.

    python tests/phone_fixture.py                 tests/phone.test.cjs starts it this way: free ports, one line of
                                                  JSON saying where everything is, and it stops when stdin closes
    python tests/phone_fixture.py --port 8767     to look at the page yourself at http://localhost:8767/ (Ctrl-C stops it)

It builds the page (phone/build.py) for its own address and serves it the way the published page is served: plain
files under /personal-finance-skill/, with no special headers.

For the tests it also has:
- /personal-finance-skill-open/   the same page with its rules taken out. The tests use it to show that a request the
                                  rules stop would otherwise go through, so that a pass means something.
- a second server, the "trap", on its own port. Nothing may ever reach it. It keeps a list of what does.
- /__test__/trap                  that list. /__test__/trap/reset empties it.
- /__test__/frame.html            a page that tries to show the phone page inside a frame.
- /personal-finance-skill/live/   a page that makes a real round trip to SimpleFIN's demo bank (tests/phone_live/),
                                  under the phone page's own rules.
- /__test__/demo-token            a fresh setup token for that made-up bank, from SimpleFIN's developer page.
- /personal-finance-skill-drive/  the same page, started by tests/phone_live/drive.js, which takes it through bank
                                  sync against that demo bank with nobody tapping. For Safari in the iPhone Simulator,
                                  which no test tool can steer. It reaches SimpleFIN only when someone opens it.
- /__test__/bank                  a made-up SimpleFIN (tests/phone_bank.py). The browser tests catch each request the
                                  page makes to SimpleFIN's address and answer it from here, so the page's own program
                                  runs unchanged. POST {"method", "address", "authorization", "today", ...} for the
                                  answer; POST /__test__/bank/reset {"shape", "down"} to start over; GET
                                  /__test__/bank/asked for what was asked so far. No login is kept in that list.
- a folder of made-up bank files to pick, named in the JSON line.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import re
import sys
import tempfile
import threading
import urllib.request
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import phone_bank  # noqa: E402
from finlib import demo  # noqa: E402

BASE = "/personal-finance-skill/"
OPEN = "/personal-finance-skill-open/"
DRIVE = "/personal-finance-skill-drive/"
LIVE = ROOT / "tests" / "phone_live"
DEVELOPERS = "https://beta-bridge.simplefin.org/info/developers"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json", ".wasm": "application/wasm",
         ".zip": "application/zip", ".txt": "text/plain; charset=utf-8"}
RULES_TAG = re.compile(rb'<meta http-equiv="Content-Security-Policy"[^>]*>\n')
START_TAG = b'<script type="module" src="app.js"></script>'


def load_build():
    """phone/build.py, as a module."""
    spec = importlib.util.spec_from_file_location("phone_build", ROOT / "phone" / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def site(origin: str) -> dict[str, tuple[str, bytes]]:
    """Every address this server answers with a file: {path: (content type, bytes)}."""
    build = load_build()
    _, made = build.files(origin, "https://github.com/example/personal-finance-skill", "", ROOT / "node_modules" / "pyodide")
    out = {}
    for prefix in (BASE, OPEN, DRIVE):
        for name, data in made.items():
            if prefix == OPEN and name == "index.html":
                data, taken = RULES_TAG.subn(b"", data)
                if taken != 1:
                    raise RuntimeError("index.html does not hold its rules in the one place the tests expect.")
            if prefix == DRIVE and name == "index.html":
                if data.count(START_TAG) != 1:
                    raise RuntimeError("index.html does not start the page in the one place the tests expect.")
                data = data.replace(START_TAG, b'<script type="module" src="drive.js"></script>')
            out[prefix + name] = (TYPES[Path(name).suffix], data)
        out[prefix] = out[prefix + "index.html"]
    out[DRIVE + "drive.js"] = (TYPES[".js"], (LIVE / "drive.js").read_bytes())
    live = (LIVE / "live.html").read_text(encoding="utf-8").replace("__POLICY__", build.policy(origin))
    out[BASE + "live/"] = (TYPES[".html"], live.encode("utf-8"))
    for name in ("live.js", "live-worker.mjs"):
        out[BASE + "live/" + name] = (TYPES[Path(name).suffix], (LIVE / name).read_bytes())
    out["/__test__/frame.html"] = (TYPES[".html"], (
        '<!DOCTYPE html><meta charset="utf-8"><title>A page that frames the phone page</title>'
        f'<iframe id="inner" src="{BASE}" width="390" height="700"></iframe>').encode("utf-8"))
    return out


def demo_token() -> str:
    """A setup token for SimpleFIN's made-up demo bank. Its developer page hands out a new one on every visit."""
    request = urllib.request.Request(DEVELOPERS, headers={"User-Agent": "personal-finance-skill-tests"})
    with urllib.request.urlopen(request, timeout=30) as response:
        page = response.read(200_000).decode("utf-8", "replace")
    for candidate in re.findall(r"[A-Za-z0-9+/]{40,}={0,2}", page):
        try:
            address = base64.b64decode(candidate + "=" * (-len(candidate) % 4)).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            continue
        if re.fullmatch(r"https://[a-z-]+\.simplefin\.org/simplefin/claim/DEMO[A-Za-z0-9-]*", address):
            return candidate
    raise RuntimeError("SimpleFIN's developer page no longer shows a demo token.")


def write_files(folder: Path) -> None:
    """Made-up bank files for the tests to pick."""
    demo.write_csvs(folder / "demo", demo.build_events())
    (folder / "not-a-bank-file.csv").write_text("this is not,a bank file\n1,2\n", encoding="utf-8")
    (folder / "rules.json").write_text(json.dumps({"rules": [{"match": "NOTHING MATCHES THIS", "name": "Nothing"}]}), encoding="utf-8")
    # A rules file whose pattern never finishes on the payee in the file next to it: the look that reads them never ends.
    (folder / "slow").mkdir()
    (folder / "slow" / "rules.json").write_text(json.dumps({"rules": [{"match": "(A+)+$", "name": "Slow", "category": "Rent"}]}), encoding="utf-8")
    (folder / "slow" / "card.csv").write_text("Date,Description,Amount\n" + "".join(
        f"2026-{m:02d}-03,{'A' * 48} B,-13.49\n" for m in range(5, 12)), encoding="utf-8")


class Bank:
    """The made-up SimpleFIN the browser tests answer the page's bank requests from."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reset({})

    def reset(self, how: dict) -> None:
        with self.lock:
            self.shape = {name: how["shape"][name] for name in ("rename", "orgs", "errlist", "extra", "only") if name in (how.get("shape") or {})}
            self.down = bool(how.get("down"))    # True: SimpleFIN cannot be reached
            self.used: set[str] = set()          # a setup token works once
            self.asked: list[dict] = []

    def answer(self, asked: dict) -> dict:
        method, address = str(asked.get("method") or ""), str(asked.get("address") or "")
        login = str(asked.get("authorization") or "")
        with self.lock:
            # What was asked, without the login itself: only whether it was the right one.
            self.asked.append({"method": method, "address": address,
                               "login": "right" if login == phone_bank.LOGIN else "wrong" if login else "none",
                               "headers": sorted(str(name).lower() for name in asked.get("headers") or []),
                               "body": int(asked.get("body") or 0)})
            if self.down:
                return {"down": True}
            today = date.fromisoformat(asked["today"]) if asked.get("today") else None
            return phone_bank.answer(method, address, login, today, used=self.used, **self.shape)


class Trap:
    def __init__(self):
        self.seen: list[str] = []
        self.lock = threading.Lock()

    def handler(self):
        trap = self

        class Handler(BaseHTTPRequestHandler):
            def _note(self):
                with trap.lock:
                    trap.seen.append(f"{self.command} {self.path}")
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")       # as welcoming as a server can be:
                self.send_header("Access-Control-Allow-Headers", "*")      # if a request is stopped, the page's rules stopped it
                self.send_header("Access-Control-Allow-Methods", "*")
                self.send_header("Content-Type", "text/javascript")
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST = do_OPTIONS = do_HEAD = _note

            def log_message(self, *args):
                pass

        return Handler


def page_handler(state: dict):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, kind: str, body: bytes, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, value, status: int = 200):
            self._send(status, "application/json", json.dumps(value).encode("utf-8"), {"Cache-Control": "no-store"})

        def do_GET(self):
            path = self.path.split("?", 1)[0].split("#", 1)[0]
            trap: Trap = state["trap"]
            if path == "/":
                return self._send(302, "text/plain", b"", {"Location": BASE})
            if path in (BASE.rstrip("/"), OPEN.rstrip("/"), DRIVE.rstrip("/"), BASE + "live"):
                return self._send(301, "text/plain", b"", {"Location": path + "/"})
            if path == "/__test__/trap":
                with trap.lock:
                    return self._json({"seen": list(trap.seen)})
            if path == "/__test__/trap/reset":
                with trap.lock:
                    trap.seen.clear()
                return self._json({"seen": []})
            if path == "/__test__/bank/asked":
                bank: Bank = state["bank"]
                with bank.lock:
                    return self._json({"asked": list(bank.asked)})
            if path == "/__test__/demo-token":
                try:
                    return self._json({"token": demo_token()})
                except Exception:    # no connection, or the page changed: the live test says so
                    return self._json({"error": "Could not get a demo token from SimpleFIN's developer page."}, 502)
            if state["watch"] and path in (BASE, OPEN, DRIVE, BASE + "live/"):
                state["site"] = site(state["origin"])    # looking at it yourself: every reload shows the files as they are now
            found = state["site"].get(path)
            if not found:
                return self._send(404, "text/plain; charset=utf-8", b"Not found")
            kind, body = found
            tag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
            if self.headers.get("If-None-Match") == tag:
                return self._send(304, kind, b"", {"ETag": tag, "Cache-Control": "no-cache"})
            # Kept by the browser, and checked with this server before each use: a reload is quick and never stale.
            return self._send(200, kind, body, {"ETag": tag, "Cache-Control": "no-cache"})

        do_HEAD = do_GET

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            if path not in ("/__test__/bank", "/__test__/bank/reset"):
                return self._send(404, "text/plain; charset=utf-8", b"Not found")
            try:
                sent = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1_000_000)) or b"{}")
                if not isinstance(sent, dict):
                    raise ValueError("not an object")
            except ValueError:
                return self._json({"error": "That was not JSON."}, 400)
            bank: Bank = state["bank"]
            if path.endswith("/reset"):
                bank.reset(sent)
                return self._json({"ok": True})
            return self._json(bank.answer(sent))

        def log_message(self, *args):
            pass

    return Handler


def main():
    ap = argparse.ArgumentParser(description="A local server for trying and testing the phone page.")
    ap.add_argument("--port", type=int, default=0, help="serve at http://localhost:PORT/ until stopped (default: a free port, for the tests)")
    args = ap.parse_args()
    trap = Trap()
    trap_server = ThreadingHTTPServer(("127.0.0.1", 0), trap.handler())
    state = {"trap": trap, "bank": Bank(), "watch": bool(args.port), "site": {}, "origin": ""}
    server = ThreadingHTTPServer(("127.0.0.1", args.port), page_handler(state))
    # The page's rules name its own address exactly, so the page is built for the address this server got.
    state["origin"] = f"http://localhost:{server.server_port}" if args.port else f"http://127.0.0.1:{server.server_port}"
    state["site"] = site(state["origin"])
    threads = [threading.Thread(target=lambda s=s: s.serve_forever(poll_interval=0.05), daemon=True) for s in (server, trap_server)]
    for thread in threads:
        thread.start()
    with tempfile.TemporaryDirectory(prefix="finance-phone-") as temporary:
        write_files(Path(temporary))
        try:
            print(json.dumps({"origin": state["origin"], "page": state["origin"] + BASE, "open": state["origin"] + OPEN,
                              "live": state["origin"] + BASE + "live/", "drive": state["origin"] + DRIVE,
                              "frame": state["origin"] + "/__test__/frame.html",
                              "control": state["origin"] + "/__test__/trap", "bank": state["origin"] + "/__test__/bank", "files": temporary,
                              "trap": f"http://127.0.0.1:{trap_server.server_port}/"}), flush=True)
            if args.port:
                threading.Event().wait()    # until stopped
            else:
                sys.stdin.readline()
        except KeyboardInterrupt:
            pass
        finally:
            for s in (server, trap_server):
                s.shutdown()
                s.server_close()
            for thread in threads:
                thread.join(timeout=2)


if __name__ == "__main__":
    main()
