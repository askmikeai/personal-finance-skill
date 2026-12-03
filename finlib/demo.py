"""Fake year of transactions, written as each bank's real CSV layout, so the whole pipeline
(parsers -> categorizer -> recurring detection -> dashboard) can be tried without real data."""
from __future__ import annotations

import csv
import json
import os
import random
import shutil
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

START, END = date(2025, 12, 1), date(2026, 11, 30)

# The made-up accounts the demo files belong to: one inbox folder each. The demo brings its own list, so it
# works whether or not you have set up config/accounts.json yet.
ACCOUNTS = [
    {"folder": "Wells Fargo bank", "id": "wf-checking", "name": "Wells Fargo Checking 1234", "institution": "Wells Fargo", "type": "bank"},
    {"folder": "Wells Fargo card", "id": "wf-card", "name": "Wells Fargo Card 2345", "institution": "Wells Fargo", "type": "credit"},
    {"folder": "Capital One card 1", "id": "capone-1", "name": "Capital One Card 4821", "institution": "Capital One", "type": "credit"},
    {"folder": "Capital One card 2", "id": "capone-2", "name": "Capital One Card 7710", "institution": "Capital One", "type": "credit"},
    {"folder": "Bank of America card", "id": "bofa-card", "name": "Bank of America Card 1234", "institution": "Bank of America", "type": "credit"},
    {"folder": "PNC card", "id": "pnc-card", "name": "PNC Card 5678", "institution": "PNC", "type": "credit"},
    {"folder": "Apple Card", "id": "apple-card", "name": "Apple Card", "institution": "Apple", "type": "credit"},
    {"folder": "Fidelity", "id": "fidelity", "name": "Fidelity Brokerage", "institution": "Fidelity", "type": "brokerage"},
]


def _months():
    y, m = START.year, START.month
    while date(y, m, 1) <= END:
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def _day(y, m, d):
    while True:
        try:
            return date(y, m, d)
        except ValueError:
            d -= 1


