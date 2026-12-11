"""A quick look at bank and card CSV exports, with no setup.

    python3 fin.py look checking.csv card.csv

It reads the files where they are (a downloads folder, files attached to a chat), works out which account
each one is, and reports recurring charges, fees and spending with the same importer, categories and
recurring-charge finder the dashboard uses. All of it happens in a scratch folder that is deleted afterwards:
your own config/ and data/ are never read or written, and nothing is kept except the page it writes.

Every guess it makes (bank account or credit card, which way the amounts point, which files belong to one
account) is printed with the option that overrides it.
"""
from __future__ import annotations

import calendar
import glob
import hashlib
import json
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import db, importer, parsers, report
from .categorize import CARD_PAYMENT_OUT, CATEGORY_GROUPS, load_user_rules, slug
from .parsers import RawTxn, UnknownFormat, is_card_repayment

NOT_CSV = {".pdf", ".xlsx", ".xls", ".numbers", ".ofx", ".qfx", ".qbo", ".qif", ".zip", ".png", ".jpg", ".jpeg",
           ".heic", ".gif", ".doc", ".docx", ".html", ".htm", ".json"}

# Formats that can only be one kind of account.
CERTAIN_KIND = {"apple_card": "credit", "bank_of_america_business_card": "credit", "bank_of_america_card": "credit",
                "fidelity": "brokerage"}
FORMAT_INSTITUTION = {"capital_one": "Capital One", "apple_card": "Apple", "bank_of_america_business_card": "Bank of America",
                      "bank_of_america_card": "Bank of America", "fidelity": "Fidelity", "pnc": "PNC"}
FILENAME_INSTITUTION = (
    (r"chase", "Chase"), (r"amex|american.?express", "American Express"), (r"discover", "Discover"),
    (r"citi", "Citi"), (r"capital.?one|360.?(checking|savings|performance)", "Capital One"), (r"wells.?fargo", "Wells Fargo"),
    (r"bofa|bank.?of.?america", "Bank of America"), (r"us.?bank", "U.S. Bank"), (r"\bpnc", "PNC"),
    (r"td.?bank", "TD Bank"), (r"\bally\b", "Ally"), (r"sofi", "SoFi"), (r"chime", "Chime"), (r"usaa", "USAA"),
    (r"navy.?federal|nfcu", "Navy Federal"), (r"cash.?app", "Cash App"), (r"venmo", "Venmo"), (r"paypal", "PayPal"),
    (r"apple.?card", "Apple"), (r"barclay", "Barclays"), (r"synchrony", "Synchrony"), (r"truist", "Truist"),
)
CARD_COLUMNS = {"card no.", "card member", "cardholder name", "card number", "card",
                "account/card number - last 4 digits"}
BANK_COLUMNS = {"balance", "running bal.", "running balance", "available balance", "ledger balance",
                "check or slip #", "check number", "check #", "check no", "check no."}
# Header rows of two common card exports that the general reader handles.
CARD_LAYOUTS = ({"transaction date", "post date", "description", "category", "type", "amount"},
                {"trans. date", "post date", "description", "amount", "category"})
CARD_WORDS = re.compile(r"INTEREST CHARGE|PURCHASE INTEREST|INTEREST ON (PURCHASES|CASH)|FINANCE CHARGE|LATE (PAYMENT )?FEE|"
                        r"ANNUAL (MEMBERSHIP )?FEE|CASH ADVANCE|FOREIGN TRANS", re.I)
BANK_WORDS = re.compile(r"PAYROLL|DIRECT ?DEP|\bDIR DEP\b|SALARY|\bATM\b|\bCHECK ?#? ?\d|ZELLE|OVERDRAFT|MONTHLY SERVICE FEE|"
                        r"MAINTENANCE FEE|ONLINE TRANSFER|TRANSFER (TO|FROM)|BILL ?PAY|\bWIRE\b|INTEREST (PAYMENT|PAID|EARNED)|"
                        r"\bDEPOSIT\b", re.I)
INVEST_WORDS = re.compile(r"\b(YOU BOUGHT|YOU SOLD|BOUGHT|SOLD|DIVIDEND|REINVEST(MENT)?|CAPITAL GAIN)\b", re.I)
MONTH_WORDS = re.compile(r"\b(jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?|sep(t(ember)?)?|oct(ober)?|"
                         r"nov(ember)?|dec(ember)?)\b")
KIND_WORDS = {"bank": "bank account", "credit": "credit card", "brokerage": "investment account"}
# Shopping that happens to land on a schedule is a habit, not something you signed up for.
HABITS = {"Dining", "Groceries", "Gas & Auto", "Rideshare & Transit"}
SMALLEST_RISE = 0.03    # a price that moved less than this (tax, a charge in another currency) is not called out
# A payee this program does not know that takes the same amount on a schedule is most often a subscription.
# These are not: a person, a move at the bank, or a payment big enough to be rent, a loan or insurance.
LIKELY_MOST = 10000     # cents for one charge
PERSON = re.compile(r"(zelle|venmo|cash app|cashapp|apple cash)\b", re.I)
BANK_MOVE = re.compile(r"(paypal|withdrawal|transfer|check|atm|wire|deposit|payment|bill ?pay)\b", re.I)
# Statements and exports this program cannot read. In a folder they are named, not skipped in silence.
STATEMENT_FILES = {".pdf", ".xlsx", ".xls", ".numbers", ".ofx", ".qfx", ".qbo", ".qif", ".png", ".jpg", ".jpeg", ".heic"}
FEW_VISITS = 5          # fewer charges than this, of changing amounts, at a shop it has no category for: shopping
CALENDAR_ONLY = "so it shows on the calendar"    # a bill note written for the dashboard, with nothing to act on here
PAYMENT_DAYS = 5        # a payment leaves the bank and reaches the card within this many days
PAYMENT_WORDS = re.compile(r"\b(PAYMENT|PYMT|PMT|PAY|AUTOPAY|E-?PAY|BILL ?PAY|CARD|VISA|MASTERCARD)\b", re.I)


@dataclass
class Source:
    """One file, as given."""
    path: Path
    name: str
    fmt: str = ""
    header: tuple[str, ...] = ()
    txns: list[RawTxn] = field(default_factory=list)   # the amounts as the file states them
    sign_certain: bool = True
    kind: str = "bank"
    sure: bool = False        # the format or the person settled the kind
    weak: bool = False        # little to go on: say so
    why: str = ""
    institution: str = ""
    last4: str | None = None
    left_out: str | None = None

    @property
    def dates(self) -> tuple[str, str] | None:
        days = sorted(t.date for t in self.txns)
        return (days[0], days[-1]) if days else None


@dataclass
class Account:
    id: str
    name: str
    kind: str
    institution: str
    files: list[Source]
    amount_sign: int | None = None
    notes: list[str] = field(default_factory=list)
    matched: list[str] = field(default_factory=list)   # bank payments found to be payments to a card in these files
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- reading the files

