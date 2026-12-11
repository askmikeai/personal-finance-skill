"""The chat page and made-up Money Check answers, for tests/connector_screens.test.cjs.

    python3 tests/screens_fixture.py FOLDER

writes FOLDER/page.html (what the connector hands Claude for its screens) and FOLDER/answers.json (answers to
check_my_money from the made-up bank in tests/phone_bank.py, the way Claude hands them to the page). Everything in
them is made up.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from finlib import connector, screens_page  # noqa: E402
import phone_bank  # noqa: E402


def answer(args: dict) -> dict:
    """check_my_money's answer for args, from the made-up bank."""
    fetch = phone_bank.fetcher()
    out = connector._message({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": "check_my_money", "arguments": args}},
                             {"authorization": phone_bank.LOGIN}, phone_bank.TODAY,
                             lambda access, start=None, end=None, balances_only=False: fetch(access, start, end, balances_only))
    return out["result"]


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
    }
    (out / "answers.json").write_text(json.dumps(answers), encoding="utf-8")
    print(json.dumps({"page": str(out / "page.html"), "answers": str(out / "answers.json")}))


if __name__ == "__main__":
    main(sys.argv[1])
