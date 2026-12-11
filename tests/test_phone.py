"""The phone page's Python side: what it can do (finlib/phone.py) and its screens (finlib/phone_page.py).

Run with:  python3 -m unittest tests.test_phone   (every name and number in here is invented)
"""
import html as html_text
import json
import re
import shutil
import sys
import tempfile
import unittest
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import phone_bank  # noqa: E402
from finlib import accounts_setup, cancel_guide, db, demo, look, phone, phone_page, simplefin  # noqa: E402

TODAY = "2026-12-10"
# A bank file whose name and whose payee are both written as code.
CODE_NAME = "<img src=x onerror=alert(1)>.csv"        # a phone's browser can hold a file called this. Windows cannot.
AMPERSAND_NAME = "R&D 'card' onerror=alert(1).csv"    # every file system can, and it still has to be shown as plain words
CODE_FILE = "Date,Description,Amount\n" + "".join(
    f"2026-{m:02d}-01,PAYROLL ACME CORP,2500.00\n"
    f"2026-{m:02d}-05,<i id=code-mark>GYM</i> <img src=x onerror=alert(1)> CLUB,-31.17\n"
    f"2026-{m:02d}-12,CORNER GROCERY,-{40 + m}.10\n" for m in range(5, 12))
CARD = "Date,Description,Amount\n" + "".join(
    f"2026-{m:02d}-03,STREAMBOX MONTHLY,-13.49\n2026-{m:02d}-17,CORNER GROCERY,-{30 + m}.25\n" for m in range(5, 12))


def text_of(html: str) -> str:
    """The words on a screen, as a person reads them."""
    return re.sub(r"\s+", " ", html_text.unescape(re.sub(r"<[^>]+>", " ", html)))


def allowed_on_a_screen() -> dict[str, list[str]]:
    """The page's own list of what a screen may hold: {tag: [attributes]}, read from phone/screen.mjs."""
    source = (ROOT / "phone" / "screen.mjs").read_text(encoding="utf-8")
    found = re.search(r"/\* allowed:start \*/(.*?)/\* allowed:end \*/", source, re.DOTALL)
    return json.loads(found.group(1))


def boxes_on_a_screen() -> dict[str, dict[str, str]]:
    """The page's own list of the boxes a screen may hold: {name: what that box always says}."""
    source = (ROOT / "phone" / "screen.mjs").read_text(encoding="utf-8")
    found = re.search(r"/\* boxes:start \*/(.*?)/\* boxes:end \*/", source, re.DOTALL)
    return json.loads(found.group(1))


class Pieces(HTMLParser):
    """Every tag on a screen with the attributes it carries."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[str, dict]] = []
        self.other: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.found.append((tag, dict(attrs)))

    handle_startendtag = handle_starttag

    def handle_comment(self, data):
        self.other.append("comment")

    def handle_decl(self, decl):
        self.other.append("declaration")

    def handle_pi(self, data):
        self.other.append("instruction")


def pieces(html: str) -> Pieces:
    parser = Pieces()
    parser.feed(html)
    parser.close()
    return parser


def can_hold(folder: Path, name: str) -> bool:
    """Whether this computer's file system takes a file called that."""
    try:
        (folder / name).write_text("", encoding="utf-8")
        (folder / name).unlink()
        return True
    except OSError:
        return False


class PhoneCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="phone-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.phone = self.new_phone()

    def new_phone(self, **start) -> phone.Phone:
        p = phone.Phone(self.root / "keep", self.root / "session", build={"repo": "https://github.com/example/money", "commit": "abc1234def", "version": "9.9"})
        p.handle("start", {"protected": True, "can_save": True, "today": TODAY, **start})
        return p

    def pick(self, files: list[tuple[str, str]], p: phone.Phone | None = None) -> dict:
        """What the page does when files are picked: write each under a number, then say what they were called."""
        p = p or self.phone
        p.incoming.mkdir(parents=True, exist_ok=True)
        picked = []
        for n, (name, text) in enumerate(files):
            (p.incoming / str(n)).write_text(text, encoding="utf-8")
            picked.append({"slot": n, "name": name})
        return p.handle("look", {"files": picked})


class Start(PhoneCase):
    def test_a_visit_is_counted_where_the_phone_keeps_things(self):
        self.assertEqual((self.phone.info["storage"], self.phone.info["visits"]), ("first", 1))
        again = self.new_phone()
        self.assertEqual((again.info["storage"], again.info["visits"]), ("kept", 2))
        self.assertEqual(json.loads((self.root / "keep" / phone.NOTE).read_text(encoding="utf-8")), {"visits": 2, "last": TODAY})

    def test_a_phone_that_cannot_save_is_told_apart_and_nothing_is_written(self):
        shutil.rmtree(self.root / "keep")
        p = phone.Phone(self.root / "keep", self.root / "session")
        out = p.handle("start", {"can_save": False})
        self.assertTrue(out["ok"])
        self.assertFalse(out["save"])
        self.assertEqual(p.info["storage"], "off")
        self.assertFalse((self.root / "keep").exists())

    def test_a_damaged_note_does_not_stop_the_page(self):
        (self.root / "keep" / phone.NOTE).write_text("not json", encoding="utf-8")
        p = phone.Phone(self.root / "keep", self.root / "session")
        self.assertTrue(p.handle("start", {"can_save": True})["ok"])
        self.assertEqual(p.info["storage"], "off")

    def test_a_note_of_another_shape_is_not_believed_and_is_written_over(self):
        # Whatever is found where the note is kept, the page starts. Anything but this page's own note counts as none.
        note = self.root / "keep" / phone.NOTE
        for found in ("[]", '"x"', "null", "123", "true", "1.5", '{"visits": "7"}', '{"visits": true}', '{"visits": -3}',
                      '{"visits": 1.5}', '{"visits": [1]}', '{"visits": null}', "{}", '[{"visits": 9}]'):
            note.write_text(found, encoding="utf-8")
            p = phone.Phone(self.root / "keep", self.root / "session")
            out = p.handle("start", {"can_save": True, "today": TODAY})
            self.assertTrue(out["ok"], f"{found}: {p.last_error}")
            self.assertEqual((p.info["storage"], p.info["visits"]), ("first", 1), found)
            self.assertEqual(json.loads(note.read_text(encoding="utf-8")), {"visits": 1, "last": TODAY}, found)

    def test_the_first_screen_says_so_when_the_browser_is_not_applying_the_rules(self):
        on = self.new_phone(protected=True).handle("home")["html"]
        self.assertNotIn("safety rules", on)
        off = text_of(self.new_phone(protected=False).handle("home")["html"])
        self.assertIn("This browser is not applying this page's safety rules.", off)
        self.assertIn("the page still sends them nowhere, but the browser is not enforcing that here.", off)
        for unknown in (None, "yes", 1, "true"):
            words = text_of(self.new_phone(protected=unknown).handle("home")["html"])
            self.assertIn("The page could not check its safety rules in this browser, so bank sync is switched off.", words, repr(unknown))
        # It stays there on every return to the first screen, next to whatever else that screen has to say.
        p = self.new_phone(protected=False)
        words = text_of(p.handle("forget")["html"])
        self.assertIn("This browser is not applying this page's safety rules.", words)
        self.assertIn("Those files are forgotten.", words)

    def test_the_first_screen_says_what_it_is_and_what_still_needs_a_computer(self):
        out = self.phone.handle("home")
        words = text_of(out["html"])
        self.assertTrue(out["ok"] and out["home"])
        self.assertIn("Test version", words)
        self.assertIn("Nothing is sent anywhere, and nothing is saved.", words)
        self.assertIn("Your key and your bank data go only between this phone and SimpleFIN.", words)
        self.assertIn('data-cmd="bank">Connect my banks</button>', out["html"])
        self.assertIn("What still needs a computer", words)
        self.assertIn('<input type="file" name="files" multiple', out["html"])

    def test_the_first_screen_offers_no_bank_sync_where_the_rules_are_not_on(self):
        for protected in (False, None):
            html = self.new_phone(protected=protected).handle("home")["html"]
            self.assertNotIn('data-cmd="bank"', html, repr(protected))
            self.assertIn("Bank sync is switched off in this browser", text_of(html))
            self.assertIn('data-cmd="computer">Continue on your computer</button>', html)

    def test_the_test_label_comes_off_when_the_build_says_so(self):
        p = phone.Phone(self.root / "keep", self.root / "session", build={"test": False})
        self.assertNotIn("Test version", p.handle("home")["html"])


class Demo(PhoneCase):
    def test_the_demo_gives_the_figure_the_computer_version_gives(self):
        out = self.phone.handle("demo")
        self.assertTrue(out["ok"], self.phone.last_error)
        self.assertRegex(out["html"], r'class="figure">\$222 ')
        self.assertIn("Demo: made-up files, not anyone's accounts", text_of(out["html"]))
        self.assertNotIn("home", out)

    def test_the_demo_leaves_nothing_behind(self):
        self.phone.handle("demo")
        self.assertEqual([p.name for p in (self.root / "session").iterdir()], [])

    def test_no_screen_carries_styles_in_its_markup(self):
        # The page's rules forbid them. A bar's width travels as data-w and the page sets it.
        self.pick([("card.csv", CARD)])
        screens = [self.phone.handle(cmd)["html"] for cmd in ("home", "demo", "computer", "about")]
        screens.append(self.phone.handle("look_again", {})["html"])
        for html in screens:
            self.assertNotRegex(html, r"\sstyle=")
            self.assertNotRegex(html, r"<script|<style|\son[a-z]+=")
        self.assertIn("data-w=", screens[1])


class OwnFiles(PhoneCase):
    def demo_files(self) -> list[tuple[str, str]]:
        folder = self.root / "made-up"
        demo.write_csvs(folder, demo.build_events())
        return [(f.name, f.read_text(encoding="utf-8")) for f in sorted(folder.rglob("*.csv"))]

    def test_picked_files_are_read_then_read_another_way_then_forgotten(self):
        files = self.demo_files()
        out = self.pick(files)
        self.assertTrue(out["ok"], self.phone.last_error)
        self.assertIn("A quick look at your money", out["html"])
        self.assertRegex(out["html"], r'class="figure">\$222 ')
        self.assertEqual(len(self.phone.files), len(files))
        self.assertEqual(len({f["name"] for f in self.phone.files}), len(files), "two files with one name are both kept")
        self.assertFalse(self.phone.incoming.exists())
        self.assertEqual(out["html"].count("<legend>"), len(files))

        first, second = self.phone.files[0]["name"], self.phone.files[1]["name"]
        out = self.phone.handle("look_again", {"kind:0": "credit", "sign:1": "positive", "separate": "on"})
        self.assertTrue(out["ok"], self.phone.last_error)
        self.assertEqual(self.phone.choices, {"kind": {first: "credit"}, "sign": {second: "positive"}, "separate": True})
        self.assertIn('<option value="credit" selected>', out["html"])
        self.assertIn('<option value="positive" selected>', out["html"])
        self.assertIn('name="separate" checked', out["html"])

        out = self.phone.handle("forget")
        self.assertIn("Those files are forgotten.", out["html"])
        self.assertEqual(self.phone.files, [])
        self.assertFalse(self.phone.files_dir.exists())
        self.assertIn("Pick them again", self.phone.handle("look_again", {})["html"])

    def test_what_was_chosen_reaches_the_look(self):
        self.pick([("a.csv", CARD), ("b.csv", CARD), ("c.csv", CARD), ("rules.json", '{"rules": []}')])
        seen = {}

        def fake(inputs, **options):
            seen.update(options, inputs=inputs)
            raise ValueError("stopped by the test")

        with mock.patch.object(look, "run", fake):
            out = self.phone.handle("look_again", {"kind:0": "bank", "kind:1": "credit", "kind:2": "brokerage", "sign:0": "negative",
                                                   "sign:2": "positive", "sign:1": "sideways", "kind:9": "bank", "separate": "on"})
        self.assertIn("stopped by the test", out["html"])
        folder = self.phone.files_dir
        self.assertEqual(seen["inputs"], [str(folder / n) for n in ("a.csv", "b.csv", "c.csv")])
        self.assertEqual((seen["bank"], seen["card"], seen["invest"]), ([str(folder / "a.csv")], [str(folder / "b.csv")], [str(folder / "c.csv")]))
        self.assertEqual((seen["spending_negative"], seen["spending_positive"]), ([str(folder / "a.csv")], [str(folder / "c.csv")]))
        self.assertTrue(seen["separate"])
        self.assertEqual(seen["rules"], str(folder / "rules.json"))
        self.assertEqual(seen["today"].isoformat(), TODAY)

    def test_a_file_that_is_not_a_bank_file_gets_a_screen_that_says_so(self):
        out = self.pick([("notes.csv", "this is not,a bank file\n1,2\n")])
        self.assertTrue(out["ok"])
        words = text_of(out["html"])
        self.assertIn("These files could not be read", words)
        self.assertIn("notes.csv could not be read", words)
        self.assertNotIn(str(self.phone.files_dir), out["html"])

    def test_a_rules_file_is_used_and_one_alone_is_explained(self):
        out = self.pick([("card.csv", CARD), ("my rules.json", json.dumps({"rules": [{"match": "STREAMBOX", "name": "Streambox", "category": "Subscriptions"}]}))])
        self.assertTrue(out["ok"], self.phone.last_error)
        self.assertEqual(self.phone.rules.name, "my rules.json")
        self.assertEqual([f["name"] for f in self.phone.files], ["card.csv"])
        out = self.pick([("rules.json", '{"rules": []}')])
        self.assertIn("A rules file was picked, but no bank or card file.", text_of(out["html"]))
        self.assertEqual(self.phone.files, [])

    def test_a_broken_rules_file_is_explained_in_phone_words(self):
        out = self.pick([("card.csv", CARD), ("rules.json", "{not json")])
        words = text_of(out["html"])
        self.assertIn('The rules file "rules.json": could not be read as JSON', words)
        self.assertNotIn("--rules", words)

    def test_picking_again_replaces_what_was_picked_before(self):
        self.pick([("old.csv", CARD)])
        self.phone.handle("look_again", {"kind:0": "bank"})
        self.pick([("new.csv", CARD)])
        self.assertEqual([f["name"] for f in self.phone.files], ["new.csv"])
        self.assertEqual(self.phone.choices, {})
        self.assertEqual(sorted(p.name for p in self.phone.files_dir.iterdir()), ["new.csv"])

    def test_what_the_page_sends_is_checked(self):
        nothing = self.phone.handle("look", {})
        self.assertIn("Pick one or more files first.", nothing["html"])
        self.assertIn("Pick one or more files first.", self.phone.handle("look", {"files": "card.csv"})["html"])
        for bad in ([{"slot": 0, "name": "gone.csv"}], [{"slot": "0", "name": "x.csv"}], [{"slot": True, "name": "x.csv"}],
                    [{"slot": -1, "name": "x.csv"}], [{"slot": 10_000, "name": "x.csv"}], ["x.csv"], [{"name": "x.csv"}]):
            out = self.phone.handle("look", {"files": bad})
            self.assertTrue(out["ok"])
            self.assertIn("One of the files did not arrive. Pick them again.", text_of(out["html"]), bad)
            self.assertEqual(self.phone.files, [])
        out = self.phone.handle("look", {"files": [{"slot": n, "name": f"{n}.csv"} for n in range(phone.MAX_FILES + 1)]})
        self.assertIn(f"This page reads up to {phone.MAX_FILES} at a time.", text_of(out["html"]))
        with mock.patch.object(phone, "MAX_FILE", 10):
            out = self.pick([("big.csv", CARD)])
        self.assertIn('"big.csv" is larger than this page can read', text_of(out["html"]))
        self.assertEqual(self.phone.files, [])

    def test_the_files_together_have_a_limit_too(self):
        # Every picked file is held in the page's memory at once, so many files under the limit can still be too much.
        small = len(CARD.encode("utf-8"))
        large = small + CARD.count("\n")    # Windows writes two bytes at the end of each line
        self.assertGreater(small * 3, large * 2, "three never fit where two just do, whichever way the lines end")
        with mock.patch.object(phone, "MAX_TOTAL", large * 2):
            self.assertTrue(self.pick([("a.csv", CARD), ("b.csv", CARD)])["ok"])
            self.assertEqual(len(self.phone.files), 2)
            out = self.pick([("a.csv", CARD), ("b.csv", CARD), ("c.csv", CARD)])
        self.assertIn("Together those files are larger than this page can read", text_of(out["html"]))
        self.assertEqual(self.phone.files, [])
        self.assertFalse(self.phone.files_dir.exists())
        self.assertFalse(self.phone.incoming.exists())
        self.assertLessEqual(phone.MAX_FILE, phone.MAX_TOTAL)

    def test_a_file_that_is_not_a_bank_file_shows_only_the_start_of_its_lines(self):
        wide = ",".join(["x" * 100_000] * 8)    # one line of 800,000 letters, each field short enough to be read
        out = self.pick([("wide.csv", f"{wide}\n{wide}\n{wide}\n")])
        self.assertTrue(out["ok"], self.phone.last_error)
        self.assertIn("wide.csv could not be read", text_of(out["html"]))
        self.assertIn("x" * 200 + "…", out["html"])
        self.assertNotIn("x" * 201, out["html"])
        self.assertLess(len(out["html"]), 4000, "a screen does not grow with the file that could not be read")

    def test_picked_files_are_never_left_behind_when_taking_them_fails(self):
        with mock.patch.object(phone.shutil, "move", side_effect=RuntimeError("the phone ran out of room")):
            out = self.pick([("a.csv", CARD), ("b.csv", CARD)])
        self.assertEqual(out, {"ok": False, "error": phone.BROKEN})
        self.assertEqual(self.phone.files, [])
        self.assertFalse(self.phone.incoming.exists())
        self.assertFalse(self.phone.files_dir.exists())


