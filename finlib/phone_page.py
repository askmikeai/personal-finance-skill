"""The screens of the phone page, as pieces of HTML.

The page itself (phone/index.html) is a frame with one empty box. Every screen is made here and put in that box, so
the wording lives in one place and is tested like the rest of the program. Anything a file or a bank can put on a
screen goes through escape() first, and the page's own rules forbid scripts and styles written into the markup.

A button or a form says what it does with data-cmd. phone/app.js sends that name to Phone.handle (phone.py).
"""
from __future__ import annotations

import re
from html import escape

from . import cancel_guide, look_page
from .look import KIND_WORDS

REREAD = "Change how a file was read"
SAY_KIND = f"(use “{REREAD}”, below)"
SAY_SIGN = f"(use “{REREAD}”, below)"

# The look explains itself in the words of a command line. On the phone the same choices are a form on the screen.
_REWORD = (
    (re.compile(r'Try --spending-(?:positive|negative) "([^"]+)", or leave the option out\.'),
     rf'Read "\1" the other way under “{REREAD}”, below, or set it back to “As guessed”.'),
    (re.compile(r'Run it again with --spending-(?:positive|negative) "([^"]+)" and see which reading makes sense\.'),
     rf'Read "\1" the other way under “{REREAD}”, below, and see which reading makes sense.'),
    (re.compile(r'If it is a bank account, add --bank "[^"]+"\.'),
     rf"If it is a bank account, say so under “{REREAD}”, below."),
    (re.compile(r'If that is backwards, add --spending-(?:positive|negative) "[^"]+"\.'),
     rf"If that is backwards, read it the other way under “{REREAD}”, below."),
    (re.compile(r'--rules "([^"]+)": '), r'The rules file "\1": '),
    (re.compile(r'--(?:card|bank|invest|spending-positive|spending-negative) ("[^"]+" does not match any of the files) given\.'),
     r"\1 that were read."),
)


def reword(text: str) -> str:
    for pattern, phone_words in _REWORD:
        text = pattern.sub(phone_words, text)
    return text


def links(info: dict) -> list[str]:
    """Every outside address a screen can link to: where the code lives, and the cancel pages of known services.

    The page is given this list once, when it starts, and shows no screen holding a link to anywhere else
    (phone/screen.mjs). None of it comes from a file."""
    return sorted({info["repo"], *cancel_guide.addresses()})


def _button(label: str, cmd: str, *, quiet: bool = False, busy: str = "") -> str:
    return (f'<button type="button" class="btn{" quiet" if quiet else ""}" data-cmd="{escape(cmd, quote=True)}"'
            + (f' data-busy="{escape(busy, quote=True)}"' if busy else "") + f">{escape(label)}</button>")


def _short(repo: str) -> str:
    return re.sub(r"^https?://", "", repo).rstrip("/")


NOT_ENFORCED = ("This browser is not applying this page's safety rules. You can still look at files, and the page "
                "still sends them nowhere, but the browser is not enforcing that here.")
NOT_CHECKED = "The page could not check its safety rules in this browser. Reload the page to check again."


def home(info: dict, notice: str = "") -> str:
    said = f'<p class="notice" role="status">{escape(notice)}</p>' if notice else ""
    protected = info.get("protected")
    unsafe = "" if protected is True else f'<p class="notice">{escape(NOT_ENFORCED if protected is False else NOT_CHECKED)}</p>'
    return (
        '<header><h1>Money Check</h1>'
        '<p class="muted">Find the subscriptions, bills and fees in your bank files. Free, and it runs on this phone.</p>'
        + ('<p class="demo">Test version</p>' if info.get("test") else "") + "</header>" + unsafe + said +
        '<section class="card"><h2>See it with made-up data</h2>'
        '<p class="muted">A made-up year of bank and card files, so you can see what it finds first.</p>'
        + _button("Try the demo", "demo", busy="Reading the made-up files…") + "</section>"
        '<section class="card"><h2>Look at my own files</h2>'
        '<p class="muted">Pick the CSV files you downloaded from your bank or card. They are read on this phone. '
        "Nothing is sent anywhere, and nothing is saved.</p>"
        '<form data-cmd="look" data-busy="Reading your files…">'
        '<label class="field"><span>Your files</span>'
        '<input type="file" name="files" multiple accept=".csv,text/csv,text/comma-separated-values,.json,application/json"></label>'
        '<button type="submit" class="btn">Look at these files</button></form>'
        "<details><summary>Where do I get a CSV file?</summary>"
        "<p>Sign in to your bank or card, on its website or in its app. Open the account's transactions or activity "
        "and look for Download or Export. Choose CSV. Three months or more works best, and one file per account.</p></details>"
        "<details><summary>Naming payees yourself</summary>"
        "<p>You can pick one rules file (.json) together with your CSV files. It tells the program what a payee is, "
        'for example that "ACME PROPERTY" is your rent. The computer version has an example, config.example/rules.json.</p></details>'
        "</section>"
        '<section class="card"><h2>Connect my banks</h2>'
        '<p class="muted">Automatic bank sync is not on the phone yet. It works on a computer today, with SimpleFIN '
        "($1.50 a month, paid to SimpleFIN).</p>"
        + _button("Continue on your computer", "computer", quiet=True) + "</section>"
        '<p class="foot">' + _link_button("About this page and your data", "about") + "</p>")


