"""What the phone page can do, one command at a time.

phone/app.js sends a command name and its details. Phone.handle answers with the next screen (phone_page.py).
Nothing here knows it is inside a browser, so all of it is tested with ordinary Python.

Two folders. `keep` is saved on the phone between visits. `session` lives only in the page's memory and is gone when
the page closes. The files a person picks stay in `session`, and so does every copy the look makes of them while it works.

Bank sync (SimpleFIN) keeps its files the way the computer version does, in a folder with config/ and data/ inside.
That folder is in `session` unless the person said "Remember on this phone", and then it is in `keep`: the key and
the bank history together. One thing is kept without being asked. A setup token works once, so the key SimpleFIN
gives for it is held in `keep` until the person says where it goes, so that a reload cannot lose it.

What `keep` always has is a small note: a count of visits, which shows whether saving works on this phone, how
many times this phone asked SimpleFIN today, and whether a key was ever used here (so that someone coming back is
shown the box for a key first, and someone new the box for a setup token).
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import tempfile
import traceback
from contextlib import closing
from datetime import date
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
REMEMBERED = "Your key and your bank history are now saved on this phone."
NOT_REMEMBERED = ("Your key and your bank history are off this phone. They stay in this page's memory until you close it, "
                  "so keep the key somewhere of your own.")
KEY_FORGOTTEN = "The key is forgotten on this phone. To switch it off for good, turn it off at SimpleFIN too."
KEY_NOT_CLEARED = "The key could not be removed from this phone. Close this page, then clear this site's data in the browser's settings."
ERASED = "Everything this page had saved on this phone is erased."
NOT_ERASED = "Not everything could be erased. Close this page, then clear this site's data in the browser's settings."
NOT_SAVED = ("This phone did not save that change, so it may be gone after a reload. Check that the phone has free "
             "space and that this is not a private window, then try again.")
BANK_COMMANDS = {"bank", "reconnect", "connect", "accounts", "accounts_save", "sync", "key", "key_copy", "key_saved",
                 "key_remember", "key_unremember", "key_forget", "erase", "erase_go", "not_saved",
                 "ask_ai", "ask_ai_set", "ai_copy"}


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
        self.asked = (None, 0)            # (day, requests to SimpleFIN that day), for a phone that cannot save the note
        self.incoming = self.session / "incoming"    # the page writes each picked file here, under a number
        self.files_dir = self.session / "files"
        self.work = self.session / "work"            # the look's own copies, while it works
        self.info = {"repo": REPO, "commit": "", "version": "", "test": True,
                     "protected": None, "storage": "off", "visits": 0, "banked": False, **(build or {})}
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
                          "not_saved": self._not_saved, "accounts": self._accounts,
                          "accounts_save": self._accounts_save, "sync": self._sync, "key": self._key_screen,
                          "key_copy": self._key_copy, "key_saved": self._key_saved, "key_remember": self._key_remember,
                          "key_unremember": self._key_unremember, "key_forget": self._key_forget,
                          "erase": self._erase, "erase_go": self._erase_go,
                          "ask_ai": self._ask_ai, "ask_ai_set": self._ask_ai_set, "ai_copy": self._ai_copy}

    # ------------------------------------------------------------ the one way in

    def handle(self, cmd: str, args: dict | None = None) -> dict:
        handler = self._commands.get(cmd)
        if handler is None:
            return {"ok": False, "error": UNKNOWN}
        try:
            return {"ok": True, **handler(args if isinstance(args, dict) else {})}
        except Exception as exc:
            if cmd in BANK_COMMANDS:
                # Where it failed, without the error's own words: those can quote an address, and an address can hold a key.
                self.last_error = "".join(traceback.format_tb(exc.__traceback__)) + type(exc).__name__
                # Whatever it had written before it failed is still saved: a new key above all.
                return {"ok": False, "error": BROKEN_BANK, "save": cmd != "not_saved"}
            self.last_error = traceback.format_exc()
            return {"ok": False, "error": BROKEN}

    def handle_json(self, cmd: str, args_json: str = "{}") -> str:
        """The same, with text on both sides: what the browser and Python pass each other most simply."""
        try:
            args = json.loads(args_json or "{}")
        except ValueError:
            return json.dumps({"ok": False, "error": UNKNOWN})
        return json.dumps(self.handle(cmd, args))

    # ------------------------------------------------------------ helpers

    def _today(self) -> date:
        return self.today or date.today()

    def _screen(self, html: str, title: str, **more) -> dict:
        return {"html": html, "title": title, **more}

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
        self.info["storage"], self.info["visits"] = self._note_visit(bool(args.get("can_save")))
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
                "accounts": len(simplefin.my_accounts(config)), "can_save": self.info.get("storage") != "off"}

    def _asked_today(self, asked) -> bool:
        return (isinstance(asked, dict) and asked.get("day") == self._today().isoformat()
                and type(asked.get("n")) is int and asked["n"] >= 0)

    def _count_ask(self) -> None:
        """Called before every request to SimpleFIN. Raises when this phone has asked enough for one day."""
        day = self._today().isoformat()
        note = self._read_note()
        saved = note["asked"]["n"] if self._asked_today(note.get("asked")) else 0
        n = max(saved, self.asked[1] if self.asked[0] == day else 0)
        if n >= ASKS_A_DAY:
            raise SimpleFinError(ENOUGH)
        self.asked = (day, n + 1)
        if self.info.get("storage") != "off":
            try:
                self.keep.mkdir(parents=True, exist_ok=True)
                (self.keep / NOTE).write_text(json.dumps({**note, "asked": {"day": day, "n": n + 1}}), encoding="utf-8")
            except OSError:
                pass    # the count in this page's memory still holds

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
            return {"save": True, **self._connect_screen(str(exc))}
        can_save = self.info.get("storage") != "off"
        if fresh:
            # The token is used up, so this key is the only one there will be. Before anything else is done with
            # it, it goes where a reload will find it: whatever fails after this line, the key is not lost.
            self.loose = True
            if can_save:
                try:
                    simplefin.save_access(self.hold, access)
                    self.loose = False
                except (OSError, SimpleFinError):
                    pass    # nowhere to hold it: the screens say to copy it before closing the page
        # The box on the form is the whole of the choice: ticked, the key and the history live on this phone.
        # Not ticked, they live in this page's memory, also when they were on the phone before.
        if args.get("remember") and can_save:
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
        self._note_banked()
        self.info["bank"] = self._bank_state()
        return {"save": True, "next": {"cmd": "accounts", "busy": "Reading your accounts…"},
                **self._screen(phone_page.connected(self.info), "Connected")}

    def _not_saved(self, args: dict) -> dict:
        """The page asked the phone to save a change, and the phone did not (phone/worker.mjs). Whatever the last
        screen said about saving is not true, so this one takes its place."""
        self.info["storage"] = "off"    # nothing more is promised to this phone on this visit
        if simplefin.is_connected(self.hold) and not self.kept.is_dir():
            self.loose = True           # the held key may not have reached the phone
            shutil.rmtree(self.hold, ignore_errors=True)
        if args.get("during") == "start":
            return self._home(args)     # only the count of visits was being saved. The About screen says saving is off.
        if simplefin.is_connected(self.bank / "data") or self._history():
            return self._key_screen(args, NOT_SAVED)
        return self._home(args, NOT_SAVED)

    def _accounts(self, args: dict, notice: str = "") -> dict:
        """Ask SimpleFIN which accounts there are, and show the ones nobody has decided about."""
        config, data = self.bank / "config", self.bank / "data"
        if not simplefin.is_connected(data):
            return self._connect_screen(NO_KEY)
        try:
            simplefin.refresh_accounts(data, config, self._fetch)
        except SimpleFinError as exc:
            return {"save": True, **self._screen(phone_page.bank_problem(self._bank_state(), str(exc)), "Could not read")}
        state = self._status()
        self.proposed = accounts_setup.propose(state["accounts"][:MAX_ACCOUNTS], simplefin.my_accounts(config))
        self.info["bank"] = self._bank_state()
        return {"save": True, **self._screen(phone_page.accounts(self.info, self.proposed, state["messages"], notice,
                                                                  more=len(state["accounts"]) - len(self.proposed)), "Your accounts")}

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
            return {"save": True, **self._money(args, "No account is being read.")}
        if not made:
            return {"save": True, **self._money(args)}    # nothing was added, so there is nothing new to ask for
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
            return {"save": True, **self._money(args, str(exc))}
        if result.get("skipped"):
            said = result["reason"]
        else:
            added, there = result["added"], result["already_here"]
            said = (f"{added:,} new transaction{'s' * (added != 1)}." if added else
                    "Nothing new since the last sync." if there else "Your banks sent no transactions.")
        return {"save": True, **self._money(args, said)}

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
        self.info["bank"] = self._bank_state()
        return self._screen(phone_page.key(self.info, notice), "Key and data")

    def _key_copy(self, args: dict) -> dict:
        """The key itself, for the person's own clipboard. No screen is made of it."""
        try:
            access = simplefin.load_access(self.bank / "data")
        except SimpleFinError:
            access = None
        return {"copy": access} if access else self._key_screen(args, NO_KEY)

    def _key_saved(self, args: dict) -> dict:
        """The person has put the key somewhere of their own: this phone stops holding it."""
        shutil.rmtree(self.hold, ignore_errors=True)
        self.loose = False
        return {"save": True, **self._key_screen(args, KEY_NOT_CLEARED if self.hold.exists() else NOT_HELD)}

    def _key_remember(self, args: dict) -> dict:
        """Keep the key and the bank history on this phone from now on."""
        if self.info.get("storage") == "off":
            return self._key_screen(args, CANNOT_SAVE)
        if not simplefin.is_connected(self.bank / "data"):
            return self._key_screen(args, NO_KEY)
        self._to_phone()
        shutil.rmtree(self.hold, ignore_errors=True)
        self.loose = False
        return {"save": True, **self._key_screen(args, REMEMBERED)}

    def _key_unremember(self, args: dict) -> dict:
        """Take the key and the bank history off this phone. They stay in this page's memory until it closes."""
        self._to_memory()
        return {"save": True, **self._key_screen(args, NOT_REMEMBERED if not self.kept.exists() else KEY_NOT_CLEARED)}

    def _key_forget(self, args: dict) -> dict:
        """Drop the key from this phone and this page. The history stays until it is erased."""
        places = (self.kept / "data", self.temp / "data", self.hold)
        for folder in places:
            try:
                simplefin.access_path(folder).unlink()
            except OSError:
                pass
        leftovers = (self.hold, self.kept.with_name(BANK + ".new"), self.temp.with_name(BANK + ".new"))
        for folder in leftovers:
            shutil.rmtree(folder, ignore_errors=True)
        self.loose = False
        gone = not any(simplefin.is_connected(folder) for folder in places) and not any(folder.exists() for folder in leftovers)
        return {"save": True, **self._key_screen(args, KEY_FORGOTTEN if gone else KEY_NOT_CLEARED)}

    def _erase(self, args: dict) -> dict:
        return self._screen(phone_page.erase(), "Erase everything")

    def _erase_go(self, args: dict) -> dict:
        """Remove the key, the bank history and every note this page saved, here and in its memory."""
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
        self.proposed, self.loose = [], False    # the count of today's requests stays in this page's memory
        self._forget()
        gone = not any(folder.is_dir() and any(folder.iterdir()) for folder in (self.keep, self.temp.parent))
        self.info["visits"], self.info["banked"] = 0, False
        return {"save": True, **self._home(args, ERASED if gone else NOT_ERASED)}