class Hostile(PhoneCase):
    def test_a_name_and_a_payee_written_as_code_are_shown_as_plain_words(self):
        files = [(AMPERSAND_NAME, CODE_FILE)]
        if can_hold(self.root, CODE_NAME):    # the browser tests pick a file with this name on every run
            files.append((CODE_NAME, CARD))
        out = self.pick(files)
        self.assertTrue(out["ok"], self.phone.last_error)
        html = out["html"]
        self.assertNotIn("<img", html)
        self.assertNotIn("<i id=code-mark>", html)
        self.assertNotIn("R&D", html)
        self.assertGreaterEqual(html.count("R&amp;D "), 2)
        if len(files) == 2:
            self.assertGreaterEqual(html.count("&lt;img src=x onerror=alert(1)&gt;.csv"), 2)
        self.assertIn("&lt;/i&gt;", html.lower(), "the payee keeps its angle brackets, as text")
        self.assertNotIn("</i> <img", html.lower())

    def test_a_file_name_cannot_leave_the_folder_or_hide_another_file(self):
        used: set[str] = set()
        names = [phone.safe_name(n, i, used) for i, n in enumerate(
            ["../../etc/passwd.csv", "C:\\Users\\x\\card.csv", "card.csv", "CARD.CSV", "", "...", "a\x00b\tc.csv", "plain", "plain", "x" * 300 + ".csv", None])]
        self.assertEqual(names[:9], ["etc passwd.csv", "C Users x card.csv", "card.csv", "CARD (2).CSV", "file-5.csv", "file-6.csv", "a b c.csv", "plain", "plain (2)"])
        self.assertLessEqual(len(names[9]), 120)
        self.assertTrue(names[9].endswith(".csv"))
        self.assertEqual(names[10], "file-11.csv")
        for name in names:
            self.assertEqual((self.phone.files_dir / name).resolve().parent, self.phone.files_dir.resolve())
            self.assertNotRegex(name, r"[/\\:\x00-\x1f]")
        out = self.pick([("../../outside.csv", CARD), ("..\\..\\outside.csv", CARD)])
        self.assertTrue(out["ok"], self.phone.last_error)
        self.assertFalse((self.root / "outside.csv").exists())
        self.assertEqual(sorted(p.name for p in self.phone.files_dir.iterdir()), ["outside (2).csv", "outside.csv"])

    def test_a_name_that_is_not_valid_text_is_still_read(self):
        # JavaScript can hand over a name holding half of a character pair. No file system takes that as a name.
        for name in ("bad\ud83dname.csv", "\udc00", "\ud800\ud800.csv"):
            out = self.pick([(name, CARD)])
            self.assertTrue(out["ok"], self.phone.last_error)
            self.assertIn("A quick look at your money", out["html"])
            kept = self.phone.files[0]["name"]
            self.assertNotRegex(kept, "[\ud800-\udfff]")
            kept.encode("utf-8")
            json.loads(self.phone.handle_json("look_again", "{}"))["html"].encode("utf-8")

    def test_a_long_name_is_cut_to_what_the_page_can_hold_and_delete(self):
        # The folders in a page's memory list a name cut to 255 bytes, so a longer one can be written and never found
        # again to delete. A name is counted in bytes, and letters outside English take up to four each.
        used: set[str] = set()
        long_names = ["\u6f22" * 83 + ".csv", "\u6f22" * 100 + ".csv", "\U0001d518" * 116 + ".csv", "\u00e9" * 300 + ".csv",
                      "x" * 300 + ".csv", "\u6f22" * 100 + ".csv", "\u6f22" * 300, "x" * 200 + "." + "y" * 200]
        for n, name in enumerate(long_names):
            kept = phone.safe_name(name, n, used)
            self.assertLessEqual(len(kept.encode("utf-8")), phone.MAX_NAME_BYTES + len(" (40)"), kept)
            self.assertLessEqual(len(kept), phone.MAX_NAME + len(" (40)"))
            self.assertLessEqual(len(look._copy_name(999, Path(kept).stem).encode("utf-8")), 255, "and the copy the look makes of it")
            if name.endswith(".csv"):
                self.assertTrue(kept.endswith(".csv"), "a name that is cut still says what the file is: " + kept)
        self.assertEqual(len(used), len(long_names), "two long names that are cut the same are still told apart")
        out = self.pick([(name, CARD) for name in long_names[:3]])
        self.assertTrue(out["ok"], self.phone.last_error)
        self.assertIn("A quick look at your money", out["html"])
        self.assertFalse(self.phone.work.exists(), "the look's own copies are gone as soon as it is done")
        self.assertIn(phone.FORGOTTEN, self.phone.handle("forget")["html"])
        self.assertEqual([p.name for p in self.phone.session.iterdir()], [])

    def test_the_looks_copies_stay_in_the_pages_own_folder(self):
        # Not in the system's temporary folder, which "Forget these files" does not look in.
        with mock.patch.object(look.tempfile, "mkdtemp", wraps=tempfile.mkdtemp) as made:
            self.assertTrue(self.pick([("card.csv", CARD)])["ok"])
            self.assertTrue(self.phone.handle("look_again", {"kind:0": "credit"})["ok"])
            self.assertTrue(self.phone.handle("demo")["ok"])
        copies = [call for call in made.call_args_list if call.kwargs.get("prefix") == "money-look-"]
        self.assertEqual(len(copies), 3, "one working folder for each look")
        for call in copies:
            self.assertEqual(Path(call.kwargs["dir"]).resolve(), self.phone.work.resolve())
        for call in made.call_args_list:
            self.assertTrue(Path(call.kwargs["dir"]).resolve().is_relative_to(self.phone.session.resolve()), "nothing is made anywhere else")
        self.assertFalse(self.phone.work.exists())

    def test_forgetting_says_so_only_when_the_files_are_really_gone(self):
        self.pick([("card.csv", CARD)])
        with mock.patch.object(phone.shutil, "rmtree"):    # a folder that will not empty, as with a name the page cannot list
            out = self.phone.handle("forget")
        self.assertTrue(out["ok"])
        self.assertNotIn("forgotten", out["html"])
        self.assertIn(phone.NOT_CLEARED, text_of(out["html"]))
        self.assertTrue(self.phone.files_dir.exists())
        self.assertEqual(self.phone.files, [], "the page lets go of them all the same")
        self.assertIn(phone.FORGOTTEN, self.phone.handle("forget")["html"])
        self.assertFalse(self.phone.files_dir.exists())

    def test_forgetting_also_forgets_what_went_wrong(self):
        # An error's own words can quote a file. They are kept for the tests, and not after the files are forgotten.
        self.pick([("card.csv", CARD)])
        with mock.patch.object(phone.look, "run", side_effect=RuntimeError("STREAMBOX MONTHLY -13.49")):
            self.assertEqual(self.phone.handle("look_again", {}), {"ok": False, "error": phone.BROKEN})
        self.assertIn("STREAMBOX", self.phone.last_error)
        self.phone.handle("forget")
        self.assertEqual(self.phone.last_error, "")

    def test_an_error_is_never_shown_in_its_own_words(self):
        with mock.patch.object(phone.demo, "build_events", side_effect=RuntimeError("secret words from inside")):
            out = self.phone.handle("demo")
        self.assertEqual(out, {"ok": False, "error": phone.BROKEN})
        self.assertIn("secret words from inside", self.phone.last_error)
        self.assertEqual(self.phone.handle("no such thing"), {"ok": False, "error": phone.UNKNOWN})
        self.assertEqual(self.phone.handle("_forget"), {"ok": False, "error": phone.UNKNOWN})
        self.assertTrue(self.phone.handle("home", "not a dict")["ok"])

    def test_text_in_and_text_out(self):
        self.assertTrue(json.loads(self.phone.handle_json("home", "{}"))["ok"])
        self.assertTrue(json.loads(self.phone.handle_json("home", ""))["ok"])
        self.assertEqual(json.loads(self.phone.handle_json("home", "{not json")), {"ok": False, "error": phone.UNKNOWN})


class Screens(PhoneCase):
    def test_every_button_does_something_the_program_knows(self):
        self.pick([("card.csv", CARD)])
        screens = [self.phone.handle(cmd)["html"] for cmd in ("home", "demo", "computer", "about")]
        screens.append(self.phone.handle("look_again", {})["html"])
        screens.append(self.pick([("notes.csv", "not,a bank file\n1,2\n")])["html"])
        named = {cmd for html in screens for cmd in re.findall(r'data-cmd="([^"]+)"', html)}
        self.assertEqual(named - set(self.phone._commands), set())
        self.assertGreaterEqual(named, {"demo", "look", "look_again", "forget", "computer", "about", "home"})

    def every_screen(self) -> dict[str, str]:
        """One of each screen the program can make, with hostile files among those picked."""
        made: dict[str, str] = {}

        def keep(name: str, out: dict) -> None:
            self.assertTrue(out["ok"], f"{name}: {self.phone.last_error}")
            made[name] = out["html"]

        for cmd in ("home", "demo", "computer", "about"):
            keep(cmd, self.phone.handle(cmd))
        keep("about, with speeds", self.phone.handle("about", {"ready_ms": 3210, "look_ms": 900}))
        made.update(bank_screens(self, self.root / "bank"))
        keep("own files", self.pick([(AMPERSAND_NAME, CODE_FILE), ("card.csv", CARD),
                                     ("rules.json", json.dumps({"rules": [
                                         {"match": "STREAMBOX", "name": "<b>Streambox</b> <meta http-equiv=refresh>", "category": "Streaming & Media"},
                                         {"match": "<img src=x>", "name": "Skipped", "category": "<script>"}]}))]))
        self.assertIn("&lt;b&gt;Streambox&lt;/b&gt;", made["own files"], "a rule's own name reaches the screen, as plain words")
        keep("read another way", self.phone.handle("look_again", {"kind:0": "credit", "sign:1": "positive", "separate": "on"}))
        folder = self.root / "made-up"
        demo.write_csvs(folder, demo.build_events())
        keep("a year of files", self.pick([(f.name, f.read_text(encoding="utf-8")) for f in sorted(folder.rglob("*.csv"))]))
        keep("forgotten", self.phone.handle("forget"))
        # Windows has no file called this, so there the file's words carry the code alone. The browser tests pick
        # a file with a name like it on every run: in a browser the files live in the page's memory.
        coded = "<script>alert(1)</script>.csv"
        keep("not a bank file", self.pick([(coded if can_hold(self.root, phone.safe_name(coded, 0, set())) else "not a bank file.csv",
                                            "<meta http-equiv=refresh content=0>,<a href=x>\n1,2\n")]))
        keep("rules alone", self.pick([("rules.json", '{"rules": []}')]))
        keep("broken rules", self.pick([("card.csv", CARD), ("rules.json", "{not json <img src=x>")]))
        keep("too many", self.phone.handle("look", {"files": [{"slot": n, "name": f"{n}.csv"} for n in range(phone.MAX_FILES + 1)]}))
        keep("nothing picked", self.phone.handle("look", {}))
        for protected in (False, None):
            other = self.new_phone(protected=protected, can_save=False)
            keep(f"home, rules {protected}", other.handle("home"))
            keep(f"about, rules {protected}", other.handle("about"))
        return made

    def test_every_screen_holds_only_what_the_page_lets_through(self):
        # phone/screen.mjs shows a screen only if every tag and attribute on it is on its list. This is that list,
        # held against every screen the program makes, so a new piece is added there on purpose and not by accident.
        allowed = allowed_on_a_screen()
        boxes = boxes_on_a_screen()
        listed = phone_page.links(self.phone.info)
        used: dict[str, set[str]] = {}
        boxes_used: set[str] = set()
        for name, html in self.every_screen().items():
            found = pieces(html)
            self.assertEqual(found.other, [], name)
            for tag, attributes in found.found:
                self.assertIn(tag, allowed, f"{name}: <{tag}> is not on the list in phone/screen.mjs")
                self.assertLessEqual(set(attributes), set(allowed[tag]), f"{name}: <{tag}> carries an attribute that is not on the list")
                used.setdefault(tag, set()).update(attributes)
                if tag == "a":
                    self.assertEqual((attributes.get("target"), attributes.get("rel")), ("_blank", "noopener noreferrer"), name)
                    self.assertIn(attributes.get("href"), ("NOTICE.txt", *listed), f"{name}: a link to an address the program did not list")
                if "data-share" in attributes:
                    self.assertIn(attributes["data-share"], listed, name)
                if tag == "input":
                    # Each box is, in every particular, the box its name stands for (phone/screen.mjs, BOXES).
                    self.assertIn(attributes.get("name"), boxes, f"{name}: a box that is not on the list in phone/screen.mjs")
                    self.assertEqual({says: attributes.get(says) for says in ("type", "autocomplete", "class", "value")},
                                     {says: boxes[attributes["name"]].get(says) for says in ("type", "autocomplete", "class", "value")},
                                     f'{name}: the box "{attributes["name"]}"')
                    boxes_used.add(attributes["name"])
                if tag == "select":
                    self.assertRegex(attributes.get("name", ""), r"^(kind|sign|type):[0-9]{1,2}$", name)
                if "data-copy" in attributes:
                    self.assertIn(attributes["data-copy"], ("key_copy", "ai_copy"), name)
                if tag == "button":
                    self.assertIn(attributes.get("type"), ("button", "submit"), name)
                if "id" in attributes:
                    self.assertEqual((tag, attributes["id"]), ("section", "reread"), name)
        # And nothing is on the list that no screen uses: the list stays as short as the screens are.
        self.assertEqual({tag: sorted(attributes) for tag, attributes in used.items()}, {tag: sorted(a) for tag, a in allowed.items()},
                         "phone/screen.mjs lets through a tag or attribute that no screen uses. Take it off the list.")
        self.assertEqual(boxes_used, set(boxes), "phone/screen.mjs lets through a box that no screen uses. Take it off the list.")
        # The one box that arrives filled in holds the label a password manager files the key under, and the key's box hides what is typed.
        self.assertEqual({name: box["value"] for name, box in boxes.items() if "value" in box}, {"username": phone_page.USERNAME})
        self.assertEqual(boxes["key"]["type"], "password")

    def test_the_page_is_told_every_address_a_screen_can_link_to(self):
        # The page shows no screen holding a link to anywhere else, so a link cannot be slipped in by a file.
        out = phone.Phone(self.root / "keep", self.root / "session", build={"repo": "https://github.com/example/money"}).handle("start", {})
        self.assertEqual(out["links"], phone_page.links({"repo": "https://github.com/example/money"}))
        self.assertIn("https://github.com/example/money", out["links"])
        self.assertGreater(len(out["links"]), 20)
        for address in out["links"]:
            self.assertRegex(address, r"^https://[a-z0-9.-]+(/[A-Za-z0-9._~/?=&%#+-]*)?$", "plain https, with nothing a file could have written")
        self.assertNotIn("links", self.phone.handle("home"), "it is said once, at the start")
        # Every cancel page the look can show is on it, whatever the charge is called and however it is paid.
        table = {entry[3] for entry in cancel_guide._GUIDE if entry[3]}
        self.assertLessEqual(table | {cancel_guide.PAYPAL_URL}, set(out["links"]))
        for key in ("netflix", "spotify", "godaddy|999", "no such merchant", "rent"):
            for via_paypal in (False, True):
                url = cancel_guide.lookup(key, via_paypal).get("url")
                self.assertTrue(url is None or url in out["links"], (key, via_paypal, url))

    def test_the_computer_screen_names_the_real_address(self):
        html = self.phone.handle("computer")["html"]
        self.assertIn('href="https://github.com/example/money"', html)
        self.assertIn('data-share="https://github.com/example/money"', html)
        self.assertIn("what is safe to spend", html)
        self.assertNotIn("Bank sync with SimpleFIN", html, "bank sync is on the phone now")
        self.assertNotIn("home", self.phone.handle("computer"))

    def test_the_about_screen_says_what_is_true_on_this_phone(self):
        words = text_of(self.phone.handle("about")["html"])
        self.assertIn("This browser is applying the page's safety rules.", words)
        self.assertIn("the browser refuses any request this page makes to anywhere but two places: this site, where the "
                      "page's own files are, and SimpleFIN", words)
        self.assertIn("your key and your bank data go only between this phone and SimpleFIN", words)
        self.assertIn("This looks like a first visit, or the phone cleared what the page had saved.", words)
        self.assertIn("The phone took the page's last save.", words)
        self.assertIn("Not affiliated with SimpleFIN or any bank.", words)
        self.assertIn("Version 9.9 · abc1234.", words)
        self.assertIn("Nothing from the files you pick is ever saved.", words)
        self.assertIn("saved only if you choose “Remember on this phone”", words)
        self.assertIn("stored without extra encryption", words)
        self.assertIn("the phone holds the new key until you say where it should live", words)
        self.assertIn('<a href="NOTICE.txt" target="_blank" rel="noopener noreferrer">Open-source notices</a>', self.phone.handle("about")["html"])
        self.assertIn("This phone kept a note from an earlier visit (visit 2), and it took the page's last save.",
                      text_of(self.new_phone().handle("about")["html"]))
        words = text_of(self.new_phone(protected=False, can_save=False).handle("about")["html"])
        self.assertIn("This browser is not applying the page's safety rules.", words)
        self.assertIn("Bank sync is switched off in this browser.", words)
        self.assertIn("On this visit the page could not open its storage on this phone, so it is saving nothing here.", words)
        self.assertNotIn("took the page's last save", words)
        for unknown in (None, "yes", 1):
            words = text_of(self.new_phone(protected=unknown).handle("about")["html"])
            self.assertIn("The page could not check whether this browser is applying its safety rules.", words, repr(unknown))
            self.assertIn("Bank sync stays switched off until the check passes.", words)

    def test_the_about_screen_says_how_saving_stands_now_not_how_it_stood_at_the_start(self):
        # The phone refuses a save partway through a visit, and later takes one. Each time the screen says what is so.
        p = self.new_phone()
        self.assertIn("it took the page's last save", text_of(p.handle("about")["html"]))
        p.handle("not_saved", {"during": "start"})
        words = text_of(p.handle("about")["html"])
        self.assertIn("This phone did not take the page's last save, so what it has stored may not match what the page shows.", words)
        self.assertNotIn("took the page's last save", words.replace("did not take the page's last save", ""))
        self.assertTrue(p.handle("save_again")["save"])
        self.assertIn("it took the page's last save", text_of(p.handle("about")["html"]), "the next command means the save went through")
        # A note that came back damaged: the page reaches the phone's storage, and adds nothing of its own to it.
        (self.root / "keep" / phone.NOTE).write_text("not json", encoding="utf-8")
        words = text_of(self.new_phone().handle("about")["html"])
        self.assertIn("The note this page keeps on this phone could not be read.", words)
        self.assertNotIn("could not open its storage", words)

    def test_the_about_screen_says_what_the_limit_on_requests_is_worth(self):
        words = text_of(self.phone.handle("about")["html"])
        self.assertIn(f"The page stops after {phone.ASKS_A_DAY} requests to SimpleFIN in a day. That count is a courtesy, kept in "
                      "the note on this phone: it starts again in a private window, or when the page is reloaded after "
                      "“Erase everything”. SimpleFIN keeps its own limit.", words)

    def test_the_about_screen_shows_the_speed_the_page_measured(self):
        plain = self.phone.handle("about")["html"]
        self.assertNotIn("Speed on this phone", plain)
        words = text_of(self.phone.handle("about", {"ready_ms": 3210, "look_ms": 1449})["html"])
        self.assertIn("Speed on this phone", words)
        self.assertIn("This time the page was ready 3.2 seconds after it was opened.", words)
        self.assertIn("The last look took 1.4 seconds.", words)
        self.assertIn("It is not saved or sent.", words)
        words = text_of(self.phone.handle("about", {"ready_ms": 940, "look_ms": None})["html"])
        self.assertIn("ready 0.9 seconds after", words)
        self.assertNotIn("The last look", words)

    def test_only_a_whole_number_of_milliseconds_is_believed_as_a_speed(self):
        plain = self.phone.handle("about")["html"]
        for bad in ("<b>9</b>", "3210", 3210.5, True, -4, 0, 3_600_000, 10 ** 30, None, [3210], {"ms": 1}):
            self.assertEqual(self.phone.handle("about", {"ready_ms": bad, "look_ms": bad})["html"], plain, repr(bad))

    def test_an_address_from_the_build_is_escaped(self):
        p = phone.Phone(self.root / "keep", self.root / "session", build={"repo": 'https://x.example/"><img src=x>'})
        for cmd in ("computer", "about"):
            self.assertNotIn("<img", p.handle(cmd)["html"])


