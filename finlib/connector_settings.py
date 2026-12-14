"""A person's saved choices in the Money Check connector: their kept form, what each one changes in a read, and how a
request to save one is checked. finlib/locked_box.py keeps them; finlib/connector.py asks for them.

Kept form (version 1), everything optional:

    {"v": 1,
     "accounts":      {SimpleFIN id: {"left_out": true, "kind": "bank" | "credit" | "brokerage", "nickname": text}},
     "cards":         {SimpleFIN id: {"due_date", "minimum", "credit_limit", "apr", "autopay", "pay_from": SimpleFIN id}},
     "subscriptions": {key: {"status": keep | cancel | review | canceled | ignore, "name": text, "on": day}},
     "todos":         {id: {"status": done | later, "until": day or null, "title": text, "on": day, "transfer": {...}}},
     "categories":    {merchant key: {"category": text, "name": text}},
     "budgets":       {category: dollars a month},
     "last_check": day, "previous_check": day, "saved_on": day}

previous_check is the last check before last_check's day, so a second daily_check on the same day still says what
is new since the check before.

Every choice means what the same choice means on the computer: subscriptions are its recurring_status, to-dos its
action_status, categories its merchant_rules, budgets its config/budget.json, cards its config/cards.json.

Inside one read this program names accounts "sf-1", "sf-2" and so on, and the keys of subscriptions and to-dos carry
those names. Kept, each is written as SimpleFIN's own id for the account between << and >>: that stays the same from
one read to the next, and is what the computer version matches accounts by (fin.py settings-import)."""
from __future__ import annotations

import json
import re
from datetime import date
from urllib.parse import quote, unquote

VERSION = 1
LOCAL = re.compile(r"(?<![A-Za-z0-9])sf-[0-9]{1,6}(?![0-9])")
TOKEN = re.compile(r"<<([^<>]{1,200})>>")
STATUSES_SAID = {"keep": "keep", "cancel": "cancel", "cancelled": "canceled", "canceled": "canceled",
                 "undecided": "review", "review": "review", "ignore": "ignore"}
TODO_SAID = {"done": "done", "later": "later", "undo": "undo"}
KINDS = ("bank", "credit", "brokerage")
MOST_NAME = 60
MOST_KEY = 400                # characters in the kept name of a subscription or a to-do
MOST_LIMIT = 100_000          # dollars a month, as finlib/budget.py takes (MAX_LIMIT); a test holds them equal


class Refused(ValueError):
    """A request to save that cannot be used as it was given. Its words say why, fit to pass on."""


def empty() -> dict:
    return {"v": VERSION}