def build_events(seed: int = 7) -> list[tuple]:
    """(folder, date, description, amount_cents, extra) with negative = money out."""
    rnd = random.Random(seed)
    ev: list[tuple] = []

    def add(folder, d, desc, cents, **extra):
        if START <= d <= END:
            ev.append((folder, d, desc, cents, extra))

    for i, (y, m) in enumerate(_months()):
        # Wells Fargo bank: pay, rent, electricity, water, a transfer to the brokerage
        add("Wells Fargo bank", _day(y, m, 1), "GUSTO PAYROLL 1234 ACME STUDIO INC", 340000)
        add("Wells Fargo bank", _day(y, m, 15), "GUSTO PAYROLL 1234 ACME STUDIO INC", 340000)
        add("Wells Fargo bank", _day(y, m, 1), f"ZELLE TO JORDAN LEE ON {m:02d}/01 REF # PP0{rnd.randint(10**6, 10**7)}", -215000)
        add("Wells Fargo bank", _day(y, m, 12), "DUKE ENERGY PAYMENT 0045 WEB PMTS", -rnd.randint(8500, 16500))
        add("Wells Fargo bank", _day(y, m, 20), "CITY WATER DEPT BILL PAY", -rnd.randint(11000, 19000))
        add("Wells Fargo bank", _day(y, m, 3), "ONLINE TRANSFER TO FIDELITY BROKERAGE REF #IB0", -30000)
        if i % 4 == 2:
            add("Wells Fargo bank", _day(y, m, 28), "MONTHLY SERVICE FEE", -1000)

        # Capital One card 1: streaming, gym, interest
        add("Capital One card 1", _day(y, m, 8), "NETFLIX.COM", -(1549 if i < 7 else 1799))
        add("Capital One card 1", _day(y, m, 14), "SPOTIFY USA", -1199)
        add("Capital One card 1", _day(y, m, 19), "HULU 877-8244858", -1899)
        if i == 5:
            add("Capital One card 1", _day(y, m, 19), "HULU 877-8244858", -1899)   # a double charge
        add("Capital One card 1", _day(y, m, 17), "PLANET FIT CLUB FEES", -2499)
        add("Capital One card 1", _day(y, m, 26), "INTEREST CHARGE:PURCHASES", -rnd.randint(3800, 6200))
        if i == 3:
            add("Capital One card 1", _day(y, m, 27), "PAST DUE FEE LATE FEE", -4000)
        if i == 2:
            add("Capital One card 1", _day(y, m, 9), "ADOBE *CREATIVE CLOUD", -26388)

        # Capital One card 2: memberships, more streaming, rides
        add("Capital One card 2", _day(y, m, 4), "Amazon Prime*1A2B3C Amzn.com/bill WA", -1499)
        add("Capital One card 2", _day(y, m, 11), "DISNEY PLUS", -1599)
        add("Capital One card 2", _day(y, m, 23), "MAX.COM", -1699)
        if i >= 10:
            add("Capital One card 2", _day(y, m, 15), "SPOTIFY USA", -1199)   # same service, second card
        if i == 4:
            add("Capital One card 2", _day(y, m, 2), "ANNUAL MEMBERSHIP FEE", -9500)

        # Bank of America card: insurance, internet, phone
        add("Bank of America card", _day(y, m, 6), "GEICO *AUTO 800-841-3000 DC", -14200)
        add("Bank of America card", _day(y, m, 9), "COMCAST XFINITY 800-266-2278 PA", -7999 if i < 9 else -8999)
        add("Bank of America card", _day(y, m, 24), "VERIZON WIRELESS PAYMENTS", -8500)

        # PNC card: AI tools
        add("PNC card", _day(y, m, 2), "ANTHROPIC SAN FRANCISCO CA", -10000)
        add("PNC card", _day(y, m, 5), "OPENAI *CHATGPT SUBSCR", -2000)
        add("PNC card", _day(y, m, 13), "MIDJOURNEY INC", -1000)

        # Wells Fargo card: small subscriptions
        add("Wells Fargo card", _day(y, m, 10), "PURCHASE AUTHORIZED ON 01/10 DROPBOX*ABC123 DROPBOX.COM CA", -1199)
        add("Wells Fargo card", _day(y, m, 18), "PURCHASE AUTHORIZED ON 01/18 GOOGLE *Google One G.CO/HELPPAY# CA", -299)
        add("Wells Fargo card", _day(y, m, 21), "PURCHASE AUTHORIZED ON 01/21 NYTIMES*NYTDIGITAL 800-698-4637 NY", -400)

        # Apple Card: Apple subscriptions billed separately, Perplexity
        add("Apple Card", _day(y, m, 5), "APPLE.COM/BILL ONE APPLE PARK WAY CUPERTINO", -299, merchant="Apple Services", category="Other", type="Purchase")
        add("Apple Card", _day(y, m, 22), "APPLE.COM/BILL ONE APPLE PARK WAY CUPERTINO", -1099, merchant="Apple Services", category="Other", type="Purchase")
        add("Apple Card", _day(y, m, 9), "APPLE.COM/BILL ONE APPLE PARK WAY CUPERTINO", -499, merchant="Apple Services", category="Other", type="Purchase")
        add("Apple Card", _day(y, m, 16), "PERPLEXITY.AI SAN FRANCISCO CA", -2000, merchant="Perplexity", category="Other", type="Purchase")

        # Fidelity
        add("Fidelity", _day(y, m, 4), "ELECTRONIC FUNDS TRANSFER RECEIVED (Cash)", 30000)
        add("Fidelity", _day(y, m, 6), "YOU BOUGHT VANGUARD TOTAL STOCK MARKET ETF (VTI) (Cash)", -30000)
        if m in (3, 6, 9, 12):
            add("Fidelity", _day(y, m, 28), "DIVIDEND RECEIVED VANGUARD TOTAL STOCK MARKET ETF (VTI) (Cash)", rnd.randint(900, 1600))

        # everyday spending spread over the cards
        last = _day(y, m, 31).day
        everyday = [
            ("Apple Card", "WHOLE FOODS MARKET #10234 BROOKLYN NY", "Whole Foods", "Grocery", 4, (4000, 16000)),
            ("Bank of America card", "TRADER JOE S #558 BROOKLYN NY", None, None, 3, (2500, 9000)),
            ("Capital One card 1", "TST* LUCKY NOODLE BAR BROOKLYN NY", None, "Dining", 5, (1400, 6500)),
            ("Capital One card 2", "UBER *TRIP HELP.UBER.COM CA", None, "Other Travel", 4, (1100, 3800)),
            ("Capital One card 2", "UBER *EATS PENDING", None, "Dining", 3, (1800, 4500)),
            ("Bank of America card", "SHELL OIL 57444812345 BROOKLYN NY", None, None, 3, (3500, 6000)),
            ("Capital One card 1", "AMZN Mktp US*2K3J45 Amzn.com/bill WA", None, "Merchandise", 4, (1200, 12000)),
            ("Wells Fargo card", "PURCHASE AUTHORIZED ON 01/02 STARBUCKS STORE 12345 BROOKLYN NY", None, None, 6, (450, 900)),
            ("PNC card", "TARGET 00012345 BROOKLYN NY", None, None, 2, (1500, 9000)),
            ("Apple Card", "LUCKY NOODLE BAR BROOKLYN NY", "Lucky Noodle Bar", "Restaurants", 2, (2000, 5000)),
        ]
        for folder, desc, merchant, cat, n, (lo, hi) in everyday:
            for _ in range(n + rnd.randint(-1, 2)):
                d = _day(y, m, rnd.randint(1, last))
                extra = {"merchant": merchant or desc.title(), "category": cat or "Other", "type": "Purchase"} if folder == "Apple Card" else {"category": cat} if cat else {}
                add(folder, d, desc, -rnd.randint(lo, hi), **extra)

    # card payments: last month's card spending, paid from Wells Fargo
    pay_desc = {"Capital One card 1": "CAPITAL ONE MOBILE PMT", "Capital One card 2": "CAPITAL ONE MOBILE PMT",
                "Bank of America card": "BANK OF AMERICA ONLINE PMT", "PNC card": "PNC CARD PAYMENT ONLINE",
                "Wells Fargo card": "WF CREDIT CARD AUTO PAY", "Apple Card": "APPLECARD GSBANK PAYMENT"}
    owed: dict[tuple, int] = defaultdict(int)
    for folder, d, _desc, cents, _x in ev:
        if folder in pay_desc and cents < 0:
            owed[(folder, d.year, d.month)] += -cents
    for (folder, y, m), cents in owed.items():
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        paid = round(cents * (0.85 if folder == "Capital One card 1" else 1.0))
        d = _day(ny, nm, 7)
        add("Wells Fargo bank", d, pay_desc[folder] + " 251107", -paid)
        if folder == "Apple Card":
            add(folder, d, "ACH DEPOSIT INTERNET TRANSFER FROM ACCOUNT ENDING IN 1234", paid, merchant="Payment", category="Payment", type="Payment")
        else:
            add(folder, d, {"Capital One card 1": "CAPITAL ONE AUTOPAY PYMT", "Capital One card 2": "CAPITAL ONE AUTOPAY PYMT",
                            "Bank of America card": "PAYMENT - THANK YOU", "PNC card": "ONLINE PAYMENT THANK YOU",
                            "Wells Fargo card": "AUTOMATIC PAYMENT - THANK YOU"}[folder], paid,
                category="Payment/Credit")
    return sorted(ev, key=lambda e: (e[1], e[0]))


