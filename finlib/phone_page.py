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
from .simplefin import BRIDGE_URL

CLAUDE_URL = "https://claude.ai/new"     # where "Open Claude" goes: a new chat, in the app when the phone has it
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
    """Every outside address a screen can link to: where the code lives, SimpleFIN's own site, a new Claude chat, and
    the cancel pages of known services.

    The page is given this list once, when it starts, and shows no screen holding a link to anywhere else
    (phone/screen.mjs). None of it comes from a file or from a bank."""
    return sorted({info["repo"], BRIDGE_URL, CLAUDE_URL, *cancel_guide.addresses()})


def _button(label: str, cmd: str, *, quiet: bool = False, busy: str = "") -> str:
    return (f'<button type="button" class="btn{" quiet" if quiet else ""}" data-cmd="{escape(cmd, quote=True)}"'
            + (f' data-busy="{escape(busy, quote=True)}"' if busy else "") + f">{escape(label)}</button>")


def _short(repo: str) -> str:
    return re.sub(r"^https?://", "", repo).rstrip("/")


NOT_ENFORCED = ("This browser is not applying this page's safety rules. You can still look at files, and the page "
                "still sends them nowhere, but the browser is not enforcing that here. Bank sync is switched off.")
NOT_CHECKED = ("The page could not check its safety rules in this browser, so bank sync is switched off. "
               "Reload the page to check again.")
UNSAVED = "This phone did not take the page's last save, so what it has stored may not match what this page shows. Try saving again."
USERNAME = "SimpleFIN key"    # the name a password manager files the key under. The one value a box on a screen may carry.
# What the phone may still hold after it refused a save that was taking something off it (Phone._left).
# "old key": the page has a key now, and the one the phone may still hold is another.
LEFT = {"key": "Your key", "key and history": "Your key and your bank history", "history": "Your bank history",
        "old key": "The key you had here before", "old key and history": "The key you had here before and your bank history",
        "something": "Something this page saved"}
TRY_OR_CLEAR = "Try saving again, or clear this site's data in the browser's settings."
# The browser refused the page the lock that makes it the only open tab (phone/app.js). A browser set to block a
# site's data does that. Without the lock the page keeps nothing on this phone for the whole visit.
NOT_KEPT = "This browser is not letting the page keep anything on this phone"
NOT_KEPT_WHY = ("What it refused is the page's check that it is open in one tab only, and the page saves nothing "
                "without that check. A browser set to block this site's data does that.")


def _left_words(bank: dict) -> str:
    """While the phone has not taken a save: what may still be stored on it that this page has removed. Or nothing."""
    left = bank.get("left")
    return f"{LEFT[left]} may still be stored on this phone until a save works. {TRY_OR_CLEAR}" if left in LEFT else ""


def _try_again() -> str:
    return _button("Try saving again", "save_again", busy="Saving…")


def home(info: dict, notice: str = "") -> str:
    said = f'<p class="notice" role="status">{escape(notice)}</p>' if notice else ""
    protected = info.get("protected")
    unsafe = "" if protected is True else f'<p class="notice">{escape(NOT_ENFORCED if protected is False else NOT_CHECKED)}</p>'
    if info.get("alone") is False:
        unsafe += (f'<p class="notice">{escape(NOT_KEPT)}, so on this visit nothing is saved here. '
                   "“About this page and your data”, at the bottom of this screen, says more.</p>")
    bank = info.get("bank") or {}
    mine = bool(bank.get("connected") or bank.get("history"))    # someone with their banks here gets their money first
    # The phone refused a save. That is said here only where something of the person's hangs on it: a key, bank
    # history, or something they asked to have removed. The About screen says it in every case.
    doubt = ""
    if bank.get("unsaved") and (mine or bank.get("left")):
        doubt = (f'<p class="notice">{escape(_left_words(bank) or UNSAVED)} '
                 "“Key and data”, at the bottom of this screen, has the button.</p>")
    # Where bank sync is switched off, its card already points at the computer.
    computer = "" if protected is not True and not mine else _link_button("What still needs a computer", "computer") + " "
    return (
        '<header><h1>Money Check</h1>'
        '<p class="muted">Find the subscriptions, bills and fees in your bank files. Free, and it runs on this phone.</p>'
        + ('<p class="demo">Test version</p>' if info.get("test") else "") + "</header>" + unsafe + said + doubt
        + (_bank_card(info) if mine else "") +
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
        + ("" if mine else _bank_card(info)) +
        '<p class="foot">' + computer + (_link_button("Key and data", "key") + " " if doubt else "")
        + _link_button("About this page and your data", "about") + "</p>")


