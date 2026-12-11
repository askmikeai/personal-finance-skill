"""The quick look as one page that opens on a phone.

Everything is in the one file: no scripts, no fonts or images fetched from anywhere, so it also opens from a
chat attachment or a file preview. Every figure is written out beside its bar, so nothing depends on hovering.
"""
from __future__ import annotations

from datetime import date
from html import escape

from .look import KIND_WORDS, LIKELY_MOST, _day, _month, money, times

CSS = """
.viz-root{color-scheme:light;--page:#f9f9f7;--surface-1:#fcfcfb;--text-primary:#0b0b0b;--text-secondary:#52514e;
--grid:#e1e0d9;--border:rgba(11,11,11,.10);--wash:rgba(11,11,11,.04);--series-1:#2a78d6;--series-1-soft:#84b9f3;--link:#1c5cab}
@media (prefers-color-scheme:dark){.viz-root{color-scheme:dark;--page:#0d0d0d;--surface-1:#1a1a19;--text-primary:#f0efec;
--text-secondary:#c3c2b7;--grid:#2c2c2a;--border:rgba(255,255,255,.10);--wash:rgba(255,255,255,.05);--series-1:#3987e5;
--series-1-soft:#1757ac;--link:#6da7ec}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;text-size-adjust:100%}
html,body{margin:0}
body{background:#f9f9f7}
@media (prefers-color-scheme:dark){body{background:#0d0d0d}}
.viz-root{font:16px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--text-primary);background:var(--page);
max-width:680px;margin:0 auto;padding:20px 16px 40px;padding-left:max(16px,env(safe-area-inset-left));
padding-right:max(16px,env(safe-area-inset-right));min-height:100vh}
h1{font-size:24px;line-height:1.2;margin:0 0 4px;font-weight:650;letter-spacing:-.01em}
h2{font-size:19px;line-height:1.25;margin:0 0 2px;font-weight:650}
p{margin:0}
a{color:var(--link)}
.muted{color:var(--text-secondary)}
.small{font-size:14px}
.demo{display:inline-block;margin:10px 0 0;padding:4px 10px;border-radius:999px;background:var(--wash);
border:1px solid var(--border);font-size:14px;font-weight:600}
.card{background:var(--surface-1);border:1px solid var(--border);border-radius:14px;padding:16px;margin-top:14px}
.hero .label{font-size:15px;color:var(--text-secondary)}
.hero .figure{font-size:52px;line-height:1.05;font-weight:650;letter-spacing:-.02em;margin:2px 0 4px}
.hero .figure span{font-size:20px;font-weight:500;letter-spacing:0;color:var(--text-secondary)}
.tiles{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:10px}
.tile{background:var(--surface-1);border:1px solid var(--border);border-radius:14px;padding:12px 14px}
.tile .label{font-size:14px;color:var(--text-secondary)}
.tile .value{font-size:24px;font-weight:650;line-height:1.2;margin-top:2px}
.tile .note{font-size:13px;color:var(--text-secondary)}
.tile:last-child:nth-child(odd){grid-column:span 2}
.note-list{margin:8px 0 0;padding-left:20px}
.note-list li{margin:6px 0}
.rows{list-style:none;margin:0;padding:0}
.rows>li{padding:12px 0;border-top:1px solid var(--grid)}
.rows>li:first-child{border-top:0;padding-top:4px}
.rows>li:last-child{padding-bottom:2px}
.rows+p{margin-top:12px}
.line{display:flex;justify-content:space-between;align-items:baseline;gap:12px}
.name{font-weight:600;overflow-wrap:anywhere}
.amount{font-weight:600;white-space:nowrap;font-variant-numeric:tabular-nums}
.sub{display:flex;justify-content:space-between;gap:12px;font-size:14px;color:var(--text-secondary)}
.sub span+span{white-space:nowrap;font-variant-numeric:tabular-nums}
details{margin-top:6px}
summary{cursor:pointer;color:var(--link);font-size:15px;padding:6px 0;min-height:32px}
details p{font-size:15px;margin:2px 0 6px}
.open{display:inline-block;margin:4px 0 2px;padding:9px 14px;border-radius:10px;border:1px solid var(--border);
background:var(--wash);font-weight:600;text-decoration:none}
.section-total{font-size:15px;color:var(--text-secondary);margin:0 0 6px}
.bars{list-style:none;margin:8px 0 0;padding:0}
.bars li{padding:7px 0}
.bars .line{font-size:15px}
.bars .name{font-weight:500}
.track{margin-top:5px;height:10px;border-left:1px solid var(--grid)}
.bar{display:block;height:10px;min-width:2px;background:var(--series-1);border-radius:0 4px 4px 0}
.bar.part{background:var(--series-1-soft)}
h3{font-size:16px;margin:18px 0 0;font-weight:650}
.key{font-size:13px;color:var(--text-secondary);margin-top:8px}
.key i{display:inline-block;width:14px;height:8px;border-radius:0 3px 3px 0;background:var(--series-1-soft);margin-right:6px}
footer{margin-top:18px;font-size:13px;color:var(--text-secondary)}
footer p{margin-top:6px}
:focus-visible{outline:2px solid var(--series-1);outline-offset:2px}
"""