class PhoneWords(unittest.TestCase):
    """The look explains itself in command-line options. A phone has none, so each of those sentences is reworded."""

    def test_each_sentence_that_names_an_option_is_reworded(self):
        said = {
            'One of the two is the wrong way round. Try --spending-negative "card.csv", or leave the option out.':
                'One of the two is the wrong way round. Read "card.csv" the other way under “Change how a file was read”, below, or set it back to “As guessed”.',
            '(most of them are). If that is backwards, add --spending-positive "card.csv".':
                "(most of them are). If that is backwards, read it the other way under “Change how a file was read”, below.",
            'read the wrong way round. Run it again with --spending-negative "card.csv" and see which reading makes sense.':
                'read the wrong way round. Read "card.csv" the other way under “Change how a file was read”, below, and see which reading makes sense.',
            'which this look does not read. If it is a bank account, add --bank "broker.csv".':
                "which this look does not read. If it is a bank account, say so under “Change how a file was read”, below.",
            '--rules "rules.json": there is no list of rules in it.': 'The rules file "rules.json": there is no list of rules in it.',
            '--card "x.csv" does not match any of the files given.': '"x.csv" does not match any of the files that were read.',
            "Nothing here names an option.": "Nothing here names an option.",
        }
        for before, after in said.items():
            self.assertEqual(phone_page.reword(before), after)

    def test_the_look_has_no_option_wording_this_file_does_not_know(self):
        source = (ROOT / "finlib" / "look.py").read_text(encoding="utf-8")
        found = Counter(re.findall(r"--(?:spending-|rules|bank|card|invest|[a-z]+)", source))
        self.assertEqual(dict(found), {"--spending-": 5, "--rules": 3, "--bank": 2, "--card": 1, "--invest": 1},
                         "finlib/look.py names a command-line option in a new place. Give it phone wording in "
                         "finlib/phone_page.py (_REWORD), add it to the test above, then update this count.")


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- bank sync

BANK_DAY = phone_bank.TODAY.isoformat()
SECRETS = (phone_bank.PASSWORD, phone_bank.USER, phone_bank.KEY, phone_bank.TOKEN, "MADE-UP-TOKEN")
CODE_ACCOUNT = '<img src=x onerror=alert(1)> "Checking" & <script>alert(2)</script>'
CODE_ORG = "<b>Bank</b> & Sons"
CODE_MESSAGE = "<b>Sign in again</b> at Example Bank <img src=x onerror=alert(3)>"
EUROS = {"id": "ACT-EUR", "conn_id": "c0", "name": "Holiday <i>Fund</i>", "currency": "EUR", "balance": "90.00",
         "balance-date": 1795000000, "transactions": []}
CODED = {"rename": {"Wells Fargo Checking 1234": CODE_ACCOUNT}, "orgs": {"Capital One": CODE_ORG},
         "errlist": [{"code": "con.auth", "msg": CODE_MESSAGE, "conn_id": "c9"}], "extra": [EUROS]}
UNREACHABLE = "Couldn't reach SimpleFIN. Check your internet connection and try again."


def bank_phone(root: Path, *, claims: list | None = None, fetches: list | None = None, shape: dict | None = None,
               fetcher=None, **start) -> phone.Phone:
    """A phone page whose SimpleFIN is the made-up bank (tests/phone_bank.py). Nothing here reaches a network."""
    p = phone.Phone(root / "keep", root / "session", build={"repo": "https://github.com/example/money"},
                    claimer=phone_bank.claimer(claims), fetcher=fetcher or phone_bank.fetcher(fetches, **(shape or {})))
    out = p.handle("start", {"protected": True, "can_save": True, "today": BANK_DAY, **start})
    assert out["ok"], p.last_error
    return p


def connect_and_read(p: phone.Phone, **form) -> dict:
    """What a person does the first time: paste the token, say what each account is, and arrive at their money."""
    out = p.handle("connect", {"token": phone_bank.TOKEN, **form})
    assert out["ok"] and out["next"] == {"cmd": "accounts", "busy": "Reading your accounts…"}, p.last_error
    assert p.handle("accounts")["ok"], p.last_error
    out = p.handle("accounts_save", {})
    assert out["ok"], p.last_error
    return out


def files_in(folder: Path) -> list[str]:
    return sorted(str(f.relative_to(folder)).replace("\\", "/") for f in folder.rglob("*") if f.is_file()) if folder.exists() else []


def unreachable(*args, **kwargs):
    raise simplefin.SimpleFinError(UNREACHABLE)


def bank_screens(case: unittest.TestCase, root: Path) -> dict[str, str]:
    """One of each bank screen, from a made-up bank whose names and messages are written as code."""
    made: dict[str, str] = {}

    def keep(name: str, p: phone.Phone, cmd: str, args: dict | None = None) -> None:
        out = p.handle(cmd, args or {})
        case.assertTrue(out["ok"], f"{name}: {p.last_error}")
        case.assertNotIn(name, made)
        made[name] = out["html"]

    p = bank_phone(root / "main", shape=CODED)
    keep("bank: connect", p, "bank")
    keep("bank: nothing pasted", p, "connect")
    keep("bank: connected", p, "connect", {"token": phone_bank.TOKEN})
    keep("bank: accounts", p, "accounts")
    keep("bank: money", p, "accounts_save")
    keep("bank: summary for an AI chat", p, "ask_ai")
    keep("bank: summary, with more in it", p, "ask_ai_set", {"balances": "on", "people": "on"})
    keep("bank: accounts, all set", p, "accounts")
    keep("bank: synced too soon", p, "sync")
    keep("bank: key, held", p, "key")
    keep("bank: key, remembered", p, "key_remember")
    keep("bank: home, connected", p, "home")
    keep("bank: connect, remembered", p, "reconnect")
    keep("bank: key, off the phone", p, "key_unremember")
    keep("bank: erase?", p, "erase")
    keep("bank: key forgotten", p, "key_forget")
    keep("bank: money without a key", p, "bank")
    keep("bank: home, history only", p, "home")
    keep("bank: erased", p, "erase_go")
    private = bank_phone(root / "private", can_save=False)
    keep("bank: connect, cannot save", private, "bank")
    keep("bank: connected, cannot save", private, "connect", {"token": phone_bank.TOKEN})
    keep("bank: key, cannot save", private, "key")
    keep("bank: summary, nothing to put in it", private, "ask_ai")
    offline = bank_phone(root / "offline", fetcher=unreachable)
    offline.handle("connect", {"token": phone_bank.TOKEN})
    keep("bank: could not read", offline, "accounts")
    empty = bank_phone(root / "empty", fetcher=lambda *a, **k: {"errlist": [], "connections": [], "accounts": []})
    empty.handle("connect", {"key": phone_bank.KEY})
    keep("bank: no accounts yet", empty, "accounts")
    unsaved = bank_phone(root / "unsaved")
    unsaved.handle("connect", {"token": phone_bank.TOKEN, "remember": "on"})
    keep("bank: the phone did not save", unsaved, "not_saved", {"during": "connect"})
    keep("bank: the phone saved after all", unsaved, "save_again")
    unsaved.handle("accounts")
    unsaved.handle("accounts_save", {})
    unsaved.handle("not_saved", {"during": "accounts_save"})
    keep("bank: money, not saved", unsaved, "bank")
    keep("bank: home, not saved", unsaved, "home")
    keep("bank: about, not saved", unsaved, "about")
    unsaved.handle("key_forget")
    keep("bank: forgetting was not saved", unsaved, "not_saved", {"during": "key_forget"})
    keep("bank: home, the key may still be stored", unsaved, "home")
    keep("bank: money, the key may still be stored", unsaved, "bank")
    unsaved.handle("erase_go")
    keep("bank: erasing was not saved", unsaved, "not_saved", {"during": "erase_go"})
    keep("bank: home, erasing was not saved", unsaved, "home")
    held = bank_phone(root / "held")
    held.handle("connect", {"token": phone_bank.TOKEN})
    keep("bank: holding was not saved", held, "not_saved", {"during": "connect"})
    held.handle("accounts")
    held.handle("accounts_save", {})
    held.handle("not_saved", {"during": "accounts_save"})
    keep("bank: money, holding was not saved", held, "bank")
    held.handle("key_saved")
    keep("bank: letting go was not saved", held, "not_saved", {"during": "key_saved"})
    refused = bank_phone(root / "refused")
    refused.handle("connect", {"token": "bm90IGEgcmVhbCB0b2tlbg=="})
    keep("bank: a refused token, not saved", refused, "not_saved", {"during": "connect"})
    stranded = bank_phone(root / "stranded")

    def fails(*args, **kwargs):
        raise OSError("no room")
    stranded._to_memory = fails
    keep("bank: copy your key", stranded, "connect", {"token": phone_bank.TOKEN})
    keep("bank: copy your key, not saved", stranded, "not_saved", {"during": "connect"})
    keep("bank: copy your key, saved after all", stranded, "key_hold")
    shutil.rmtree(stranded.hold)
    keep("bank: copy your key, not held yet", stranded, "key")
    lost = bank_phone(root / "lost", can_save=False)
    lost._to_memory = fails
    keep("bank: copy your key, cannot save", lost, "connect", {"token": phone_bank.TOKEN})
    keep("bank: copy your key, cannot hold", lost, "key_hold")
    case.assertNotIn("bank: copy your key, smallest", made)
    made["bank: copy your key, smallest"] = phone_page.KEY_RESCUE_SMALLEST
    # A page that could not make sure it is the only open tab: it saves nothing, and says why.
    unlocked = bank_phone(root / "unlocked", alone=False)
    keep("bank: home, not the only tab for sure", unlocked, "home")
    keep("bank: about, not the only tab for sure", unlocked, "about")
    keep("bank: connect, not the only tab for sure", unlocked, "bank")
    nowhere = bank_phone(root / "nowhere", can_save=False)
    nowhere.handle("connect", {"key": phone_bank.KEY})
    keep("bank: key of ones own, cannot save", nowhere, "key")
    keep("bank: forgotten, cannot save", nowhere, "key_forget")
    keep("bank: erased, cannot save", nowhere, "erase_go")
    for protected in (False, None):
        keep(f"bank: connect, rules {protected}", bank_phone(root / f"rules-{protected}", protected=protected), "bank")
    return made


class BankCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="phone-bank-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.claims: list = []
        self.fetches: list = []
        self.keep, self.session = self.root / "keep", self.root / "session"
        self.phone = self.again()

    def again(self, **more) -> phone.Phone:
        """The page, opened (or reloaded) on the same phone."""
        return bank_phone(self.root, claims=self.claims, fetches=self.fetches, **more)

    def reload(self, **more) -> phone.Phone:
        """Closing or reloading the page empties its memory. What the phone saved is all that is left."""
        shutil.rmtree(self.session, ignore_errors=True)
        return self.again(**more)

    def words(self, cmd: str, args: dict | None = None, p: phone.Phone | None = None) -> str:
        p = p or self.phone
        out = p.handle(cmd, args or {})
        self.assertTrue(out["ok"], p.last_error)
        return text_of(out["html"])