def gather(inputs: list[str]) -> tuple[list[Path], list[str]]:
    """Files to read, in the order given. A folder means every CSV in it."""
    found: list[Path] = []
    notes: list[str] = []
    for raw in inputs:
        p = Path(raw).expanduser()
        if p.is_dir():
            inside = sorted(f for f in p.iterdir() if f.is_file() and not f.name.startswith("."))
            if not any(f.suffix.lower() == ".csv" for f in inside):
                notes.append(f"{p.name}: there are no CSV files in this folder.")
            found += [f for f in inside if f.suffix.lower() == ".csv" or f.suffix.lower() in STATEMENT_FILES]
        elif p.is_file():
            found.append(p)
        else:
            matches = sorted(Path(m) for m in glob.glob(str(p)) if Path(m).is_file())
            if matches:
                found += matches
            else:
                notes.append(f"{raw}: there is no such file.")
    files, seen, paths, not_csv = [], {}, set(), []
    for f in found:
        if f.resolve() in paths:
            continue    # named twice, for example as a file and again in an option
        paths.add(f.resolve())
        if f.suffix.lower() in NOT_CSV:
            not_csv.append(f.name)
            continue
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        if digest in seen:
            notes.append(f"{f.name}: the same file as {seen[digest]}, so it was read once.")
            continue
        seen[digest] = f.name
        files.append(f)
    if not_csv:
        notes.append(", ".join(not_csv) + (": not a CSV file, so it was not read." if len(not_csv) == 1 else
                                           ": not CSV files, so they were not read.")
                     + " A CSV export of the account is best: on the bank's website, choose Download or Export and pick CSV "
                     "(sometimes called \"Comma Separated\" or \"Excel\"). A statement that only comes as a PDF has to be put "
                     "into a CSV file first.")
    return files, notes


def _header(rows: list[list[str]]) -> tuple[str, ...]:
    for row in rows[:40]:
        names = [re.sub(r"\s+", " ", c.strip().lower()) for c in row]
        if (any(n in parsers.DATE_HEADERS or n == "run date" for n in names)
                and any(n in parsers.DESC_HEADERS or n == "action" for n in names)):
            return tuple(names)
    return ()


def _last4(src: Source, rows: list[list[str]]) -> str | None:
    """The account's last four digits, when the file itself or its name states them."""
    for column in ("card no.", "account/card number - last 4 digits"):
        if column in src.header:
            start = next(i for i, row in enumerate(rows) if tuple(re.sub(r"\s+", " ", c.strip().lower()) for c in row) == src.header)
            j = src.header.index(column)
            values = {re.sub(r"\D", "", row[j])[-4:] for row in rows[start + 1:] if j < len(row) and re.sub(r"\D", "", row[j])}
            return values.pop() if len(values) == 1 else None
    if src.fmt == "pnc":
        digits = re.sub(r"\D", "", rows[0][0])
        if len(digits) >= 4:
            return digits[-4:]
    stem = src.path.stem
    groups = [g for g in re.findall(r"(?<!\d)(\d{4})(?!\d)", stem) if not 1990 <= int(g) <= 2099]
    marked = [g for g in re.findall(r"(?:card|acct|account|ending|checking|savings|x{2,}|\*{2,}|\.{2,})[\s_\-]*(\d{4})(?!\d)", stem, re.I)
              if g in groups]
    # 0926 or 2609 or 1130 next to other digits is more likely a statement's month or day than an account
    not_dates = [g for g in groups if not re.fullmatch(r"(0[1-9]|1[0-2])([23]\d)|([23]\d)(0[1-9]|1[0-2])|(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])", g)]
    return (marked or not_dates or groups or [None])[0]


def read_source(path: Path) -> Source:
    src = Source(path=path, name=path.name)
    try:
        rows = parsers.read_rows(path)
        src.fmt, src.txns = parsers.parse_file(path, "bank")
    except UnknownFormat as exc:
        src.left_out = f"could not be read: {exc}"
        return src
    except OSError:
        src.left_out = "could not be opened."
        return src
    if not src.txns:
        src.left_out = "has no transactions in it."
        return src
    src.header = _header(rows)
    if src.fmt == "generic":
        src.sign_certain = bool(parsers.parse_generic(rows)[1])
    src.last4 = _last4(src, rows)
    src.institution = FORMAT_INSTITUTION.get(src.fmt, "")
    if src.fmt == "wells_fargo" and rows[0][2] == "*":
        src.institution = "Wells Fargo"
    if not src.institution:
        lowered = path.stem.lower()
        src.institution = next((name for pattern, name in FILENAME_INSTITUTION if re.search(pattern, lowered)), "")
        named = re.match(r"([a-z][a-z&']+(?:[ _-][a-z][a-z&']+){0,2}?)[ _-]+(?:credit[ _-]?card|card|visa|mastercard|checking|savings|bank)"
                         r"(?![a-z])", lowered)
        if not src.institution and named:
            src.institution = " ".join(w.capitalize() for w in re.split(r"[ _-]+", named.group(1)))
    _guess_kind(src)
    return src