def _link_button(label: str, cmd: str) -> str:
    return f'<button type="button" class="linklike" data-cmd="{escape(cmd, quote=True)}">{escape(label)}</button>'


def _choice(name: str, options: list[tuple[str, str]], chosen: str) -> str:
    return (f'<select name="{escape(name, quote=True)}">'
            + "".join(f'<option value="{escape(value, quote=True)}"{" selected" if value == chosen else ""}>{escape(label)}</option>'
                      for value, label in options) + "</select>")


def reread_form(files: list[dict], choices: dict, guessed: dict[str, str] | None = None) -> str:
    """One row per file: what kind of account it is and which way its amounts point. files: [{"name": ...}]."""
    if not files:
        return ""
    guessed = guessed or {}
    rows = []
    for n, f in enumerate(files):
        was = guessed.get(f["name"])
        as_guessed = "As guessed" + (f" ({KIND_WORDS[was]})" if was in KIND_WORDS else "")
        rows.append(
            f'<fieldset><legend>{escape(f["name"])}</legend>'
            '<label class="field"><span>Kind of account</span>'
            + _choice(f"kind:{n}", [("", as_guessed), ("bank", "Bank account"), ("credit", "Credit card"),
                                    ("brokerage", "Investment account")], choices.get("kind", {}).get(f["name"], ""))
            + '</label><label class="field"><span>Which amounts are spending</span>'
            + _choice(f"sign:{n}", [("", "As guessed"), ("positive", "The positive amounts"), ("negative", "The negative amounts")],
                      choices.get("sign", {}).get(f["name"], ""))
            + "</label></fieldset>")
    return (f'<section class="card" id="reread"><h2>{REREAD}</h2>'
            '<p class="muted small">If a file was taken for the wrong kind of account, or its amounts point the wrong way, '
            "set it here and look again.</p>"
            '<form data-cmd="look_again" data-busy="Reading your files again…">' + "".join(rows)
            + '<label class="check"><input type="checkbox" name="separate"' + (" checked" if choices.get("separate") else "")
            + "> <span>Keep every file as its own account</span></label>"
            '<button type="submit" class="btn">Look again</button></form></section>')


def look_result(found: dict, demo: bool, files: list[dict], choices: dict) -> str:
    guessed = {name: a["kind"] for a in found["accounts"] for name in a["files"]}
    inner = look_page.body(found, demo, inline=False, say_kind=SAY_KIND, say_sign=SAY_SIGN, reword=reword)
    if demo:
        after = ('<section class="card"><h2>Now your own</h2>'
                 '<p class="muted">Those were made-up files. The same look works on yours.</p>'
                 + _button("Look at my own files", "home") + "</section>")
    else:
        after = (reread_form(files, choices, guessed)
                 + '<section class="card"><h2>Done looking?</h2>'
                 '<p class="muted">Your files are only in this page\'s memory. They are gone when you close it, or now if you want.</p>'
                 + _button("Forget these files", "forget", quiet=True) + "</section>")
    return '<p class="topbar">' + _button("Back", "home", quiet=True) + "</p>" + inner + after


def problem(title: str, lines: list[str], files: list[dict] | None = None, choices: dict | None = None) -> str:
    """A screen for something the person can fix. lines: a sentence, then any points under it."""
    first, rest = (lines[0], lines[1:]) if lines else ("", [])
    return ('<p class="topbar">' + _button("Back", "home", quiet=True) + "</p>"
            f"<header><h1>{escape(title)}</h1></header>"
            f'<section class="card"><p>{escape(reword(first))}</p>'
            + ('<ul class="note-list">' + "".join(f"<li>{escape(reword(r))}</li>" for r in rest) + "</ul>" if rest else "")
            + "</section>" + reread_form(files or [], choices or {}))