def plain(text) -> str:
    """For matching a name as a person writes it: no case, punctuation or extra spaces."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(text).replace("�", "").lower()).split())


def portable(text: str, sf_of: dict[str, str]) -> str | None:
    """A key with this read's account names written as SimpleFIN's ids. None when it names an account this read
    does not know."""
    missing = []

    def swap(m):
        found = sf_of.get(m.group(0))
        if found is None:
            missing.append(m.group(0))
            return m.group(0)
        return f"<<{found}>>"
    out = LOCAL.sub(swap, text)
    return None if missing else out


def local(text: str, local_of: dict[str, str]) -> str | None:
    """A kept key with SimpleFIN's ids written as this read's account names. None when an account it names is not
    in this read (left out, or gone): the choice stays kept, and waits."""
    missing = []

    def swap(m):
        found = local_of.get(m.group(1))
        if found is None:
            missing.append(m.group(1))
            return m.group(0)
        return found
    out = TOKEN.sub(swap, text)
    return None if missing else out


STREAM = "|account:"           # a subscription's key: its merchant, then the account it bills (finlib/recurring.py)


def portable_stream(key: str, sf_of: dict[str, str]) -> str | None:
    """A subscription's key with its account written as SimpleFIN's id; only the account part is touched. A key can
    end in "|" and a price, for a payee that bills one account at two prices: that ending is kept as it is."""
    merchant, sep, acct = key.rpartition(STREAM)
    acct, bar, price = acct.partition("|")          # an account's id is quoted in a key, so it holds no "|" itself
    found = sf_of.get(unquote(acct)) if sep else None
    return f"{merchant}{STREAM}<<{found}>>{bar}{price}" if found else None


_KEPT_STREAM = re.compile(r"<<([^<>]{1,200})>>(\|[^<>]{0,40})?")


def local_stream(key: str, local_of: dict[str, str]) -> str | None:
    """A kept subscription's key with its account as one read, or one computer, names it. None when that account
    is not there."""
    merchant, sep, acct = key.rpartition(STREAM)
    m = _KEPT_STREAM.fullmatch(acct) if sep else None
    found = local_of.get(m.group(1)) if m else None
    return f"{merchant}{STREAM}{quote(found, safe='')}{m.group(2) or ''}" if found else None


# ---------- what saved choices change in a read

def left_out(saved: dict | None) -> set[str]:
    return {sf for sf, a in ((saved or {}).get("accounts") or {}).items() if a.get("left_out")}


def kinds(saved: dict | None) -> dict[str, str]:
    return {sf: a["kind"] for sf, a in ((saved or {}).get("accounts") or {}).items() if a.get("kind") in KINDS}


def nicknames(saved: dict | None) -> dict[str, str]:
    return {sf: a["nickname"] for sf, a in ((saved or {}).get("accounts") or {}).items() if a.get("nickname")}


def named(names: dict[str, str], saved: dict | None) -> tuple[dict[str, str], dict[str, str]]:
    """The accounts' names with their nicknames, and {each name an account had before: its id}, so that a name
    from before still finds it. A nickname another account already goes by is not used."""
    out, before = dict(names), {}
    taken = {plain(n) for n in names.values()}
    for sf, nick in nicknames(saved).items():
        if sf in out and plain(nick) not in taken:
            before[out[sf]] = sf
            taken.add(plain(nick))
            out[sf] = nick
    return out, before


def apply(conn, config, saved: dict | None, local_of: dict[str, str], today: date, rules_path) -> None:
    """Put the person's saved keep/cancel, done/later, category fixes and budget limits into a read's working
    database and config, the way the dashboard on a computer saves them."""
    if not saved:
        return
    from . import budget, choices, importer, report
    for key, v in (saved.get("subscriptions") or {}).items():
        here = local_stream(key, local_of)
        if here and v.get("status") in report.STATUSES:
            choices.set_subscription(conn, here, v["status"], when=v.get("on"))
    for aid, v in (saved.get("todos") or {}).items():
        here = local(aid, local_of)
        if not here or v.get("status") not in choices.TODO_STATUSES:
            continue
        if v["status"] == "later" and (v.get("until") or "") <= today.isoformat():
            continue                                    # put off until a day that has come
        moved, info = v.get("transfer"), None
        if isinstance(moved, dict):
            frm, to = local(moved.get("from", ""), local_of), local(moved.get("to", ""), local_of)
            if frm and to:
                info = choices.transfer_info(frm, to, moved.get("amount_cents") or 0, moved.get("date"))
        choices.set_todo(conn, here, v["status"], title=v.get("title") or "", until=v.get("until"), transfer=info)
    fixes = saved.get("categories") or {}
    for key, v in fixes.items():
        choices.set_category(conn, key, v["category"])
    if fixes:
        importer.recategorize(conn, rules_path)
    conn.commit()
    limits = {c: v for c, v in (saved.get("budgets") or {}).items() if c in budget.flexible_categories()
              and isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= budget.MAX_LIMIT}
    if limits:
        choices.set_budget(config, limits)


# ---------- a request to save, checked against what one read holds

def _find(asked, by_id: dict[str, str], what: str, also: dict[str, str] | None = None) -> str:
    """The id of the one thing called asked. Refused when nothing is, so a mistyped name never saves the wrong one."""
    if not isinstance(asked, str) or not asked.strip():
        raise Refused(f"Each {what} must be named.")
    want = plain(asked)
    found = [i for i, n in by_id.items() if plain(n) == want] or [i for n, i in (also or {}).items() if plain(n) == want]
    if not found:
        listed = sorted(set(by_id.values()))
        raise Refused(f"No {what} is called \"{asked[:80]}\", so nothing was saved. "
                      + (f"Use a name exactly as Money Check writes it: {'; '.join(listed[:40])}." if listed else ""))
    return found[0]


def _all_named(asked: str, by_id: dict[str, str], what: str) -> list[str]:
    """Every id called asked: one subscription can bill two cards."""
    want = plain(asked)
    found = [i for i, n in by_id.items() if plain(n) == want]
    if not found:
        listed = sorted(set(by_id.values()))
        raise Refused(f"No {what} is called \"{str(asked)[:80]}\", so nothing was saved. "
                      + (f"Use a name exactly as Money Check writes it: {'; '.join(listed[:40])}." if listed else ""))
    return found


def change(saved: dict, request: dict, ctx: dict, today: date) -> list[str]:
    """Check every part of a request to save against one read (ctx, from finlib/connector.py), and only when all of
    it can be used, change saved in place. Returns a line for each change. Raises Refused, and changes nothing,
    for anything that cannot be used as it was given.

    ctx: names {SimpleFIN id: name}, also {an earlier name: SimpleFIN id}, sf_of / local_of, streams
    [{key, name}], actions [{id, title}], merchants {merchant key: name}, categories, budget_categories, and
    check_cards, which checks card details as check_my_money's cards input does and raises Refused."""
    day = today.isoformat()
    names, also = ctx["names"], ctx.get("also") or {}
    new = json.loads(json.dumps(saved))
    accts = new.setdefault("accounts", {})
    said: list[str] = []

    def account(asked) -> str:
        return _find(asked, names, "account", also)

    for asked in _list(request.get("leave_out"), "leave_out"):
        sf = account(asked)
        accts.setdefault(sf, {})["left_out"] = True
        said.append(f"{names[sf]} is left out of every check.")
    for asked in _list(request.get("include"), "include"):
        sf = account(asked)
        accts.setdefault(sf, {}).pop("left_out", None)
        said.append(f"{names[sf]} is read again.")
    for asked, kind in _map(request.get("kinds"), "kinds").items():
        if kind not in KINDS:
            raise Refused("A kind must be one of: " + ", ".join(KINDS) + ".")
        sf = account(asked)
        accts.setdefault(sf, {})["kind"] = kind
        said.append(f"{names[sf]} is read as a {'bank account' if kind == 'bank' else 'credit card' if kind == 'credit' else 'investment account'}.")
    for asked, nick in _map(request.get("nicknames"), "nicknames").items():
        if not isinstance(nick, str) or len(nick.strip()) > MOST_NAME or (nick.strip() and not plain(nick)):
            raise Refused(f"A nickname is up to {MOST_NAME} letters, or \"\" to go back to the bank's name.")
        sf = account(asked)
        nick = " ".join(nick.split())
        if nick and any(plain(nick) == plain(n) for i, n in names.items() if i != sf):
            raise Refused(f"Another account is already called {nick}.")
        if nick:
            accts.setdefault(sf, {})["nickname"] = nick
            said.append(f"{names[sf]} is called {nick} from now on.")
        else:
            accts.setdefault(sf, {}).pop("nickname", None)
            said.append(f"{names[sf]} goes by the bank's name again.")
    cards = _map(request.get("cards"), "cards")
    if cards:
        kept, touched = new.setdefault("cards", {}), {}
        for asked, details in cards.items():
            sf = account(asked)
            if details is None:
                kept.pop(sf, None)
                said.append(f"{names[sf]}'s card details are forgotten.")
                continue
            if not isinstance(details, dict):
                raise Refused("A card's details are {due_date, minimum, credit_limit, apr, autopay, pay_from}, or null "
                              "to forget them.")
            merged = {**(kept.get(sf) or {}), **details}
            if isinstance(merged.get("pay_from"), str) and not merged["pay_from"].startswith("<<"):
                merged["pay_from"] = "<<" + account(merged["pay_from"]) + ">>"
            kept[sf] = touched[sf] = merged
            said.append(f"{names[sf]}'s card details are kept: " + ", ".join(sorted(details)) + ".")
        ctx["check_cards"](touched)
    subs = new.setdefault("subscriptions", {})
    for asked, word in _map(request.get("subscriptions"), "subscriptions").items():
        status = STATUSES_SAID.get(str(word).strip().lower())
        if not status:
            raise Refused("A subscription's choice is keep, cancel or undecided.")
        by_key = {s["key"]: s["name"] for s in ctx["streams"]}
        keys = [asked] if asked in by_key else _all_named(asked, by_key, "subscription")
        for key in keys:
            kept_key = portable_stream(key, ctx["sf_of"])
            if kept_key is None:
                raise Refused("That subscription is on an account this read does not have.")
            if status == "review":
                subs.pop(kept_key, None)
            else:
                subs[kept_key] = {"status": status, "name": by_key[key][:MOST_NAME], "on": day}
        word_said = {"keep": "kept", "cancel": "to cancel", "canceled": "cancelled", "review": "undecided again",
                     "ignore": "left out of the subscriptions"}[status]
        said.append(f"{by_key[keys[0]]}: {word_said}" + (f" (on {len(keys)} accounts)." if len(keys) > 1 else "."))
    todos = new.setdefault("todos", {})
    for asked, word in _map(request.get("todos"), "todos").items():
        status = TODO_SAID.get(str(word).strip().lower()) if isinstance(word, str) else None
        moved = None
        if isinstance(word, dict):
            status, moved = TODO_SAID.get(str(word.get("status", "")).strip().lower()), word.get("transfer")
        if not status:
            raise Refused("A to-do's choice is done, later or undo.")
        by_id = {a["id"]: a["title"] for a in ctx["actions"]}
        aid = asked if asked in by_id else _find(asked, by_id, "to-do")
        kept_id = portable(aid, ctx["sf_of"])
        if kept_id is None:
            raise Refused("That to-do is about an account this read does not have.")
        if status == "undo":
            todos.pop(kept_id, None)
            said.append(f"\"{by_id[aid]}\" is back on the list.")
            continue
        entry = {"status": status, "title": by_id[aid][:200], "on": day,
                 "until": date.fromordinal(today.toordinal() + 1).isoformat() if status == "later" else None}
        if status == "done" and isinstance(moved, dict):
            frm, to = portable(str(moved.get("from", "")), ctx["sf_of"]), portable(str(moved.get("to", "")), ctx["sf_of"])
            cents = moved.get("amount_cents")
            if frm and to and frm != to and type(cents) is int and 0 < cents < 1_000_000_000:
                entry["transfer"] = {"from": frm, "to": to, "amount_cents": cents, "date": day}
        todos[kept_id] = entry
        said.append(f"\"{by_id[aid]}\" is " + ("done." if status == "done" else "put off until tomorrow."))
    fixes = new.setdefault("categories", {})
    for asked, category in _map(request.get("categories"), "categories").items():
        if category not in ctx["categories"]:
            raise Refused("A category must be one of: " + ", ".join(sorted(ctx["categories"])) + ".")
        merchants = ctx["merchants"]
        keys = [asked] if asked in merchants else _all_named(asked, merchants, "payee")
        for key in keys:
            fixes[key] = {"category": category, "name": merchants[key][:MOST_NAME]}
        said.append(f"{merchants[keys[0]]} counts as {category}.")
    limits = new.setdefault("budgets", {})
    for category, dollars in _map(request.get("budgets"), "budgets").items():
        if category not in ctx["budget_categories"]:
            raise Refused("A budget limit is for one of: " + ", ".join(sorted(ctx["budget_categories"])) + ".")
        if dollars is None or dollars == "":
            limits.pop(category, None)
            said.append(f"No limit for {category}.")
            continue
        if isinstance(dollars, bool) or not isinstance(dollars, (int, float)) or not 0 <= dollars <= MOST_LIMIT:
            raise Refused(f"A budget limit is dollars a month, from 0 to {MOST_LIMIT:,}, or null to stop tracking it.")
        limits[category] = round(float(dollars), 2)
        said.append(f"{category}: a limit of ${limits[category]:,.2f} a month.")
    new["accounts"] = {sf: a for sf, a in new.get("accounts", {}).items() if a}
    new["todos"] = {i: v for i, v in new.get("todos", {}).items()
                    if v.get("status") != "later" or (v.get("until") or "") > day}
    for part in ("accounts", "cards", "subscriptions", "todos", "categories", "budgets"):
        if not new.get(part):
            new.pop(part, None)
    if said:
        new["saved_on"] = day
        saved.clear()
        saved.update(new)
    return said