def _guess_kind(src: Source) -> None:
    """Bank account, credit card or investment account. Sets kind, sure, weak and why."""
    names = set(src.header)
    if src.fmt in CERTAIN_KIND or (src.fmt == "capital_one" and "card no." in names):
        src.kind, src.sure = CERTAIN_KIND.get(src.fmt, "credit"), True
        src.why = "the file's layout says so"
        return
    texts = [t.description for t in src.txns]
    moved = [t for t in src.txns if t.amount_cents]
    invest = sum(1 for d in texts if INVEST_WORDS.search(d))
    if invest >= max(3, len(texts) // 5):
        src.kind, src.why = "brokerage", "it lists buys, sells or dividends"
        return
    credit, bank, credit_why, bank_why = 0, 0, [], []
    if names & CARD_COLUMNS:
        credit += 3
        credit_why.append("it has a card column")
    if any(layout <= names for layout in CARD_LAYOUTS):
        credit += 2
        credit_why.append("its columns match a card export")
    if names & BANK_COLUMNS:
        bank += 3
        bank_why.append("it has a balance or check column")
    if any(is_card_repayment(d) for d in texts):
        credit += 3
        credit_why.append("it has \"payment, thank you\" lines")
    if any(CARD_WORDS.search(d) for d in texts):
        credit += 2
        credit_why.append("it has card interest or card fees")
    bank_lines = sum(1 for d in texts if BANK_WORDS.search(d))
    if bank_lines:
        bank += min(3, bank_lines)
        bank_why.append("it has deposits, transfers or checks")
    pays_card = any(t.amount_cents < 0 and CARD_PAYMENT_OUT.search(t.description) and not is_card_repayment(t.description)
                    for t in src.txns)
    if pays_card:
        bank += 3
        bank_why.append("it pays a credit card")
    lowered = src.name.lower()
    if re.search(r"credit|card|visa|mastercard|amex|discover", lowered):
        credit += 1
        credit_why.append("its name")
    if re.search(r"check|chk|saving|debit", lowered):
        bank += 1
        bank_why.append("its name")
    positive = sum(1 for t in moved if t.amount_cents > 0)
    if not src.sign_certain and len(moved) >= 8 and positive / len(moved) > 0.6 and not bank_lines and not pays_card:
        credit += 2
        credit_why.append("most amounts are positive, the way some cards list purchases")
    if credit > bank:
        src.kind, src.why = "credit", ", ".join(credit_why)
    else:
        src.kind, src.why = "bank", ", ".join(bank_why) or "nothing in it says credit card"
    src.weak = abs(credit - bank) < 2


# ---------------------------------------------------------------- which files are one account

def _name_token(stem: str) -> str:
    """'Apple Card Transactions - November 2026 (1)' -> 'apple card transactions'."""
    text = re.sub(r"\(\d+\)|\bcopy\b", " ", stem.lower())
    text = MONTH_WORDS.sub(" ", re.sub(r"[_\-.]+", " ", text))
    text = re.sub(r"(?<![a-z])(?:\d{5,}|(?:19|20)\d{2}|\d{1,2})(?![a-z\d])", " ", text)   # dates, not "checking1"
    return " ".join(text.split())


def _row_keys(src: Source, start: str, end: str) -> Counter:
    return Counter((t.date, t.amount_cents, " ".join(t.description.upper().split()))
                   for t in src.txns if start <= t.date <= end)


def same_account(a: Source, b: Source) -> bool:
    """Two exports of one account: the same layout and either the same digits, shared rows or the same name."""
    if (a.fmt, a.header, a.kind) != (b.fmt, b.header, b.kind):
        return False
    if a.last4 and b.last4:
        return a.last4 == b.last4
    (a_from, a_to), (b_from, b_to) = a.dates, b.dates
    start, end = max(a_from, b_from), min(a_to, b_to)
    if start <= end:
        left, right = _row_keys(a, start, end), _row_keys(b, start, end)
        smaller = min(sum(left.values()), sum(right.values()))
        if smaller:
            # Two exports of one account repeat each other where their dates overlap; two accounts do not.
            return sum((left & right).values()) * 2 >= smaller
    return bool(_name_token(a.path.stem)) and _name_token(a.path.stem) == _name_token(b.path.stem)


def _account_name(kind: str, institution: str, last4: str | None, files: list[Source]) -> str:
    stem = files[0].path.stem
    word = {"credit": "card", "brokerage": "investments"}.get(kind) or (
        "savings" if re.search(r"sav", stem, re.I) else "checking" if re.search(r"check|chk", stem, re.I) else "account")
    if institution == "Apple" and kind == "credit":
        return "Apple Card"
    if institution:
        return f"{institution} {word}" + (f" ...{last4}" if last4 else "")
    return f"{word.capitalize()} ({files[0].name})"


def plan(sources: list[Source], *, separate: bool = False) -> list[Account]:
    """Group the readable files into accounts and settle each account's name and sign."""
    usable = [s for s in sources if not s.left_out]
    groups: list[list[Source]] = []
    for src in usable:
        home = None if separate else next((g for g in groups if any(same_account(src, other) for other in g)), None)
        if home is None:
            groups.append([src])
        else:
            home.append(src)
    accounts: list[Account] = []
    used: Counter = Counter()
    for files in groups:
        first = files[0]
        last4 = next((f.last4 for f in files if f.last4), None)
        name = _account_name(first.kind, first.institution, last4, files)
        used[name] += 1
        if used[name] > 1:
            name = f"{name} ({used[name]})"
        ident = slug(name)[:80].strip("-") or "unknown"    # it is also a folder's name, and an account can be named after a file
        while any(a.id == ident for a in accounts):
            ident += "-x"
        accounts.append(Account(id=ident, name=name, kind=first.kind, institution=first.institution, files=files))
    return accounts


def settle_signs(accounts: list[Account], spending_positive: set[str], spending_negative: set[str]) -> None:
    """A file with one amount column does not say which way is out. Decide once per account."""
    for acct in accounts:
        names = {f.name for f in acct.files}
        if all(f.sign_certain for f in acct.files):
            continue
        txns = [t for f in acct.files for t in f.txns]
        if names & (spending_positive | spending_negative):
            acct.amount_sign = -1 if names & spending_positive else 1
            paid = [t for t in txns if is_card_repayment(t.description) and t.amount_cents]
            # A payment to a card lowers what is owed: under the sign that was asked for it has to come out as money in.
            if acct.kind == "credit" and paid and all(t.amount_cents * acct.amount_sign < 0 for t in paid):
                said, other = ("positive", "negative") if acct.amount_sign == -1 else ("negative", "positive")
                acct.warnings.append(f"{acct.files[0].name}: purchases were taken to be the {said} amounts, as asked, but then its own "
                                     f"payment lines (\"{paid[0].description.strip()}\") come out as charges. One of the two is the "
                                     f"wrong way round. Try --spending-{other} \"{acct.files[0].name}\", or leave the option out.")
        elif acct.kind == "credit":
            try:
                acct.amount_sign = -1 if parsers.card_sign_flipped(txns) else 1
            except UnknownFormat:
                moved = [t for t in txns if t.amount_cents]
                flipped = sum(1 for t in moved if t.amount_cents > 0) * 2 > len(moved)
                acct.amount_sign = -1 if flipped else 1
                way = "positive" if flipped else "negative"
                share = "all" if len({t.amount_cents > 0 for t in moved}) == 1 else "most"
                acct.notes.append(f"No payment lines to go by, so purchases were taken to be the {way} amounts "
                                  f"({share} of them are). If that is backwards, add "
                                  f"--spending-{'negative' if flipped else 'positive'} \"{acct.files[0].name}\".")


# ---------------------------------------------------------------- the look itself

def _months_between(start: str, end: str) -> list[str]:
    y, m = int(start[:4]), int(start[5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= end[:7]:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _full_months(spans: list[tuple[str, str]]) -> list[str]:
    """Months that every span covers from about the first day to about the last."""
    if not spans:
        return []
    start, end = max(s[0] for s in spans), min(s[1] for s in spans)
    if start > end:
        return []
    full = []
    for month in _months_between(start, end):
        y, m = int(month[:4]), int(month[5:7])
        last = calendar.monthrange(y, m)[1]
        if start <= f"{month}-04" and end >= f"{month}-{last - 3:02d}":
            full.append(month)
    return full


def _stretch(spans: list[tuple[str, str]], first: str, last: str, days: int = 14) -> list[tuple[str, str]]:
    """An export covers more days than it has transactions on. When an account's first or last transaction is
    within two weeks of the earliest or latest date in all the files, take its file to reach that date too."""
    def near(a: str, b: str) -> bool:
        return abs((date.fromisoformat(a) - date.fromisoformat(b)).days) <= days
    return [(first if near(start, first) else start, last if near(end, last) else end) for start, end in spans]


def _fixed(s: dict) -> bool:
    """The same amount each time, give or take what tax or another currency moves it, allowing for one change of price."""
    levels, lowest = 0, 0
    for amount in sorted({c["amount_cents"] for c in s["charges"]}):
        if not levels or amount - lowest > max(5, SMALLEST_RISE * lowest):
            levels, lowest = levels + 1, amount
    return not s["variable"] and levels <= 2


def _likely_subscription(s: dict) -> bool:
    """Not a payee this program knows, but it takes the same modest amount on a schedule and is not a person or the bank."""
    return (s["group"] not in ("Bills", "Subscriptions") and s["category"] not in ("Taxes & Government", "Cash & ATM")
            and s["fixed"] and s["typical_cents"] <= LIKELY_MOST
            and not PERSON.match(s["name"]) and not BANK_MOVE.match(s["name"]))


def summarize(data: dict, accounts: list[Account], sources: list[Source], notes: list[str], today: date,
              matched: list[dict] = (), ruled: set[str] = frozenset(), *, synced: bool = False) -> dict:
    """Everything the text and the page show, worked out once. ruled: payees the person's own rules file names.
    synced: the accounts were filled by bank sync, not from files, so the notes speak of accounts and history."""
    txns = data["transactions"]
    names = {a.id: a.name for a in accounts}
    kinds = {a.id: a.kind for a in accounts}

    # how far back each account goes
    spans = {}
    for a in accounts:
        days = sorted(t["date"] for t in txns if t["account_id"] == a.id)
        if days:
            spans[a.id] = (days[0], days[-1])

    streams = [s for s in data["recurring"] if s["category"] not in HABITS]
    for s in streams:
        s["fixed"] = _fixed(s)
        # What the person said a payee is stands: the guess is only for payees nobody has named.
        s["unnamed"] = _likely_subscription(s) and s["merchant_key"] not in ruled
        # the last day the files can show a charge from this payee
        s["data_end"] = max((spans[a][1] for a in s["accounts"] if a in spans), default=data["range"]["to"])
        if s["cancel"].get("known") and CALENDAR_ONLY in s["cancel"].get("how", ""):
            s["cancel"] = {**s["cancel"], "known": False}
    # A few visits for changing amounts to a shop this program has no category for is shopping, not something signed up for.
    streams = [s for s in streams if s["group"] in ("Bills", "Subscriptions") or s["fixed"] or s["count"] >= FEW_VISITS
               or s["merchant_key"] in ruled or PERSON.match(s["name"])]
    live = [s for s in streams if not s["stopped"] and not s["possible"]]
    by_cost = lambda s: -s["per_year_cents"]    # noqa: E731
    subscriptions = (sorted((s for s in live if s["group"] == "Subscriptions"), key=by_cost)
                     + sorted((s for s in live if s["unnamed"]), key=by_cost))
    bills = sorted((s for s in live if s["group"] == "Bills"), key=by_cost)
    other_regular = sorted((s for s in live if s["group"] not in ("Bills", "Subscriptions") and not s["unnamed"]), key=by_cost)
    possible = sorted((s for s in streams if s["possible"]), key=lambda s: -s["typical_cents"])
    busy = [spans[a] for a in spans if sum(1 for t in txns if t["account_id"] == a and t["kind"] == "spend") >= 10]
    full = _full_months(_stretch(busy or list(spans.values()), data["range"]["from"], data["range"]["to"]))
    window = set(full)

    spend = [t for t in txns if t["kind"] == "spend"]
    by_month: dict[str, int] = defaultdict(int)
    for t in spend:
        by_month[t["date"][:7]] += -t["amount_cents"]
    all_months = _months_between(data["range"]["from"], data["range"]["to"]) if txns else []
    months = [{"month": m, "cents": by_month.get(m, 0), "full": m in window} for m in all_months][-12:]

    in_window = [t for t in spend if t["date"][:7] in window] if window else spend
    by_category: dict[str, int] = defaultdict(int)
    by_merchant: dict[str, dict] = {}
    for t in in_window:
        by_category[t["category"]] += -t["amount_cents"]
        m = by_merchant.setdefault(t["merchant_key"], {"name": t["merchant"], "cents": 0, "count": 0})
        m["cents"] += -t["amount_cents"]
        m["count"] += 1
    categories = sorted(({"name": c, "group": CATEGORY_GROUPS.get(c, "Everyday"), "cents": v}
                         for c, v in by_category.items() if v > 0), key=lambda c: -c["cents"])
    merchants = sorted((m for m in by_merchant.values() if m["cents"] > 0), key=lambda m: -m["cents"])[:10]

    has_bank = any(a.kind == "bank" for a in accounts)
    income_month: dict[str, int] = defaultdict(int)
    for t in txns:
        if t["kind"] == "income" and kinds.get(t["account_id"]) == "bank":
            income_month[t["date"][:7]] += t["amount_cents"]
    paid_out = sum(-t["amount_cents"] for t in txns if t["category"] == "Card Payment" and t["amount_cents"] < 0
                   and kinds.get(t["account_id"]) == "bank")
    paid_in = sum(t["amount_cents"] for t in txns if t["category"] == "Card Payment" and t["amount_cents"] > 0
                  and kinds.get(t["account_id"]) == "credit")
    unseen_cards = paid_out - paid_in if paid_out - paid_in > max(10000, paid_out // 4) else 0

    by_key = {s["key"]: s for s in streams}
    waste = data["waste"]
    flags = []
    for d in waste["double_charges"][:5]:
        flags.append({"kind": "double", "text": f"{d['name']}: ${d['amount_cents'] / 100:,.2f} charged {times(d['times'])} on "
                      f"{_day(d['date'])} ({', '.join(names.get(a, a) for a in d['accounts'])}). Worth checking it was not a mistake."})
    risen = set()
    for key in waste["price_increases"]:
        s = by_key.get(key)
        c = s and s["price_change"]
        if not s or c["to_cents"] - c["from_cents"] < SMALLEST_RISE * c["from_cents"]:
            continue
        if (s["merchant_key"], c["from_cents"], c["to_cents"]) in risen:
            continue    # the same rise on a second account: said once
        risen.add((s["merchant_key"], c["from_cents"], c["to_cents"]))
        flags.append({"kind": "price", "text": f"{s['name']} went up from ${c['from_cents'] / 100:,.2f} to "
                      f"${c['to_cents'] / 100:,.2f} on {_day(c['date'])}."})
    seen_twice = set()
    for key in waste["two_accounts"]:
        s = by_key.get(key)
        if not s or s["merchant_key"] in seen_twice:
            continue
        twins = [other for other in live if other["merchant_key"] == s["merchant_key"] and other["accounts"] != s["accounts"]]
        if s["group"] not in ("Bills", "Subscriptions"):
            # A payee the program cannot name: two accounts only matter when both are charged the same amount.
            twins = [other for other in twins if abs(other["typical_cents"] - s["typical_cents"]) * 100 <= s["typical_cents"]]
        if not twins:
            continue
        seen_twice.add(s["merchant_key"])
        where = sorted({names.get(a, a) for other in [s, *twins] for a in other["accounts"]})
        flags.append({"kind": "twice", "text": f"{s['name'].split(' · ')[0]} is charging more than one account ({', '.join(where)})."})
    # One service under two spellings, as two banks print it: the same amount on two accounts, one name inside the other.
    subs_live = [s for s in live if s["group"] == "Subscriptions" or s["unnamed"]]
    for i, a in enumerate(subs_live):
        for b in subs_live[i + 1:]:
            short, long = sorted((a["name"].lower(), b["name"].lower()), key=len)
            if (a["merchant_key"] != b["merchant_key"] and a["accounts"] != b["accounts"] and a["typical_cents"] == b["typical_cents"]
                    and long.startswith(short) and a["merchant_key"] not in seen_twice and b["merchant_key"] not in seen_twice):
                seen_twice.update((a["merchant_key"], b["merchant_key"]))
                where = sorted({names.get(x, x) for s in (a, b) for x in s["accounts"]})
                flags.append({"kind": "twice", "text": f"{a['name']} and {b['name']} look like one service charging two accounts: "
                              f"{money(a['typical_cents'])} on each ({', '.join(where)})."})
    for o in waste["overlap"]:
        label = {"Streaming & Media": "streaming and media services", "AI Tools": "AI tools"}.get(o["category"], o["category"])
        flags.append({"kind": "overlap", "text": f"{o['count']} {label} at once: ${o['per_month_cents'] / 100:,.2f} a month "
                      f"({', '.join(o['names'])})."})

    warnings = []
    covered = (date.fromisoformat(data["range"]["to"]) - date.fromisoformat(data["range"]["from"])).days + 1 if txns else 0
    if txns and covered < 75:
        warnings.append((f"The history your banks gave covers only {covered} days. A monthly charge needs about three months to show "
                         "as recurring, so this list is probably short. It fills in as you keep syncing.") if synced else
                        (f"These files cover only {covered} days. A monthly charge needs about three months to show as recurring, "
                         "so this list is probably short. A longer export (12 months if the bank allows it) finds more."))
    elif txns and covered < 380:
        warnings.append(("Yearly subscriptions only show as recurring once there is more than a year of history here." if synced else
                         "Yearly subscriptions only show as recurring when the files go back more than a year.")
                        + (" Charges seen once or twice are listed separately." if possible else ""))
    if len(set(spans.values())) > 1 and len(spans) > 1:
        starts = sorted(s[0] for s in spans.values())
        if (date.fromisoformat(starts[-1]) - date.fromisoformat(starts[0])).days > 45:
            warnings.append(("Your accounts do not go back to the same date, so earlier months are missing some of them: " if synced else
                             "The files do not cover the same dates, so earlier months are missing some accounts: ")
                            + "; ".join(f"{names[a]} {_day(s[0])} to {_day(s[1])}" for a, s in spans.items()) + ".")
    if unseen_cards and synced:
        warnings.append(f"Your bank account paid ${unseen_cards / 100:,.2f} to credit cards that are not connected here, or in "
                        "months a card's history does not cover. What was bought with those cards then is not counted here.")
    elif unseen_cards:
        warnings.append(f"Your bank account paid ${unseen_cards / 100:,.2f} to credit cards that are not in these files, or in "
                        "months a card's file does not cover. What was bought with those cards then is not counted here. "
                        "Add the missing card files to see it.")
    if not has_bank and txns:
        warnings.append("No bank account is connected here, so money coming in is not shown." if synced else
                        "There is no bank account file here, so money coming in is not shown.")

    counted = {a.id: {"spent": 0, "came_in": 0, "moved": 0, "out_rows": 0, "rows": 0} for a in accounts}
    for t in txns:
        c = counted[t["account_id"]]
        c["rows"] += 1
        c["out_rows"] += t["amount_cents"] < 0
        if t["kind"] == "spend":
            c["spent"] += -t["amount_cents"]
        elif t["kind"] == "income":
            c["came_in"] += t["amount_cents"]
        else:
            c["moved"] += abs(t["amount_cents"])
    for a in accounts:
        warnings += a.warnings
        if counted[a.id]["spent"] < 0:
            fix = ""
            if not all(f.sign_certain for f in a.files):
                fix = (f" Run it again with --spending-{'negative' if a.amount_sign == -1 else 'positive'} "
                       f"\"{a.files[0].name}\" and see which reading makes sense.")
            warnings.append(f"{a.name} comes out with spending below zero ({money(counted[a.id]['spent'])}): more refunds than "
                            "purchases" + (" in this history." if synced else
                                           f". Most often that means its amounts were read the wrong way round.{fix}"))
    for m in matched:
        acct = next((a for a in accounts if a.id == m["account"]), None)
        if acct:
            acct.matched.append(f"\"{m['name']}\", {m['count']} payment{'s' * (m['count'] != 1)}, {money(m['cents'])}: the same "
                                f"amounts arrive on {names.get(m['card'], m['card'])} within days, so they are counted as "
                                "payments to that card, not as spending.")
    for a in accounts:
        c = counted[a.id]
        if a.kind == "bank" and c["rows"] >= 10 and c["out_rows"] in (0, c["rows"]):
            way = "positive" if c["out_rows"] == 0 else "negative"
            a.notes.append(f"Every amount in this {'account' if synced else 'file'} is {way}, so it does not show which rows are money "
                           "going out. That is normal for a savings account that only receives deposits. For an account you spend "
                           "from, its numbers here are wrong.")

    return {
        **({"synced": True} if synced else {}),
        "made": today.isoformat(),
        "range": data["range"],
        "transactions": len(txns),
        "accounts": [{"id": a.id, "name": a.name, "kind": a.kind, "files": [f.name for f in a.files],
                      "rows": counted[a.id]["rows"], "span": spans.get(a.id),
                      "spent_cents": counted[a.id]["spent"], "came_in_cents": counted[a.id]["came_in"],
                      "moved_cents": counted[a.id]["moved"],
                      "why": a.files[0].why, "weak": any(f.weak for f in a.files) and not a.files[0].sure,
                      "notes": a.notes, "matched": a.matched} for a in accounts],
        "left_out": [{"file": s.name, "reason": s.left_out} for s in sources if s.left_out],
        "notes": notes,
        "names": names,
        "subscriptions": subscriptions,
        "bills": bills,
        "other_regular": other_regular,
        "possible": possible,
        "stopped": sorted((s for s in streams if s["stopped"]), key=lambda s: s["last_date"], reverse=True),
        "flags": flags,
        "fees": waste["fees"],
        "fees_total_cents": waste["fees_total_cents"],
        "months": months,
        "full_months": full,
        "average_cents": round(sum(by_month.get(m, 0) for m in full) / len(full)) if full else None,
        "categories": categories,
        "merchants": merchants,
        "income_average_cents": (round(sum(income_month.get(m, 0) for m in full) / len(full)) if full and has_bank else None),
        "warnings": warnings,
    }


def pair_card_payments(conn, kinds: dict[str, str]) -> list[dict]:
    """A payment to a card from a bank this program has no name for looks like spending in the bank account's file.
    When the card's own file shows the same amount arriving within a few days, it is that card's payment.
    Marks those rows as card payments and returns what it matched, for the account's notes."""
    rows = [dict(zip(("id", "account_id", "date", "amount_cents", "description", "merchant", "merchant_key", "category", "kind"), r))
            for r in conn.execute("SELECT id, account_id, date, amount_cents, description, merchant, merchant_key, category, kind "
                                  "FROM transactions ORDER BY date, id")]
    bank_out = [r for r in rows if kinds.get(r["account_id"]) == "bank" and r["amount_cents"] < 0]
    known = [r for r in bank_out if r["category"] == "Card Payment"]
    unknown = [r for r in bank_out if r["kind"] == "spend" and r["category"] == "Other" and not PERSON.match(r["merchant"])]
    received = [r for r in rows if kinds.get(r["account_id"]) == "credit" and r["amount_cents"] > 0 and r["category"] == "Card Payment"]
    used: set[int] = set()

    def partner(pool: list[dict], payment: dict) -> dict | None:
        day = date.fromisoformat(payment["date"])
        near = [(abs((date.fromisoformat(r["date"]) - day).days), r["id"], r) for r in pool
                if r["id"] not in used and r["amount_cents"] == -payment["amount_cents"]]
        near = [n for n in near if n[0] <= PAYMENT_DAYS]
        if not near:
            return None
        used.add(min(near)[1])
        return min(near)[2]

    unpaired = [r for r in received if not partner(known, r)]    # a payment the program knew by name takes its own partner first
    pairs: dict[str, list[tuple[dict, str]]] = defaultdict(list)
    for payment in unpaired:
        row = partner(unknown, payment)
        if row:
            pairs[row["merchant_key"]].append((row, payment["account_id"]))
    found = []
    for key, hits in pairs.items():
        if len(hits) == 1 and not PAYMENT_WORDS.search(hits[0][0]["description"]):
            continue    # one match by amount alone could be chance
        chosen = {row["id"]: row for row, _ in hits}
        if len(hits) >= 2:
            # the same payee paid this card twice: its other payments are card payments too, in months the card's file does not cover
            chosen.update({r["id"]: r for r in unknown if r["merchant_key"] == key})
        conn.executemany("UPDATE transactions SET merchant = 'Card payment', merchant_key = 'card-payment', "
                         "category = 'Card Payment', kind = 'transfer' WHERE id = ?", [(i,) for i in chosen])
        found.append({"name": hits[0][0]["merchant"], "account": hits[0][0]["account_id"], "card": hits[0][1],
                      "count": len(chosen), "cents": -sum(r["amount_cents"] for r in chosen.values())})
    conn.commit()
    return found


def times(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


def _day(iso: str) -> str:
    d = date.fromisoformat(iso[:10])
    return f"{d:%b} {d.day}, {d.year}"


RULES_SHAPE = 'It has to look like this: {"rules": [{"match": "WORDS FROM THE BANK LINE", "name": "Rent", "category": "Rent"}]}'


def read_rules(path: Path) -> tuple[list[dict], list[str]]:
    """The person's rules file, checked before use: the rules that can work, and a note for each one that cannot.

    The dashboard skips a rule it cannot use without a word. Here nobody is watching a dashboard, so it is said."""
    try:
        loaded = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:    # not JSON, or not text
        raise ValueError(f'--rules "{path.name}": could not be read as JSON ({exc}). {RULES_SHAPE}') from None
    rows = loaded.get("rules") if isinstance(loaded, dict) else loaded
    if not isinstance(rows, list):
        raise ValueError(f'--rules "{path.name}": there is no list of rules in it. {RULES_SHAPE}')
    spelled = {c.lower(): c for c in CATEGORY_GROUPS}
    good, notes, listed = [], [], False
    for n, r in enumerate(rows, 1):
        match = r.get("match") if isinstance(r, dict) else None
        if not isinstance(match, str) or not match.strip():
            notes.append(f'Rules file, rule {n}: it has no "match" (words from the bank\'s description), so it was skipped.')
            continue
        category = r.get("category")
        known = spelled.get(category.strip().lower()) if isinstance(category, str) else None
        if not known:
            said = f'"{category}" is not a category this program knows' if category else 'it has no "category"'
            notes.append(f'Rules file, rule {n} ("{match}"): {said}, so it was skipped.'
                         + ("" if listed else " The categories: " + ", ".join(CATEGORY_GROUPS) + "."))
            listed = True
            continue
        rule = {"match": match, "category": known}
        if isinstance(r.get("name"), str) and r["name"].strip():
            rule["name"] = r["name"].strip()
        if r.get("account"):
            notes.append(f'Rules file, rule {n} ("{match}"): it names an account. This look gives the accounts its own names, '
                         "so the rule was used for every file.")
        good.append({"n": n, **rule})
    return good, notes


def rules_at_work(conn, good: list[dict], rules_file: Path) -> tuple[set[str], list[str]]:
    """Which payees the person's rules named, and a note for each rule that changed nothing."""
    loaded = load_user_rules(rules_file)
    if len(loaded) != len(good):
        return set(), []
    first, any_match, ruled = Counter(), Counter(), set()
    for row in conn.execute("SELECT description, merchant_hint, merchant_key FROM transactions"):
        text, hint = (row["description"] or "").upper(), (row["merchant_hint"] or "").upper()
        matching = [i for i, r in enumerate(loaded) if r.regex.search(text) or (hint and r.regex.search(hint))]
        any_match.update(matching)
        if matching:
            first[matching[0]] += 1     # the first rule that matches is the one used
            ruled.add(row["merchant_key"])
    notes = []
    for i, rule in enumerate(good):
        if not any_match[i]:
            notes.append(f'Rules file, rule {rule["n"]} ("{rule["match"]}"): no transaction in these files matches it, '
                         "so it changed nothing. It is tried against the bank's description, as a pattern.")
        elif not first[i]:
            notes.append(f'Rules file, rule {rule["n"]} ("{rule["match"]}"): it changed nothing, because an earlier rule '
                         "in the file already covers every transaction it matches.")
    return ruled, notes


def _copy_name(n: int, stem: str) -> str:
    """What a file is copied under while it is read: its number, then as much of its own name as any folder can hold.
    The number is what the copy is known by afterwards."""
    return f"{n:03d}-{stem.encode('utf-8', 'ignore')[:120].decode('utf-8', 'ignore')}.csv"


def run(inputs: list[str], *, card: list[str] = (), bank: list[str] = (), invest: list[str] = (),
        spending_positive: list[str] = (), spending_negative: list[str] = (), separate: bool = False,
        rules: str | Path | None = None, today: date | None = None, work_dir: str | Path | None = None) -> dict:
    """Read the files and return the summary. Raises ValueError when there is nothing to look at.
    work_dir: where the copies made while working go, and are removed from. The system's temporary folder when not given."""
    today = today or date.today()
    in_options = [n for chosen in (card, bank, invest, spending_positive, spending_negative) for n in chosen]
    files, notes = gather(list(inputs) + [n for n in in_options if Path(n).expanduser().is_file()])
    sources = [read_source(f) for f in files]
    known = {s.name for s in sources}
    for option, chosen in (("--card", card), ("--bank", bank), ("--invest", invest),
                           ("--spending-positive", spending_positive), ("--spending-negative", spending_negative)):
        for name in chosen:
            if Path(name).name not in known:
                raise ValueError(f"{option} \"{name}\" does not match any of the files given.")
    if rules and not Path(rules).expanduser().is_file():
        raise ValueError(f"--rules \"{rules}\": there is no such file.")
    own_rules, rule_notes = read_rules(Path(rules).expanduser()) if rules else ([], [])
    forced = {Path(n).name: kind for kind, chosen in (("credit", card), ("bank", bank), ("brokerage", invest)) for n in chosen}
    for s in sources:
        if s.left_out:
            continue
        if s.name in forced:
            s.kind, s.sure, s.weak, s.why = forced[s.name], True, False, "you said so"
        elif s.kind == "brokerage" and s.fmt != "fidelity":
            s.left_out = ("looks like an investment account, which this look does not read. "
                          f"If it is a bank account, add --bank \"{s.name}\".")
    accounts = plan(sources, separate=separate)
    settle_signs(accounts, {Path(n).name for n in spending_positive}, {Path(n).name for n in spending_negative})
    if not accounts:
        reasons = [f"{s.name} {s.left_out}" for s in sources if s.left_out] + notes
        raise ValueError("There was nothing to read." + ("\n  - " + "\n  - ".join(reasons) if reasons else
                         " Give it one or more CSV files exported from your bank or card."))

    if work_dir:
        Path(work_dir).mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="money-look-", dir=work_dir))
    try:
        inbox = work / "inbox"
        for acct in accounts:
            folder = inbox / acct.id
            folder.mkdir(parents=True)
            for n, f in enumerate(acct.files):
                shutil.copyfile(f.path, folder / _copy_name(n, f.path.stem))
        listed = [{"id": a.id, "name": a.name, "institution": a.institution, "type": a.kind, "folder": a.id,
                   **({"amount_sign": a.amount_sign} if a.amount_sign else {})} for a in accounts]
        (work / "accounts.json").write_text(json.dumps({"accounts": listed}), encoding="utf-8")
        # The checked rules, written again in plain ASCII so the shared reader takes them the same on every system.
        (work / "rules.json").write_text(json.dumps({"rules": [{k: v for k, v in r.items() if k != "n"} for r in own_rules]}),
                                         encoding="utf-8")
        with closing(db.connect(work / "look.db")) as conn:
            results = importer.import_inbox(conn, inbox, work / "accounts.json", work / "rules.json")
            ruled, unused = rules_at_work(conn, own_rules, work / "rules.json")
            matched = pair_card_payments(conn, {a.id: a.kind for a in accounts})
            data = report.build(conn)
        notes += rule_notes + unused
        copied_from = {a.id: list(a.files) for a in accounts}
        failed = set()
        for r in results:
            if r["status"] == "error":
                folder, copied = r["file"].split("/", 1)
                src = copied_from[folder][int(copied.split("-", 1)[0])]    # the number each copy's name starts with
                src.left_out = f"could not be read: {r['error']}"
                failed.add(id(src))
        for acct in accounts:
            acct.files = [f for f in acct.files if id(f) not in failed]
        accounts = [a for a in accounts if a.files]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if not data["transactions"]:
        raise ValueError("The files were read, but there are no transactions in them.")
    return summarize(data, accounts, sources, notes, today, matched, ruled)


def from_synced(database: str | Path, accounts: list[dict], *, today: date | None = None,
                work_dir: str | Path | None = None) -> dict:
    """The same summary for accounts filled by bank sync. Raises ValueError when there is nothing to look at.

    database: the database the sync fills. It is only read: the look works on a copy, because it marks card
    payments it finds as it goes. accounts: [{"id", "name", "type", "institution"}], the ones being read."""
    if work_dir:
        Path(work_dir).mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="money-look-", dir=work_dir))
    try:
        with closing(db.connect(database)) as kept, closing(db.connect(work / "look.db")) as conn:
            kept.backup(conn)
            stored = {row["id"] for row in conn.execute("SELECT id FROM accounts")}
            listed = [Account(id=a["id"], name=a["name"], kind=a["type"], institution=a.get("institution", ""),
                              files=[Source(path=Path(a["id"]), name=a["name"], kind=a["type"], sure=True, why="you said so")])
                      for a in accounts if a["id"] in stored]
            matched = pair_card_payments(conn, {a.id: a.kind for a in listed})
            data = report.build(conn)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if not data["transactions"]:
        raise ValueError("Your banks have not sent any transactions yet.")
    known = {a.id for a in listed}
    if any(t["account_id"] not in known for t in data["transactions"]):
        raise ValueError("The saved history holds an account this page no longer lists.")
    return summarize(data, listed, [], [], today or date.today(), matched, synced=True)


# ---------------------------------------------------------------- plain text

def money(cents: int) -> str:
    return ("-" if cents < 0 else "") + f"${abs(cents) / 100:,.2f}"


def _whole(cents: int) -> str:
    return ("-" if cents < 0 else "") + f"${abs(cents) / 100:,.0f}"


def _month(month: str) -> str:
    return f"{date(int(month[:4]), int(month[5:7]), 1):%b %Y}"


def stream_line(s: dict, names: dict[str, str], made: str, synced: bool = False) -> str:
    amount = ("" if s.get("fixed", not s["variable"]) else "about ") + money(s["typical_cents"])
    where = ", ".join(names.get(a, a) for a in s["accounts"])
    line = f"- {s['name']}: {amount} {s['cadence'].lower()} = {money(s['per_year_cents'])} a year. On {where}. Last charged {_day(s['last_date'])}"
    if s.get("next_date"):
        if s["next_date"] >= made:
            line += f", next about {_day(s['next_date'])}"
        elif s["next_date"] > s.get("data_end", made):
            # not late: the files (or the history sync has brought in) stop before it
            line += f", due again about {_day(s['next_date'])}, after " + ("this history ends" if synced else "these files end")
        else:
            line += f", was due again about {_day(s['next_date'])} and is not in " + ("this history" if synced else "these files")
    return line + "."


def findings_lines(look: dict, names: dict[str, str] | None = None) -> list[str]:
    """What the look found, as lines of plain text: what is worth a second look, the regular charges, and spending.

    render() puts the files and accounts in front of these lines. names says what to call each account, for a
    reader who should not see the look's own names for them (finlib/ai_summary.py)."""
    names = look["names"] if names is None else names
    synced = bool(look.get("synced"))    # filled by bank sync: the lines speak of the history, not of files
    these = "this history" if synced else "these files"
    out: list[str] = []

    def charges(rows: list[dict]) -> None:
        for s in rows:
            out.append(stream_line(s, names, look["made"], synced))
            c = s["cancel"]
            if c.get("known"):
                out.append(f"  How to {'lower it' if c['type'] == 'bill' else 'cancel'}: {c['how']}" + (f" {c['url']}" if c.get("url") else ""))

    def section(title: str, rows: list[dict], note: str = "") -> None:
        if not rows:
            return
        month = sum(s["per_month_cents"] for s in rows)
        out.extend(["", f"== {title}: {len(rows)}, {money(month)} a month, {money(month * 12)} a year =="])
        if note:
            out.append(note)

    subs = look["subscriptions"]
    regular = subs + look["other_regular"] + look["bills"]
    if not regular:
        out += ["", "REGULAR CHARGES FOUND: none. See the warnings above for why that can happen."]

    if look["flags"] or look["fees"]:
        out += ["", "== WORTH A SECOND LOOK =="]
        out += [f"- {f['text']}" for f in look["flags"]]
        if look["fees"]:
            parts = ", ".join(f"{f['name']} {money(f['total_cents'])} ({times(f['count'])})" for f in look["fees"][:6])
            out.append(f"- Fees and interest in {these}: {money(look['fees_total_cents'])}. {parts}.")

    unnamed = [s for s in subs if s["unnamed"]]
    section("SUBSCRIPTIONS", subs)
    charges([s for s in subs if not s["unnamed"]])
    if unnamed:
        which = f"{len(unnamed)} of the {len(subs)}" if len(unnamed) < len(subs) else "all of them" if len(subs) > 1 else "this one"
        each, one = ("it", "It") if len(unnamed) == 1 else ("each", "One")
        out.append(f"NOT KNOWN BY NAME ({which}): counted because {each} takes the same amount on a schedule, {_whole(LIKELY_MOST)} "
                   f"or less at a time, which is how a subscription looks. {one} may be something else.")
        charges(unnamed)
    if any(not s["cancel"].get("known") for s in subs):
        out.append("Where no cancel steps are shown: sign in on the company's website and look under Account, then Billing or Subscription.")
    section("OTHER REGULAR PAYMENTS", look["other_regular"],
            f"Regular, but not counted as subscriptions: a person you pay, a move at the bank, an amount that changes, or more than "
            f"{_whole(LIKELY_MOST)} at a time to a payee this program does not know. Often rent, a loan or a bill. One may still be a subscription.")
    charges(look["other_regular"])
    section("BILLS", look["bills"], "What this program knows as rent, utilities, phone, insurance or a loan. Some can be lowered. "
            "A bill it could not name is under other regular payments.")
    charges(look["bills"])
    if regular:
        month = sum(s["per_month_cents"] for s in regular)
        out += ["", f"ALL REGULAR CHARGES TOGETHER (subscriptions, other regular payments and bills): {len(regular)}, "
                f"{money(month)} a month, {money(month * 12)} a year."]
    if look["possible"]:
        out += ["", f"== SEEN ONCE OR TWICE: {len(look['possible'])} ==",
                "Subscription-type charges with too little history to be sure. A yearly one comes back around the same date."]
        out += [f"- {s['name']}: {money(s['typical_cents'])} on {_day(s['last_date'])}. On {', '.join(names.get(a, a) for a in s['accounts'])}."
                for s in look["possible"]]
    if look["stopped"]:
        out += ["", f"== STOPPED: {len(look['stopped'])} ==",
                "No charge lately on these accounts. If you still use one, it is being billed somewhere "
                + ("these accounts do not show." if synced else "these files don't show.")]
        out += [f"- {s['name']}: was {money(s['typical_cents'])} {s['cadence'].lower()}, last charged {_day(s['last_date'])}."
                for s in look["stopped"]]

    out += ["", "== SPENDING ==", "Card payments, transfers between your own accounts and investing are left out."]
    if look["average_cents"] is not None:
        n = len(look["full_months"])
        out.append(f"Average: {money(look['average_cents'])} a month over the {n} full month{'s' * (n != 1)} in {these} "
                   f"({_month(look['full_months'][0])} to {_month(look['full_months'][-1])}).")
    else:
        out.append("No month is covered from start to finish, so there is no monthly average.")
    if look["income_average_cents"] is not None:
        out.append(f"Money in (bank accounts, same months): {money(look['income_average_cents'])} a month.")
    out.append("By month: " + ", ".join(f"{_month(m['month'])} {_whole(m['cents'])}" + ("" if m["full"] else " (part)")
                                        for m in look["months"]) + ".")
    scope = "per month, same months" if look["full_months"] else "all of it"
    divide = len(look["full_months"]) or 1
    if look["categories"]:
        out.append(f"Where it goes ({scope}): " + ", ".join(f"{c['name']} {_whole(round(c['cents'] / divide))}"
                                                            for c in look["categories"][:10]) + ".")
    if look["merchants"]:
        out.append(f"Biggest payees ({scope}): " + ", ".join(f"{m['name']} {_whole(round(m['cents'] / divide))}"
                                                             for m in look["merchants"][:8]) + ".")
    return out


def render(look: dict) -> str:
    names = look["names"]
    r = look["range"]
    files = sum(len(a["files"]) for a in look["accounts"])
    out = [f"QUICK LOOK, made {_day(look['made'])}",
           f"Read {files} file{'s' * (files != 1)} as {len(look['accounts'])} account{'s' * (len(look['accounts']) != 1)}: "
           f"{look['transactions']:,} transactions, {_day(r['from'])} to {_day(r['to'])}.", ""]
    out.append("== ACCOUNTS ==")
    for a in look["accounts"]:
        span = f", {_day(a['span'][0])} to {_day(a['span'][1])}" if a["span"] else ""
        files_text = ", ".join(a["files"]) if len(a["files"]) <= 3 else f"{len(a['files'])} files, {a['files'][0]} and others"
        out.append(f"- {a['name']}: {KIND_WORDS[a['kind']]}, {a['rows']:,} transactions{span}. From {files_text}.")
        out.append(f"  Counted as spending {money(a['spent_cents'])}, as money in {money(a['came_in_cents'])}, "
                   f"as payments, transfers or investing {money(a['moved_cents'])}.")
        if a["weak"]:
            other = "card" if a["kind"] == "bank" else "bank"
            out.append(f"  GUESS: read as a {KIND_WORDS[a['kind']]} because {a['why']}. If it is a "
                       f"{KIND_WORDS['credit' if other == 'card' else 'bank']}, add --{other} \"{a['files'][0]}\".")
        out += [f"  GUESS: {note}" for note in a["notes"]]
        out += [f"  MATCHED: {note}" for note in a["matched"]]
    for item in look["left_out"]:
        out.append(f"- LEFT OUT: {item['file']} {item['reason']}")
    out += [f"- NOTE: {note}" for note in look["notes"]]
    out += [f"WARNING: {w}" for w in look["warnings"]]

    out += findings_lines(look, names)

    out += ["", "== WHAT THIS LOOK CANNOT SEE ==",
            "- Balances, due dates and card interest rates are not read, even where a file has them, so there is no "
            "\"available to spend\" figure, no bill calendar and no overdraft warning. The full dashboard on a computer has those.",
            "- Accounts whose files were not given.",
            "- Nothing was cancelled, paid or changed. This only reads."]
    return "\n".join(out) + "\n"