class BankConnect(BankCase):
    def test_the_connect_screen_has_a_box_for_a_token_and_a_box_for_a_key_both_empty(self):
        out = self.phone.handle("bank")
        self.assertEqual(out["title"], "Connect my banks")
        boxes = [attributes for tag, attributes in pieces(out["html"]).found if tag == "input"]
        self.assertEqual([(b["type"], b["name"], b.get("autocomplete"), b.get("value")) for b in boxes],
                         [("text", "token", "off", None), ("checkbox", "remember", None, None),
                          ("text", "username", "username", "SimpleFIN key"), ("password", "key", "current-password", None),
                          ("checkbox", "remember", None, None)])
        self.assertTrue(all("checked" not in b for b in boxes), "Remember is off until its owner switches it on")
        words = text_of(out["html"])
        self.assertIn("It costs $1.50 a month, paid to SimpleFIN.", words)
        self.assertIn("It can only read: it has no way to move money.", words)
        self.assertIn("This page is not part of SimpleFIN or of any bank.", words)
        self.assertIn(f'href="{simplefin.BRIDGE_URL}"', out["html"])
        self.assertEqual((self.claims, self.fetches), ([], []), "looking at the screen asks SimpleFIN nothing")
        self.assertLess(out["html"].index('name="token"'), out["html"].index('name="key"'), "someone new is offered the token box first")

    def test_the_connect_screen_promises_only_what_the_page_does(self):
        words = self.words("bank")
        # Remember off is not quite "nothing on this phone": a key from a token is held there until its owner places it.
        self.assertIn("Off: your key and your bank history stay in this page's memory and are gone when you close it. "
                      "One exception: a key from a setup token is held on this phone until you say where it should live.", words)
        # While it waits for SimpleFIN the page offers no way to stop (phone/app.js, and the browser test holds it to that).
        self.assertIn("After you tap Connect, keep this page open until it answers. While it waits for SimpleFIN it does not "
                      "offer to stop, because closing or reloading the page then can leave the token used with no key to show "
                      "for it. If that happens, switch that connection off at SimpleFIN and make a new token.", words)
        self.assertNotIn("until it says Connected", words)

    def test_a_token_is_traded_once_and_the_key_is_held_until_its_owner_decides(self):
        out = self.phone.handle("connect", {"token": f"  {phone_bank.TOKEN[:20]}\n {phone_bank.TOKEN[20:]} "})
        self.assertTrue(out["ok"] and out["save"], "the phone saves the key before anything else is asked")
        self.assertEqual(out["next"], {"cmd": "accounts", "busy": "Reading your accounts…"})
        self.assertEqual((self.claims, self.fetches), ([phone_bank.TOKEN], []), "one request, and the accounts are a step of their own")
        # Remember was not ticked: nothing of bank sync is saved on the phone but the key being held.
        self.assertEqual(files_in(self.keep), ["hold/simplefin_access", phone.NOTE])
        self.assertEqual(simplefin.load_access(self.keep / "hold"), phone_bank.KEY)
        self.assertEqual(simplefin.load_access(self.session / "bank" / "data"), phone_bank.KEY)
        words = self.words("accounts")
        self.assertIn("Save your key", words)
        self.assertIn("This phone is holding it for now, so that a reload cannot lose it.", words)
        for label in ("Remember on this phone", "Copy my key", "I saved it myself. Stop holding it."):
            self.assertIn(label, words)

    def test_remember_puts_the_key_and_the_history_on_the_phone_and_holds_nothing(self):
        words = text_of(connect_and_read(self.phone, remember="on")["html"])
        self.assertNotIn("Save your key", words, "its owner has already said where it lives")
        self.assertEqual(simplefin.load_access(self.keep / "bank" / "data"), phone_bank.KEY)
        self.assertIn("bank/data/finances.db", files_in(self.keep))
        self.assertNotIn("hold/simplefin_access", files_in(self.keep))
        self.assertEqual(files_in(self.session / "bank"), [])
        # Closed and opened again, it is all still there, and nothing is asked of SimpleFIN to show it.
        asked = len(self.fetches)
        again = self.reload()
        words = self.words("bank", p=again)
        self.assertIn("My money", words)
        self.assertIn("Subscriptions found", words)
        self.assertEqual(len(self.fetches), asked)
        self.assertIn('data-cmd="bank" data-busy="Opening…">My money</button>', again.handle("home")["html"])

    def test_a_key_of_ones_own_is_checked_on_the_phone_and_not_held(self):
        out = self.phone.handle("connect", {"key": phone_bank.KEY})
        self.assertTrue(out["ok"])
        self.assertEqual(self.claims, [], "a key is not a token: nothing is traded")
        self.assertEqual(files_in(self.keep), [phone.NOTE], "its owner already has it, so the phone holds nothing")
        self.assertNotIn("Save your key", self.words("accounts"))
        # Either box takes either one: what was pasted is told apart by its shape.
        self.assertTrue(self.reload().handle("connect", {"token": phone_bank.KEY})["ok"])
        self.assertEqual(self.claims, [])

    def test_what_is_not_a_key_is_refused_before_anything_is_sent(self):
        for bad in ("https://beta-bridge.simplefin.org/simplefin", "https://user:pw@evil.example/simplefin",
                    "https://user:pw@simplefin.org.evil.example/x", "HTTPS://user@beta-bridge.simplefin.org/simplefin"):
            words = self.words("connect", {"key": bad})
            self.assertIn("That isn't a SimpleFIN key.", words, bad)
            self.assertNotIn("pw@", words)
            self.assertNotIn("save", self.phone.handle("connect", {"key": bad}), "nothing changed, so the phone is asked to save nothing")
        self.assertEqual((self.claims, self.fetches), ([], []))
        self.assertEqual(files_in(self.keep), [phone.NOTE])
        self.assertEqual(files_in(self.session), [])
        for nothing in ({}, {"token": ""}, {"token": "   \n"}, {"key": None}, {"token": None, "key": ""}):
            self.assertIn("Paste your SimpleFIN setup token first.", self.words("connect", nothing))

    def test_a_refused_token_is_not_tried_twice(self):
        words = self.words("connect", {"token": "bm90IGEgcmVhbCB0b2tlbg=="})
        self.assertIn("SimpleFIN says this setup token was already used or doesn't exist.", words)
        self.assertEqual(self.claims, ["bm90IGEgcmVhbCB0b2tlbg=="], "asked once")
        self.assertIn('name="token"', self.phone.handle("reconnect")["html"])
        self.assertEqual(files_in(self.keep), [phone.NOTE])
        # The real one still works afterwards, and a second try with it is SimpleFIN's to refuse, once.
        self.assertTrue(self.phone.handle("connect", {"token": phone_bank.TOKEN})["ok"])
        self.assertIn("already used", self.words("connect", {"token": phone_bank.TOKEN}))
        self.assertEqual(len(self.claims), 3)
        self.assertEqual(simplefin.load_access(self.keep / "hold"), phone_bank.KEY, "the key from the first time is still held")

    def test_nothing_is_asked_of_simplefin_where_the_rules_are_not_on(self):
        for protected in (False, None, "yes"):
            p = bank_phone(self.root / repr(protected), claims=self.claims, fetches=self.fetches, protected=protected)
            html = p.handle("bank")["html"]
            self.assertNotIn("<input", html, repr(protected))
            self.assertNotIn("<form", html)
            out = p.handle("connect", {"token": phone_bank.TOKEN, "remember": "on"})
            self.assertTrue(out["ok"])
            self.assertNotIn("next", out)
            self.assertIn("Bank sync works on a computer.", text_of(out["html"]))
            self.assertEqual(files_in(self.root / repr(protected) / "keep"), [phone.NOTE])
        self.assertEqual((self.claims, self.fetches), ([], []))

    def test_a_reload_finds_the_key_the_phone_was_holding(self):
        self.phone.handle("connect", {"token": phone_bank.TOKEN})
        again = self.reload()    # the page was closed before the accounts ever arrived
        self.assertEqual(simplefin.load_access(self.session / "bank" / "data"), phone_bank.KEY)
        self.assertIn("Your accounts are connected through SimpleFIN.", text_of(again.handle("home")["html"]))
        out = again.handle("bank")
        self.assertEqual(out["title"], "Your accounts")
        self.assertIn("This phone is holding it for now", text_of(out["html"]))
        self.assertEqual(self.claims, [phone_bank.TOKEN], "the token was not needed a second time")

    def test_the_new_key_is_held_before_anything_else_can_go_wrong(self):
        # Whatever fails once SimpleFIN has answered, the one key that token will ever give is already where a reload
        # finds it, and the screen that goes up hands it over instead of saying to reload.
        def fails(*args, **kwargs):
            raise OSError(f"no room left for {phone_bank.KEY}")
        for step in ("_to_memory", "_to_phone", "_bank_state"):
            root = self.root / step
            p = bank_phone(root, claims=self.claims)
            setattr(p, step, fails)
            out = p.handle("connect", {"token": phone_bank.TOKEN, **({"remember": "on"} if step == "_to_phone" else {})})
            self.assertTrue(out["ok"] and out["save"], step)
            self.assertEqual(out["title"], "Copy your key", step)
            self.assertNotIn("next", out, "nothing more is asked of SimpleFIN until the key is safe")
            words = text_of(out["html"])
            self.assertIn("SimpleFIN gave this page a key, and then something went wrong on this page.", words)
            # The key is held by then, so the screen says so, and names no button it does not have.
            self.assertIn("This phone is holding the key, so a reload will find it.", words)
            self.assertIn("Copy it somewhere safe as well. Then reload this page to go on.", words)
            self.assertNotIn("it may be nowhere else", words)
            self.assertNotIn("Reload the page and try again", words)
            self.assertEqual(re.findall(r'data-(?:cmd|copy)="([^"]+)"', out["html"]), ["home", "key_copy"], step)
            self.assertEqual(p.handle("key_copy"), {"ok": True, "copy": phone_bank.KEY}, f"{step}: the page still has the key to hand over")
            self.assertEqual(simplefin.load_access(root / "keep" / "hold"), phone_bank.KEY, f"{step}: the key is held")
            self.assertNotIn(phone_bank.PASSWORD, p.last_error)
            for secret in SECRETS:
                self.assertNotIn(secret, json.dumps(out), step)
            # After a reload the key is there, and the token is not asked for again.
            shutil.rmtree(root / "session", ignore_errors=True)
            again = bank_phone(root, claims=self.claims)
            self.assertEqual(again.handle("bank")["title"], "Your accounts", step)
        self.assertEqual(len(self.claims), 3, "one request for each token, and none after")

    def test_on_a_phone_that_cannot_save_a_failure_after_the_token_is_used_still_leaves_the_key_to_copy(self):
        # Nothing can hold the key there but the page's own memory. So whatever fails, the key stays in it until its
        # owner has had the chance to keep it, and every way back into bank sync leads to the screen that hands it over.
        def fails(*args, **kwargs):
            raise OSError(f"no room left for {phone_bank.KEY}")

        def no_room_in_memory(folder, access):
            raise simplefin.SimpleFinError("could not write the key")

        for step in ("_to_memory", "save_access", "_note_banked", "_bank_state"):
            root = self.root / step
            p = bank_phone(root, claims=self.claims, can_save=False)
            if step == "save_access":
                patched = mock.patch.object(simplefin, "save_access", no_room_in_memory)
                patched.start()
                self.addCleanup(patched.stop)
            else:
                setattr(p, step, fails)
            out = p.handle("connect", {"token": phone_bank.TOKEN})
            if step == "save_access":
                patched.stop()
            self.assertTrue(out["ok"], f"{step}: {p.last_error}")
            self.assertEqual(out["title"], "Copy your key", step)
            self.assertEqual(files_in(root / "keep"), [], f"{step}: this phone keeps nothing")
            self.assertEqual(p.handle("key_copy"), {"ok": True, "copy": phone_bank.KEY}, f"{step}: the key is still in the page")
            for cmd in ("bank", "key"):
                again = p.handle(cmd)
                self.assertTrue(again["ok"], f"{step} {cmd}: {p.last_error}")
                words = text_of(again["html"])
                # Where the key never reached its place, or the page is still failing, that is the same screen again.
                # Where it did, the usual screen says the same thing: copy it before closing.
                if step in ("_to_memory", "save_access", "_bank_state"):
                    self.assertEqual(again["title"], "Copy your key", f"{step} {cmd}")
                self.assertIn("Copy my key", words, f"{step} {cmd}")
                self.assertRegex(words, r"Copy it (now and keep it )?somewhere safe,? before you close", f"{step} {cmd}")
            self.assertEqual(p.handle("key_copy"), {"ok": True, "copy": phone_bank.KEY}, step)
            for secret in SECRETS:
                self.assertNotIn(secret, json.dumps(out) + p.last_error, step)
        self.assertEqual(len(self.claims), 4, "each token was traded once, and never again")

    def test_the_key_the_page_hands_over_after_a_failure_is_the_new_one_and_it_goes_when_its_owner_says(self):
        # An older key is remembered here. A new token is traded, and then putting the new key away fails.
        older = phone_bank.KEY.replace(phone_bank.PASSWORD, "an-older-made-up-password")
        self.phone.handle("connect", {"key": older, "remember": "on"})

        def fails(*args, **kwargs):
            raise OSError("no room")
        self.phone._to_memory = fails
        out = self.phone.handle("connect", {"token": phone_bank.TOKEN})
        self.assertEqual(out["title"], "Copy your key")
        self.assertEqual(self.phone.handle("key_copy"), {"ok": True, "copy": phone_bank.KEY}, "never the older key")
        self.assertEqual(simplefin.load_access(self.keep / "bank" / "data"), older, "which is still the one bank sync has")
        # Its owner says it is kept: the page lets go of it, and says where things stand with the older key.
        out = self.phone.handle("key_saved")
        self.assertTrue(out["ok"] and out["save"])
        words = text_of(out["html"])
        self.assertIn("This page has let go of the new key. To use it here, connect with the copy you kept, under “Been here before”.", words)
        self.assertIn("Saved on this phone, together with your bank history.", words)
        self.assertEqual(self.phone.handle("key_copy"), {"ok": True, "copy": older})
        self.assertFalse((self.keep / "hold").exists())

    def rescued(self, out: dict, p: phone.Phone, why: str) -> str:
        """An answer that is the screen handing the key over, and not a word about reloading. Returns its words."""
        self.assertTrue(out.get("ok"), f"{why}: {out.get('error')} {p.last_error}")
        self.assertEqual((out["title"], out.get("failed")), ("Copy your key", True), why)
        words = text_of(out["html"])
        self.assertNotIn("Reload the page and try again", words, why)
        self.assertIn("Copy it now and keep it somewhere safe, before you close or reload this page.", words, why)
        self.assertIn('data-copy="key_copy">Copy my key</button>', out["html"], why)
        self.assertEqual(p.handle("key_copy"), {"ok": True, "copy": phone_bank.KEY}, f"{why}: the page still has the key to hand over")
        for secret in SECRETS:
            self.assertNotIn(secret, json.dumps(out), why)
        return words

    def test_an_error_while_the_new_key_is_only_in_the_page_never_says_to_reload(self):
        def breaks(*args, **kwargs):
            raise RuntimeError(f"could not open {phone_bank.KEY}")

        def fails(*args, **kwargs):
            raise RuntimeError("a made-up failure")
        # A phone that cannot save: after "Reload the page and try again" the key would be gone for good.
        p = self.again(fetcher=breaks, can_save=False)
        self.assertTrue(p.handle("connect", {"token": phone_bank.TOKEN})["ok"])
        self.rescued(p.handle("accounts"), p, "a bank command")
        for secret in SECRETS:
            self.assertNotIn(secret, p.last_error)
        # Not only bank commands. The screen that hands the key over has a Back button, and Back is the first
        # screen: so is the About screen, so is a look. None of them touches the key, and each can fail.
        for cmd, (where, name) in {"home": (phone_page, "home"), "about": (phone_page, "about"), "computer": (phone_page, "on_computer"),
                                   "demo": (look, "run"), "key": (phone_page, "key"), "erase": (phone_page, "erase")}.items():
            with mock.patch.object(where, name, fails):
                self.rescued(p.handle(cmd), p, f"{cmd}, with {name} failing")
        # A look at picked files that fails partway.
        p.incoming.mkdir(parents=True, exist_ok=True)
        (p.incoming / "0").write_text(CARD, encoding="utf-8")
        with mock.patch.object(look, "run", fails):
            self.rescued(p.handle("look", {"files": [{"slot": 0, "name": "card.csv"}]}), p, "a look at picked files")
        # Something every screen asks for fails, so every command does.
        with mock.patch.object(p, "_bank_state", fails):
            for cmd in ("home", "bank", "key", "sync", "key_remember", "reconnect"):
                self.rescued(p.handle(cmd), p, f"{cmd}, with what every screen asks for failing")
        # What goes wrong outside any command: the bookkeeping before one and after one, a command the program does
        # not know, a command that is not a name, and details that cannot be read.
        for step in ("_settle", "_give_back"):
            with mock.patch.object(p, step, fails):
                self.rescued(p.handle("home"), p, f"home, with {step} failing")
        # On a phone that saves, the list of what to save is bookkeeping too, after any command that saves. Here
        # the phone refused the save of the key, so the key is only in this page.
        saves = bank_phone(self.root / "saves", fetcher=breaks)
        saves.handle("connect", {"token": phone_bank.TOKEN})
        saves.handle("not_saved", {"during": "connect"})
        with mock.patch.object(saves, "_kept_files", fails):
            self.rescued(saves.handle("accounts"), saves, "accounts, with _kept_files failing")
        self.rescued(p.handle("no_such_command"), p, "a command the program does not know")
        self.rescued(p.handle(None), p, "a command that is not a name")
        self.rescued(p.handle(["home"]), p, "a command that is a list")
        self.rescued(json.loads(p.handle_json("home", "{not json")), p, "details that cannot be read")
        with mock.patch.object(p, "handle", lambda cmd, args=None: {"ok": True, "html": {1, 2}}):    # an answer that cannot be written as text
            out = json.loads(p.handle_json("home", "{}"))
        self.rescued(out, p, "an answer that cannot be sent")
        # This phone saves nothing, so the screen offers no way to put the key on it, and says the copy is the only one.
        out = p.handle("no_such_command")
        self.assertEqual(re.findall(r'data-(?:cmd|copy)="([^"]+)"', out["html"]), ["home", "key_copy", "key_saved"])
        self.assertIn("The page cannot put this key on this phone on this visit, so the copy you keep is the only one.", text_of(out["html"]))
        self.assertNotIn("save", out, "and nothing is asked to be saved where nothing is")
        # Once its owner has it, an error is an error again, and reloading is the thing to do.
        self.assertTrue(p.handle("key_saved")["ok"])
        self.assertEqual(p.handle("accounts"), {"ok": False, "error": "Something went wrong on this page. Reload the page and try again."})
        with mock.patch.object(phone_page, "home", fails):
            self.assertEqual(p.handle("home"), {"ok": False, "error": phone.BROKEN})
        self.assertEqual(p.handle("no_such_command"), {"ok": False, "error": phone.UNKNOWN})
        self.assertEqual(json.loads(p.handle_json("home", "{not json")), {"ok": False, "error": phone.UNKNOWN})
        with mock.patch.object(p, "_settle", fails):
            self.assertEqual(p.handle("home"), {"ok": False, "error": phone.BROKEN_BANK}, "and handle does not raise then either")
        # The same while a phone that does save has refused the save that was to hold the key. There the screen
        # offers to ask the phone again.
        other = bank_phone(self.root / "other", fetcher=breaks)
        other.handle("connect", {"token": phone_bank.TOKEN})
        other.handle("not_saved", {"during": "connect"})
        out = other.handle("accounts")
        self.rescued(out, other, "a bank command after a refused save")
        self.assertTrue(out["save"], "what a bank command wrote before it failed is still saved")
        other.handle("not_saved", {"during": "accounts"})
        with mock.patch.object(phone_page, "home", fails):
            out = other.handle("home")
        words = self.rescued(out, other, "the first screen after a refused save")
        self.assertNotIn("save", out, "a command that is not bank sync's changed nothing to save")
        self.assertIn("This phone did not take the page's last save. “Try saving again” asks it once more to hold the key, "
                      "so that a reload finds it.", words)
        self.assertEqual(re.findall(r'data-(?:cmd|copy)="([^"]+)"', out["html"]), ["home", "key_copy", "key_hold", "key_saved"])
        # And where the phone does hold the key, a failure is told the plain way: there a reload loses nothing.
        held = bank_phone(self.root / "held", fetcher=breaks)
        held.handle("connect", {"token": phone_bank.TOKEN})
        with mock.patch.object(phone_page, "home", fails):
            self.assertEqual(held.handle("home"), {"ok": False, "error": phone.BROKEN})
        self.assertEqual(held.handle("no_such_command"), {"ok": False, "error": phone.UNKNOWN})
        self.assertEqual(simplefin.load_access(self.root / "held" / "keep" / "hold"), phone_bank.KEY)

    def test_the_screen_that_hands_the_key_over_goes_up_even_when_it_cannot_be_made(self):
        def fails(*args, **kwargs):
            raise RuntimeError(f"could not make a screen for {phone_bank.KEY}")
        smallest = phone_page.KEY_RESCUE_SMALLEST
        self.assertIn('data-copy="key_copy">Copy my key</button>', smallest)
        self.assertEqual(re.findall(r'data-cmd="([^"]+)"', smallest), [], "it asks nothing more of a page that is failing")
        self.assertIn("Copy it now and keep it somewhere safe, before you close or reload this page.", text_of(smallest))
        # A key that could not be put away, on a phone that cannot save, and now the screen for it fails as well.
        p = self.again(can_save=False)
        p._to_memory = fails
        with mock.patch.object(phone_page, "key_rescue", fails):
            answers = {"connect": p.handle("connect", {"token": phone_bank.TOKEN}), "bank": p.handle("bank"), "key": p.handle("key"),
                       "key_hold": p.handle("key_hold"), "page_failed": p.handle("page_failed", {"saved": False}),
                       "no_such_command": p.handle("no_such_command")}
            with mock.patch.object(phone_page, "home", fails):
                answers["home"] = p.handle("home")
        for cmd, out in answers.items():
            self.assertEqual((out["ok"], out["title"], out["html"]), (True, "Copy your key", smallest), cmd)
            for secret in SECRETS:
                self.assertNotIn(secret, json.dumps(out) + p.last_error, cmd)
        self.assertEqual(p.handle("key_copy"), {"ok": True, "copy": phone_bank.KEY})
        # Whatever it is that fails while the screen is being worked out.
        answers = iter([True])
        with mock.patch.object(p, "_key_only_here", lambda: next(answers)):    # the second time it is asked, it fails
            out = p.handle("no_such_command")
        self.assertEqual((out["ok"], out["html"]), (True, smallest))
        self.assertEqual(len(self.claims), 1)

    def test_a_page_closed_partway_through_remembering_finishes_it_on_the_next_visit(self):
        # The key was held, bank sync's folder had reached the phone, and the page closed before the key was put in it.
        other = phone_bank.KEY.replace(phone_bank.PASSWORD, "an-older-made-up-password")
        for name, older in (("no key there yet", None), ("an older key there", other), ("the same key there", phone_bank.KEY)):
            root = self.root / name.replace(" ", "-")
            keep = root / "keep"
            simplefin.save_access(keep / "hold", phone_bank.KEY)
            (keep / "bank" / "data").mkdir(parents=True)
            if older:
                simplefin.save_access(keep / "bank" / "data", older)
            (keep / "bank.new" / "data").mkdir(parents=True)    # and a copy that never finished, with a key in it
            simplefin.save_access(keep / "bank.new" / "data", phone_bank.KEY)
            p = bank_phone(root)
            self.assertEqual(simplefin.load_access(keep / "bank" / "data"), phone_bank.KEY, f"{name}: the newest key is the one in use")
            self.assertEqual(files_in(keep), ["bank/data/simplefin_access", phone.NOTE], f"{name}: one copy of the key, where the screens say it is")
            state = p.info["bank"]
            self.assertEqual((state["connected"], state["remembered"], state["held"]), (True, True, False), name)
            self.assertIn("Saved on this phone, together with your bank history.", text_of(p.handle("key")["html"]))

    def test_a_reload_before_the_accounts_were_chosen_comes_back_to_choosing_them(self):
        self.phone.handle("connect", {"key": phone_bank.KEY, "remember": "on"})
        self.assertEqual(self.phone.handle("accounts")["title"], "Your accounts")
        again = self.reload()
        self.assertIn("Your accounts are connected through SimpleFIN.", text_of(again.handle("home")["html"]))
        self.assertEqual(again.handle("bank")["title"], "Your accounts", "nothing was read yet, so there is no money to show")

    def test_the_box_for_a_key_comes_first_only_where_a_key_was_used_before(self):
        def order(p) -> list[str]:
            return re.findall(r"<h2>(First time|Been here before)</h2>", p.handle("bank")["html"])

        self.assertEqual(order(self.phone), ["First time", "Been here before"])
        # Coming back does not change that: someone who tried the demo yesterday has still never had a key.
        for _ in range(3):
            again = self.reload()
            self.assertEqual(order(again), ["First time", "Been here before"])
        again.handle("connect", {"token": phone_bank.TOKEN})
        self.assertIs(json.loads((self.keep / phone.NOTE).read_text(encoding="utf-8"))["banked"], True)
        again.handle("key_saved")
        again.handle("key_forget")
        self.assertEqual(order(again), ["Been here before", "First time"], "they have a key of their own now")
        later = self.reload()
        self.assertEqual(order(later), ["Been here before", "First time"], "and on the next visit too")
        # Only the page's own yes counts, and erasing everything starts over.
        for odd in ('"yes"', "1", "[true]", "null"):
            (self.keep / phone.NOTE).write_text('{"visits": 4, "banked": %s}' % odd, encoding="utf-8")
            self.assertEqual(order(self.reload()), ["First time", "Been here before"], odd)
        later.handle("erase_go")
        self.assertEqual(order(later), ["First time", "Been here before"])
        self.assertEqual(order(self.reload()), ["First time", "Been here before"])
        # A phone that cannot save: the box for a key comes first for the rest of that visit, and that is all.
        private = bank_phone(self.root / "private", claims=self.claims, can_save=False)
        self.assertEqual(order(private), ["First time", "Been here before"])
        private.handle("connect", {"key": phone_bank.KEY})
        private.handle("key_forget")
        self.assertEqual(order(private), ["Been here before", "First time"])
        self.assertEqual(files_in(self.root / "private" / "keep"), [])

    def test_a_phone_that_cannot_save_says_to_copy_the_key_before_closing(self):
        p = self.again(can_save=False)
        words = text_of(p.handle("bank")["html"])
        self.assertIn("This browser will not let the page save anything (private browsing does that), so it cannot remember your key.", words)
        self.assertNotIn('name="remember"', p.handle("bank")["html"])
        out = p.handle("connect", {"token": phone_bank.TOKEN, "remember": "on"})
        self.assertTrue(out["ok"])
        words = text_of(out["html"])
        self.assertIn("It is only in this page's memory, and this browser will not let the page save it.", words)
        self.assertIn("Copy it somewhere safe before you close this page.", words)
        self.assertNotIn("Remember on this phone", words)
        self.assertFalse((self.keep / "bank").exists())
        self.assertFalse((self.keep / "hold").exists())
        self.assertNotIn("Save your key", self.words("key_saved", p=p), "its owner says it is saved, and is believed")

    def test_unticking_remember_takes_it_all_off_the_phone(self):
        connect_and_read(self.phone, remember="on")
        html = self.phone.handle("reconnect")["html"]
        self.assertEqual(html.count('name="remember" checked'), 2, "the box shows where things are now")
        # Connecting again with the box unticked: the key and the history move into the page's memory.
        self.assertTrue(self.phone.handle("connect", {"key": phone_bank.KEY})["ok"])
        self.assertEqual(files_in(self.keep), [phone.NOTE])
        self.assertIn("data/finances.db", files_in(self.session / "bank"))
        self.assertEqual(simplefin.load_access(self.session / "bank" / "data"), phone_bank.KEY)
        gone = self.reload()
        self.assertEqual(gone.handle("bank")["title"], "Connect my banks", "and the phone has nothing after a reload")


