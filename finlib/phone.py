"""What the phone page can do, one command at a time.

phone/app.js sends a command name and its details. Phone.handle answers with the next screen (phone_page.py).
Nothing here knows it is inside a browser, so all of it is tested with ordinary Python.

Two folders. `keep` is saved on the phone between visits. `session` lives only in the page's memory and is gone when
the page closes. The files a person picks stay in `session`, and so does every copy the look makes of them while it works.

Bank sync (SimpleFIN) keeps its files the way the computer version does, in a folder with config/ and data/ inside.
That folder is in `session` unless the person said "Remember on this phone", and then it is in `keep`: the key and
the bank history together. One thing is kept without being asked. A setup token works once, so the key SimpleFIN
gives for it is held in `keep` until the person says where it goes, so that a reload cannot lose it. Until then it
also stays in this page's own memory, whatever happens to the files.

What `keep` always has is a small note: a count of visits, which shows whether saving works on this phone, how
many times this phone asked SimpleFIN today, and whether a key was ever used here (so that someone coming back is
shown the box for a key first, and someone new the box for a setup token).

Saving. The page copies `keep` to the phone after every answer that says `save` (phone/worker.mjs). The screen in
that answer is written as if the phone takes the save. When the phone refuses, the page asks for `not_saved` and
shows that screen instead. From then until a save works, nobody can know what the phone has, so the screens say
what may be only in this page's memory and what may still be stored on the phone. Nothing is given up in between.

One open page at a time: phone/app.js sees to that, because each save makes the phone match the page that saved.
A page that could not make sure of that saves nothing at all (`alone`, in start).

When something fails. Phone.handle never raises: it answers with a few fixed words to show. One case is different.
While a key SimpleFIN just gave may be nowhere but this page's memory, no failure of any command is answered with
"reload the page", because a reload would lose a key that cannot be had twice. The screen that hands the key over
goes up instead (_failed, _rescue_screen). The page does the same for a failure of its own (page_failed).
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import tempfile
import traceback
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from . import accounts_setup, ai_summary, db, demo, look, phone_page, simplefin
from .simplefin import SimpleFinError

REPO = "https://github.com/askmikeai/personal-finance-skill"    # phone/build.py writes in the real one
NOTE = "phone.json"       # keep/: the count of visits, how many times SimpleFIN was asked today, whether a key was used here
BANK = "bank"             # keep/ or session/: bank sync's own config/ and data/
HOLD = "hold"             # keep/: a key SimpleFIN has just given, until the person says where it goes
DATABASE = "finances.db"  # in bank/data, as on a computer
ASKS_A_DAY = 20           # requests to SimpleFIN from this phone in one day. SimpleFIN expects 24 or fewer.
MAX_ACCOUNTS = 99         # accounts the choosing screen can list
MAX_FILE = 20_000_000     # bytes in one picked file
MAX_TOTAL = 40_000_000    # bytes in all the picked files together: they are all held in the page's memory at once
MAX_FILES = 40
MAX_NAME = 120            # letters kept of a picked file's name
MAX_NAME_BYTES = 180      # and bytes. The folders in a page's memory cannot list a name over 255 bytes, so they cannot
                          # delete it either, and the look puts a few more letters in front of a name when it copies a file.
KINDS = {"bank", "credit", "brokerage"}
SIGNS = {"positive", "negative"}
UNKNOWN = "This page asked for something it does not know how to do. Reload the page and try again."
BROKEN = "Something went wrong on this page. Nothing was changed. Reload the page and try again."
FORGOTTEN = "Those files are forgotten."
NOT_CLEARED = "Those files could not be cleared from this page's memory. Close this page, or reload it, and they are gone."
BROKEN_BANK = "Something went wrong on this page. Reload the page and try again."
NO_KEY = "This page has no SimpleFIN key now. Connect again to bring your accounts up to date."
NO_TOKEN = "Paste your SimpleFIN setup token first."
NOT_A_KEY = "That isn't a SimpleFIN key. A key starts with https:// and has a login in it. Paste the whole key, or a new setup token."
ENOUGH = "That is enough checks for today. SimpleFIN allows about 24 a day, and your banks update about once a day."
CANNOT_SAVE = "This browser will not let the page save anything, so it cannot remember."
NOT_HELD = "This phone no longer holds your key. It stays in this page's memory until you close the page."
KEY_KEPT_HERE = "The key stays in this page's memory until you close the page."
KEY_LET_GO = "This page has let go of the new key. To use it here, connect with the copy you kept, under “Been here before”."
REMEMBERED = "Your key and your bank history are now saved on this phone."
NOT_REMEMBERED = ("Your key and your bank history are off this phone. They stay in this page's memory until you close it, "
                  "so keep the key somewhere of your own.")
KEY_FORGOTTEN = "The key is forgotten on this phone. To switch it off for good, turn it off at SimpleFIN too."
KEY_NOT_CLEARED = "The key could not be removed from this phone. Close this page, then clear this site's data in the browser's settings."
ERASED = "Everything this page had saved on this phone is erased."
NOT_ERASED = "Not everything could be erased. Close this page, then clear this site's data in the browser's settings."
# Where the browser gave the page no storage on this visit, the page has not seen what an earlier visit saved, and
# cannot change it. So forgetting and erasing there speak for this page's memory and no further.
NOT_REACHED = ("The page could not open its storage on this phone this time, so it cannot tell if an earlier visit "
               "saved anything here. To be sure, clear this site's data in the browser's settings.")
KEY_FORGOTTEN_HERE = "The key is forgotten in this page. " + NOT_REACHED + " To switch the key off for good, turn it off at SimpleFIN too."
ERASED_HERE = "Everything in this page's memory is erased. " + NOT_REACHED
# The phone refused a save. The first is for when nothing was being taken off the phone, the second for when something was.
NOT_SAVED = ("This phone did not save that change, so it may be gone after a reload. Check that the phone has free "
             "space and that this is not a private window, then try again.")
STILL_STORED = "This phone would not save that change. {what} may still be stored on this phone. " + phone_page.TRY_OR_CLEAR
SAVED_AGAIN = "This phone took the save. What it has stored now matches this page."
COULD_NOT_HOLD = "The key could not be put on this phone. Copy it now, before you close or reload this page."
BANK_COMMANDS = {"bank", "reconnect", "connect", "accounts", "accounts_save", "sync", "key", "key_copy", "key_saved",
                 "key_remember", "key_unremember", "key_forget", "erase", "erase_go", "not_saved", "save_again", "count_ahead",
                 "key_hold", "page_failed", "ask_ai", "ask_ai_set", "ai_copy"}
# The two things the page asks about a save it has just tried (phone/worker.mjs). Neither means that the phone took
# the save before it, and no save follows either.
ABOUT_A_SAVE = ("not_saved", "page_failed")
# The most requests one sync can send: the longest look back, cut into the pieces SimpleFIN is asked for.
SYNC_ASKS = len(simplefin._windows(date.min, date.min + timedelta(days=simplefin.MAX_SYNC_DAYS + 2)))


def safe_name(name: str, n: int, used: set[str]) -> str:
    """A file's own name, made safe to use as a file name here, and different from the ones already taken."""
    base = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f/\\:\ud800-\udfff]", " ", str(name or ""))).strip(" .")
    stem, dot, ext = base.rpartition(".")
    ending = dot + ext if stem and len(ext) <= 8 else ""    # ".csv" stays on a name that is cut: it says what the file is
    stem = (stem if ending else base)[:MAX_NAME - len(ending)]
    while len((stem + ending).encode("utf-8")) > MAX_NAME_BYTES:
        stem = stem[:-1]
    base = (stem.strip(" .") + ending).strip(" .") or f"file-{n + 1}.csv"
    stem, dot, ext = base.rpartition(".")
    candidate, k = base, 1
    while candidate.lower() in used:
        k += 1
        candidate = f"{stem} ({k}).{ext}" if dot else f"{base} ({k})"
    used.add(candidate.lower())
    return candidate


