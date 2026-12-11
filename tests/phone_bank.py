"""A made-up bank that answers the way SimpleFIN does, for the phone page's tests.

Every account, payee and amount comes from the demo (finlib/demo.py): nothing here is anyone's. The login and the
setup token below are made up too, and work nowhere.

    python tests/phone_bank.py METHOD ADDRESS AUTHORIZATION [TODAY]

prints what the made-up SimpleFIN says to one request, as JSON: {"status": 200, "text": "..."}. AUTHORIZATION is the
request's Authorization header, or - for none. The tests that run in a browser or in Pyodide ask it this way.
"""
from __future__ import annotations

import base64
import json
import sys
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from finlib import demo  # noqa: E402

HOST = "beta-bridge.simplefin.org"
USER, PASSWORD = "made-up-user", "made-up-password-9f3"
KEY = f"https://{USER}:{PASSWORD}@{HOST}/simplefin"
CLAIM = f"https://{HOST}/simplefin/claim/MADE-UP-TOKEN-7c1"
TOKEN = base64.b64encode(CLAIM.encode("ascii")).decode("ascii")
LOGIN = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode("ascii")).decode("ascii")
TODAY = date(2026, 12, 1)     # the day after the demo's year ends, so the demo's own dates are used as they are
BALANCES = {"bank": ("1800.00", "1750.00"), "credit": ("-250.00", None), "brokerage": ("6140.00", "310.00")}


def _stamp(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc).timestamp())


def events(today: date = TODAY) -> list[tuple]:
    """The demo's year, moved so that it ends the day before `today`."""
    shift = (today - timedelta(days=1)) - demo.END
    return [(folder, day + shift, text, cents, extra) for folder, day, text, cents, extra in demo.build_events()]


def payload(start: date | None = None, end: date | None = None, balances_only: bool = False, *, today: date = TODAY,
            rename: dict[str, str] | None = None, orgs: dict[str, str] | None = None, errlist: list[dict] | None = None,
            extra: list[dict] | None = None, only: tuple[str, ...] | None = None) -> dict:
    """What SimpleFIN's /accounts answers. `end` is not included, as with SimpleFIN.

    rename: {a demo account's name: the name to send in its place}. orgs: the same for a bank's name.
    errlist: messages to send along. extra: whole accounts to add, as SimpleFIN writes them.
    only: the demo accounts to send, by their ids in finlib/demo.py. Without it, all of them."""
    rename, orgs = rename or {}, orgs or {}
    rows = events(today)
    accounts = []
    for n, a in enumerate(demo.ACCOUNTS):
        if only is not None and a["id"] not in only:
            continue
        balance, available = BALANCES[a["type"]]
        mine = [] if balances_only else [
            {"id": f"t{n}-{i}", "posted": _stamp(day), "amount": f"{cents / 100:.2f}", "description": text}
            for i, (folder, day, text, cents, _) in enumerate(rows)
            if folder == a["folder"] and (start is None or day >= start) and (end is None or day < end)]
        accounts.append({"id": f"ACT-{n}", "conn_id": f"c{n}", "name": rename.get(a["name"], a["name"]), "currency": "USD",
                         "balance": balance, **({"available-balance": available} if available else {}),
                         "balance-date": _stamp(today), "transactions": mine})
    return {"errlist": list(errlist or []),
            "connections": [{"conn_id": f"c{n}", "name": a["institution"], "org_name": orgs.get(a["institution"], a["institution"]),
                             "sfin_url": "x"} for n, a in enumerate(demo.ACCOUNTS)],
            "accounts": accounts + list(extra or [])}


def fetcher(calls: list | None = None, *, today: date = TODAY, **shape):
    """A stand-in for simplefin.fetch. Every call is added to `calls` as (start, end, balances_only)."""
    def fetch(access, start=None, end=None, balances_only=False):
        if access != KEY:
            raise AssertionError("the made-up bank was asked with a key that is not its own")
        if calls is not None:
            calls.append((start, end, balances_only))
        return payload(start, end, balances_only, today=today, **shape)
    return fetch


def claimer(calls: list | None = None):
    """A stand-in for simplefin.claim: the made-up token gives the made-up key, once."""
    used: list[str] = []

    def claim(token):
        if calls is not None:
            calls.append(token)
        if token != TOKEN or used:
            from finlib.simplefin import SimpleFinError
            raise SimpleFinError("SimpleFIN says this setup token was already used or doesn't exist.")
        used.append(token)
        return KEY
    return claim


def answer(method: str, address: str, authorization: str = "", today: date | None = None, *, used: set | None = None,
           **shape) -> dict:
    """What the made-up SimpleFIN says to one request from a browser: {"status": ..., "text": ...}.

    used: the tokens already traded. Given one, a token works once, as SimpleFIN's do. shape: as for payload()."""
    url = urllib.parse.urlsplit(address)
    if url.scheme != "https" or url.hostname != HOST or url.username or url.password:
        return {"status": 404, "text": ""}
    if method == "POST" and url.path == urllib.parse.urlsplit(CLAIM).path:
        if used is not None:
            if url.path in used:
                return {"status": 403, "text": ""}
            used.add(url.path)
        return {"status": 200, "text": KEY}
    if method == "GET" and url.path == "/simplefin/accounts":
        if authorization != LOGIN:
            return {"status": 403, "text": ""}
        query = dict(urllib.parse.parse_qsl(url.query))

        def day(name: str) -> date | None:
            return datetime.fromtimestamp(int(query[name]), tz=timezone.utc).date() if name in query else None
        return {"status": 200, "text": json.dumps(payload(day("start-date"), day("end-date"), query.get("balances-only") == "1",
                                                          today=today or date.today(), **shape))}
    return {"status": 403, "text": ""}


if __name__ == "__main__":
    when = date.fromisoformat(sys.argv[4]) if len(sys.argv) > 4 and sys.argv[4] else None
    print(json.dumps(answer(sys.argv[1], sys.argv[2], "" if sys.argv[3] == "-" else sys.argv[3], when)))