def _bank_card(info: dict) -> str:
    """The first screen's way in to bank sync, for where this phone stands."""
    bank = info.get("bank") or {}
    if bank.get("connected") or bank.get("history"):
        if bank.get("connected"):
            said = "Your accounts are connected through SimpleFIN."
        elif bank.get("remembered") and bank.get("unsaved"):
            # What the phone has is not known just now, so this speaks for the page only.
            said = ("Your bank history is meant to be saved on this phone. The page has no key now, so it cannot be "
                    "brought up to date yet.")
        elif bank.get("remembered"):
            said = "Your bank history is saved on this phone. The key is not, so it cannot be brought up to date yet."
        else:
            said = ("Your bank history is in this page's memory until you close it. The page has no key now, so it "
                    "cannot be brought up to date yet.")
        return ('<section class="card"><h2>My banks</h2>' + f'<p class="muted">{said}</p>'
                + _button("My money", "bank", busy="Opening…") + "</section>")
    if info.get("protected") is not True:
        return ('<section class="card"><h2>Connect my banks</h2>'
                '<p class="muted">Bank sync is switched off in this browser, because the page could not confirm that the '
                "browser is applying its safety rules. It works on a computer, with SimpleFIN ($1.50 a month, paid to SimpleFIN).</p>"
                + _button("Continue on your computer", "computer", quiet=True) + "</section>")
    return ('<section class="card"><h2>Connect my banks</h2>'
            '<p class="muted">No files to download: SimpleFIN reads your banks for you ($1.50 a month, paid to SimpleFIN). '
            "Your key and your bank data go only between this phone and SimpleFIN.</p>"
            + _button("Connect my banks", "bank") + "</section>")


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
            "<li>What is about to come out of your accounts, and what is safe to spend.</li>"
            "<li>Card due dates and minimum payments.</li>"
            "<li>A daily check, with reminders. A page only works while it is open.</li>"
            "<li>History that keeps growing, with backups you control.</li>"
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
    protected, storage, visits = info.get("protected"), info.get("storage"), int(info.get("visits") or 0)
    speed = []
    if ready_ms:
        speed.append(f"This time the page was ready {_seconds(ready_ms)} after it was opened.")
    if look_ms:
        speed.append(f"The last look took {_seconds(look_ms)}.")
    if protected is True:
        safety = ("This browser is applying the page's safety rules. With them on, the browser refuses any request this page "
                  "makes to anywhere but two places: this site, where the page's own files are, and SimpleFIN, which bank "
                  "sync asks for your balances and transactions. A link you tap opens outside the page, as on any site.")
    elif protected is False:
        safety = ("This browser is not applying the page's safety rules. Looking at files still works: the page's own code "
                  "sends nothing, but the browser is not enforcing that here. Bank sync is switched off in this browser.")
    else:
        safety = ("The page could not check whether this browser is applying its safety rules. Reload the page to check "
                  "again. Bank sync stays switched off until the check passes.")
    # How saving stands now, on this visit. Not a promise about the next save.
    if info.get("alone") is False:
        saving = (f"{NOT_KEPT}, so on this visit the page is saving nothing here. {NOT_KEPT_WHY} "
                  "What the page has stays in its memory, and is gone when you close it.")
    elif not info.get("reach"):
        saving = ("On this visit the page could not open its storage on this phone, so it is saving nothing here. "
                  "Private browsing can do that.")
    elif info.get("unsaved"):
        saving = ("This phone did not take the page's last save, so what it has stored may not match what the page shows. "
                  "“Key and data” has a button to try again.")
    elif storage == "kept":
        saving = ((f"This phone kept a note from an earlier visit (visit {visits}), and it " if visits else "This phone ")
                  + "took the page's last save.")
    elif storage == "first":
        saving = ("This looks like a first visit, or the phone cleared what the page had saved. "
                  "Safari can do that after a week unused. The phone took the page's last save.")
    else:
        saving = ("The note this page keeps on this phone could not be read. So on this visit the page saves no new key "
                  "and no count here. What an earlier visit saved is still stored, and the page still uses it.")
    asks = int(info.get("asks_a_day") or 0)
    repo = info["repo"]
    version = " · ".join(v for v in (info.get("version"), (info.get("commit") or "")[:7]) if v)
    return ('<p class="topbar">' + _button("Back", "home", quiet=True) + "</p>"
            "<header><h1>About this page</h1></header>"
            '<section class="card"><h2>Your data</h2><ul class="note-list">'
            "<li>The files you pick are read on this phone. They are not sent anywhere.</li>"
            "<li>They are kept only in this page's memory, and are gone when you close it.</li>"
            "<li>With bank sync, your key and your bank data go only between this phone and SimpleFIN. Nobody else "
            "receives them: not this site, and not the people who made this page.</li>"
            "<li>Nothing is cancelled, paid or changed. This page only reads, and a SimpleFIN key can only read.</li></ul></section>"
            f'<section class="card"><h2>Safety check</h2><p>{escape(safety)}</p></section>'
            f'<section class="card"><h2>Saving on this phone</h2><p>{escape(saving)}</p>'
            '<ul class="note-list"><li>Nothing from the files you pick is ever saved.</li>'
            "<li>Your SimpleFIN key and your bank history are saved only if you choose “Remember on this phone”. They are "
            "then stored without extra encryption, so anyone who can open this browser on your unlocked phone can use them.</li>"
            "<li>One exception: right after a setup token is used, the phone holds the new key until you say where it "
            "should live. A token works once, and a reload must not lose the only key.</li>"
            "<li>Safari can erase what a page saved after a week unused. Keep your key somewhere of your own as well.</li>"
            "<li>The page also keeps one small note: how many times it was opened here, the date of the last time, "
            "how many times it asked SimpleFIN today, and whether a key was ever used here.</li>"
            + (f"<li>The page stops after {asks} requests to SimpleFIN in a day. That count is a courtesy, kept in the note "
               "on this phone: it starts again in a private window, or when the page is reloaded after “Erase everything”. "
               "SimpleFIN keeps its own limit.</li>"
               if asks else "") + "</ul>"
            + _button("Key and data", "key", quiet=True) + "</section>"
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


# ---------------------------------------------------------------- bank sync

KIND_CHOICES = [("bank", "Bank account"), ("credit", "Credit card"), ("brokerage", "Investment account"),
                ("skip", "Don't read this one")]
KEY_STEPS = ("<details><summary>Keeping it in your phone's passwords</summary>"
             "<p>Copy the key. Open your phone's Passwords app, or the password manager you use, and add a new login. "
             f"For the website, use this page's address. For the user name, use “{USERNAME}”. Paste the key as the password.</p>"
             "<p>Next time, tap the key box on this page and your phone offers to fill it in.</p></details>")


def _notice(text: str) -> str:
    return f'<p class="notice" role="status">{escape(text)}</p>' if text else ""


def _top(cmd: str = "home") -> str:
    return '<p class="topbar">' + _button("Back", cmd, quiet=True) + "</p>"


def _simplefin_link(label: str) -> str:
    return (f'<p class="address"><a href="{escape(BRIDGE_URL, quote=True)}" target="_blank" rel="noopener noreferrer">'
            f"{escape(label)}</a></p>")


def _remember_box(bank: dict) -> str:
    if not bank.get("can_save"):
        if bank.get("alone") is False:
            return (f'<p class="muted small">{escape(NOT_KEPT)} (blocking this site\'s data does that), so it cannot '
                    "remember your key.</p>")
        return ('<p class="muted small">This browser will not let the page save anything (private browsing does that), '
                "so it cannot remember your key.</p>")
    return ('<label class="check"><input type="checkbox" name="remember"' + (" checked" if bank.get("remembered") else "")
            + "> <span>Remember on this phone</span></label>"
            '<p class="muted small">Off: your key and your bank history stay in this page\'s memory and are gone when you '
            "close it. One exception: a key from a setup token is held on this phone until you say where it should live. "
            "On: both are saved on this phone, without extra encryption, so anyone who can open this browser "
            "on your unlocked phone can use them.</p>")


def _key_card(bank: dict) -> str:
    """Where the key is, while nobody has decided where it should live. Nothing when that is settled."""
    if not bank.get("connected") or bank.get("remembered") or not (bank.get("held") or bank.get("loose")):
        return ""
    if bank.get("held") and bank.get("unsaved"):
        where = ("A setup token works once, so this key is the only one you will get for it. This phone is meant to be "
                 "holding it for now, but it did not take the last save, so the key may be only in this page's memory. "
                 "Copy it somewhere safe before you close this page.")
        buttons = (_copy_button() + _try_again() + _button("Remember on this phone", "key_remember")
                   + _button("I saved it myself. Stop holding it.", "key_saved", quiet=True))
    elif bank.get("held"):
        where = ("A setup token works once, so this key is the only one you will get for it. This phone is holding it "
                 "for now, so that a reload cannot lose it. Choose where it lives:")
        buttons = (_button("Remember on this phone", "key_remember") + _copy_button()
                   + _button("I saved it myself. Stop holding it.", "key_saved", quiet=True))
    else:
        where = ("A setup token works once, so this key is the only one you will get for it. It is only in this page's "
                 "memory, and this browser will not let the page save it. Copy it somewhere safe before you close this page.")
        buttons = _copy_button() + _button("I saved it myself", "key_saved", quiet=True)
    return f'<section class="card"><h2>Save your key</h2><p>{where}</p>{buttons}{KEY_STEPS}</section>'


def _copy_button() -> str:
    return '<button type="button" class="btn quiet" data-copy="key_copy">Copy my key</button>'


def connect(info: dict, notice: str = "") -> str:
    """Two boxes: a setup token from SimpleFIN for a first time, or the key this page gave before."""
    bank = info.get("bank") or {}
    if info.get("protected") is not True:
        why = NOT_ENFORCED if info.get("protected") is False else NOT_CHECKED
        return (_top() + "<header><h1>Connect my banks</h1></header>" + _notice(notice)
                + f'<section class="card"><p>{escape(why)}</p>'
                '<p class="muted">Bank sync works on a computer.</p>'
                + _button("Continue on your computer", "computer", quiet=True) + "</section>")
    token = (
        '<section class="card"><h2>First time</h2><ul class="note-list">'
        "<li>Create a SimpleFIN account and link each of your banks there. It costs $1.50 a month, paid to SimpleFIN. "
        "You sign in to your banks on SimpleFIN's site, never here.</li>"
        "<li>In SimpleFIN, add a new app connection and copy the setup token it shows. A token works once.</li>"
        "<li>Paste the token here and nowhere else. Do not paste it into a chat with an AI.</li></ul>"
        + _simplefin_link("Open SimpleFIN") +
        '<form data-cmd="connect" data-busy="Asking SimpleFIN…">'
        '<label class="field"><span>Setup token</span>'
        '<input type="text" name="token" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false"></label>'
        + _remember_box(bank) + '<button type="submit" class="btn">Connect</button></form>'
        '<p class="muted small">After you tap Connect, keep this page open until it answers. While it waits for SimpleFIN '
        "it does not offer to stop, because closing or reloading the page then can leave the token used with no key "
        "to show for it. If that happens, switch that connection off at SimpleFIN and make a new token.</p></section>")
    key = (
        '<section class="card"><h2>Been here before</h2>'
        '<p class="muted">Paste the key this page gave you last time, or let your phone\'s passwords fill it in.</p>'
        '<form data-cmd="connect" data-busy="Checking your key…">'
        f'<input type="text" class="aside" name="username" autocomplete="username" value="{escape(USERNAME, quote=True)}">'
        '<label class="field"><span>Your key</span>'
        '<input type="password" name="key" autocomplete="current-password" autocapitalize="off" autocorrect="off" spellcheck="false"></label>'
        + _remember_box(bank) + '<button type="submit" class="btn">Connect with my key</button></form></section>')
    first = not info.get("banked")    # someone whose key was used on this phone before is here to paste it again
    return (_top() + "<header><h1>Connect my banks</h1>"
            '<p class="muted">SimpleFIN reads your banks for you. This page asks it for your balances and transactions. '
            "It can only read: it has no way to move money.</p></header>" + _notice(notice)
            + (token + key if first else key + token) +
            '<p class="muted small">This page is not part of SimpleFIN or of any bank.</p>')


def connected(info: dict) -> str:
    """Shown for a moment, between SimpleFIN giving the key and the list of accounts arriving."""
    return ('<header><h1>Connected</h1><p class="muted">SimpleFIN gave this page a key. Reading your accounts…</p></header>'
            + _key_card(info.get("bank") or {}))


def _messages(messages: list[dict]) -> str:
    said = [str(m.get("msg") or "") for m in messages if isinstance(m, dict) and m.get("msg")]
    if not said:
        return ""
    return ('<section class="card"><h2>SimpleFIN says</h2><ul class="note-list">'
            + "".join(f"<li>{escape(text)}</li>" for text in said) + "</ul>"
            '<p class="muted small">A bank that needs signing in to again is fixed at SimpleFIN, not here.</p></section>')


def accounts(info: dict, rows: list[dict], messages: list[dict], notice: str = "", *, more: int = 0) -> str:
    """Every account SimpleFIN lists. The ones nobody has decided about get a choice."""
    bank = info.get("bank") or {}
    words = dict(KIND_CHOICES)
    new, left, old, foreign = [], [], [], []
    for n, row in enumerate(rows):
        if row["settled"]:
            old.append(f'<li><div class="line"><span class="name">{escape(row["name"])}</span>'
                       f'<span class="amount">{escape(words.get(row["kind"], ""))}</span></div></li>')
        elif not row["usd"]:
            foreign.append(f'<li>{escape(row["name"])} is in {escape(row["currency"] or "a currency this page does not know")}. '
                           "Only US dollar accounts can be read, so it is left out.</li>")
        else:
            (left if row.get("left_out") else new).append(
                f'<fieldset><legend>{escape(row["name"])}</legend><label class="field"><span>What it is</span>'
                + _choice(f"type:{n}", KIND_CHOICES, row["kind"]) + "</label></fieldset>")
    if not rows:
        body = ('<section class="card"><p>SimpleFIN lists no accounts yet. Link a bank at SimpleFIN first, then check again.</p>'
                + _simplefin_link("Open SimpleFIN") + _button("Check again", "accounts", busy="Reading your accounts…") + "</section>")
    else:
        body = ""
        if new or left or foreign:
            body += ('<section class="card"><h2>' + ("New here" if new or not left else "Left out") + "</h2>"
                     '<p class="muted small">Say what each account is. That is how the page tells spending from card payments. '
                     "Once an account is being read, what it is cannot be changed without erasing and connecting again. "
                     "One you leave out can be added later.</p>"
                     '<form data-cmd="accounts_save" data-busy="Reading your transactions…">' + "".join(new)
                     + ("<h3>Left out earlier</h3>" if new and left else "") + "".join(left)
                     + ('<ul class="note-list">' + "".join(foreign) + "</ul>" if foreign else "")
                     + '<button type="submit" class="btn">' + ("Read these accounts" if new else "Save" if left else "Go on")
                     + "</button></form></section>")
        if old:
            body += ('<section class="card"><h2>Being read</h2><ul class="rows">' + "".join(old) + "</ul>"
                     + ("" if new or left or foreign else _button("See my money", "bank")) + "</section>")
        if more > 0:
            body += f'<p class="muted small">SimpleFIN lists {more} more than this page can show.</p>'
    return (_top("bank" if bank.get("history") else "home") + "<header><h1>Your accounts</h1>"
            '<p class="muted">These are the accounts SimpleFIN lists for you.</p></header>'
            + _notice(notice) + _key_card(bank) + _messages(messages) + body)


def bank_problem(bank: dict, message: str) -> str:
    """SimpleFIN could not be asked, or said no. The key, if there is a new one, still has to be saved."""
    return (_top() + "<header><h1>Could not read your accounts</h1></header>"
            f'<section class="card"><p>{escape(message)}</p>'
            + _button("Try again", "accounts", busy="Reading your accounts…")
            + _button("Key and data", "key", quiet=True) + "</section>" + _key_card(bank))


def _when(stamp: str | None) -> str:
    """A saved time, as a day and an hour. Empty when there is none."""
    if not stamp or len(stamp) < 16:
        return ""
    try:
        day = look_page._day(stamp)
    except ValueError:
        return ""
    return f"{day} at {stamp[11:16]}"


def _balances(state: dict, mine: list[dict]) -> str:
    kinds = {a["id"]: a["type"] for a in mine}
    names = {a["id"]: a["name"] for a in mine}
    rows = []
    for a in state.get("accounts", []):
        kind = kinds.get(a.get("account"))
        if not kind or a.get("balance_cents") is None:
            continue
        raw, available = a["balance_cents"], a.get("available_cents")
        if kind == "credit":
            figure, word = abs(raw), "owed"
        elif kind == "bank" and available is not None:
            figure, word = available, "available"
        else:
            figure, word = raw, "balance" if kind == "bank" else "worth"
        try:
            asof = f" · {look_page._day(a['balance_date'])}" if a.get("balance_date") else ""
        except ValueError:
            asof = ""
        rows.append(f'<li><div class="line"><span class="name">{escape(names[a["account"]])}</span>'
                    f'<span class="amount">{escape(look_page.money(figure))}</span></div>'
                    f'<div class="sub"><span>{escape(KIND_WORDS[kind])} · {word}{escape(asof)}</span></div></li>')
    if not rows:
        return ""
    return ('<section class="card"><h2>Balances</h2><p class="muted small">As your banks last reported them to SimpleFIN. '
            "A card shows what is owed.</p>" f'<ul class="rows">{"".join(rows)}</ul></section>')


def money(info: dict, state: dict, mine: list[dict], found: dict | None, why: str = "", notice: str = "") -> str:
    """Balances, then the look at whatever history there is."""
    bank = info.get("bank") or {}
    synced = _when(state.get("last_sync"))
    facts = []
    if found:
        r = found["range"]
        facts.append(f'{len(found["accounts"])} account{"s" * (len(found["accounts"]) != 1)}, {found["transactions"]:,} transactions, '
                     f'{look_page._day(r["from"])} to {look_page._day(r["to"])}.')
    facts.append(f"Last synced {synced}." if synced else "Not synced yet.")
    head = ("<header><h1>My money</h1>" + f'<p class="muted">{escape(" ".join(facts))}</p>'
            + ('<p class="demo">Test version</p>' if info.get("test") else "") + "</header>")
    if bank.get("connected"):
        waiting = state.get("needs_matching") or 0
        sync = ('<section class="card"><h2>Bring it up to date</h2>'
                '<p class="muted small">Banks report about once a day, so once a day is plenty.</p>'
                + _button("Sync now", "sync", busy="Asking your banks…")
                + (_button(f"{waiting} new account{'s' * (waiting != 1)} to look at", "accounts", quiet=True, busy="Reading your accounts…")
                   if waiting else _button("Accounts", "accounts", quiet=True, busy="Reading your accounts…")) + "</section>")
    else:
        sync = ('<section class="card"><h2>Bring it up to date</h2>'
                '<p class="muted">This page has no key now, so it cannot ask your banks. Connect again with your key.</p>'
                + _button("Connect", "reconnect") + "</section>")
    ask = ""
    if found:
        ask = ('<section class="card"><h2>Ask Claude about this</h2>'
               '<p class="muted small">Make a summary of this screen to paste into the Claude app, or any other AI chat. '
               "You see every word before you copy it. Your key is never in it.</p>"
               + _button("Make a summary for Claude", "ask_ai", busy="Writing the summary…") + "</section>")
        inner = look_page.body(found, False, inline=False, head=False)
    else:
        inner = f'<section class="card"><p>{escape(why or "There is no history to show yet. Sync to bring it in.")}</p></section>'
    last = ('<section class="card"><h2>What needs a computer</h2>'
            '<p class="muted small">What is about to come out of your accounts, what is safe to spend, card due dates and '
            "a daily check with reminders are not on the phone yet. They work on a computer today.</p>"
            + _button("Continue on your computer", "computer", quiet=True) + "</section>"
            '<section class="card"><h2>Key and data</h2>'
            '<p class="muted small">Where your key is, how to forget it, and how to erase everything here.</p>'
            + _button("Key and data", "key", quiet=True) + "</section>")
    # The phone refused a save. The card for a held key says so itself. Without that card, this line does.
    doubt = ""
    if bank.get("unsaved") and not _key_card(bank):
        doubt = f'<p class="notice">{escape(_left_words(bank) or UNSAVED)} “Key and data”, below, has the button.</p>'
    return (_top() + head + _notice(notice) + doubt + _key_card(bank) + _messages(state.get("messages") or [])
            + _balances(state, mine) + sync + ask + inner + last)


def _tick(name: str, label: str, on: bool) -> str:
    return (f'<label class="check"><input type="checkbox" name="{escape(name, quote=True)}"' + (" checked" if on else "")
            + f"> <span>{escape(label)}</span></label>")


def ask_ai(info: dict, text: str, why: str, chosen: dict, notice: str = "") -> str:
    """The summary for an AI chat, shown whole before it can be copied (finlib/ai_summary.py)."""
    head = ("<header><h1>Ask Claude</h1>"
            '<p class="muted">A summary of your money to paste into the Claude app, or any other AI chat.</p>'
            + ('<p class="demo">Test version</p>' if info.get("test") else "") + "</header>")
    if not text:
        return (_top("bank") + head + _notice(notice)
                + f'<section class="card"><p>{escape(why or "There is no history to summarize yet. Sync first.")}</p></section>')
    steps = ('<section class="card"><h2>How</h2>'
             '<ul class="note-list"><li>Tap Copy the summary.</li><li>Open Claude and start a new chat.</li>'
             "<li>Paste, add your own question if you have one, and send.</li></ul>"
             '<button type="button" class="btn" data-copy="ai_copy">Copy the summary</button>'
             f'<a class="btn quiet" href="{escape(CLAUDE_URL, quote=True)}" target="_blank" rel="noopener noreferrer">Open Claude</a>'
             '<p class="muted small">Pasting it sends it to the company that runs that chat. This page sends nothing '
             "itself, and the chat gets no way into your bank.</p></section>")
    boxes = ('<section class="card"><h2>What goes in</h2>'
             '<p class="muted small">Never in it: your key, account numbers, or a line the way your bank wrote it.</p>'
             '<form data-cmd="ask_ai_set" data-busy="Writing the summary…">'
             + _tick("balances", "Add my balances", bool(chosen.get("balances")))
             + _tick("people", "Add the names of people I pay", bool(chosen.get("people")))
             + '<button type="submit" class="btn quiet">Write it again</button></form>'
             '<p class="muted small">Names of people are left out where the page can tell a person from a shop. '
             "Read the summary before you paste it.</p></section>")
    shown = ('<section class="card"><h2>What is copied</h2>'
             f'<pre class="copytext">{escape(text)}</pre></section>')
    return _top("bank") + head + _notice(notice) + steps + boxes + shown


def key(info: dict, notice: str = "") -> str:
    bank = info.get("bank") or {}
    # While the phone has not taken a save (unsaved), nobody knows what it holds. So the words then say what the page
    # meant to keep there, that it may not be there, and what may still be there that the page has removed.
    unsaved, left = bool(bank.get("unsaved")), _left_words(bank)
    key_left = "key" in (bank.get("left") or "")
    doubt = left
    if not bank.get("connected"):
        where = "This page has no key now."
    elif bank.get("remembered") and unsaved:
        where = ("Meant to be saved on this phone, together with your bank history. But the phone did not take the last "
                 "save, so the key may be only in this page's memory. Copy it somewhere safe, then try saving again.")
    elif bank.get("remembered"):
        where = ("Saved on this phone, together with your bank history. They are stored without extra encryption: anyone "
                 "who can open this browser on your unlocked phone can use them.")
    elif bank.get("held") and unsaved:
        where = ("This phone is meant to be holding it until you choose where it lives. But the phone did not take the "
                 "last save, so the key may be only in this page's memory. Copy it somewhere safe, then try saving again.")
    elif bank.get("held"):
        where = "This phone is holding it until you choose where it lives."
    elif bank.get("loose"):
        where = ("Only in this page's memory, and the page cannot save it here. Copy it somewhere safe before you close "
                 "this page: a setup token works once, so there is no second key.")
    elif not bank.get("reach"):
        where = "Only in this page's memory. The page forgets it when you close it."    # it cannot speak for the phone's storage
    elif key_left:
        where = "This page has it in its memory, and forgets it when you close the page."
    else:
        where = "Only in this page's memory. It is gone from this phone when you close the page."
    if unsaved and not doubt and not (bank.get("connected") and (bank.get("remembered") or bank.get("held"))):
        doubt = UNSAVED
    buttons = ""
    if bank.get("connected"):
        if not bank.get("remembered") and bank.get("can_save"):
            buttons += _button("Remember on this phone", "key_remember")
        buttons += _copy_button()
    if unsaved:
        buttons += _try_again()
    if bank.get("connected"):
        if bank.get("held"):
            buttons += _button("I saved it myself. Stop holding it.", "key_saved", quiet=True)
        if bank.get("remembered"):
            buttons += _button("Stop remembering on this phone", "key_unremember", quiet=True)
        buttons += _button("Forget the key on this phone", "key_forget", quiet=True)
    return (_top("bank" if bank.get("connected") or bank.get("history") else "home")
            + "<header><h1>Key and data</h1></header>" + _notice(notice)
            + f'<section class="card"><h2>Your SimpleFIN key</h2><p>{escape(where)}</p>'
            + (f"<p>{escape(doubt)}</p>" if doubt else "") + buttons
            + (KEY_STEPS if bank.get("connected") else "") + "</section>"
            '<section class="card"><h2>Switching it off for good</h2>'
            "<p>Forgetting the key here does not switch it off. To do that, sign in at SimpleFIN and delete this "
            "connection from your apps there. A key that is switched off is useless to anyone who has a copy.</p>"
            + _simplefin_link("Open SimpleFIN") + "</section>"
            '<section class="card"><h2>Erase everything</h2>'
            '<p class="muted">Removes the key, your bank history and every note this page saved on this phone.</p>'
            + _button("Erase everything…", "erase", quiet=True) + "</section>")


def key_rescue(notice: str = "", *, held: bool = False, can_hold: bool = False, refused: bool = False) -> str:
    """For a key SimpleFIN just gave, when something failed on the page after that. “Copy my key” takes the key from
    the page's memory, so this screen has to be told only how saving stands:

    held      the phone has the key, as far as the page can tell, so a reload finds it. What is done with it next
              is chosen after that reload, on the usual screens.
    can_hold  it has not, and the page can ask the phone to hold it (key_hold)
    refused   the phone refused the last save, so that button says "again"

    It names no button it does not have. When the phone will not copy, phone/app.js says so in its own words and
    offers to show the key instead."""
    start = "SimpleFIN gave this page a key, and then something went wrong on this page. "
    once = " A setup token works once, so this is the only key you will get for it."
    if held:
        lines = [start + "This phone is holding the key, so a reload will find it." + once,
                 "Copy it somewhere safe as well. Then reload this page to go on."]
        buttons = _copy_button()
        after = ""
    else:
        lines = [start + "The key is still in this page's memory, and it may be nowhere else." + once,
                 "Copy it now and keep it somewhere safe, before you close or reload this page."]
        buttons = _copy_button()
        if can_hold and refused:
            lines.append("This phone did not take the page's last save. “Try saving again” asks it once more to hold "
                         "the key, so that a reload finds it.")
            buttons += _button("Try saving again", "key_hold", busy="Saving…")
        elif can_hold:
            lines.append("“Hold it on this phone” asks this phone to keep the key for now, so that a reload finds it.")
            buttons += _button("Hold it on this phone", "key_hold", busy="Saving…")
        else:
            lines.append("The page cannot put this key on this phone on this visit, so the copy you keep is the only one.")
        buttons += _button("I saved it myself", "key_saved", quiet=True)
        after = f'<p class="muted small">{KEY_AFTER}</p>'
    return (_top() + "<header><h1>Copy your key now</h1></header>" + _notice(notice)
            + '<section class="card"><h2>Save your key</h2>' + "".join(f"<p>{line}</p>" for line in lines) + buttons
            + KEY_STEPS + after + "</section>")


KEY_AFTER = "When you have it, reload this page and paste the key under “Been here before”."
# The same screen with nothing in it that has to be worked out, for when the one above cannot be made
# (Phone._rescue_screen). It has the one button that matters.
KEY_RESCUE_SMALLEST = ("<header><h1>Copy your key now</h1></header>"
                       '<section class="card"><h2>Save your key</h2>'
                       "<p>Something went wrong on this page. Your SimpleFIN key is still in this page's memory, and it may be "
                       "nowhere else. Copy it now and keep it somewhere safe, before you close or reload this page.</p>"
                       + _copy_button() + f'<p class="muted small">{KEY_AFTER}</p></section>')


def erase() -> str:
    return (_top("key") + "<header><h1>Erase everything?</h1></header>"
            '<section class="card"><p>This removes the key, your bank history and every note this page saved on this phone. '
            "It cannot be undone here.</p>"
            "<p>It does not switch the key off at SimpleFIN. Do that at SimpleFIN if you are done with it.</p>"
            + _button("Erase everything", "erase_go", busy="Erasing…") + _button("Keep it", "key", quiet=True) + "</section>")
