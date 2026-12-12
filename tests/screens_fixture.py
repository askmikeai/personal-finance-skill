"""The chat page and made-up Money Check answers, for tests/connector_screens.test.cjs.

    python3 tests/screens_fixture.py FOLDER

writes FOLDER/page.html (what the connector hands Claude for its screens) and FOLDER/answers.json (answers to
check_my_money from the made-up bank in tests/phone_bank.py, the way Claude hands them to the page). Everything in
them is made up. Where the cryptography package is installed, answers.json also has a check made where saving is set
up (a stand-in store), and save_from_screens' answer to keeping Netflix.
"""
from __future__ import annotations

import base64
import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from finlib import connector, locked_box, screens_page  # noqa: E402
import phone_bank  # noqa: E402


def answer(args: dict, tool: str = "check_my_money") -> dict:
    """check_my_money's answer for args, from the made-up bank (or another tool's)."""
    fetch = phone_bank.fetcher()
    out = connector._message({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": tool, "arguments": args}},
                             {"authorization": phone_bank.LOGIN}, phone_bank.TODAY,
                             lambda access, start=None, end=None, balances_only=False: fetch(access, start, end, balances_only))
    return out["result"]


def saving() -> dict:
    """With saving set up: a check, and what save_from_screens answers when Netflix's Keep is tapped on it."""
    try:
        import cryptography  # noqa: F401
    except ImportError:
        return {}
    before = connector.BOX
    connector.BOX = locked_box.Box(locked_box.Kept(), "a made-up server secret for the screens test only")
    try:
        check = answer({})
        packed = check["_meta"][connector.SCREENS_KEY]
        data = json.loads(gzip.decompress(base64.b64decode(packed["gzip"])).decode("utf-8"))
        netflix = next(s for s in data["recurring"] if s["name"].startswith("Netflix"))
        request = {"path": "/api/status", "body": {"key": netflix["key"], "status": "keep"}, "asked": data["chat"]["asked"]}
        saved = answer(request, "save_from_screens")
        assert not saved.get("isError") and connector.SCREENS_KEY in saved.get("_meta", {}), saved["content"][0]["text"][:300]
        return {"saving": check, "saved": saved, "saved_request": request}
    finally:
        connector.BOX = before


def main(folder: str) -> None:
    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    (out / "page.html").write_text(screens_page.build(), encoding="utf-8")
    full = answer({})
    assert not full["isError"] and connector.SCREENS_KEY in full.get("_meta", {}), full["content"][0]["text"][:300]
    answers = {
        "full": full,
        "no_balances": answer({"balances": False}),
        "failed": {"content": [{"type": "text", "text": connector.UNREACHED}], "isError": True},
        "unreadable": {**full, "_meta": {connector.SCREENS_KEY: {"v": 1, "gzip": "bm90IGd6aXA="}}},
        **saving(),
    }
    (out / "answers.json").write_text(json.dumps(answers), encoding="utf-8")
    print(json.dumps({"page": str(out / "page.html"), "answers": str(out / "answers.json")}))


if __name__ == "__main__":
    main(sys.argv[1])