def _whole(cents: int) -> str:
    return ("-" if cents < 0 else "") + f"${abs(cents) / 100:,.0f}"


def _near(iso: str, made: str) -> str:
    """'Dec 17' for a date within about ten months of the day the page was made, else 'Dec 17, 2027'."""
    d = date.fromisoformat(iso[:10])
    close = abs((d - date.fromisoformat(made)).days) < 300
    return f"{d:%b} {d.day}" + ("" if close else f", {d.year}")


def _stream(s: dict, names: dict[str, str], made: str) -> str:
    amount = ("" if s.get("fixed", not s["variable"]) else "about ") + money(s["typical_cents"])
    where = ", ".join(names.get(a, a) for a in s["accounts"])
    # Files that end before the next charge was due cannot show whether it came: give the last one instead.
    upcoming = s.get("next_date") and s["next_date"] >= made
    when = f"Next about {_near(s['next_date'], made)}" if upcoming else f"Last charged {_near(s['last_date'], made)}"
    cancel = s["cancel"]
    how = ""
    if cancel.get("known"):
        label = "How to lower it" if cancel["type"] == "bill" else "How to cancel"
        link = (f'<a class="open" href="{escape(cancel["url"], quote=True)}" target="_blank" rel="noopener noreferrer">'
                "Open the page</a>") if cancel.get("url") else ""
        how = f"<details><summary>{label}</summary><p>{escape(cancel['how'])}</p>{link}</details>"
    return (f'<li><div class="line"><span class="name">{escape(s["name"])}</span>'
            f'<span class="amount">{escape(amount)} {escape(s["cadence"].lower())}</span></div>'
            f'<div class="sub"><span>{escape(where)}</span><span>{money(s["per_year_cents"])} a year</span></div>'
            f'<div class="sub"><span>{escape(when)}</span></div>'
            f"{how}</li>")


def _section(title: str, rows: list[dict], names: dict[str, str], made: str, note: str = "", after: str = "") -> str:
    if not rows:
        return ""
    month = sum(s["per_month_cents"] for s in rows)
    return (f'<section class="card"><h2>{escape(title)}</h2>'
            f'<p class="section-total">{len(rows)} · {money(month)} a month · {money(month * 12)} a year</p>'
            + (f'<p class="muted small">{escape(note)}</p>' if note else "")
            + f'<ul class="rows">{"".join(_stream(s, names, made) for s in rows)}</ul>'
            + (f'<p class="muted small">{escape(after)}</p>' if after else "") + "</section>")


def _bars(items: list[tuple[str, int, bool]], unit: str, inline: bool = True) -> str:
    """Horizontal bars from one baseline: a name, its figure, and the bar. Each item is (name, cents, part month).

    inline=False writes each width as data-w, for a page that may not carry styles in its markup and sets them itself."""
    top = max((cents for _, cents, _ in items), default=0)
    out = []
    for name, cents, part in items:
        width = max(0.0, cents / top * 100) if top > 0 else 0.0
        title = f"{name}: {_whole(cents)}{unit}"
        out.append(f'<li title="{escape(title, quote=True)}"><div class="line"><span class="name">{escape(name)}</span>'
                   f'<span class="amount">{_whole(cents)}</span></div>'
                   f'<div class="track"><span class="bar{" part" if part else ""}" '
                   + (f'style="width:{width:.1f}%"' if inline else f'data-w="{width:.1f}"') + "></span></div></li>")
    return f'<ul class="bars">{"".join(out)}</ul>'