class BankAccounts(BankCase):
    def test_each_account_gets_a_guess_and_what_is_chosen_is_kept(self):
        self.phone.handle("connect", {"token": phone_bank.TOKEN})
        out = self.phone.handle("accounts")
        self.assertEqual(self.fetches, [(None, None, True)], "only balances are asked for, to list the accounts")
        chosen = re.findall(r'<legend>([^<]+)</legend>.*?<option value="(\w+)" selected>', out["html"])
        self.assertEqual(chosen, [(a["name"], a["type"]) for a in demo.ACCOUNTS], "each of the demo's accounts is guessed right by its name")
        # Its owner corrects two of them and leaves one out.
        out = self.phone.handle("accounts_save", {"type:1": "bank", "type:6": "skip", "type:7": "skip"})
        self.assertTrue(out["ok"], self.phone.last_error)
        mine = simplefin.my_accounts(self.session / "bank" / "config")
        self.assertEqual([(a["id"], a["name"], a["type"]) for a in mine],
                         [("sf-1", "Wells Fargo Checking 1234", "bank"), ("sf-2", "Wells Fargo Card 2345", "bank"),
                          ("sf-3", "Capital One Card 4821", "credit"), ("sf-4", "Capital One Card 7710", "credit"),
                          ("sf-5", "Bank of America Card 1234", "credit"), ("sf-6", "PNC Card 5678", "credit")])
        words = text_of(out["html"])
        self.assertIn("6 accounts,", words)
        self.assertNotIn("Apple Card", words.split("Bring it up to date")[0], "an account left out has no balance shown")
        asked = len(self.fetches)
        again = self.phone.handle("accounts")["html"]
        self.assertIn("Being read", text_of(again))
        self.assertNotIn("New here", text_of(again))
        # The two left out are still theirs to add: each has its choice back, set to "Don't read this one".
        self.assertIn("<h2>Left out</h2>", again)
        self.assertEqual(re.findall(r'<legend>([^<]+)</legend>.*?<option value="(\w+)" selected>', again),
                         [("Apple Card", "skip"), ("Fidelity Brokerage", "skip")])
        self.assertIn('<button type="submit" class="btn">Save</button>', again)

    def test_an_account_left_out_can_be_added_later_and_one_that_stays_out_asks_nothing(self):
        self.phone.handle("connect", {"token": phone_bank.TOKEN})
        self.phone.handle("accounts")
        self.phone.handle("accounts_save", {"type:6": "skip", "type:7": "skip"})
        self.phone.handle("accounts")
        asked = len(self.fetches)
        # Saved with nothing changed: no account is made, so SimpleFIN is asked for nothing more.
        words = self.words("accounts_save", {})
        self.assertIn("6 accounts,", words)
        self.assertEqual(len(self.fetches), asked)
        # The brokerage is added after all. Its history is asked for straight away, though a sync ran a moment ago.
        self.phone.handle("accounts")
        words = self.words("accounts_save", {"type:7": "brokerage"})
        self.assertIn("7 accounts,", words)
        self.assertIn("Fidelity Brokerage $6,140.00 investment account · worth", words)
        self.assertGreater(len(self.fetches), asked + 1)
        mine = simplefin.my_accounts(self.session / "bank" / "config")
        self.assertEqual((mine[-1]["id"], mine[-1]["name"], mine[-1]["type"]), ("sf-7", "Fidelity Brokerage", "brokerage"))
        left = self.phone.handle("accounts")["html"]
        self.assertEqual(re.findall(r'<legend>([^<]+)</legend>', left), ["Apple Card"])

    def test_an_account_in_another_currency_is_left_out_and_said_so(self):
        p = self.again(shape={"extra": [EUROS]})
        p.handle("connect", {"key": phone_bank.KEY})
        out = p.handle("accounts")
        self.assertIn("Holiday <i>Fund</i> is in EUR. Only US dollar accounts can be read, so it is left out.", text_of(out["html"]))
        self.assertNotIn("<i>Fund", out["html"])
        self.assertTrue(p.handle("accounts_save", {f"type:{len(demo.ACCOUNTS)}": "bank"})["ok"], p.last_error)
        self.assertEqual(len(simplefin.my_accounts(self.session / "bank" / "config")), len(demo.ACCOUNTS), "saying it is a bank account does not make it one")

    def test_a_choice_that_is_not_one_of_the_four_is_not_believed(self):
        self.phone.handle("connect", {"token": phone_bank.TOKEN})
        self.phone.handle("accounts")
        out = self.phone.handle("accounts_save", {"type:0": "<script>", "type:1": 7, "type:2": ["bank"], "type:99": "bank", "type:x": "bank",
                                                  "kind:0": "brokerage"})
        self.assertTrue(out["ok"], self.phone.last_error)
        self.assertEqual([a["type"] for a in simplefin.my_accounts(self.session / "bank" / "config")], [a["type"] for a in demo.ACCOUNTS])

    def test_a_screen_from_before_a_reload_is_asked_for_again_and_guesses_nothing(self):
        self.phone.handle("connect", {"token": phone_bank.TOKEN})
        self.phone.handle("accounts")
        again = self.reload()
        out = again.handle("accounts_save", {"type:0": "credit"})
        self.assertEqual(out["title"], "Your accounts", "the list is read again, and nothing is saved from a screen nobody is looking at")
        self.assertEqual(simplefin.my_accounts(self.session / "bank" / "config"), [])

    def test_an_account_that_turns_up_later_is_asked_about_and_the_others_are_left_alone(self):
        some = tuple(a["id"] for a in demo.ACCOUNTS[:3])
        p = self.again(shape={"only": some})
        connect_and_read(p, remember="on")
        before = simplefin.my_accounts(self.keep / "bank" / "config")
        self.assertEqual(len(before), 3)
        later = self.again()    # the same phone, and SimpleFIN now lists all eight
        out = later.handle("accounts")
        html = out["html"]
        self.assertEqual(len(re.findall(r"<fieldset>", html)), len(demo.ACCOUNTS) - 3)
        self.assertEqual(len(re.findall(r'<li><div class="line">', html.split("Being read")[1])), 3)
        self.assertTrue(later.handle("accounts_save", {})["ok"], later.last_error)
        after = simplefin.my_accounts(self.keep / "bank" / "config")
        self.assertEqual(after[:3], before)
        self.assertEqual([a["id"] for a in after], [f"sf-{n}" for n in range(1, len(demo.ACCOUNTS) + 1)])

    def test_saying_none_of_them_reads_nothing(self):
        self.phone.handle("connect", {"token": phone_bank.TOKEN})
        self.phone.handle("accounts")
        asked = len(self.fetches)
        words = self.words("accounts_save", {f"type:{n}": "skip" for n in range(len(demo.ACCOUNTS))})
        self.assertIn("No account is being read.", words)
        self.assertEqual(len(self.fetches), asked, "with nothing to read, SimpleFIN is not asked")


class BankMoney(BankCase):
    def test_the_money_screen_shows_balances_and_the_look_in_words_about_accounts(self):
        out = connect_and_read(self.phone)
        start = phone_bank.TODAY - phone.simplefin.timedelta(days=simplefin.MAX_SYNC_DAYS)
        expected = [e for e in phone_bank.events() if e[1] >= start]
        words = text_of(out["html"])
        self.assertIn(f"{len(expected)} new transactions.", words)
        self.assertIn(f"8 accounts, {len(expected)} transactions,", words)
        self.assertIn("Wells Fargo Checking 1234 $1,750.00 bank account · available · Dec 1, 2026", words)
        self.assertIn("Capital One Card 4821 $250.00 credit card · owed · Dec 1, 2026", words)
        self.assertIn("Fidelity Brokerage $6,140.00 investment account · worth · Dec 1, 2026", words)
        self.assertIn("Subscriptions found", words)
        self.assertIn("Yearly subscriptions only show as recurring once there is more than a year of history here.", words)
        self.assertIn("credit card · from your bank", words)
        for phrase in ("these files", "this file", "the files", "Each file", "file was", "files were", "CSV", "export"):
            self.assertNotIn(phrase, words, "nobody picked a file, so no sentence speaks of one")
        self.assertNotIn("A quick look at your money", words, "the screen has one heading of its own")
        self.assertEqual(out["html"].count("<h1>"), 1)
        # The first sync asks for as much history as SimpleFIN keeps, in pieces of 45 days.
        self.assertEqual(self.fetches, [(None, None, True), (start, start + phone.simplefin.timedelta(days=45), False),
                                        (start + phone.simplefin.timedelta(days=45), phone_bank.TODAY + phone.simplefin.timedelta(days=2), False)])

    def test_with_banks_connected_the_first_screen_leads_with_them_and_still_points_at_the_computer(self):
        before = self.phone.handle("home")["html"]
        self.assertLess(before.index("See it with made-up data"), before.index("<h2>Connect my banks</h2>"))
        connect_and_read(self.phone)
        after = self.phone.handle("home")["html"]
        self.assertLess(after.index("<h2>My banks</h2>"), after.index("See it with made-up data"), "their own money comes first")
        for html in (before, after):
            self.assertEqual(html.count('data-cmd="computer">What still needs a computer</button>'), 1)
        # And the money screen says what is not on the phone yet, with the way to it.
        money = self.phone.handle("bank")["html"]
        self.assertIn("card due dates and a daily check with reminders are not on the phone yet. They work on a computer today.", text_of(money))
        self.assertIn('data-cmd="computer">Continue on your computer</button>', money)
        # Where bank sync is switched off, its card is the pointer, and it is not said twice.
        off = bank_phone(self.root / "off", protected=False).handle("home")["html"]
        self.assertEqual(off.count('data-cmd="computer"'), 1)
        self.assertIn('data-cmd="computer">Continue on your computer</button>', off)

    def test_the_same_made_up_charges_are_found_as_in_files(self):
        # The demo's year, read from files and cut to the days a first sync covers, has to give the same subscriptions.
        connect_and_read(self.phone)
        synced = look.from_synced(self.session / "bank" / "data" / phone.DATABASE, simplefin.my_accounts(self.session / "bank" / "config"),
                                  today=phone_bank.TODAY)
        start = phone_bank.TODAY - phone.simplefin.timedelta(days=simplefin.MAX_SYNC_DAYS)
        folder = self.root / "files"
        demo.write_csvs(folder, [e for e in demo.build_events() if e[1] >= start])
        from_files = look.run([str(f) for f in sorted(folder.rglob("*.csv"))], today=phone_bank.TODAY)
        self.assertTrue(synced["synced"])
        self.assertNotIn("synced", from_files)
        self.assertEqual(synced["transactions"], from_files["transactions"])
        self.assertEqual(sorted((s["name"], s["typical_cents"], s["cadence"]) for s in synced["subscriptions"]),
                         sorted((s["name"], s["typical_cents"], s["cadence"]) for s in from_files["subscriptions"]))
        self.assertGreater(len(synced["subscriptions"]), 5)
        self.assertEqual(synced["average_cents"], from_files["average_cents"])

    def test_looking_changes_nothing_that_was_saved(self):
        connect_and_read(self.phone, remember="on")
        saved = self.keep / "bank"
        before = {name: (saved / name).read_bytes() for name in files_in(saved)}
        asked = len(self.fetches)
        for cmd in ("bank", "home", "key", "bank", "about"):
            self.assertTrue(self.phone.handle(cmd)["ok"], self.phone.last_error)
        self.assertEqual({name: (saved / name).read_bytes() for name in files_in(saved)}, before)
        self.assertEqual(len(self.fetches), asked)
        self.assertEqual(files_in(self.session), [], "the look's own copy is gone again when it is done")

    def test_a_second_sync_too_soon_asks_simplefin_nothing(self):
        connect_and_read(self.phone)
        asked = len(self.fetches)
        words = self.words("sync")
        self.assertIn("Synced a few minutes ago. Your banks update about once a day, so try again in", words)
        self.assertEqual(len(self.fetches), asked)
        self.assertIn("Subscriptions found", words, "what is already here is still shown")

    def test_what_simplefin_says_is_shown_as_plain_words(self):
        p = self.again(shape=CODED)
        html = connect_and_read(p)["html"]
        self.assertIn("SimpleFIN says", text_of(html))
        self.assertIn(html_text.escape(CODE_MESSAGE), html)
        self.assertIn(html_text.escape(CODE_ACCOUNT), html)
        self.assertIn(html_text.escape(f"{CODE_ORG} Capital One Card 4821"), html)
        for code in ("<img", "<script", "<b>", "<i>", "onerror=alert(1)>"):
            self.assertNotIn(code, html.replace("<i></i>", ""), code)

    def test_when_simplefin_cannot_be_reached_the_key_can_still_be_saved(self):
        p = self.again(fetcher=unreachable)
        self.assertTrue(p.handle("connect", {"token": phone_bank.TOKEN})["ok"])
        out = p.handle("accounts")
        self.assertEqual(out["title"], "Could not read")
        words = text_of(out["html"])
        self.assertIn(UNREACHABLE, words)
        self.assertIn("Save your key", words)
        self.assertIn("Try again", words)
        self.assertTrue(out["save"])
        # And a sync that fails says so, next to what was already there.
        connect_and_read(self.phone, remember="on")
        later = self.again(fetcher=unreachable)
        db_path = self.keep / "bank" / "data" / phone.DATABASE
        with phone.closing(db.connect(db_path)) as conn:
            db.set_meta(conn, "simplefin_last_sync", "2026-11-30T08:00:00")
            conn.commit()
        words = self.words("sync", p=later)
        self.assertIn(UNREACHABLE, words)
        self.assertIn("Subscriptions found", words)