def _money(cents: int) -> str:
    return f"{cents / 100:.2f}"


def write_csvs(inbox: Path, events: list[tuple]) -> None:
    by_folder: dict[str, list] = defaultdict(list)
    for e in events:
        by_folder[e[0]].append(e)
    os.makedirs(inbox, exist_ok=True)

    def writer(path: Path):
        os.makedirs(path.parent, exist_ok=True)
        f = path.open("w", newline="")
        return f, csv.writer(f)

    # Wells Fargo (bank and card): no header
    for folder in ("Wells Fargo bank", "Wells Fargo card"):
        f, w = writer(inbox / folder / "Checking1.csv" if folder.endswith("bank") else inbox / folder / "CreditCard1.csv")
        for _, d, desc, cents, _x in reversed(by_folder[folder]):
            w.writerow([d.strftime("%m/%d/%Y"), _money(cents), "*", "", desc])
        f.close()

    # Capital One: Debit / Credit columns, card number
    for folder, last4 in (("Capital One card 1", "4821"), ("Capital One card 2", "7710")):
        f, w = writer(inbox / folder / "2026-12-01_transaction_download.csv")
        w.writerow(["Transaction Date", "Posted Date", "Card No.", "Description", "Category", "Debit", "Credit"])
        for _, d, desc, cents, x in reversed(by_folder[folder]):
            w.writerow([d.isoformat(), (d + timedelta(days=1)).isoformat(), last4, desc, x.get("category", "Other Services"),
                        _money(-cents) if cents < 0 else "", _money(cents) if cents > 0 else ""])
        f.close()

    # Bank of America card
    f, w = writer(inbox / "Bank of America card" / "November2026_1234.csv")
    w.writerow(["Posted Date", "Reference Number", "Payee", "Address", "Amount"])
    for n, (_, d, desc, cents, _x) in enumerate(reversed(by_folder["Bank of America card"])):
        w.writerow([d.strftime("%m/%d/%Y"), f"2446{n:012d}", desc, "", _money(cents)])
    f.close()

    # PNC: older layout with a summary first row
    f, w = writer(inbox / "PNC card" / "AccountActivityExport.csv")
    w.writerow(["XXXXXXXXXXXX5678", START.strftime("%Y/%m/%d"), END.strftime("%Y/%m/%d"), "0.00", "0.00"])
    for n, (_, d, desc, cents, _x) in enumerate(by_folder["PNC card"]):
        w.writerow([d.strftime("%Y/%m/%d"), _money(abs(cents)), desc, "", f"{n:09d}", "DEBIT" if cents < 0 else "CREDIT"])
    f.close()

    # Apple Card: one file per monthly statement, purchases positive
    per_month: dict[tuple, list] = defaultdict(list)
    for e in by_folder["Apple Card"]:
        per_month[(e[1].year, e[1].month)].append(e)
    for (y, m), rows in per_month.items():
        f, w = writer(inbox / "Apple Card" / f"Apple Card Transactions - {date(y, m, 1):%B %Y}.csv")
        w.writerow(["Transaction Date", "Clearing Date", "Description", "Merchant", "Category", "Type", "Amount (USD)", "Purchased By"])
        for _, d, desc, cents, x in reversed(rows):
            w.writerow([d.strftime("%m/%d/%Y"), (d + timedelta(days=1)).strftime("%m/%d/%Y"), desc, x.get("merchant", desc.title()),
                        x.get("category", "Other"), x.get("type", "Purchase"), _money(-cents), "Demo User"])
        f.close()

    # Fidelity: blank lines, header, rows, then the disclaimer
    f, w = writer(inbox / "Fidelity" / "Accounts_History.csv")
    w.writerow([])
    w.writerow([])
    w.writerow(["Run Date", "Action", "Symbol", "Description", "Type", "Quantity", "Price ($)", "Commission ($)",
                "Fees ($)", "Accrued Interest ($)", "Amount ($)", "Cash Balance ($)", "Settlement Date"])
    for _, d, desc, cents, _x in reversed(by_folder["Fidelity"]):
        w.writerow([d.strftime("%m/%d/%Y"), desc, "VTI" if "VTI" in desc else "", "No Description", "Cash", "", "", "", "", "",
                    _money(cents), "", ""])
    w.writerow([])
    w.writerow(["The data and information in this spreadsheet is provided to you solely for your use and is not for distribution."])
    f.close()


def make_demo(root: Path) -> Path:
    """Write demo/inbox/*.csv, demo/accounts.json and demo/rules.json. Returns the demo folder."""
    demo = root / "demo"
    if (demo / "inbox").exists():
        shutil.rmtree(demo / "inbox")
    write_csvs(demo / "inbox", build_events())
    (demo / "accounts.json").write_text(json.dumps({"accounts": ACCOUNTS}, indent=2) + "\n")
    (demo / "rules.json").write_text(json.dumps({"rules": [
        {"match": "ZELLE TO JORDAN LEE", "name": "Rent (landlord)", "category": "Rent"},
        {"match": "CITY WATER DEPT", "name": "Water (city)", "category": "Utilities"},
    ]}, indent=2) + "\n")
    return demo