def on_computer(info: dict) -> str:
    repo = info["repo"]
    return ('<p class="topbar">' + _button("Back", "home", quiet=True) + "</p>"
            "<header><h1>Continue on your computer</h1>"
            '<p class="muted">The phone page is new. These parts work on a computer today.</p></header>'
            '<section class="card"><h2>What the computer version adds</h2><ul class="note-list">'
            "<li>Bank sync with SimpleFIN, so there are no files to download.</li>"
            "<li>Balances, what is about to come out, and what is safe to spend.</li>"
            "<li>A daily check, with reminders.</li>"
            "<li>With an AI agent: help cancelling a subscription or following up with a company.</li></ul></section>"
            '<section class="card"><h2>How to get it</h2>'
            "<p>On your computer, open this address and follow “Start here”:</p>"
            f'<p class="address"><a href="{escape(repo, quote=True)}" target="_blank" rel="noopener noreferrer">{escape(_short(repo))}</a></p>'
            f'<button type="button" class="btn" data-share="{escape(repo, quote=True)}" data-share-title="Money Check on a computer">'
            "Send this address to my computer</button>"
            '<p class="muted small">It is free, and the code is public. It needs Python 3.10 or newer, and nothing else to install.</p></section>')


def _seconds(ms: int) -> str:
    return f"{ms / 1000:.1f} seconds"


def about(info: dict, *, ready_ms: int | None = None, look_ms: int | None = None) -> str:
    """`ready_ms` and `look_ms` are what the page measured on this visit: how long it took to start, and the last look."""
    protected, storage = info.get("protected"), info.get("storage")
    speed = []
    if ready_ms:
        speed.append(f"This time the page was ready {_seconds(ready_ms)} after it was opened.")
    if look_ms:
        speed.append(f"The last look took {_seconds(look_ms)}.")
    if protected is True:
        safety = ("This browser is applying the page's safety rules. With them on, the browser refuses any request this page "
                  "makes to anywhere but this site, where the page's own files are. A link you tap opens outside the page, "
                  "as on any site.")
    elif protected is False:
        safety = ("This browser is not applying the page's safety rules. Looking at files still works: the page's own code "
                  "sends nothing, but the browser is not enforcing that here. Bank sync will stay switched off in this browser.")
    else:
        safety = ("The page could not check whether this browser is applying its safety rules. Reload the page to check "
                  "again. Bank sync stays switched off until the check passes.")
    if storage == "kept":
        saving = f"This phone kept a note from an earlier visit (visit {int(info.get('visits') or 0)}), so saving works here."
    elif storage == "first":
        saving = ("This looks like a first visit, or the phone cleared what the page had saved. "
                  "Safari can do that after a week unused.")
    else:
        saving = "This browser will not let the page save anything. Private browsing does that."
    repo = info["repo"]
    version = " · ".join(v for v in (info.get("version"), (info.get("commit") or "")[:7]) if v)
    return ('<p class="topbar">' + _button("Back", "home", quiet=True) + "</p>"
            "<header><h1>About this page</h1></header>"
            '<section class="card"><h2>Your data</h2><ul class="note-list">'
            "<li>The files you pick are read on this phone. They are not sent anywhere.</li>"
            "<li>They are kept only in this page's memory, and are gone when you close it.</li>"
            "<li>Nothing is cancelled, paid or changed. This page only reads.</li></ul></section>"
            f'<section class="card"><h2>Safety check</h2><p>{escape(safety)}</p></section>'
            f'<section class="card"><h2>Saving on this phone</h2><p>{escape(saving)}</p>'
            '<p class="muted small">Nothing from your files is saved in this version. The page keeps one small note on this phone: '
            "how many times it was opened here, and the date of the last time. That note only shows whether saving will work later.</p></section>"
            + ('<section class="card"><h2>Speed on this phone</h2>' + "".join(f"<p>{escape(line)}</p>" for line in speed)
               + '<p class="muted small">Measured by this page on this visit. It is not saved or sent.</p></section>' if speed else "") +
            '<section class="card"><h2>Who made it</h2>'
            "<p>Ask Mike AI. The code is public, so anyone can read what this page does.</p>"
            f'<p class="address"><a href="{escape(repo, quote=True)}" target="_blank" rel="noopener noreferrer">{escape(_short(repo))}</a></p>'
            '<p class="muted small">Not affiliated with SimpleFIN or any bank. This is bookkeeping, not financial advice.'
            + (f" Version {escape(version)}." if version else "") + "</p></section>"
            '<section class="card"><h2>What it is built with</h2>'
            "<p>Python, running inside this browser with Pyodide. Pyodide is open source, under the Mozilla Public License 2.0. "
            "The page loads it from this site, never from another one.</p>"
            '<p><a href="NOTICE.txt" target="_blank" rel="noopener noreferrer">Open-source notices</a></p></section>')