class BankKey(BankCase):
    def everything_said(self, p: phone.Phone, steps: list[tuple[str, dict]]) -> str:
        said = []
        for cmd, args in steps:
            out = p.handle(cmd, args)
            self.assertTrue(out["ok"], f"{cmd}: {p.last_error}")
            if cmd == "key_copy":
                self.assertEqual(out, {"ok": True, "copy": phone_bank.KEY}, "the key is handed over alone, as nothing but itself")
                continue
            said.append(json.dumps(out))
        return "\n".join(said)

    def test_no_screen_ever_holds_the_key_or_the_token(self):
        steps = [("bank", {}), ("connect", {"token": phone_bank.TOKEN}), ("accounts", {}), ("accounts_save", {}), ("key", {}),
                 ("ask_ai", {}), ("ai_copy", {}), ("ask_ai_set", {"balances": "on", "people": "on"}), ("ai_copy", {}),
                 ("key_copy", {}), ("key_remember", {}), ("home", {}), ("about", {}), ("bank", {}), ("sync", {}), ("reconnect", {}),
                 ("connect", {"key": phone_bank.KEY, "remember": "on"}), ("accounts", {}), ("key_unremember", {}), ("key_saved", {}),
                 ("connect", {"token": phone_bank.TOKEN}), ("connect", {"key": phone_bank.KEY + "x"}),
                 ("connect", {"key": phone_bank.KEY.replace("beta-bridge.simplefin.org", "evil.example")}),
                 ("key_forget", {}), ("key", {}), ("erase", {}), ("erase_go", {})]
        said = self.everything_said(self.phone, steps)
        for secret in SECRETS:
            self.assertNotIn(secret, said)
        self.assertNotIn(phone_bank.LOGIN, said)
        self.assertEqual(self.phone.last_error, "")

    def test_copying_hands_over_the_key_only_while_there_is_one(self):
        out = self.phone.handle("key_copy")
        self.assertNotIn("copy", out)
        self.assertIn("This page has no SimpleFIN key now.", text_of(out["html"]))
        self.phone.handle("connect", {"token": phone_bank.TOKEN})
        self.assertEqual(self.phone.handle("key_copy"), {"ok": True, "copy": phone_bank.KEY})
        self.phone.handle("key_forget")
        self.assertNotIn("copy", self.phone.handle("key_copy"))

    def test_saying_it_is_saved_stops_the_phone_holding_it(self):
        self.phone.handle("connect", {"token": phone_bank.TOKEN})
        out = self.phone.handle("key_saved")
        self.assertTrue(out["save"])
        words = text_of(out["html"])
        self.assertIn("This phone no longer holds your key. It stays in this page's memory until you close the page.", words)
        self.assertIn("Only in this page's memory. It is gone from this phone when you close the page.", words)
        self.assertEqual(files_in(self.keep), [phone.NOTE])
        self.assertEqual(simplefin.load_access(self.session / "bank" / "data"), phone_bank.KEY)
        self.assertEqual(self.reload().handle("bank")["title"], "Connect my banks")

    def test_remembering_later_moves_the_key_and_the_history_onto_the_phone(self):
        connect_and_read(self.phone)
        self.assertNotIn("bank/data/finances.db", files_in(self.keep))
        out = self.phone.handle("key_remember")
        words = text_of(out["html"])
        self.assertIn("Your key and your bank history are now saved on this phone.", words)
        self.assertIn("stored without extra encryption: anyone who can open this browser on your unlocked phone can use them", words)
        self.assertIn("Stop remembering on this phone", words)
        kept = files_in(self.keep)
        self.assertIn("bank/data/simplefin_access", kept)
        self.assertIn("bank/data/finances.db", kept)
        self.assertIn("bank/config/accounts.json", kept)
        self.assertNotIn("hold/simplefin_access", kept)
        self.assertEqual(files_in(self.session / "bank"), [])
        self.assertFalse((self.keep / "bank.new").exists())
        again = self.reload()
        self.assertIn("Subscriptions found", self.words("bank", p=again))
        # And off again.
        words = self.words("key_unremember", p=again)
        self.assertIn("Your key and your bank history are off this phone.", words)
        self.assertEqual(files_in(self.keep), [phone.NOTE])
        self.assertIn("data/finances.db", files_in(self.session / "bank"))

    def test_remembering_needs_a_key_and_a_phone_that_saves(self):
        self.assertIn("This page has no SimpleFIN key now.", self.words("key_remember"))
        self.assertFalse((self.keep / "bank").exists())
        p = self.again(can_save=False)
        p.handle("connect", {"token": phone_bank.TOKEN})
        self.assertIn("This browser will not let the page save anything, so it cannot remember.", self.words("key_remember", p=p))
        self.assertFalse((self.keep / "bank").exists())

    def test_forgetting_removes_every_copy_of_the_key_and_keeps_the_history(self):
        for remember in ({}, {"remember": "on"}):
            root = self.root / ("kept" if remember else "memory")
            p = bank_phone(root)
            connect_and_read(p, **remember)
            out = p.handle("key_forget")
            self.assertTrue(out["save"])
            self.assertIn("The key is forgotten on this phone. To switch it off for good, turn it off at SimpleFIN too.", text_of(out["html"]))
            everything = files_in(root)
            self.assertEqual([name for name in everything if name.endswith("simplefin_access")], [])
            self.assertEqual(len([name for name in everything if name.endswith(phone.DATABASE)]), 1)
            for name in everything:
                self.assertNotIn(phone_bank.PASSWORD.encode(), (root / name).read_bytes(), name)
            words = text_of(p.handle("bank")["html"])
            self.assertIn("This page has no SimpleFIN key now. Connect again to bring your accounts up to date.", words)
            self.assertIn("Subscriptions found", words)
            self.assertNotIn("Balances", words)
            self.assertIn('data-cmd="reconnect">Connect</button>', p.handle("bank")["html"])
            home = text_of(p.handle("home")["html"])
            # Where the history is, said as it is: on the phone only when its owner said to remember.
            self.assertIn("Your bank history is saved on this phone. The key is not, so it cannot be brought up to date yet." if remember else
                          "Your bank history is in this page's memory until you close it. The page has no key now", home)
            self.assertEqual("saved on this phone" in home, bool(remember))

    def test_erasing_leaves_nothing_on_the_phone_or_in_the_page(self):
        connect_and_read(self.phone, remember="on")
        self.assertIn("It does not switch the key off at SimpleFIN.", self.words("erase"))
        self.assertIn("bank/data/finances.db", files_in(self.keep), "asking is not erasing")
        out = self.phone.handle("erase_go")
        self.assertTrue(out["save"] and out["home"])
        self.assertIn("Everything this page had saved on this phone is erased.", text_of(out["html"]))
        self.assertEqual(files_in(self.keep), [])
        self.assertEqual(files_in(self.session), [])
        self.assertIn('data-cmd="bank">Connect my banks</button>', out["html"])
        self.assertEqual(self.reload().info["storage"], "first", "the phone is as it was before the first visit")

    def test_erasing_and_forgetting_also_remove_what_an_interrupted_save_left_behind(self):
        connect_and_read(self.phone, remember="on")
        for stray in (self.keep / "bank.new" / "data", self.session / "bank.new" / "data", self.keep / "hold"):
            simplefin.save_access(stray, phone_bank.KEY)
        (self.keep / "something-else").mkdir()
        (self.keep / "something-else" / "note.txt").write_text("left by an older version of this page", encoding="utf-8")
        out = self.phone.handle("key_forget")
        self.assertIn("The key is forgotten on this phone.", text_of(out["html"]))
        for name in files_in(self.root):
            self.assertFalse(name.endswith("simplefin_access"), name)
        self.assertIn("keep/bank/data/finances.db", files_in(self.root), "the history stays")
        out = self.phone.handle("erase_go")
        self.assertIn("Everything this page had saved on this phone is erased.", text_of(out["html"]))
        self.assertEqual(files_in(self.keep), [], "everything in the page's own folder goes, whatever it is called")
        self.assertEqual(files_in(self.session), [])
        self.assertEqual([p.name for p in self.keep.iterdir()], [])

    def test_an_error_keeps_no_words_that_could_hold_the_key(self):
        def breaks(*args, **kwargs):
            raise RuntimeError(f"could not open {phone_bank.KEY}")
        p = self.again(fetcher=breaks)
        p.handle("connect", {"token": phone_bank.TOKEN})
        out = p.handle("accounts")
        self.assertEqual(out, {"ok": False, "error": "Something went wrong on this page. Reload the page and try again.", "save": True})
        self.assertEqual(out["error"], phone.BROKEN_BANK)
        self.assertIn("RuntimeError", p.last_error)
        self.assertIn("phone.py", p.last_error)
        for secret in SECRETS:
            self.assertNotIn(secret, p.last_error)
        self.assertEqual(simplefin.load_access(self.keep / "hold"), phone_bank.KEY, "and the key it had just been given is still held")

    def test_what_the_phone_did_not_save_is_not_called_saved(self):
        # phone/worker.mjs asks for this when the phone refuses a save the page had counted on.
        connect_and_read(self.phone, remember="on")
        self.phone.handle("key")
        out = self.phone.handle("not_saved", {"during": "key_remember"})
        self.assertNotIn("save", out)
        words = text_of(out["html"])
        self.assertIn("This phone did not save that change, so it may be gone after a reload.", words)
        self.assertIn("Meant to be saved on this phone, together with your bank history. But the phone did not take the last "
                      "save, so the key may be only in this page's memory. Copy it somewhere safe, then try saving again.", words)
        self.assertNotIn("Saved on this phone, together with your bank history.", words)
        self.assertNotIn("may still be stored", words, "nothing was being taken off the phone")
        self.assertIn('data-cmd="save_again" data-busy="Saving…">Try saving again</button>', out["html"])
        self.assertEqual(self.phone.info["storage"], "kept" if self.phone.info["visits"] > 1 else "first", "one refusal does not switch saving off")
        # A key that was only being held is still held in the page, to go to the phone with the next save that works.
        other = bank_phone(self.root / "other")
        other.handle("connect", {"token": phone_bank.TOKEN})
        out = other.handle("not_saved", {"during": "connect"})
        words = text_of(out["html"])
        self.assertIn("This phone is meant to be holding it until you choose where it lives. But the phone did not take the "
                      "last save, so the key may be only in this page's memory. Copy it somewhere safe, then try saving again.", words)
        self.assertNotIn("This phone is holding it until", words)
        self.assertEqual(simplefin.load_access(self.root / "other" / "keep" / "hold"), phone_bank.KEY, "nothing is given up")
        self.assertEqual(other.handle("key_copy"), {"ok": True, "copy": phone_bank.KEY})
        for label in ("Copy my key", "Try saving again", "Remember on this phone", "I saved it myself. Stop holding it."):
            self.assertIn(label, words)
        # At the very start only the count of visits was being saved. Someone with nothing here is not troubled with
        # it on the first screen, and the About screen says how things stand.
        fresh = bank_phone(self.root / "fresh")
        out = fresh.handle("not_saved", {"during": "start"})
        self.assertTrue(out["home"])
        self.assertNotIn("did not take", text_of(out["html"]))
        self.assertNotIn('data-cmd="key"', out["html"])
        self.assertIn("This phone did not take the page's last save", text_of(fresh.handle("about")["html"]))
        # Someone whose key and history are on this phone is told on the first screen too.
        back = self.reload()
        out = back.handle("not_saved", {"during": "start"})
        words = text_of(out["html"])
        self.assertIn("This phone did not take the page's last save, so what it has stored may not match what this page shows.", words)
        self.assertIn('data-cmd="key">Key and data</button>', out["html"])

    def test_the_days_requests_to_simplefin_are_counted_across_reloads(self):
        connect_and_read(self.phone)    # one token, one list of accounts, two pieces of history
        note = json.loads((self.keep / phone.NOTE).read_text(encoding="utf-8"))
        self.assertEqual(note["asked"], {"day": BANK_DAY, "n": 4})
        p = self.phone
        while len(self.fetches) + len(self.claims) < phone.ASKS_A_DAY:
            p = self.reload()
            self.assertEqual(p.handle("accounts")["title"], "Your accounts")
        asked = (len(self.claims), len(self.fetches))
        again = self.reload()
        out = again.handle("accounts")
        self.assertIn("That is enough checks for today.", text_of(out["html"]))
        self.assertIn("That is enough checks for today.", self.words("connect", {"token": phone_bank.TOKEN}, p=again))
        self.assertEqual((len(self.claims), len(self.fetches)), asked, "nothing more is asked that day, and a token is not spent")
        # The next day it starts again.
        tomorrow = self.reload(today="2026-12-02")
        self.assertEqual(tomorrow.handle("accounts")["title"], "Your accounts")
        self.assertEqual(json.loads((self.keep / phone.NOTE).read_text(encoding="utf-8"))["asked"], {"day": "2026-12-02", "n": 1})

    def test_a_page_that_cannot_save_still_counts_while_it_is_open(self):
        p = self.again(can_save=False)
        p.handle("connect", {"key": phone_bank.KEY})
        for _ in range(phone.ASKS_A_DAY):
            p.handle("accounts")
        self.assertEqual(len(self.fetches), phone.ASKS_A_DAY)
        self.assertIn("That is enough checks for today.", self.words("accounts", p=p))
        self.assertEqual(len(self.fetches), phone.ASKS_A_DAY)

    def test_every_bank_button_does_something_the_program_knows(self):
        named = set()
        for html in bank_screens(self, self.root / "screens").values():
            named.update(re.findall(r'data-(?:cmd|copy)="([^"]+)"', html))
        self.assertEqual(named - set(self.phone._commands), set())
        self.assertGreaterEqual(named, {"ask_ai", "ask_ai_set", "ai_copy",
                                        "bank", "reconnect", "connect", "accounts", "accounts_save", "sync", "key", "key_copy",
                                        "key_saved", "key_remember", "key_unremember", "key_forget", "erase", "erase_go", "computer", "home"})
        self.assertLessEqual(phone.BANK_COMMANDS, set(self.phone._commands))