SAY_KIND = "(in a chat, say which it is)"
SAY_SIGN = "(in a chat, say so)"


def body(look: dict, demo: bool = False, *, inline: bool = True, say_kind: str = SAY_KIND, say_sign: str = SAY_SIGN,
         reword=None, head: bool = True) -> str:
    """Everything inside the page. The phone page shows this inside its own page, so it can say how to read a file
    another way (say_kind, say_sign), change words meant for a command line (reword), set bar widths itself, and
    put its own heading above (head=False)."""
    names = look["names"]
    r = look["range"]
    synced = bool(look.get("synced"))    # filled by bank sync: the page speaks of accounts and history, not of files
    files = sum(len(a["files"]) for a in look["accounts"])
    these = "this history" if synced else "these files"
    subs, bills, other = look["subscriptions"], look["bills"], look["other_regular"]
    sub_month = sum(s["per_month_cents"] for s in subs)
    bill_month = sum(s["per_month_cents"] for s in bills)
    n_months = len(look["full_months"])

    top = ('<header><h1>A quick look at your money</h1>'
            f'<p class="muted">{files} {"account" if synced else "file"}{"s" * (files != 1)}, {look["transactions"]:,} transactions, '
            f'{escape(_day(r["from"]))} to {escape(_day(r["to"]))}. Made {escape(_day(look["made"]))}.</p>'
            + ('<p class="demo">Demo: made-up files, not anyone\'s accounts</p>' if demo else "") + "</header>")

    made = look["made"]
    other_month = sum(s["per_month_cents"] for s in other)
    one = len(other) == 1
    payments = "1 regular payment" if one else f"{len(other)} regular payments"
    guessed = [s for s in subs if s["unnamed"]]
    if subs:
        count = "1 subscription" if len(subs) == 1 else f"{len(subs)} subscriptions"
        text = f"{count}: {money(sub_month)} a month, {money(sub_month * 12)} a year."
        if guessed and len(subs) == 1:
            text += " This program does not know it by name. It is counted because it takes the same amount on a schedule."
        elif guessed and len(guessed) == len(subs):
            text += " This program does not know them by name. They are counted because each takes the same amount on a schedule."
        elif guessed:
            text += (f" {len(guessed)} of them {'is' if len(guessed) == 1 else 'are'} counted for taking the same amount on a schedule, "
                     f"not because this program knows the name{'s' * (len(guessed) != 1)}.")
        if other:
            text += (f" Also found: {payments.replace(' regular', ' other regular')}, {_whole(other_month)} a month, "
                     f"that {'does' if one else 'do'} not look like {'a subscription' if one else 'subscriptions'}.")
        hero = ('<section class="card hero"><p class="label">Subscriptions found</p>'
                f'<p class="figure">{_whole(sub_month)} <span>a month</span></p>'
                f'<p class="muted">{escape(text)}</p></section>')
    elif other:
        # No subscription, but payments on a schedule all the same: lead with those, not with "None".
        hero = ('<section class="card hero"><p class="label">Regular payments found</p>'
                f'<p class="figure">{_whole(other_month)} <span>a month</span></p>'
                f'<p class="muted">{payments}: {money(other_month)} a month, {money(other_month * 12)} a year. '
                + ("It does not look like a subscription" if one else "None of them looks like a subscription")
                + ": the list below says why.</p></section>")
    else:
        hero = ('<section class="card hero"><p class="label">Subscriptions found</p><p class="figure">None</p>'
                f'<p class="muted">Nothing in {these} repeats like a subscription. The notes below say why that can happen.</p></section>')
    tiles = []
    if bills:
        tiles.append(("Bills", _whole(bill_month), f"a month · {len(bills)} found"))
    if look["average_cents"] is not None:
        tiles.append(("All spending", _whole(look["average_cents"]), f"a month · average of {n_months} month{'s' * (n_months != 1)}"))
    if look["income_average_cents"] is not None:
        tiles.append(("Money in", _whole(look["income_average_cents"]), "a month · bank accounts, same months"))
    if look["fees_total_cents"]:
        tiles.append(("Fees and interest", _whole(look["fees_total_cents"]), f"in {these}"))
    tile_html = ('<div class="tiles">' + "".join(
        f'<div class="tile"><p class="label">{escape(a)}</p><p class="value">{escape(b)}</p><p class="note">{escape(c)}</p></div>'
        for a, b, c in tiles) + "</div>") if tiles else ""

    cautions = list(look["warnings"])
    for a in look["accounts"]:
        if a["weak"]:
            cautions.append(f"{a['files'][0]} was read as a {KIND_WORDS[a['kind']]} because {a['why']}. "
                            "If that is wrong, its numbers here are wrong too: it has to be read again as the other kind "
                            f"{say_kind}.")
        cautions += [f"{a['files'][0]}: {note.split(' If that is backwards')[0]}"
                     + (f" If that is backwards, its numbers here are wrong: it has to be read again the other way {say_sign}."
                        if " If that is backwards" in note else "") for note in a["notes"]]
    cautions += [f"{item['file']} was left out: it {item['reason']}" for item in look["left_out"]]
    cautions += look["notes"]
    if reword:
        cautions = [reword(c) for c in cautions]
    caution_html = ('<section class="card"><h2>Before you trust these numbers</h2><ul class="note-list">'
                    + "".join(f"<li>{escape(c)}</li>" for c in cautions) + "</ul></section>") if cautions else ""

    sections = ""
    if subs:
        named = [s for s in subs if not s["unnamed"]]
        sections = ('<section class="card"><h2>Subscriptions</h2>'
                    f'<p class="section-total">{len(subs)} · {money(sub_month)} a month · {money(sub_month * 12)} a year</p>')
        if named:
            sections += f'<ul class="rows">{"".join(_stream(s, names, made) for s in named)}</ul>'
        if guessed:
            each, one_of = ("it", "It") if len(guessed) == 1 else ("each", "One")
            sections += (f'<h3>Not known by name</h3><p class="muted small">Counted because {each} takes the same amount on a schedule, '
                         f'{_whole(LIKELY_MOST)} or less at a time, which is how a subscription looks. {one_of} may be something else.</p>'
                         f'<ul class="rows">{"".join(_stream(s, names, made) for s in guessed)}</ul>')
        if any(not s["cancel"].get("known") for s in subs):
            sections += ('<p class="muted small">Where no cancel steps are shown: sign in on the company\'s website and look under '
                         "Account, then Billing or Subscription.</p>")
        sections += "</section>"

    second = [f"<li>{escape(f['text'])}</li>" for f in look["flags"]]
    if look["fees"]:
        parts = ", ".join(f"{f['name']} {money(f['total_cents'])} ({times(f['count'])})" for f in look["fees"][:6])
        second.append(f"<li>Fees and interest in {these}: {money(look['fees_total_cents'])}. {escape(parts)}.</li>")
    # What may need doing comes before the long lists.
    flagged = (f'<section class="card"><h2>Worth a second look</h2><ul class="note-list">{"".join(second)}</ul></section>'
               if second else "")

    sections += _section("Other regular payments", other, names, made,
                         "Regular, but not counted as subscriptions: a person you pay, a move at the bank, an amount that changes, "
                         f"or more than {_whole(LIKELY_MOST)} at a time to a payee this program does not know. Often rent, a loan or a bill. "
                         "One may still be a subscription.")
    sections += _section("Bills", bills, names, made, "What this program knows as rent, utilities, phone, insurance or a loan. "
                         "Some can be lowered. A bill it could not name is under other regular payments.")
    if look["possible"]:
        rows = "".join(f'<li><div class="line"><span class="name">{escape(s["name"])}</span><span class="amount">{money(s["typical_cents"])}</span></div>'
                       f'<div class="sub"><span>{escape(", ".join(names.get(a, a) for a in s["accounts"]))} · {escape(_near(s["last_date"], made))}</span></div></li>'
                       for s in look["possible"])
        sections += ('<section class="card"><h2>Seen once or twice</h2><p class="muted small">Subscription-type charges with too little '
                     f'history to be sure. A yearly one comes back around the same date.</p><ul class="rows">{rows}</ul></section>')
    if look["stopped"]:
        rows = "".join(f'<li><div class="line"><span class="name">{escape(s["name"])}</span><span class="amount">{money(s["typical_cents"])} {escape(s["cadence"].lower())}</span></div>'
                       f'<div class="sub"><span>Last charged {escape(_near(s["last_date"], made))}</span></div></li>'
                       for s in look["stopped"])
        sections += ('<section class="card"><h2>Stopped</h2><p class="muted small">No charge lately on these accounts. If you still use one, '
                     f'it is being billed somewhere {"these accounts do" if synced else "these files do"} not show.</p>'
                     f'<ul class="rows">{rows}</ul></section>')

    spending = ['<section class="card"><h2>Spending</h2>'
                '<p class="muted small">Card payments, transfers between your own accounts and investing are left out.</p>']
    month_rows = [(_month(m["month"]), m["cents"], not m["full"]) for m in look["months"]]
    spending.append("<h3>By month</h3>" + _bars(month_rows, "", inline))
    if any(part for _, _, part in month_rows):
        spending.append('<p class="key"><i></i>A month the ' + ("history only partly covers" if synced else "files only partly cover") + "</p>")
    divide = n_months or 1
    scope = (f"A month, on average ({_month(look['full_months'][0])} to {_month(look['full_months'][-1])})." if n_months
             else f"Everything in {these}.")
    if look["categories"]:
        keep = 9 if len(look["categories"]) == 9 else 8    # one leftover category keeps its name
        shown = look["categories"][:keep]
        rest = sum(c["cents"] for c in look["categories"][keep:])
        items = [(c["name"], round(c["cents"] / divide), False) for c in shown]
        if rest > 0:
            items.append(("Everything else", round(rest / divide), False))
        spending.append(f'<h3>Where it goes</h3><p class="muted small">{escape(scope)}</p>' + _bars(items, " a month" if n_months else "", inline))
    if look["merchants"]:
        items = [(m["name"], round(m["cents"] / divide), False) for m in look["merchants"][:8]]
        spending.append(f'<h3>Biggest payees</h3><p class="muted small">{escape(scope)}</p>' + _bars(items, " a month" if n_months else "", inline))
    spending.append("</section>")

    accounts = "".join(
        f'<li><div class="line"><span class="name">{escape(a["name"])}</span><span class="amount">{a["rows"]:,} transactions</span></div>'
        f'<div class="sub"><span>{escape(KIND_WORDS[a["kind"]])}'
        + (" · from your bank" if synced else f' · from {escape(a["files"][0])}' + (f' and {len(a["files"]) - 1} more' if len(a["files"]) > 1 else ""))
        + "</span></div>"
        f'<div class="sub"><span>Counted as spending {money(a["spent_cents"])}, money in {money(a["came_in_cents"])}, '
        f'payments, transfers or investing {money(a["moved_cents"])}</span></div>'
        + "".join(f'<div class="sub"><span>Matched as card payments: {escape(note)}</span></div>' for note in a["matched"]) + "</li>"
        for a in look["accounts"])
    if synced:
        unseen = ("<li>Due dates and card interest rates are not read. So there is no \"available to spend\" figure, no bill "
                  "calendar and no overdraft warning here. The full dashboard on a computer has those.</li>"
                  "<li>Accounts that are not connected, and anything older than the history your banks gave.</li>")
    else:
        unseen = ("<li>Balances, due dates and card interest rates are not read, even where a file has them. So there is no "
                  "\"available to spend\" figure, no bill calendar and no overdraft warning here. The full dashboard on a computer has those.</li>"
                  "<li>Accounts whose files were not given.</li>")
    footer = (f'<section class="card"><h2>What was read</h2><p class="muted small">Each {"account" if synced else "file"}, and what it was taken to be.</p>'
              f'<ul class="rows">{accounts}</ul></section>'
              f'<section class="card"><h2>What this look cannot see</h2><ul class="note-list">{unseen}</ul></section>'
              "<footer><p>Nothing was cancelled, paid or changed. This page only reads"
              + ("." if synced else " the files it was given.") + "</p>"
              "<p>This is bookkeeping, not financial advice. Decisions about your money are yours.</p>"
              "<p>Made with personal-finance-skill.</p></footer>")

    return (top if head else "") + hero + tile_html + caution_html + flagged + sections + "".join(spending) + footer


def render(look: dict, demo: bool = False) -> str:
    """The look as one whole page, with its styles inside it."""
    return ("<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1, viewport-fit=cover\">\n"
            "<meta name=\"color-scheme\" content=\"light dark\">\n<title>A quick look at your money</title>\n"
            f"<style>{CSS}</style>\n</head>\n<body>\n<div class=\"viz-root\">\n{body(look, demo)}\n</div>\n</body>\n</html>\n")
