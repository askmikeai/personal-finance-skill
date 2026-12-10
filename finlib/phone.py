"""What the phone page can do, one command at a time.

phone/app.js sends a command name and its details. Phone.handle answers with the next screen (phone_page.py).
Nothing here knows it is inside a browser, so all of it is tested with ordinary Python.

Two folders. `keep` is saved on the phone between visits. `session` lives only in the page's memory and is gone when
the page closes. In this version the only thing kept is a count of visits, which shows whether saving works on
this phone. The files a person picks stay in `session`, and so does every copy the look makes of them while it works.
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import traceback
from datetime import date
from pathlib import Path

from . import demo, look, phone_page

REPO = "https://github.com/askmikeai/personal-finance-skill"    # phone/build.py writes in the real one
NOTE = "phone.json"       # keep/: the count of visits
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
    def __init__(self, keep: str | Path, session: str | Path, *, build: dict | None = None):
        self.keep, self.session = Path(keep), Path(session)
        self.incoming = self.session / "incoming"    # the page writes each picked file here, under a number
        self.files_dir = self.session / "files"
        self.work = self.session / "work"            # the look's own copies, while it works
        self.info = {"repo": REPO, "commit": "", "version": "", "test": True,
                     "protected": None, "storage": "off", "visits": 0, **(build or {})}
        self.today: date | None = None
        self.files: list[dict] = []       # [{"name": ..., "path": Path}], in the order they were picked
        self.rules: Path | None = None
        self.choices: dict = {}           # {"kind": {name: ...}, "sign": {name: ...}, "separate": bool}
        self.last_error = ""              # for tests. Never shown: an error's own words can quote a file.
        self._commands = {"start": self._start, "home": self._home, "demo": self._demo, "look": self._look,
                          "look_again": self._look_again, "forget": self._forget_command,
                          "computer": self._computer, "about": self._about}

    # ------------------------------------------------------------ the one way in

    def handle(self, cmd: str, args: dict | None = None) -> dict:
        handler = self._commands.get(cmd)
        if handler is None:
            return {"ok": False, "error": UNKNOWN}
        try:
            return {"ok": True, **handler(args if isinstance(args, dict) else {})}
        except Exception:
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

    def _note_visit(self, can_save: bool) -> tuple[str, int]:
        """Count this visit in the saved folder. Returns ("kept" | "first" | "off", visits so far)."""
        if not can_save:
            return "off", 0
        note = self.keep / NOTE
        try:
            saved = json.loads(note.read_text(encoding="utf-8")) if note.is_file() else None
            before = saved.get("visits") if isinstance(saved, dict) else 0    # any other shape is not this page's note
            before = before if type(before) is int and before >= 0 else 0
            self.keep.mkdir(parents=True, exist_ok=True)
            note.write_text(json.dumps({"visits": before + 1, "last": self._today().isoformat()}), encoding="utf-8")
        except (OSError, ValueError):
            return "off", 0
        return ("kept" if before else "first"), before + 1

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
        return self._screen(phone_page.home(self.info), "Money Check", home=True, save=self.info["storage"] != "off",
                            links=phone_page.links(self.info))

    def _home(self, args: dict, notice: str = "") -> dict:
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