class BankSummary(BankCase):
    """The summary to paste into an AI chat (finlib/ai_summary.py), from the made-up bank."""

    def summary(self, p: phone.Phone | None = None) -> str:
        out = (p or self.phone).handle("ai_copy")
        self.assertTrue(out["ok"], (p or self.phone).last_error)
        self.assertEqual(set(out), {"ok", "copy"}, "the summary is handed over alone")
        return out["copy"]

    def test_it_is_offered_where_the_money_is_and_says_what_it_is(self):
        money = text_of(connect_and_read(self.phone)["html"])
        self.assertIn("Ask Claude about this", money)
        words = self.words("ask_ai")
        for said in ("Copy the summary", "Open Claude", "What goes in", "What is copied", "Never in it: your key, account numbers"):
            self.assertIn(said, words)
        text = self.summary()
        self.assertTrue(text.startswith("MY MONEY SUMMARY, made Dec 1, 2026\n"))
        for part in ("== ACCOUNTS ==", "== SUBSCRIPTIONS", "== SPENDING ==", "== WHAT THIS SUMMARY LEAVES OUT ==",
                     "https://github.com/example/money", "Netflix"):
            self.assertIn(part, text)

    def test_the_words_copied_are_the_words_shown(self):
        connect_and_read(self.phone)
        for boxes in ({}, {"balances": "on"}, {"people": "on"}, {"balances": "on", "people": "on"}):
            html = self.phone.handle("ask_ai_set", boxes)["html"]
            shown = re.search(r'<pre class="copytext">(.*?)</pre>', html, re.DOTALL).group(1)
            self.assertEqual(html_text.unescape(shown), self.summary(), boxes)

    def test_it_leaves_out_numbers_people_and_balances_until_asked(self):
        connect_and_read(self.phone)
        text = self.summary()
        for number in ("1234", "2345", "4821", "7710", "5678"):      # the made-up accounts' last digits
            self.assertNotIn(number, text)
        self.assertNotIn("Jordan", text)
        self.assertIn("Zelle to a person", text)
        self.assertNotIn("available", text)
        self.assertNotIn("Owes ", text)
        self.assertIn("- My balances. I can add them if you need them.", text)
        self.assertNotRegex(text, r"these files|the files|CSV|export|--[a-z]", "nobody picked a file, so nothing speaks of one")
        self.assertIn("Capital One Card (1)", text, "two accounts that come out alike are told apart")
        self.assertIn("Capital One Card (2)", text)
        more = text_of(self.phone.handle("ask_ai_set", {"balances": "on", "people": "on"})["html"])
        self.assertIn("Zelle to Jordan Lee", more)
        text = self.summary()
        self.assertIn("Zelle to Jordan Lee", text)
        self.assertIn("$1,750.00 available as of", text)
        self.assertIn("Owes $250.00 as of", text)
        self.assertIn("Worth $6,140.00 as of", text)
        self.assertNotIn("My balances. I can add them", text)
        for number in ("1234", "2345", "4821", "7710", "5678"):
            self.assertNotIn(number, text, "an account number stays out whatever is ticked")

    def test_nothing_of_the_key_or_of_simplefins_ids_is_in_it(self):
        connect_and_read(self.phone, remember="on")
        self.phone.handle("ask_ai_set", {"balances": "on", "people": "on"})
        text = self.summary()
        for secret in (*SECRETS, phone_bank.LOGIN, phone_bank.HOST, "ACT-", "sf-1", "conn_id"):
            self.assertNotIn(secret, text)
        ids = [a["id"] for a in phone_bank.payload()["accounts"]]
        self.assertTrue(ids)
        for ident in ids:
            self.assertNotIn(ident, text)

    def test_a_name_written_as_code_stays_plain_words(self):
        p = bank_phone(self.root / "coded", shape=CODED)
        connect_and_read(p)
        html = p.handle("ask_ai")["html"]
        self.assertEqual(pieces(html).other, [])
        self.assertNotIn("<img", html)
        self.assertIn("&lt;img src=x onerror=alert", html)
        self.assertIn("<img src=x onerror=alert", self.summary(p), "the clipboard gets the words as they are: it is plain text")

    def test_what_was_ticked_lasts_for_the_visit_and_is_not_saved(self):
        connect_and_read(self.phone, remember="on")
        self.phone.handle("ask_ai_set", {"people": "on"})
        self.assertIn("Jordan Lee", self.summary())
        self.assertIn("Jordan Lee", self.words("ask_ai"), "coming back to the screen keeps what was ticked")
        again = self.reload()
        self.assertNotIn("Jordan Lee", self.summary(again))

    def test_with_nothing_read_there_is_nothing_to_copy(self):
        out = self.phone.handle("ai_copy")
        self.assertTrue(out["ok"])
        self.assertNotIn("copy", out)
        self.assertIn("There is no history to summarize yet. Sync first.", text_of(out["html"]))
        self.phone.handle("connect", {"token": phone_bank.TOKEN})
        self.assertNotIn("copy", self.phone.handle("ai_copy"), "a key alone is not a history")
        self.assertNotIn("copytext", self.phone.handle("ask_ai")["html"])


# ---------------------------------------------------------------- bank sync, with a phone that can refuse a save

DOUBT = r"did not take the (page's )?last save|may still be stored on this phone"
NOT_A_TOKEN = "bm90IGEgcmVhbCB0b2tlbg=="