class Phone:
    def __init__(self, keep: str | Path, session: str | Path, *, build: dict | None = None, claimer=None, fetcher=None):
        self.keep, self.session = Path(keep), Path(session)
        self.kept, self.temp, self.hold = self.keep / BANK, self.session / BANK, self.keep / HOLD
        self._claim_once = claimer or simplefin.claim     # one request to SimpleFIN each. Tests pass their own.
        self._fetch_once = fetcher or simplefin.fetch
        self.proposed: list[dict] = []    # the rows of the screen that asks which accounts to read, as they were shown
        self.loose = False                # a key SimpleFIN just gave that is nowhere but this page's memory
        self.fresh: str | None = None     # that key itself, from SimpleFIN's answer until its owner has put it somewhere
        self.asked = (None, 0)            # (day, requests to SimpleFIN that day), for a phone that cannot save the note
        self.ahead = 0                    # requests counted before the command that may send them (count_ahead), not sent yet
        self.reach = False                # the page can save to this phone at all on this visit. The page says so at the start.
        self.unsaved = False              # the phone refused the last save, and none has worked since
        self.phone: set[str] = set()      # the files the phone may be holding for this page: what it had after the last
                                          # save that worked, and whatever a refused save since then tried to put there
        self._sent: set[str] | None = None    # the files the last answer asked the phone to save, until it is known how that went
        self._doubt: set[str] = set()     # "key", "history": what a refused save was taking off the phone. Kept until a save works.
        self._other = {"key": False, "history": False}    # what is in that doubt is not what this page has now: the page's
                                                          # own was forgotten, erased or replaced since
        self._said = ""                   # what that answer had to say that was not about saving, such as SimpleFIN's own words
        self.incoming = self.session / "incoming"    # the page writes each picked file here, under a number
        self.files_dir = self.session / "files"
        self.work = self.session / "work"            # the look's own copies, while it works
        self.info = {"repo": REPO, "commit": "", "version": "", "test": True, "protected": None, "storage": "off",
                     "reach": False, "unsaved": False, "alone": True, "visits": 0, "banked": False, "asks_a_day": ASKS_A_DAY,
                     **(build or {})}
        self.today: date | None = None
        self.files: list[dict] = []       # [{"name": ..., "path": Path}], in the order they were picked
        self.rules: Path | None = None
        self.choices: dict = {}           # {"kind": {name: ...}, "sign": {name: ...}, "separate": bool}
        self.ai = {"balances": False, "people": False}    # what the summary for an AI chat adds (finlib/ai_summary.py)
        self.last_error = ""              # for tests. Never shown: an error's own words can quote a file.
        self._commands = {"start": self._start, "home": self._home, "demo": self._demo, "look": self._look,
                          "look_again": self._look_again, "forget": self._forget_command,
                          "computer": self._computer, "about": self._about,
                          "bank": self._bank, "reconnect": self._reconnect, "connect": self._connect,
                          "not_saved": self._not_saved, "save_again": self._save_again, "count_ahead": self._count_ahead,
                          "page_failed": self._page_failed, "key_hold": self._key_hold,
                          "accounts": self._accounts,
                          "accounts_save": self._accounts_save, "sync": self._sync, "key": self._key_screen,
                          "key_copy": self._key_copy, "key_saved": self._key_saved, "key_remember": self._key_remember,
                          "key_unremember": self._key_unremember, "key_forget": self._key_forget,
                          "erase": self._erase, "erase_go": self._erase_go,
                          "ask_ai": self._ask_ai, "ask_ai_set": self._ask_ai_set, "ai_copy": self._ai_copy}

    # ------------------------------------------------------------ the one way in

    def handle(self, cmd: str, args: dict | None = None) -> dict:
        """One command in, one answer out. It never raises: whatever fails, the page gets an answer it can show."""
        if cmd == "key_copy" and self.fresh:
            # Handing over a key SimpleFIN just gave, from this page's memory, is the one thing that has to work
            # whatever else is broken. It changes nothing, so it skips the bookkeeping around every other command:
            # the next command does that.
            return {"ok": True, "copy": self.fresh}
        try:
            return self._handle(cmd, args)
        except Exception as exc:
            # Something outside the command itself: settling what was saved, the count, the list of files.
            self.last_error = "".join(traceback.format_tb(exc.__traceback__)) + type(exc).__name__
            return self._failed(BROKEN_BANK)

    def _handle(self, cmd: str, args: dict | None) -> dict:
        handler = self._commands.get(cmd) if isinstance(cmd, str) else None
        if handler is None:
            return self._failed(UNKNOWN)
        if cmd not in ABOUT_A_SAVE:
            self._settle()    # the page has gone on to something else, so the phone took the last save
            self._said = ""
        try:
            out = {"ok": True, **handler(args if isinstance(args, dict) else {})}
        except Exception as exc:
            if cmd in BANK_COMMANDS:
                # Where it failed, without the error's own words: those can quote an address, and an address can hold a key.
                self.last_error = "".join(traceback.format_tb(exc.__traceback__)) + type(exc).__name__
                out = self._failed(BROKEN_BANK)
                # Whatever it had written before it failed is still saved: a new key above all.
                out["save"] = cmd not in ABOUT_A_SAVE
            else:
                # The error's own words are kept for the tests, as they can name what in a file broke a look. Not
                # while this page has a key: then they could quote it.
                where = "".join(traceback.format_tb(exc.__traceback__)) + type(exc).__name__
                self.last_error = where if self._might_quote_a_key() else traceback.format_exc()
                out = self._failed(BROKEN)    # nothing of bank sync was touched, so there is nothing to save
        if cmd not in ("count_ahead", *ABOUT_A_SAVE) and self._give_back():
            out["save"] = True    # so that the count on the phone is put right too
        if cmd != "start" and not self.reach:
            out.pop("save", None)    # a page that saves nothing on this visit asks for nothing to be saved
        if out.get("save"):
            self._sent = self._kept_files()
        return out

    def _failed(self, error: str) -> dict:
        """The answer when something failed, whatever it was: a bank command, a look, the first screen, a command
        this page does not know.

        While a key SimpleFIN just gave may be nowhere but this page's memory, that answer is never "reload the
        page": a reload would lose a key that cannot be had twice. The screen that hands the key over goes up
        instead. `failed` tells the page that this screen is not the one the command was asked for."""
        if self._key_only_here():
            return {"ok": True, "failed": True, **self._rescue_screen()}
        return {"ok": False, "error": error}

    def handle_json(self, cmd: str, args_json: str = "{}") -> str:
        """The same, with text on both sides: what the browser and Python pass each other most simply."""
        try:
            args = json.loads(args_json or "{}")
        except ValueError:
            return json.dumps(self._failed(UNKNOWN))
        try:
            return json.dumps(self.handle(cmd, args))
        except Exception:    # an answer that cannot be written as text
            return json.dumps(self._failed(BROKEN_BANK))

    # ------------------------------------------------------------ helpers

    def _today(self) -> date:
        return self.today or date.today()

    def _screen(self, html: str, title: str, **more) -> dict:
        return {"html": html, "title": title, **more}

    # ------------------------------------------------------------ what the phone has saved

    def _kept_files(self) -> set[str]:
        """The names of the files in the folder the phone keeps, as that folder is in this page now."""
        try:
            return {f.relative_to(self.keep).as_posix() for f in self.keep.rglob("*") if f.is_file()}
        except OSError:
            return set()

    def _saved(self, make, said: str = "") -> dict:
        """An answer that asks the phone to save what this page now has. `make` writes its screen.

        The screen is written as if the phone takes the save, so any doubt left by an earlier refusal is put aside
        first. When the phone refuses this one too, the page asks for not_saved and shows that screen in its place.
        `said` is what this screen tells that has nothing to do with saving. The other screen repeats it."""
        self.unsaved = False
        self._said = said
        return {"save": True, **make()}

    def _settle(self) -> None:
        """The page asks for one thing at a time, and asks for not_saved straight after a save the phone refused.
        So when it asks for anything else, the phone took the last save, and now holds what this page had then."""
        if self._sent is not None and self.reach:
            self.phone, self.unsaved = self._sent, False
            self._no_doubt()    # the phone matches this page again
        self._sent = None

    @staticmethod
    def _keys(names: set[str]) -> set[str]:
        """Of these files, the ones that hold a key: wherever a key is kept, its file has the one name."""
        return {name for name in names if name.rsplit("/", 1)[-1] == simplefin.ACCESS_FILE}

    @classmethod
    def _past(cls, names: set[str]) -> set[str]:
        """Of these files, bank sync's own, other than a key: the accounts and the history."""
        return {name for name in names - cls._keys(names) if name.startswith(BANK + "/")}

    def _taken_off(self) -> set[str]:
        """What the phone may hold that this page no longer keeps there, by the names of the files: "key",
        "history", "something".

        A key counts only when this page now keeps no key on the phone at all, and bank history only when it keeps
        none there. A key that only moved, from being held to being remembered, was not taken off the phone."""
        now = self._kept_files()
        gone = self.phone - now
        found = set()
        if self._keys(gone) and not self._keys(now):
            found.add("key")
        if self._past(gone) and not self._past(now):
            found.add("history")
        if gone - self._keys(gone) - self._past(gone):
            found.add("something")
        return found

    def _note_refused(self) -> None:
        """The phone refused a save, or the page cannot tell. What that save was taking off the phone stays in
        doubt from here until a save works, whatever is put in the same place meanwhile: the names of the files
        cannot tell a new key from the one the phone may still have."""
        self.unsaved = True
        self.phone |= self._sent if self._sent is not None else self._kept_files()
        self._sent = None
        taken = self._taken_off()
        self._doubt |= taken & {"key", "history"}
        # Forgotten or erased, and not only moved into this page's memory: whatever this page gets next is another.
        if "key" in taken and not self._has_key():
            self._other["key"] = True
        if "history" in taken and not self._has_past():
            self._other["history"] = True

    def _no_doubt(self) -> None:
        """A save worked, so the phone has what this page has, and nothing else."""
        self._doubt, self._other = set(), {"key": False, "history": False}

    def _changes(self, *what: str) -> None:
        """This page's key, or its history, is about to be dropped or replaced. If the phone may still hold one that
        a refused save was taking off it, that one is from now on not what this page has."""
        for one in what:
            if one in self._doubt:
                self._other[one] = True

    def _has_key(self) -> bool:
        return bool(self.fresh) or simplefin.is_connected(self.bank / "data")

    def _might_quote_a_key(self) -> bool:
        """True when this page has a key, or cannot tell."""
        try:
            return self._has_key()
        except Exception:
            return True

    def _has_past(self) -> bool:
        """True when this page has anything of bank sync's besides a key, on the phone or in its memory."""
        try:
            return any(f.is_file() and f.name != simplefin.ACCESS_FILE for f in self.bank.rglob("*"))
        except OSError:
            return True    # not known, so it is not called gone

    def _left(self) -> str:
        """While a save has not gone through: what the phone may still hold that this page took off it.
        "key", "old key", "history", either key with " and history" after it, "something", or "" for nothing.

        What a refused save was taking off the phone stays in doubt until a save works (_note_refused). One thing
        ends that doubt sooner: the same key, or the same history, being back in the folder the phone keeps, as
        when "Stop remembering" is followed by "Remember". A key the page was given since then is not the same
        key, and history read after an erase is not the same history, so those end nothing (_other). "old key"
        says the first case: this page has a key now, and the one the phone may still hold is another."""
        if not self.unsaved:
            return ""
        doubt = self._doubt | self._taken_off()
        now = self._kept_files()
        key = "key" in doubt and (self._other["key"] or not self._keys(now))
        past = "history" in doubt and (self._other["history"] or not self._past(now))
        if key:
            return ("old key" if self._other["key"] and self._has_key() else "key") + (" and history" if past else "")
        return "history" if past else "something" if "something" in doubt else ""

    def _read_note(self) -> dict:
        try:
            saved = json.loads((self.keep / NOTE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return saved if isinstance(saved, dict) else {}    # any other shape is not this page's note

    def _note_visit(self, can_save: bool) -> tuple[str, int]:
        """Count this visit in the saved folder. Returns ("kept" | "first" | "off", visits so far)."""
        if not can_save:
            return "off", 0
        note = self.keep / NOTE
        try:
            saved = json.loads(note.read_text(encoding="utf-8")) if note.is_file() else None
            saved = saved if isinstance(saved, dict) else {}    # any other shape is not this page's note
            before = saved.get("visits")
            before = before if type(before) is int and before >= 0 else 0
            asked = saved.get("asked")
            banked = saved.get("banked") is True
            self.keep.mkdir(parents=True, exist_ok=True)
            note.write_text(json.dumps({"visits": before + 1, "last": self._today().isoformat(),
                                        **({"asked": asked} if self._asked_today(asked) else {}),
                                        **({"banked": True} if banked else {})}), encoding="utf-8")
        except (OSError, ValueError):
            return "off", 0    # a note that comes back damaged: this phone's saving is not relied on
        self.info["banked"] = banked
        return ("kept" if before else "first"), before + 1

    def _note_banked(self) -> None:
        """A key has been used on this phone. The next time, the box for a key is offered before the one for a token."""
        self.info["banked"] = True
        if self.info.get("storage") == "off":
            return
        try:
            note = self._read_note()
            if note.get("banked") is not True:
                self.keep.mkdir(parents=True, exist_ok=True)
                (self.keep / NOTE).write_text(json.dumps({**note, "banked": True}), encoding="utf-8")
        except OSError:
            pass    # only the order of two boxes hangs on it

    def _forget(self) -> bool:
        """Drop the picked files, every copy made of them and what was chosen for them. False when a file is still there."""
        folders = (self.files_dir, self.incoming, self.work)
        for folder in folders:
            shutil.rmtree(folder, ignore_errors=True)
        self.files, self.rules, self.choices = [], None, {}
        self.last_error = ""    # an error's own words can quote a file
        return not any(folder.exists() for folder in folders)    # looked at, not assumed: a folder that would not empty is still there

    def _take_files(self, picked: list) -> str | None:
        """Move what the page wrote under numbers to files under their own names. Returns a problem, or None."""
        if len(picked) > MAX_FILES:
            return f"That is {len(picked)} files. This page reads up to {MAX_FILES} at a time."
        self.files_dir.mkdir(parents=True, exist_ok=True)
        used: set[str] = set()
        total = 0
        for n, item in enumerate(picked):
            slot = item.get("slot") if isinstance(item, dict) else None
            if not isinstance(slot, int) or isinstance(slot, bool) or not 0 <= slot < MAX_FILES:
                return "One of the files did not arrive. Pick them again."
            source = self.incoming / str(slot)
            if not source.is_file():
                return "One of the files did not arrive. Pick them again."
            name = safe_name(item.get("name"), n, used)
            size = source.stat().st_size
            if size > MAX_FILE:
                return f'"{name}" is larger than this page can read ({MAX_FILE // 1_000_000} MB). Export a shorter stretch of time.'
            total += size
            if total > MAX_TOTAL:
                return (f"Together those files are larger than this page can read ({MAX_TOTAL // 1_000_000} MB). "
                        "Pick fewer, or export a shorter stretch of time.")
            target = self.files_dir / name
            shutil.move(str(source), str(target))
            if name.lower().endswith(".json") and self.rules is None:
                self.rules = target       # one rules file may come along with the CSV files
            else:
                self.files.append({"name": name, "path": target})
        return None

    def _looked(self, inputs: list[str], **options) -> dict:
        """One look. Its copies of the files are made in this page's own folder, and are gone again when it is done."""
        try:
            return look.run(inputs, today=self._today(), work_dir=self.work, **options)
        finally:
            shutil.rmtree(self.work, ignore_errors=True)

    def _run_look(self) -> dict:
        kinds, signs = self.choices.get("kind", {}), self.choices.get("sign", {})
        paths = {f["name"]: str(f["path"]) for f in self.files}

        def chosen(table: dict, value: str) -> list[str]:
            return [paths[name] for name in paths if table.get(name) == value]

        try:
            found = self._looked(list(paths.values()), card=chosen(kinds, "credit"), bank=chosen(kinds, "bank"),
                                 invest=chosen(kinds, "brokerage"), spending_positive=chosen(signs, "positive"),
                                 spending_negative=chosen(signs, "negative"), separate=bool(self.choices.get("separate")),
                                 rules=str(self.rules) if self.rules else None)
        except ValueError as exc:    # the look's own words for what it could not read: written to be shown
            words = str(exc)
            for folder in (str(self.files_dir) + "/", str(self.files_dir) + "\\"):
                words = words.replace(folder, "")    # a file is known by its name, not by where this page keeps it
            lines = [re.sub(r"^-\s+", "", line.strip()) for line in words.splitlines()]    # a list's dash, not an option's two
            return self._screen(phone_page.problem("These files could not be read", [line for line in lines if line],
                                                   self.files, self.choices), "Could not read")
        return self._screen(phone_page.look_result(found, False, self.files, self.choices), "Your files")

    # ------------------------------------------------------------ commands

    def _start(self, args: dict) -> dict:
        protected = args.get("protected")
        self.info["protected"] = protected if isinstance(protected, bool) else None
        if isinstance(args.get("today"), str):
            try:
                self.today = date.fromisoformat(args["today"])
            except ValueError:
                self.today = None
        # `alone`: the page made sure it is the only open tab of this site (phone/app.js). One that could not opens
        # no storage and saves nothing, here as there, so that it can never undo what another tab saved.
        self.info["alone"] = args.get("alone") is not False
        # Whether the page can save to this phone at all on this visit, and what the phone gave back: the files it
        # holds now, before this visit changes any.
        self.reach = self.info["reach"] = bool(args.get("can_save")) and self.info["alone"]
        self.phone = self._kept_files() if self.reach else set()
        self.unsaved, self._sent = False, None
        self._no_doubt()
        self.info["storage"], self.info["visits"] = self._note_visit(self.reach)
        self._take_up_held_key()
        self.info["bank"] = self._bank_state()
        return self._screen(phone_page.home(self.info), "Money Check", home=True, save=self.info["storage"] != "off",
                            links=phone_page.links(self.info))

    def _take_up_held_key(self) -> None:
        """A key this phone was holding when the page was last closed or reloaded goes back to work.

        If the page closed partway through putting that key on the phone for good, that is finished here, so a key
        is never left where no screen would find it."""
        for folder in (self.kept, self.temp):
            shutil.rmtree(folder.with_name(BANK + ".new"), ignore_errors=True)    # a move that never finished
        try:
            held = simplefin.load_access(self.hold)
            if not held:
                return
            if self.kept.is_dir():
                # Bank sync's folder is on the phone, so that is where its key goes. The held key is the newer one:
                # a key is only ever held from the moment SimpleFIN gives it until it has reached its place.
                if simplefin.load_access(self.kept / "data") != held:
                    simplefin.save_access(self.kept / "data", held)
                shutil.rmtree(self.hold, ignore_errors=True)
            elif not simplefin.is_connected(self.temp / "data"):
                simplefin.save_access(self.temp / "data", held)
        except (OSError, SimpleFinError):
            pass    # the page still starts. The key screen says where things stand.

    def _home(self, args: dict, notice: str = "") -> dict:
        self.info["bank"] = self._bank_state()
        return self._screen(phone_page.home(self.info, notice), "Money Check", home=True)

    def _demo(self, args: dict) -> dict:
        self.session.mkdir(parents=True, exist_ok=True)
        scratch = Path(tempfile.mkdtemp(prefix="demo-", dir=self.session))
        try:
            demo.write_csvs(scratch, demo.build_events())
            found = self._looked(sorted(str(f) for f in scratch.rglob("*.csv")))
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        return self._screen(phone_page.look_result(found, True, [], {}), "The demo")

    def _look(self, args: dict) -> dict:
        picked = args.get("files")
        if not isinstance(picked, list) or not picked:
            return self._home(args, "Pick one or more files first.")
        for folder in (self.files_dir, self.work):    # the last look's files. The new ones are still in incoming.
            shutil.rmtree(folder, ignore_errors=True)
        self.files, self.rules, self.choices = [], None, {}
        try:
            trouble = self._take_files(picked)
        except Exception:
            self._forget()    # whatever went wrong, none of the picked files stays behind
            raise
        finally:
            shutil.rmtree(self.incoming, ignore_errors=True)
        if trouble:
            self._forget()
            return self._screen(phone_page.problem("Those files did not load", [trouble]), "Did not load")
        if not self.files:
            self._forget()
            return self._screen(phone_page.problem("Those files did not load", [
                "A rules file was picked, but no bank or card file. Pick your CSV files together with it."]), "Did not load")
        return self._run_look()

    def _look_again(self, args: dict) -> dict:
        if not self.files:
            return self._home(args, "Those files are no longer in this page. Pick them again.")
        kinds, signs = {}, {}
        for n, f in enumerate(self.files):
            if args.get(f"kind:{n}") in KINDS:
                kinds[f["name"]] = args[f"kind:{n}"]
            if args.get(f"sign:{n}") in SIGNS:
                signs[f["name"]] = args[f"sign:{n}"]
        self.choices = {"kind": kinds, "sign": signs, "separate": bool(args.get("separate"))}
        return self._run_look()

    def _forget_command(self, args: dict) -> dict:
        return self._home(args, FORGOTTEN if self._forget() else NOT_CLEARED)

    def _computer(self, args: dict) -> dict:
        return self._screen(phone_page.on_computer(self.info), "Continue on your computer")

    def _about(self, args: dict) -> dict:
        def ms(value) -> int | None:    # what the page measured, or nothing: only a whole number under an hour is believed
            return value if type(value) is int and 0 < value < 3_600_000 else None

        self.info["unsaved"] = self.unsaved    # how saving stands now, not how it stood when the page started
        return self._screen(phone_page.about(self.info, ready_ms=ms(args.get("ready_ms")), look_ms=ms(args.get("look_ms"))),
                            "About this page")

    # ------------------------------------------------------------ bank sync: where things are

    @property
    def bank(self) -> Path:
        """The folder bank sync works in: on the phone when the person said to remember, in this page's memory when not."""
        return self.kept if self.kept.is_dir() else self.temp

    def _history(self) -> bool:
        """True when bank sync has brought in at least one transaction. Only looks: nothing is made or changed."""
        path = self.bank / "data" / DATABASE
        if not path.is_file():
            return False
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                return conn.execute("SELECT 1 FROM transactions LIMIT 1").fetchone() is not None
        except (sqlite3.Error, ValueError):
            return False    # not a database this page made: nothing to show from it

    def _bank_state(self) -> dict:
        """What the screens say about the connection. Nothing in it is a secret."""
        config, data = self.bank / "config", self.bank / "data"
        connected = simplefin.is_connected(data)
        return {"connected": connected, "remembered": self.kept.is_dir(),
                "held": simplefin.is_connected(self.hold), "loose": self.loose and connected, "history": self._history(),
                "accounts": len(simplefin.my_accounts(config)), "can_save": self.info.get("storage") != "off",
                "alone": self.info.get("alone"),
                # How saving stands: whether the page reaches the phone at all, whether the phone refused the last
                # save, and what it may then still hold that this page has removed.
                "reach": self.reach, "unsaved": self.unsaved, "left": self._left()}

    def _asked_today(self, asked) -> bool:
        return (isinstance(asked, dict) and asked.get("day") == self._today().isoformat()
                and type(asked.get("n")) is int and asked["n"] >= 0)

    def _asked(self) -> tuple[dict, int]:
        """The note, and how many requests to SimpleFIN are counted for today: the larger of what the note says
        and what this page remembers (the note may have been erased, or may not be kept at all)."""
        note = self._read_note()
        saved = note["asked"]["n"] if self._asked_today(note.get("asked")) else 0
        return note, max(saved, self.asked[1] if self.asked[0] == self._today().isoformat() else 0)

    def _set_asked(self, note: dict, n: int) -> None:
        day = self._today().isoformat()
        self.asked = (day, n)
        if self.info.get("storage") != "off":
            try:
                self.keep.mkdir(parents=True, exist_ok=True)
                (self.keep / NOTE).write_text(json.dumps({**note, "asked": {"day": day, "n": n}}), encoding="utf-8")
            except OSError:
                pass    # the count in this page's memory still holds

    def _count_ask(self) -> None:
        """Called before every request to SimpleFIN. Raises when this phone has asked enough for one day."""
        if self.ahead:
            self.ahead -= 1    # counted before this command began, and saved on the phone by now (count_ahead)
            return
        note, n = self._asked()
        if n >= ASKS_A_DAY:
            raise SimpleFinError(ENOUGH)
        self._set_asked(note, n + 1)

    def _most_asks(self, cmd, args: dict) -> int:
        """The most requests to SimpleFIN a command could send, as things stand. Only looks: nothing is changed."""
        if self.info.get("protected") is not True:
            return 0    # nothing is sent where the page's rules are not on
        connected = simplefin.is_connected(self.bank / "data")
        if cmd == "connect":
            text = "".join(str(args.get("token") or args.get("key") or "").split())
            return 1 if text and not text.lower().startswith("https://") else 0    # a token is traded. A key is only checked.
        if cmd == "accounts":
            return 1 if connected else 0
        if cmd == "bank":
            state = self._bank_state()
            return 1 if state["connected"] and not state["accounts"] and not state["history"] else 0    # it goes on to the accounts
        if cmd in ("sync", "accounts_save"):
            return SYNC_ASKS if connected else 0
        return 0

    def _count_ahead(self, args: dict) -> dict:
        """Count the requests a command could send before it runs. The page asks for this first, saves, and only
        then runs the command (phone/worker.mjs). So the phone has counted a request before it leaves, and a page
        that is closed or reloaded while one is on its way has still counted it. Whatever the command does not
        send after all comes off the count again when it is done (handle).

        Answers {"asks": how many were counted}. More than none also tells the page that a request may be on its
        way while that command runs, so the page does not offer to stop then: that could lose a key."""
        changed = self._give_back()    # counted ahead of a command that never came
        its = args.get("args")
        most = self._most_asks(args.get("cmd"), its if isinstance(its, dict) else {})
        k = 0
        if most:
            note, n = self._asked()
            k = max(0, min(most, ASKS_A_DAY - n))    # none when it is enough for today: the command says so itself
            if k:
                self._set_asked(note, n + k)
                self.ahead, changed = k, True
        return {"asks": k, **({"save": True} if changed and self.info.get("storage") != "off" else {})}

    def _give_back(self) -> bool:
        """Requests that were counted ahead and never sent come off the count again. True when there were any."""
        k, self.ahead = self.ahead, 0
        if not k:
            return False
        note, n = self._asked()
        self._set_asked(note, max(0, n - k))
        return True

    def _claim(self, token: str) -> str:
        self._count_ask()
        return self._claim_once(token)

    def _fetch(self, access: str, start: date | None = None, end: date | None = None, balances_only: bool = False) -> dict:
        self._count_ask()
        return self._fetch_once(access, start, end, balances_only)

    @staticmethod
    def _own_key(text: str) -> str:
        """A key the person saved earlier, checked for shape. Nothing is sent."""
        try:
            parts = simplefin._checked(text)
        except SimpleFinError:
            raise SimpleFinError(NOT_A_KEY) from None
        if not parts.username or not parts.password:
            raise SimpleFinError(NOT_A_KEY)
        return text

    def _status(self) -> dict:
        config, data = self.bank / "config", self.bank / "data"
        with closing(db.connect(data / DATABASE)) as conn:
            return simplefin.status(conn, data, config)

    # ------------------------------------------------------------ bank sync: commands

    def _bank(self, args: dict, notice: str = "") -> dict:
        """The way in: whichever screen comes next for this phone."""
        if self._stranded():
            return self._rescue_screen(notice)
        state = self._bank_state()
        if not state["connected"]:
            return self._money(args, notice or NO_KEY) if state["history"] else self._connect_screen(notice)
        if not state["accounts"] and not state["history"]:
            return self._accounts(args, notice)
        return self._money(args, notice)

    def _connect_screen(self, notice: str = "") -> dict:
        self.info["bank"] = self._bank_state()
        return self._screen(phone_page.connect(self.info, notice), "Connect my banks")

    def _reconnect(self, args: dict) -> dict:
        return self._connect_screen()

    @staticmethod
    def _move(source: Path, target: Path) -> None:
        """Bank sync's folder goes from one place to the other, whole or not at all."""
        if target.is_dir():
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        if not source.is_dir():
            target.mkdir()
            return
        staging = target.with_name(target.name + ".new")
        shutil.rmtree(staging, ignore_errors=True)
        try:
            shutil.copytree(source, staging)
            staging.replace(target)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)    # a half-made copy holds a copy of the key: it does not stay
            raise
        shutil.rmtree(source, ignore_errors=True)

    def _to_phone(self) -> None:
        """Remember on: bank sync's folder is the one saved on this phone. What this page had in memory moves there."""
        self._move(self.temp, self.kept)

    def _to_memory(self) -> None:
        """Remember off: what was saved on this phone moves into this page's memory, and is gone from the phone."""
        if self.kept.is_dir():
            shutil.rmtree(self.temp, ignore_errors=True)
            self._move(self.kept, self.temp)

    def _connect(self, args: dict) -> dict:
        if self.info.get("protected") is not True:
            return self._connect_screen()    # the screen says why there is nothing to fill in
        # Two boxes on the screen, one way of reading them: a key starts with https://, and anything else is a token.
        text = "".join(str(args.get("token") or args.get("key") or "").split())
        if not text:
            return self._connect_screen(NO_TOKEN)
        fresh = not text.lower().startswith("https://")
        try:
            access = self._claim(text) if fresh else self._own_key(text)    # one request, never tried twice
        except SimpleFinError as exc:
            said = str(exc)
            if not fresh:
                return self._connect_screen(said)    # a key that is not one: nothing was sent, and nothing changed to save
            return self._saved(lambda: self._connect_screen(said), said)
        # A token is used up by now, so its key is the only one there will be. From this line until its owner has
        # put it somewhere, it stays in this page's own memory, whatever happens to the files below. A key that was
        # pasted in is its owner's already.
        self.fresh = access if fresh else None
        self._changes("key")
        try:
            self._put_away(access, fresh, bool(args.get("remember")))
            self._note_banked()
            return self._saved(self._connected_screen)
        except Exception as exc:
            if not fresh:
                raise
            # Something failed after SimpleFIN answered. The answer to that is never "reload and try again": the
            # token cannot be tried again. It is a screen that still hands over the key (key_copy).
            self.last_error = "".join(traceback.format_tb(exc.__traceback__)) + type(exc).__name__    # never its own words
            return self._saved(self._rescue_screen)

    def _put_away(self, access: str, fresh: bool, remember: bool) -> None:
        """Put a key where bank sync works with it, and where the person said it should live."""
        can_save = self.info.get("storage") != "off"
        if fresh:
            # Before anything else is done with it, a new key goes where a reload will find it: whatever fails
            # after this, the phone is asked to keep it.
            self.loose = True
            if can_save:
                try:
                    simplefin.save_access(self.hold, access)
                    self.loose = False
                except (OSError, SimpleFinError):
                    pass    # nowhere to hold it: the screens say to copy it before closing the page
        # The box on the form is the whole of the choice: ticked, the key and the history live on this phone.
        # Not ticked, they live in this page's memory, also when they were on the phone before.
        if remember and can_save:
            self._to_phone()
        else:
            self._to_memory()
        simplefin.save_access(self.bank / "data", access)
        if not fresh:
            self.loose = False
            shutil.rmtree(self.hold, ignore_errors=True)    # an older key that was being held is not this one
        elif self.kept.is_dir():
            shutil.rmtree(self.hold, ignore_errors=True)    # it is on the phone with the history now
            self.loose = False

    def _connected_screen(self) -> dict:
        self.info["bank"] = self._bank_state()
        return {"next": {"cmd": "accounts", "busy": "Reading your accounts…"},
                **self._screen(phone_page.connected(self.info), "Connected")}

    def _stranded(self) -> bool:
        """True while a key SimpleFIN just gave is in this page's memory and is not the key bank sync works with:
        something failed before it could be put away (connect)."""
        if not self.fresh:
            return False
        try:
            return simplefin.load_access(self.bank / "data") != self.fresh
        except Exception:
            return True

    def _rescue_screen(self, notice: str = "") -> dict:
        """The screen that hands over a key SimpleFIN just gave, when something failed after that. Its “Copy my key”
        takes the key from this page's memory (key_copy), so it works whatever has become of the files.

        It says how saving stands: whether the phone has the key, as far as this page can tell, and if not, whether
        the page can ask the phone to hold it (key_hold). If even that cannot be worked out, the smallest screen
        that still has the button goes up. A key that cannot be had twice is never left behind an error."""
        try:
            held = not self._key_only_here()
            can_hold = not held and self.reach and self.info.get("storage") != "off"
            html = phone_page.key_rescue(notice, held=held, can_hold=can_hold, refused=self.unsaved)
        except Exception:
            html = phone_page.KEY_RESCUE_SMALLEST
        return self._screen(html, "Copy your key")

    def _key_only_here(self) -> bool:
        """True when a key SimpleFIN just gave may be nowhere but this page's memory, so that a reload could lose it."""
        try:
            if not self.fresh:
                return False
            if self.unsaved or not self.reach or self.info.get("storage") == "off":
                return True
            return not any(simplefin.load_access(folder) == self.fresh for folder in (self.hold, self.kept / "data"))
        except Exception:
            return True    # not known, so the careful answer

    def _not_saved(self, args: dict) -> dict:
        """The page asked the phone to save, and the phone did not (phone/worker.mjs). Whatever the last screen said
        about saving is not true, so this one takes its place.

        Nothing in this page's memory is given up: a key that was to be held is still in the folder the phone
        keeps, and the next save that works puts it on the phone after all. What the phone has now cannot be known.
        It may be what it had before, what it was just asked to keep, or some of each. So until a save works, the
        screens say what may be only in this page's memory, and what may still be stored on the phone."""
        self._note_refused()
        during = args.get("during")
        if during == "count_ahead":
            return {}                   # only the count was being saved. The command it was counted for is still to come.
        if during == "start":
            return self._home(args)     # the first screen says so itself, where there is something of the person's to lose
        left = self._left()
        notice = " ".join(words for words in (self._said, STILL_STORED.format(what=phone_page.LEFT[left]) if left else NOT_SAVED) if words)
        if (during == "connect" and not left and not self._stranded()
                and not simplefin.is_connected(self.bank / "data") and not self._history()):
            return self._connect_screen(notice)    # SimpleFIN gave no key, and there is nothing here to lose: back to the boxes
        return self._key_screen(args, notice)

    def _page_failed(self, args: dict) -> dict:
        """Something failed on the page outside this program (phone/worker.mjs, phone/app.js), and the page is about
        to tell its owner to reload. Before that it asked the phone to save what this page has, where the phone
        saves at all, so that a key the phone was to hold is on the phone first. `saved` says how that went.

        The answer is what to show: the screen that hands a key over, while a reload could still lose one, and
        the plain words when it could not."""
        if self.reach:
            if args.get("saved") is True:
                self.phone, self.unsaved = self._kept_files(), False
                self._no_doubt()
            else:
                self._note_refused()
        self._sent = None
        if self._key_only_here():
            return {"failed": True, **self._rescue_screen()}
        return {"ok": False, "error": BROKEN_BANK}

    def _key_hold(self, args: dict) -> dict:
        """From the screen that hands a key over: have this phone hold the key SimpleFIN just gave, so that a reload
        finds it. Where the key is already in the folder the phone keeps, this asks the phone once more to save."""
        if not self.fresh:
            return self._key_screen(args)    # no key is waiting to be put anywhere. That screen says where things stand.
        if not self.reach or self.info.get("storage") == "off":
            return self._rescue_screen(CANNOT_SAVE)
        try:
            if not any(simplefin.load_access(folder) == self.fresh for folder in (self.hold, self.kept / "data")):
                simplefin.save_access(self.hold, self.fresh)
        except Exception as exc:
            self.last_error = "".join(traceback.format_tb(exc.__traceback__)) + type(exc).__name__    # never its own words
            return self._rescue_screen(COULD_NOT_HOLD)
        return self._saved(lambda: self._key_screen(args, SAVED_AGAIN))

    def _save_again(self, args: dict) -> dict:
        """Ask the phone once more to take what this page has. The page saves after any answer that says to."""
        if not self.reach:
            return self._key_screen(args, CANNOT_SAVE)
        return self._saved(lambda: self._key_screen(args, SAVED_AGAIN))

    def _accounts(self, args: dict, notice: str = "") -> dict:
        """Ask SimpleFIN which accounts there are, and show the ones nobody has decided about."""
        config, data = self.bank / "config", self.bank / "data"
        if not simplefin.is_connected(data):
            return self._connect_screen(NO_KEY)
        try:
            simplefin.refresh_accounts(data, config, self._fetch)
        except SimpleFinError as exc:
            said = str(exc)
            return self._saved(lambda: self._screen(phone_page.bank_problem(self._bank_state(), said), "Could not read"), said)
        state = self._status()
        self.proposed = accounts_setup.propose(state["accounts"][:MAX_ACCOUNTS], simplefin.my_accounts(config))

        def screen() -> dict:
            self.info["bank"] = self._bank_state()
            return self._screen(phone_page.accounts(self.info, self.proposed, state["messages"], notice,
                                                    more=len(state["accounts"]) - len(self.proposed)), "Your accounts")
        return self._saved(screen)

    def _accounts_save(self, args: dict) -> dict:
        if not self.proposed:    # the page was reloaded since the screen was shown: ask SimpleFIN again
            return self._accounts(args)
        chosen = {row["sf"]: args[f"type:{n}"] for n, row in enumerate(self.proposed)
                  if args.get(f"type:{n}") in (*accounts_setup.KINDS, accounts_setup.SKIP)}
        try:
            made = accounts_setup.save(self.bank / "config", self.proposed, chosen)
        except SimpleFinError as exc:
            return self._accounts(args, str(exc))
        self.proposed = []
        if not simplefin.my_accounts(self.bank / "config"):
            return self._saved(lambda: self._money(args, "No account is being read."), "No account is being read.")
        if not made:
            return self._saved(lambda: self._money(args))    # nothing was added, so there is nothing new to ask for
        with closing(db.connect(self.bank / "data" / DATABASE)) as conn:
            db.set_meta(conn, "simplefin_matches_changed", "1")    # lets this sync run right away, as on a computer
            conn.commit()
        return self._sync(args)

    def _sync(self, args: dict) -> dict:
        config, data = self.bank / "config", self.bank / "data"
        if not simplefin.is_connected(data):
            return self._bank(args, NO_KEY)
        try:
            with closing(db.connect(data / DATABASE)) as conn:
                result = simplefin.sync(conn, data, config, config / "rules.json", force=True, today=self._today(),
                                        fetcher=self._fetch)
        except SimpleFinError as exc:
            said = str(exc)
            return self._saved(lambda: self._money(args, said), said)
        if result.get("skipped"):
            said = result["reason"]
        else:
            added, there = result["added"], result["already_here"]
            said = (f"{added:,} new transaction{'s' * (added != 1)}." if added else
                    "Nothing new since the last sync." if there else "Your banks sent no transactions.")
        return self._saved(lambda: self._money(args, said), said)

    def _read_money(self) -> tuple[dict, list[dict], dict | None, str]:
        """What sync has brought in: its record of the accounts, the accounts being read, and the look at their history
        (or the look's own words for why there is nothing to show)."""
        config = self.bank / "config"
        state = self._status()
        mine = simplefin.my_accounts(config)
        found, why = None, ""
        if self._history() and mine:
            try:
                found = look.from_synced(self.bank / "data" / DATABASE, mine, today=self._today(), work_dir=self.work)
            except ValueError as exc:
                why = str(exc)
            finally:
                shutil.rmtree(self.work, ignore_errors=True)
        return state, mine, found, why

    def _money(self, args: dict, notice: str = "") -> dict:
        """Balances, and the look at whatever history there is."""
        state, mine, found, why = self._read_money()
        self.info["bank"] = self._bank_state()
        return self._screen(phone_page.money(self.info, state, mine, found, why, notice), "My money")

    def _summary(self) -> tuple[str, str]:
        """The summary to paste into an AI chat, as the two boxes now stand, or why there is none."""
        state, _mine, found, why = self._read_money()
        if not found:
            return "", why
        return ai_summary.text(found, state, balances=self.ai["balances"], people=self.ai["people"],
                               repo=self.info.get("repo", "")), ""

    def _ask_ai(self, args: dict, notice: str = "") -> dict:
        """The summary, shown whole before it can be copied."""
        text, why = self._summary()
        self.info["bank"] = self._bank_state()
        return self._screen(phone_page.ask_ai(self.info, text, why, self.ai, notice), "Ask Claude")

    def _ask_ai_set(self, args: dict) -> dict:
        """The form on that screen: what the person wants added. It lasts for this visit and is not saved."""
        self.ai = {"balances": bool(args.get("balances")), "people": bool(args.get("people"))}
        return self._ask_ai(args)

    def _ai_copy(self, args: dict) -> dict:
        """The same text, for the person's own clipboard. Nothing but the summary is handed over: the key is not in it."""
        text, _why = self._summary()
        return {"copy": text} if text else self._ask_ai(args)

    def _key_screen(self, args: dict, notice: str = "") -> dict:
        if self._stranded():
            return self._rescue_screen(notice)
        self.info["bank"] = self._bank_state()
        return self._screen(phone_page.key(self.info, notice), "Key and data")

    def _key_copy(self, args: dict) -> dict:
        """The key itself, for the person's own clipboard. No screen is made of it."""
        access = self.fresh    # a key SimpleFIN just gave is the one to keep, wherever the files stand
        if not access:
            try:
                access = simplefin.load_access(self.bank / "data")
            except SimpleFinError:
                access = None
        return {"copy": access} if access else self._key_screen(args, NO_KEY)

    def _key_saved(self, args: dict) -> dict:
        """The person has put the key somewhere of their own: this phone stops holding it, and this page stops
        keeping a copy of its own on the side."""
        held, stranded = simplefin.is_connected(self.hold), self._stranded()
        shutil.rmtree(self.hold, ignore_errors=True)
        self.loose, self.fresh = False, None
        if self.hold.exists():
            notice = KEY_NOT_CLEARED
        elif stranded:
            notice = KEY_LET_GO
        else:
            notice = NOT_HELD if held else KEY_KEPT_HERE
        return self._saved(lambda: self._key_screen(args, notice))

    def _key_remember(self, args: dict) -> dict:
        """Keep the key and the bank history on this phone from now on."""
        if self.info.get("storage") == "off":
            return self._key_screen(args, CANNOT_SAVE)
        if not simplefin.is_connected(self.bank / "data"):
            return self._key_screen(args, NO_KEY)
        self._to_phone()
        shutil.rmtree(self.hold, ignore_errors=True)
        self.loose = False
        return self._saved(lambda: self._key_screen(args, REMEMBERED))

    def _key_unremember(self, args: dict) -> dict:
        """Take the key and the bank history off this phone. They stay in this page's memory until it closes."""
        self._to_memory()
        return self._saved(lambda: self._key_screen(args, NOT_REMEMBERED if not self.kept.exists() else KEY_NOT_CLEARED))

    def _key_forget(self, args: dict) -> dict:
        """Drop the key from this phone and this page. The history stays until it is erased."""
        self._changes("key")
        places = (self.kept / "data", self.temp / "data", self.hold)
        for folder in places:
            try:
                simplefin.access_path(folder).unlink()
            except OSError:
                pass
        leftovers = (self.hold, self.kept.with_name(BANK + ".new"), self.temp.with_name(BANK + ".new"))
        for folder in leftovers:
            shutil.rmtree(folder, ignore_errors=True)
        self.loose, self.fresh = False, None
        gone = not any(simplefin.is_connected(folder) for folder in places) and not any(folder.exists() for folder in leftovers)
        notice = KEY_NOT_CLEARED if not gone else KEY_FORGOTTEN if self.reach else KEY_FORGOTTEN_HERE
        return self._saved(lambda: self._key_screen(args, notice))

    def _erase(self, args: dict) -> dict:
        return self._screen(phone_page.erase(), "Erase everything")

    def _erase_go(self, args: dict) -> dict:
        """Remove the key, the bank history and every note this page saved, here and in its memory."""
        self._changes("key", "history")
        # The saved folder is this page's own, so everything in it goes, whatever it is called.
        for folder in (self.keep, self.temp.parent):
            for path in (list(folder.iterdir()) if folder.is_dir() else []):
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    try:
                        path.unlink()
                    except OSError:
                        pass
        # The count of today's requests goes from the phone with the rest. It stays in this page's memory until the
        # page is closed or reloaded.
        self.proposed, self.loose, self.fresh = [], False, None
        self._forget()
        gone = not any(folder.is_dir() and any(folder.iterdir()) for folder in (self.keep, self.temp.parent))
        self.info["visits"], self.info["banked"] = 0, False
        notice = NOT_ERASED if not gone else ERASED if self.reach else ERASED_HERE
        return self._saved(lambda: self._home(args, notice))