def _list(value, what: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 50:
        raise Refused(f"{what} must be a list of account names.")
    return value


def _map(value, what: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 50 or not all(isinstance(k, str) and 0 < len(k) <= 200 for k in value):
        raise Refused(f"{what} must be given by name: {{name: choice}}, at most 50 at a time.")
    return value


# ---------- a whole file of choices, from the setup page

PARTS = ("accounts", "cards", "subscriptions", "todos", "categories", "budgets")
DAYS = ("last_check", "previous_check", "saved_on")
MOST_IN_A_PART = 500
_ID = re.compile(r"[^<>\x00-\x1f\x7f]{1,200}")
_ONE_TOKEN = re.compile(r"<<[^<>\x00-\x1f\x7f]{1,200}>>")
NOT_OURS = ("That file is not one of saved choices as Money Check or fin.py settings-export writes them, so nothing "
            "was saved.")


def _day(value) -> bool:
    try:
        return isinstance(value, str) and len(value) == 10 and bool(date.fromisoformat(value))
    except ValueError:
        return False


def _words(value, most: int) -> bool:
    return isinstance(value, str) and len(value) <= most and not re.search(r"[\x00-\x1f\x7f]", value)


def _number(value, most: float) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= most


def _only(entry, fields: tuple) -> bool:
    return isinstance(entry, dict) and not set(entry) - set(fields)


def checked(saved, categories: set[str], budget_categories: set[str]) -> dict:
    """A whole kept form handed in from outside (the setup page's upload), or Refused. Only the fields this form
    has may be in it, each of the kind and size it has here: a file with anything else in it, a balance or a list of
    payments say, is turned away whole, so nothing but choices can be put in the box this way. The days of the last
    checks are not taken from a file."""
    def no() -> Refused:
        return Refused(NOT_OURS)
    if not _only(saved, ("v", *PARTS, *DAYS)) or saved.get("v") != VERSION:
        raise no()
    out: dict = empty()
    for part in PARTS:
        found = saved.get(part, {})
        if not isinstance(found, dict) or len(found) > MOST_IN_A_PART:
            raise no()
    for day in DAYS:
        if day in saved and not _day(saved[day]):
            raise no()
    for sf, a in saved.get("accounts", {}).items():
        if not _ID.fullmatch(sf) or not _only(a, ("left_out", "kind", "nickname")) or not a:
            raise no()
        if a.get("left_out", True) is not True or a.get("kind", KINDS[0]) not in KINDS:
            raise no()
        if "nickname" in a and not (_words(a["nickname"], MOST_NAME) and plain(a["nickname"])):
            raise no()
    for sf, c in saved.get("cards", {}).items():
        if not _ID.fullmatch(sf) or not _only(c, ("due_date", "minimum", "credit_limit", "apr", "autopay", "pay_from")) or not c:
            raise no()
        if "due_date" in c and not (isinstance(c["due_date"], str) and _day(c["due_date"].strip())):
            raise no()
        if not all(_number(c[k], most) for k, most in (("minimum", 1e6), ("credit_limit", 1e7), ("apr", 100)) if k in c):
            raise no()
        auto = c.get("autopay")
        if not (auto is None or _number(auto, 1e6)
                or (isinstance(auto, str) and auto.strip().lower() in ("none", "minimum", "full balance"))):
            raise no()
        if "pay_from" in c and not (isinstance(c["pay_from"], str) and _ONE_TOKEN.fullmatch(c["pay_from"])):
            raise no()
    for key, v in saved.get("subscriptions", {}).items():
        merchant, sep, acct = key.rpartition(STREAM)
        if (len(key) > MOST_KEY or not sep or not merchant or not _words(merchant, 200) or not _KEPT_STREAM.fullmatch(acct)
                or not _only(v, ("status", "name", "on"))):
            raise no()
        if v.get("status") not in ("keep", "cancel", "canceled", "ignore") or not _words(v.get("name", ""), MOST_NAME) \
                or not _day(v.get("on")):
            raise no()
    for ident, v in saved.get("todos", {}).items():
        if not ident or not _words(ident, MOST_KEY) or not _only(v, ("status", "until", "title", "on", "transfer")):
            raise no()
        if v.get("status") not in ("done", "later") or not _words(v.get("title", ""), 200) or not _day(v.get("on")):
            raise no()
        if v.get("until") is not None and not _day(v["until"]):
            raise no()
        if (v["status"] == "later") != (v.get("until") is not None):
            raise no()
        moved = v.get("transfer")
        if moved is not None:
            if not _only(moved, ("from", "to", "amount_cents", "date")) or set(moved) != {"from", "to", "amount_cents", "date"}:
                raise no()
            if not all(isinstance(moved[k], str) and _ONE_TOKEN.fullmatch(moved[k]) for k in ("from", "to")) \
                    or moved["from"] == moved["to"] or type(moved["amount_cents"]) is not int \
                    or not 0 < moved["amount_cents"] < 1_000_000_000 or not _day(moved["date"]) or v["status"] != "done":
                raise no()
    for key, v in saved.get("categories", {}).items():
        if not key or not _words(key, 200) or not _only(v, ("category", "name")) or v.get("category") not in categories \
                or not _words(v.get("name", ""), MOST_NAME):
            raise no()
    for category, dollars in saved.get("budgets", {}).items():
        if category not in budget_categories or not _number(dollars, MOST_LIMIT):
            raise no()
    for part in PARTS:
        if saved.get(part):
            out[part] = json.loads(json.dumps(saved[part]))
    if _day(saved.get("saved_on")):
        out["saved_on"] = saved["saved_on"]
    return out


def merge(kept: dict, new: dict, today: date) -> tuple[int, int]:
    """Put a checked file of choices (new) into what is kept, in place. The newer choice wins: a subscription or a
    to-do by the day it was chosen, anything else by the day each side was last saved, and the file when the days
    are the same. Returns how many choices were taken from the file and how many of its choices were left because
    what is kept is newer. The days of the last checks stay as they are kept."""
    taken = left = 0
    file_day, kept_day = new.get("saved_on") or today.isoformat(), kept.get("saved_on") or ""
    for part in PARTS:
        here = kept.get(part) or {}
        for key, value in (new.get(part) or {}).items():
            if here.get(key) == value:
                continue
            if key in here:
                dated = part in ("subscriptions", "todos")
                theirs = value.get("on", "") if dated else file_day
                ours = (here[key].get("on") or "") if dated else kept_day
                if theirs < ours:
                    left += 1
                    continue
            here[key] = value
            taken += 1
        if here:
            kept[part] = here
    day = today.isoformat()
    if kept.get("todos"):
        kept["todos"] = {i: v for i, v in kept["todos"].items() if v.get("status") != "later" or (v.get("until") or "") > day}
        if not kept["todos"]:
            kept.pop("todos")
    if taken:
        kept["saved_on"] = day
    kept["v"] = VERSION
    return taken, left


def accounts_named(saved: dict) -> set[str]:
    """SimpleFIN's id of every account that saved choices are about."""
    found = set((saved.get("accounts") or {})) | set((saved.get("cards") or {}))
    for part in ("subscriptions", "todos"):
        for key, v in (saved.get(part) or {}).items():
            found.update(TOKEN.findall(key))
            moved = v.get("transfer") if isinstance(v, dict) else None
            if isinstance(moved, dict):
                found.update(TOKEN.findall(str(moved.get("from", "")) + str(moved.get("to", ""))))
    for c in (saved.get("cards") or {}).values():
        found.update(TOKEN.findall(str(c.get("pay_from", ""))))
    return found


# ---------- saved choices said back

def describe(saved: dict | None, names: dict[str, str], today: date, bank: dict[str, str] | None = None) -> list[str]:
    """What is saved, one line a kind, in the words the person used. bank: {SimpleFIN id: the bank's own name for an
    account that has a nickname}."""
    if not saved:
        return []
    out = []
    accts = saved.get("accounts") or {}

    def name(sf):
        return names.get(sf, "an account SimpleFIN no longer lists")
    gone = [name(sf) for sf, a in accts.items() if a.get("left_out")]
    if gone:
        out.append("- Left out of every check: " + "; ".join(sorted(gone)) + ".")
    for sf, a in sorted(accts.items(), key=lambda x: name(x[0])):
        if a.get("nickname"):
            out.append(f"- {a['nickname']} is a nickname" + (f" for {bank[sf]}." if (bank or {}).get(sf) else "."))
        if a.get("kind"):
            out.append(f"- {name(sf)} is read as: {a['kind']}.")
    for sf, card in sorted((saved.get("cards") or {}).items(), key=lambda x: name(x[0])):
        bits = []
        if card.get("due_date"):
            bits.append(f"due {card['due_date']}")
        for key, label in (("minimum", "minimum $"), ("credit_limit", "limit $")):
            if card.get(key) is not None:
                bits.append(f"{label}{float(card[key]):,.2f}")
        if card.get("apr") is not None:
            bits.append(f"{card['apr']}% interest")
        if card.get("autopay") is not None:
            bits.append(f"autopay: {card['autopay']}")
        pay = card.get("pay_from")
        if isinstance(pay, str) and pay.startswith("<<"):
            bits.append(f"paid from {name(pay[2:-2])}")
        out.append(f"- Card details for {name(sf)}: " + (", ".join(bits) or "none") + ".")
    subs = saved.get("subscriptions") or {}
    for status, label in (("keep", "Keep"), ("cancel", "To cancel"), ("canceled", "Cancelled"), ("ignore", "Not a subscription")):
        found = sorted({v.get("name", "") for v in subs.values() if v.get("status") == status} - {""})
        if found:
            out.append(f"- {label}: " + "; ".join(found) + ".")
    todos = saved.get("todos") or {}
    done = sorted(v.get("title", "") for v in todos.values() if v.get("status") == "done")
    later = sorted(v.get("title", "") for v in todos.values()
                   if v.get("status") == "later" and (v.get("until") or "") > today.isoformat())
    if done:
        out.append("- To-dos done: " + "; ".join(f'"{t}"' for t in done[:10]) + (f" and {len(done) - 10} more." if len(done) > 10 else "."))
    if later:
        out.append("- Put off until tomorrow: " + "; ".join(f'"{t}"' for t in later[:10]) + ".")
    for key, v in sorted((saved.get("categories") or {}).items(), key=lambda x: x[1].get("name", "")):
        out.append(f"- {v.get('name') or key} counts as {v['category']}.")
    limits = saved.get("budgets") or {}
    if limits:
        out.append("- Budget limits a month: " + "; ".join(f"{c} ${v:,.2f}" for c, v in sorted(limits.items())) + ".")
    return out