def note_on(folder: Path) -> dict:
    try:
        return json.loads((folder / phone.NOTE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def counted(n: int) -> dict:
    return {"day": BANK_DAY, "n": n}


class Tab:
    """The page as phone/worker.mjs runs it, with a folder standing in for what the phone keeps between visits.

    Each command goes the way the worker sends it. First the requests it may make are counted, and that count is
    saved. Then the command runs. Then what it changed is saved, and when the phone refuses, the program is asked
    for the screen that says so. A save makes the phone's folder match the page's, also in what is no longer there,
    as the browser's does. `refuse` makes the phone say no to every save."""

    lands = False    # with refuse: the phone says no, and keeps the save all the same, as a save cut off late can

    def __init__(self, root: Path, *, claims: list | None = None, fetches: list | None = None, claimer=None, fetcher=None,
                 can_save: bool = True, **start):
        self.stored = root / "phone"    # what the phone holds: all that is left when the page closes
        self.keep, self.session = root / "page" / "keep", root / "page" / "session"
        shutil.rmtree(root / "page", ignore_errors=True)    # a page that opens has nothing in its memory
        self.can_save, self.refuse = can_save, False
        self.asking: list[bool] = []    # for each command: whether the worker said a request may be on its way
        if can_save and self.stored.is_dir():
            shutil.copytree(self.stored, self.keep)
        self.page = phone.Phone(self.keep, self.session, build={"repo": "https://github.com/example/money"},
                                claimer=claimer or phone_bank.claimer(claims), fetcher=fetcher or phone_bank.fetcher(fetches))
        self.first = self.send("start", {"protected": True, "today": BANK_DAY, **start})
        assert self.first["ok"], self.page.last_error

    def save(self) -> bool:
        if not self.can_save or (self.refuse and not self.lands):
            return False
        shutil.rmtree(self.stored, ignore_errors=True)
        if self.keep.is_dir():
            shutil.copytree(self.keep, self.stored)
        return not self.refuse

    def fail(self) -> dict:
        """What phone/worker.mjs does when something fails outside the program's own answer: it asks the phone to
        save, where it saves at all, and then asks the program what to show (failed, in the worker)."""
        saved = self.save() if self.can_save else False
        return self.page.handle("page_failed", {"saved": saved})

    def send(self, cmd: str, args: dict | None = None) -> dict:
        args = dict(args or {})
        if cmd == "start":
            args["can_save"] = self.can_save
        ahead = self.page.handle("count_ahead", {"cmd": cmd, "args": args})
        self.asking.append(ahead.get("asks", 0) > 0)
        if ahead.get("save") and not self.save() and self.can_save:
            self.page.handle("not_saved", {"during": "count_ahead"})
        out = self.page.handle(cmd, args)
        if out.get("save"):
            out["saved"] = self.save()
            if not out["saved"] and self.can_save:
                out = {**self.page.handle("not_saved", {"during": cmd}), "saved": False}
        return out

    def words(self, cmd: str, args: dict | None = None) -> str:
        out = self.send(cmd, args)
        assert out["ok"], self.page.last_error
        return text_of(out["html"])

    def connect_and_read(self, **form) -> None:
        for cmd, args in (("connect", {"token": phone_bank.TOKEN, **form}), ("accounts", {}), ("accounts_save", {})):
            out = self.send(cmd, args)
            assert out["ok"] and out.get("saved"), self.page.last_error


class BankSaving(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="phone-saving-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.claims: list = []
        self.fetches: list = []

    def tab(self, root: Path | None = None, **more) -> Tab:
        """The page, opened (or reloaded) on the same phone."""
        return Tab(root or self.root, claims=self.claims, fetches=self.fetches, **more)

    def keys_on(self, folder: Path) -> list[str]:
        return [name for name in files_in(folder) if name.endswith(simplefin.ACCESS_FILE)]

    # ------------------------------------------------------------ a save the phone refuses

    # ------------------------------------------------------------ what a refused save leaves in doubt

    def test_a_save_the_phone_said_no_to_may_have_landed_so_what_it_carried_stays_in_doubt(self):
        tab = self.tab()
        tab.refuse = tab.lands = True    # the phone says no to holding the new key, but keeps it all the same
        out = tab.send("connect", {"token": phone_bank.TOKEN})
        self.assertIs(out["saved"], False)
        self.assertEqual(self.keys_on(tab.stored), ["hold/simplefin_access"], "the key did land on the phone")
        # Its owner saves the key and tells the page to stop holding it. The phone refuses that too, so it may still
        # have the key that the first save was carrying, and the screen has to say so.
        tab.lands = False
        words = text_of(tab.send("key_saved")["html"])
        self.assertIn(phone.STILL_STORED.format(what=phone_page.LEFT["key"]), words)
        self.assertEqual(self.keys_on(tab.stored), ["hold/simplefin_access"], "and it does")
        tab.refuse = False
        self.assertIn(phone.SAVED_AGAIN, text_of(tab.send("save_again")["html"]))
        self.assertEqual(self.keys_on(tab.stored), [], "a save that works takes it off")

    def test_a_key_the_phone_may_still_have_is_not_taken_for_a_new_one_put_in_the_same_place(self):
        tab = self.tab()
        tab.connect_and_read()
        self.assertTrue(tab.send("key_remember")["saved"])
        self.assertEqual(self.keys_on(tab.stored), ["bank/data/simplefin_access"])
        # Forget the key, and the phone refuses. Then paste another key to remember, in the same place, and the
        # phone refuses again. The phone may still have the first key, whatever the names of the files say.
        tab.refuse = True
        self.assertIn(phone.STILL_STORED.format(what=phone_page.LEFT["key"]), text_of(tab.send("key_forget")["html"]))
        other = phone_bank.KEY.replace(phone_bank.PASSWORD, "another-made-up-password")
        words = text_of(tab.send("connect", {"key": other, "remember": "on"})["html"])
        self.assertIn(phone.STILL_STORED.format(what=phone_page.LEFT["old key"]), words)
        self.assertEqual(simplefin.load_access(tab.stored / "bank" / "data"), phone_bank.KEY, "the phone does still have the first key")
        # Until a save works, every screen keeps saying it.
        self.assertIn(phone_page.LEFT["old key"], text_of(tab.send("key")["html"]))
        tab.refuse = False
        self.assertIn(phone.SAVED_AGAIN, text_of(tab.send("save_again")["html"]))
        self.assertEqual(simplefin.load_access(tab.stored / "bank" / "data"), other, "and then the phone has the new key only")
        self.assertNotIn(phone_page.LEFT["old key"], text_of(tab.send("key")["html"]))

    def test_a_count_the_phone_would_not_save_is_not_taken_for_a_save_that_worked(self):
        tab = self.tab(fetcher=phone_bank.fetcher(self.fetches))
        tab.refuse = True
        tab.send("connect", {"token": phone_bank.TOKEN})    # the phone did not take the key
        tab.refuse = False
        # The worker saves the count before a command that may ask SimpleFIN, and tells the program when the phone
        # refused (count_ahead, then not_saved). The command after it must not take that save as one that worked.
        ahead = tab.page.handle("count_ahead", {"cmd": "accounts", "args": {}})
        self.assertTrue(ahead.get("save"))
        tab.page.handle("not_saved", {"during": "count_ahead"})

        def breaks(*args, **kwargs):
            raise RuntimeError("a made-up failure")
        with mock.patch.object(tab.page, "_fetch_once", breaks):
            out = tab.page.handle("accounts")
        self.assertEqual((out["ok"], out.get("failed"), out["title"]), (True, True, "Copy your key"),
                         "the key may still be only in this page, so a failure hands it over and does not say reload")

    # ------------------------------------------------------------ a failure outside the program

    def test_a_failure_outside_the_program_saves_first_and_never_loses_a_new_key(self):
        tab = self.tab()
        tab.refuse = True
        tab.send("connect", {"token": phone_bank.TOKEN})
        out = tab.fail()    # the phone refuses the save the worker tries first: the key is only in the page
        self.assertEqual((out["ok"], out.get("failed"), out["title"]), (True, True, "Copy your key"))
        words = text_of(out["html"])
        self.assertNotIn("Reload the page and try again", words)
        self.assertEqual(re.findall(r'data-(?:cmd|copy)="([^"]+)"', out["html"]), ["home", "key_copy", "key_hold", "key_saved"])
        self.assertNotIn("save", out, "the program asks for no save: the worker has just tried one")
        self.assertEqual(tab.send("key_copy"), {"ok": True, "copy": phone_bank.KEY})
        # The phone takes saves again. The worker's save puts the key on the phone, so now a reload finds it, and
        # a failure is told the plain way.
        tab.refuse = False
        self.assertEqual(tab.fail(), {"ok": False, "error": phone.BROKEN_BANK})
        self.assertEqual(simplefin.load_access(tab.stored / "hold"), phone_bank.KEY)
        self.assertEqual(self.tab().send("bank")["title"], "Your accounts", "and a reload does find it")
        # A phone that saves nothing: the worker does not try, and the key is handed over.
        nowhere = self.tab(self.root / "nowhere", can_save=False)
        nowhere.send("connect", {"token": phone_bank.TOKEN})
        out = nowhere.fail()
        self.assertEqual((out["ok"], out.get("failed"), out["title"]), (True, True, "Copy your key"))
        self.assertIn("The page cannot put this key on this phone on this visit, so the copy you keep is the only one.", text_of(out["html"]))
        self.assertEqual(self.claims, [phone_bank.TOKEN, phone_bank.TOKEN], "each token was traded once")
        # With no new key, there is nothing to hand over.
        pasted = self.tab(self.root / "pasted")
        pasted.send("connect", {"key": phone_bank.KEY})
        self.assertEqual(pasted.fail(), {"ok": False, "error": phone.BROKEN_BANK})

    def test_a_page_that_is_not_alone_asks_for_no_save_even_where_the_phone_could_save(self):
        # The worker opens no storage when the page is not alone, so it says it cannot save. Should it ever say it
        # can, the program still asks for no save: another tab may be saving the same files.
        unsure = Tab(self.root / "unsure", claims=self.claims, fetches=self.fetches, can_save=True, alone=False)
        self.assertIn(phone_page.NOT_KEPT, text_of(unsure.first["html"]))
        self.assertFalse(unsure.first.get("save"))
        for cmd, args in (("demo", {}), ("connect", {"token": phone_bank.TOKEN}), ("key_hold", {}), ("key_saved", {})):
            self.assertFalse(unsure.send(cmd, args).get("save"), cmd)
        self.assertFalse(unsure.stored.exists(), "nothing was saved on the phone")

    def test_a_page_that_could_not_make_sure_it_is_alone_saves_nothing(self):
        tab = self.tab()
        tab.connect_and_read()
        self.assertTrue(tab.send("key_remember")["saved"])
        before = files_in(tab.stored)
        # The browser would not say whether another tab has the page (phone/app.js): the worker opens no storage,
        # so it hands the program nothing that was saved, and says why.
        alone = Tab(self.root, claims=self.claims, fetches=self.fetches, can_save=False, alone=False)
        words = text_of(alone.first["html"])
        self.assertIn(phone_page.NOT_KEPT, words)
        self.assertNotIn("save", alone.send("demo"))
        self.assertEqual(alone.page.handle("count_ahead", {"cmd": "connect", "args": {"token": phone_bank.TOKEN}}).get("save"), None)
        self.assertEqual(files_in(tab.stored), before, "what another tab saved is untouched")

    def test_a_key_being_held_is_not_given_up_when_the_phone_refuses_a_save(self):
        tab = self.tab()
        tab.refuse = True
        out = tab.send("connect", {"token": phone_bank.TOKEN})
        self.assertIs(out["saved"], False)
        self.assertNotIn("next", out, "the screen that says the key is not safe yet stays up")
        words = text_of(out["html"])
        self.assertIn("This phone is meant to be holding it until you choose where it lives. But the phone did not take the "
                      "last save, so the key may be only in this page's memory.", words)
        self.assertEqual(self.keys_on(tab.stored), [], "the phone has no key")
        self.assertEqual(tab.send("key_copy"), {"ok": True, "copy": phone_bank.KEY}, "and the page still does")
        # The phone takes saves again. The very next one puts the held key there: nobody has to ask a second time.
        tab.refuse = False
        out = tab.send("accounts")
        self.assertIs(out["saved"], True)
        self.assertIn("This phone is holding it for now, so that a reload cannot lose it.", text_of(out["html"]))
        self.assertEqual(simplefin.load_access(tab.stored / "hold"), phone_bank.KEY)
        again = self.tab()
        self.assertEqual(again.send("bank")["title"], "Your accounts", "and a reload finds it")
        self.assertEqual(self.claims, [phone_bank.TOKEN], "the token was traded once")

    def test_a_key_the_phone_already_holds_survives_a_later_refusal(self):
        tab = self.tab()
        self.assertIs(tab.send("connect", {"token": phone_bank.TOKEN})["saved"], True)
        tab.refuse = True
        out = tab.send("accounts")
        self.assertIs(out["saved"], False)
        self.assertRegex(text_of(out["html"]), DOUBT)
        self.assertEqual(simplefin.load_access(tab.keep / "hold"), phone_bank.KEY, "the page gives up nothing")
        tab.refuse = False
        self.assertIs(tab.send("accounts")["saved"], True)
        self.assertIs(tab.send("accounts_save", {})["saved"], True)
        self.assertEqual(simplefin.load_access(tab.stored / "hold"), phone_bank.KEY, "and a save that works deletes nothing")
        self.assertIn("This phone is holding it until you choose where it lives.", tab.words("key"))
        self.assertEqual(self.tab().send("bank")["title"], "Your accounts")

    def test_forgetting_erasing_and_stopping_say_so_when_the_phone_would_not_save(self):
        key, both = "Your key", "Your key and your bank history"
        cases = (("key_forget", {"remember": "on"}, key), ("key_unremember", {"remember": "on"}, both),
                 ("erase_go", {"remember": "on"}, both), ("key_saved", {}, key), ("key_forget", {}, key), ("erase_go", {}, key))
        for n, (cmd, form, what) in enumerate(cases):
            case = f"{cmd} {form}"
            tab = self.tab(self.root / f"case-{n}")
            tab.connect_and_read(**form)
            before = files_in(tab.stored)
            self.assertEqual(len(self.keys_on(tab.stored)), 1, case)
            tab.refuse = True
            out = tab.send(cmd)
            self.assertIs(out["saved"], False, case)
            words = text_of(out["html"])
            self.assertIn(f"This phone would not save that change. {what} may still be stored on this phone. Try saving again, "
                          "or clear this site's data in the browser's settings.", words, case)
            for untrue in ("The key is forgotten on this phone.", "Everything this page had saved on this phone is erased.",
                           "are off this phone", "This phone no longer holds your key.", "It is gone from this phone"):
                self.assertNotIn(untrue, words, case)
            self.assertIn('data-cmd="save_again"', out["html"], case)
            self.assertEqual(files_in(tab.stored), before, f"{case}: the phone has it all still")
            # Until a save works, every screen that says where things are says this too.
            for look in ("home", "key", "about", "key"):
                said = tab.words(look)
                self.assertRegex(said, DOUBT, f"{case}: {look}")
                self.assertNotIn("The key is not, so", said, f"{case}: {look}")
                self.assertNotIn("It is gone from this phone", said, f"{case}: {look}")
            self.assertIn(f"{what} may still be stored on this phone until a save works.", tab.words("key"), case)
            # Trying again while the phone still refuses changes nothing, and says the same.
            self.assertIn(f"{what} may still be stored on this phone.", tab.words("save_again"), case)
            self.assertEqual(files_in(tab.stored), before, case)
            # The phone takes the save. Now it is so, and the screens say so.
            tab.refuse = False
            out = tab.send("save_again")
            self.assertIs(out["saved"], True, case)
            words = text_of(out["html"])
            self.assertIn("This phone took the save. What it has stored now matches this page.", words, case)
            self.assertNotRegex(words, DOUBT, case)
            self.assertEqual(self.keys_on(tab.stored), [], f"{case}: the key is off the phone")
            self.assertEqual(files_in(tab.stored), files_in(tab.keep), case)
            for look in ("home", "key"):
                self.assertNotRegex(tab.words(look), DOUBT, f"{case}: {look}")
            self.assertIn("took the page's last save", tab.words("about"), case)

    def test_a_refused_remember_is_not_called_remembered_and_can_be_tried_again(self):
        tab = self.tab()
        tab.connect_and_read()
        tab.refuse = True
        out = tab.send("key_remember")
        words = text_of(out["html"])
        self.assertIn("This phone did not save that change, so it may be gone after a reload.", words)
        self.assertIn("Meant to be saved on this phone, together with your bank history. But the phone did not take the last save", words)
        self.assertNotIn("are now saved on this phone", words)
        self.assertNotIn("may still be stored", words, "the key only moved: nothing was being taken off the phone")
        self.assertEqual(files_in(tab.stored), ["hold/simplefin_access", phone.NOTE], "the phone still holds the key as before")
        tab.refuse = False
        words = tab.words("save_again")
        self.assertIn("Saved on this phone, together with your bank history.", words)
        self.assertEqual(simplefin.load_access(tab.stored / "bank" / "data"), phone_bank.KEY)
        self.assertNotIn("hold/simplefin_access", files_in(tab.stored))
        self.assertIn("Subscriptions found", self.tab().words("bank"))

    def test_one_refusal_does_not_switch_saving_off_for_the_rest_of_the_visit(self):
        tab = self.tab()
        tab.refuse = True
        self.assertIs(tab.send("connect", {"key": phone_bank.KEY})["saved"], False)
        self.assertRegex(tab.words("about"), DOUBT)
        tab.refuse = False
        words = tab.words("key_remember")
        self.assertIn("Your key and your bank history are now saved on this phone.", words)
        self.assertEqual(simplefin.load_access(tab.stored / "bank" / "data"), phone_bank.KEY)
        self.assertIn("took the page's last save", tab.words("about"))

    def test_a_save_that_works_puts_the_doubt_to_rest(self):
        tab = self.tab()
        tab.connect_and_read(remember="on")
        self.assertIs(tab.send("key_forget")["saved"], True)
        self.assertEqual(self.keys_on(tab.stored), [])
        # A later save is refused. The key went off the phone before that, so nothing says it may still be there.
        tab.refuse = True
        words = tab.words("save_again")
        self.assertIn("This phone did not save that change, so it may be gone after a reload.", words)
        self.assertNotIn("may still be stored", words)
        self.assertIn("This phone did not take the page's last save", tab.words("key"))

    def test_while_a_save_has_not_gone_through_every_screen_about_the_key_says_so(self):
        for form in ({}, {"remember": "on"}):
            tab = self.tab(self.root / ("kept" if form else "held"))
            tab.connect_and_read(**form)
            tab.refuse = True
            self.assertIs(tab.send("accounts")["saved"], False)
            for look in ("home", "bank", "key", "about"):
                out = tab.send(look)
                self.assertTrue(out["ok"], tab.page.last_error)
                words = text_of(out["html"])
                self.assertRegex(words, DOUBT, f"{form} {look}")
                for untrue in ("This phone is holding it for now", "This phone is holding it until",
                               "Saved on this phone, together with your bank history.", "took the page's last save"):
                    self.assertNotIn(untrue, words.replace("did not take the page's last save", ""), f"{form} {look}")
            self.assertIn('data-cmd="key">Key and data</button>', tab.send("home")["html"], "the first screen leads to the button")

    def test_at_the_start_a_refused_save_is_told_to_someone_with_something_here(self):
        tab = self.tab()
        tab.connect_and_read(remember="on")
        again = Tab(self.root, claims=self.claims, fetches=self.fetches)
        self.assertNotRegex(text_of(again.first["html"]), DOUBT)
        # The same phone, refusing from the first moment. Tab saves at the start, so the refusal is set up by hand.
        refusing = Tab.__new__(Tab)
        refusing.stored, refusing.keep, refusing.session = again.stored, again.keep, again.session
        shutil.rmtree(self.root / "page")
        shutil.copytree(refusing.stored, refusing.keep)
        refusing.can_save, refusing.refuse, refusing.asking = True, True, []
        refusing.page = phone.Phone(refusing.keep, refusing.session, claimer=phone_bank.claimer(self.claims), fetcher=phone_bank.fetcher(self.fetches))
        first = refusing.send("start", {"protected": True, "today": BANK_DAY})
        self.assertTrue(first["home"])
        self.assertIn("This phone did not take the page's last save, so what it has stored may not match what this page shows.", text_of(first["html"]))
        # Someone new, with nothing here but the count of visits, is not troubled with it on the first screen.
        new = Tab.__new__(Tab)
        new.stored, new.keep, new.session = self.root / "new" / "phone", self.root / "new" / "page" / "keep", self.root / "new" / "page" / "session"
        new.can_save, new.refuse, new.asking = True, True, []
        new.page = phone.Phone(new.keep, new.session)
        first = new.send("start", {"protected": True, "today": BANK_DAY})
        self.assertTrue(first["home"])
        self.assertNotRegex(text_of(first["html"]), DOUBT)
        self.assertRegex(new.words("about"), DOUBT)

    def test_what_simplefin_said_is_still_shown_when_the_phone_refuses_the_save(self):
        tab = self.tab()
        tab.refuse = True
        out = tab.send("connect", {"token": NOT_A_TOKEN})
        self.assertEqual(out["title"], "Connect my banks", "there is no key here to look after, so the boxes come back")
        words = text_of(out["html"])
        self.assertIn("SimpleFIN says this setup token was already used or doesn't exist.", words)
        self.assertIn("This phone did not save that change", words)
        self.assertIn('name="token"', out["html"])
        # With a key in the page, the screen about the key goes up, and still carries SimpleFIN's words.
        other = Tab(self.root / "other", fetcher=unreachable)
        other.send("connect", {"key": phone_bank.KEY})
        other.refuse = True
        out = other.send("accounts")
        self.assertEqual(out["title"], "Key and data")
        self.assertIn(UNREACHABLE, text_of(out["html"]))

    def test_a_page_that_could_not_open_its_storage_does_not_speak_for_the_phone(self):
        tab = self.tab(can_save=False)
        tab.send("connect", {"key": phone_bank.KEY})
        words = tab.words("key")
        self.assertIn("Only in this page's memory. The page forgets it when you close it.", words)
        self.assertNotIn("gone from this phone", words)
        words = tab.words("key_forget")
        self.assertIn("The key is forgotten in this page. The page could not open its storage on this phone this time, so it "
                      "cannot tell if an earlier visit saved anything here. To be sure, clear this site's data in the browser's "
                      "settings.", words)
        self.assertNotIn("The key is forgotten on this phone.", words)
        words = tab.words("erase_go")
        self.assertIn("Everything in this page's memory is erased.", words)
        self.assertNotIn("Everything this page had saved on this phone is erased.", words)
        self.assertNotRegex(words + tab.words("key"), DOUBT, "nothing was refused: there was nowhere to save")
        self.assertIn("could not open its storage on this phone", tab.words("about"))

    # ------------------------------------------------------------ the day's count of requests

    def watched(self, root: Path) -> tuple[Tab, list]:
        """A page whose every request to SimpleFIN first notes what the phone had counted at that moment."""
        seen: list = []
        claim, fetch = phone_bank.claimer(self.claims), phone_bank.fetcher(self.fetches)
        stored = root / "phone"

        def claimer(token):
            seen.append(note_on(stored).get("asked"))
            return claim(token)

        def fetcher(*args, **kwargs):
            seen.append(note_on(stored).get("asked"))
            return fetch(*args, **kwargs)

        return Tab(root, claimer=claimer, fetcher=fetcher), seen

    def test_each_request_is_counted_on_the_phone_before_it_leaves(self):
        tab, seen = self.watched(self.root)
        tab.connect_and_read()    # one token, one list of accounts, two pieces of history
        self.assertEqual(seen, [counted(1), counted(2), counted(4), counted(4)],
                         "a sync that may send two requests has both on the phone before the first one goes")
        self.assertEqual(note_on(tab.stored)["asked"], counted(4))
        self.assertEqual(tab.asking, [False, True, True, True], "and the screen is told each time that a request may be on its way")
        # A later sync asks for one piece. Two are counted before it goes, and the one not sent comes off again.
        with phone.closing(db.connect(tab.session / "bank" / "data" / phone.DATABASE)) as conn:
            db.set_meta(conn, "simplefin_last_sync", "2026-11-30T08:00:00")
            conn.commit()
        self.assertIn("Nothing new since the last sync.", tab.words("sync"))
        self.assertEqual(seen[4:], [counted(6)])
        self.assertEqual(note_on(tab.stored)["asked"], counted(5), "on the phone too")
        # A sync that is too soon sends nothing, and leaves the count where it was.
        self.assertIn("Synced a few minutes ago.", tab.words("sync"))
        self.assertEqual(len(seen), 5)
        self.assertEqual(note_on(tab.stored)["asked"], counted(5))
        self.assertEqual(note_on(tab.keep)["asked"], counted(5))
        # A page closed while a request was on its way had counted it already: the next visit starts from what the phone has.
        self.assertEqual(self.tab().page._asked()[1], 5)

    def test_nothing_is_counted_for_what_sends_nothing(self):
        tab = self.tab()
        for cmd, args in (("home", {}), ("bank", {}), ("connect", {}), ("connect", {"key": phone_bank.KEY}), ("key", {}),
                          ("key_copy", {}), ("key_remember", {}), ("key_unremember", {}), ("about", {}), ("erase", {})):
            self.assertTrue(tab.send(cmd, args)["ok"], f"{cmd}: {tab.page.last_error}")
        self.assertEqual(tab.asking, [False] * 11, "the start, and each of those")
        self.assertNotIn("asked", note_on(tab.stored))
        self.assertEqual((self.claims, self.fetches), ([], []))
        # Where the page's rules are not on, nothing is sent, so nothing is counted.
        off = Tab(self.root / "off", claims=self.claims, fetches=self.fetches, protected=False)
        off.send("connect", {"token": phone_bank.TOKEN})
        self.assertEqual((off.asking, note_on(off.stored).get("asked"), self.claims), ([False, False], None, []))

    def test_the_limit_holds_when_requests_are_counted_ahead(self):
        tab = self.tab()
        tab.send("connect", {"key": phone_bank.KEY, "remember": "on"})
        for _ in range(phone.ASKS_A_DAY):
            self.assertEqual(tab.send("accounts")["title"], "Your accounts")
        self.assertEqual(len(self.fetches), phone.ASKS_A_DAY)
        self.assertEqual(note_on(tab.stored)["asked"], counted(phone.ASKS_A_DAY))
        self.assertIn("That is enough checks for today.", tab.words("accounts"))
        self.assertIs(tab.asking[-1], False, "nothing is on its way")
        self.assertIn("That is enough checks for today.", tab.words("connect", {"token": phone_bank.TOKEN}))
        self.assertEqual((self.claims, len(self.fetches)), ([], phone.ASKS_A_DAY), "nothing more is asked, and a token is not spent")
        self.assertEqual(note_on(tab.stored)["asked"], counted(phone.ASKS_A_DAY))
        self.assertIn("That is enough checks for today.", self.tab().words("accounts"), "after a reload too")
        self.assertEqual(len(self.fetches), phone.ASKS_A_DAY)

    def test_a_sync_that_would_pass_the_limit_stops_at_it(self):
        root = self.root / "nearly"
        (root / "phone").mkdir(parents=True)
        (root / "phone" / phone.NOTE).write_text(json.dumps({"visits": 3, "last": BANK_DAY, "asked": counted(phone.ASKS_A_DAY - 2)}), encoding="utf-8")
        tab = self.tab(root)
        tab.send("connect", {"key": phone_bank.KEY})
        tab.send("accounts")                       # one left for today
        words = tab.words("accounts_save", {})     # the first sync wants two pieces of history
        self.assertIn("That is enough checks for today.", words)
        self.assertEqual(len(self.fetches), 2, "the list of accounts and one piece: the second piece was not asked for")
        self.assertEqual(note_on(tab.stored)["asked"], counted(phone.ASKS_A_DAY))

    def test_the_count_reaches_the_phone_with_the_next_save_that_works(self):
        tab, seen = self.watched(self.root)
        tab.send("connect", {"key": phone_bank.KEY})
        tab.refuse = True
        tab.send("accounts")    # one request. The phone took neither the count nor what came back.
        self.assertEqual(seen, [None])
        self.assertNotIn("asked", note_on(tab.stored))
        self.assertEqual(note_on(tab.keep)["asked"], counted(1), "the page still has it")
        tab.refuse = False
        tab.send("accounts")
        self.assertEqual(seen[1:], [counted(2)], "both are on the phone before the second request goes")
        self.assertEqual(note_on(tab.stored)["asked"], counted(2))

    def test_erasing_takes_the_count_off_the_phone_and_the_open_page_still_keeps_it(self):
        tab = self.tab()
        tab.send("connect", {"key": phone_bank.KEY})
        for _ in range(phone.ASKS_A_DAY):
            tab.send("accounts")
        tab.send("erase_go")
        self.assertEqual(files_in(tab.stored), [], "everything is off the phone, the count with it")
        tab.send("connect", {"key": phone_bank.KEY})
        self.assertIn("That is enough checks for today.", tab.words("accounts"), "the page that asked still knows")
        # A reload after erasing starts the count again. The screens and the docs say the limit is that kind of limit.
        again = self.tab()
        again.send("connect", {"key": phone_bank.KEY})
        self.assertEqual(again.send("accounts")["title"], "Your accounts")

    # ------------------------------------------------------------ the gap between two syncs

    def test_the_gap_between_syncs_holds_within_a_visit_whatever_remember_says(self):
        tab = self.tab()
        tab.connect_and_read()    # Remember is off
        asked = len(self.fetches)
        for cmd in ("sync", "key_remember", "sync", "key_unremember", "sync"):
            words = tab.words(cmd)
            if cmd == "sync":
                self.assertIn("Synced a few minutes ago.", words)
        self.assertEqual(len(self.fetches), asked, "nothing was asked of SimpleFIN")
        # With Remember on, it holds across a reload too: the time of the last sync is saved with the history.
        tab.send("key_remember")
        self.assertIn("Synced a few minutes ago.", self.tab().words("sync"))
        self.assertEqual(len(self.fetches), asked)

    def test_with_remember_off_a_reload_empties_the_history_and_the_time_of_the_last_sync_with_it(self):
        tab = self.tab()
        tab.connect_and_read()
        asked = len(self.fetches)
        again = self.tab()    # the key was being held, so it is here. The history was only in the page.
        self.assertEqual(again.send("bank")["title"], "Your accounts")
        words = again.words("accounts_save", {})
        self.assertNotIn("Synced a few minutes ago.", words)
        self.assertIn("new transactions.", words)
        self.assertEqual(len(self.fetches), asked + 3, "the accounts and the history are read again")
        self.assertEqual(note_on(again.stored)["asked"], counted(7), "and each of those requests is in the day's count")
