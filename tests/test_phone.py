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

from finlib import cancel_guide, demo, look, phone, phone_page  # noqa: E402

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
            self.assertIn("The page could not check its safety rules in this browser.", words, repr(unknown))
        # It stays there on every return to the first screen, next to whatever else that screen has to say.
        p = self.new_phone(protected=False)
        words = text_of(p.handle("forget")["html"])
        self.assertIn("This browser is not applying this page's safety rules.", words)
        self.assertIn("Those files are forgotten.", words)

    def test_the_first_screen_says_what_it_is_and_what_it_cannot_do_yet(self):
        out = self.phone.handle("home")
        words = text_of(out["html"])
        self.assertTrue(out["ok"] and out["home"])
        self.assertIn("Test version", words)
        self.assertIn("Nothing is sent anywhere, and nothing is saved.", words)
        self.assertIn("Automatic bank sync is not on the phone yet.", words)
        self.assertIn("Continue on your computer", words)
        self.assertIn('<input type="file" name="files" multiple', out["html"])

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
        listed = phone_page.links(self.phone.info)
        used: dict[str, set[str]] = {}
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
                    self.assertIn(attributes.get("type"), ("file", "checkbox"), name)
                if tag == "button":
                    self.assertIn(attributes.get("type"), ("button", "submit"), name)
                if "id" in attributes:
                    self.assertEqual((tag, attributes["id"]), ("section", "reread"), name)
        # And nothing is on the list that no screen uses: the list stays as short as the screens are.
        self.assertEqual({tag: sorted(attributes) for tag, attributes in used.items()}, {tag: sorted(a) for tag, a in allowed.items()},
                         "phone/screen.mjs lets through a tag or attribute that no screen uses. Take it off the list.")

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
        self.assertIn("Bank sync with SimpleFIN", html)
        self.assertNotIn("home", self.phone.handle("computer"))

    def test_the_about_screen_says_what_is_true_on_this_phone(self):
        words = text_of(self.phone.handle("about")["html"])
        self.assertIn("This browser is applying the page's safety rules.", words)
        self.assertIn("the browser refuses any request this page makes to anywhere but this site", words)
        self.assertNotIn("SimpleFIN.", words.split("Saving on this phone")[0], "this version's rules do not let the page reach SimpleFIN")
        self.assertIn("This looks like a first visit", words)
        self.assertIn("Not affiliated with SimpleFIN or any bank.", words)
        self.assertIn("Version 9.9 · abc1234.", words)
        self.assertIn("Nothing from your files is saved in this version.", words)
        self.assertIn('<a href="NOTICE.txt" target="_blank" rel="noopener noreferrer">Open-source notices</a>', self.phone.handle("about")["html"])
        self.assertIn("kept a note from an earlier visit (visit 2)", text_of(self.new_phone().handle("about")["html"]))
        words = text_of(self.new_phone(protected=False, can_save=False).handle("about")["html"])
        self.assertIn("This browser is not applying the page's safety rules.", words)
        self.assertIn("Bank sync will stay switched off in this browser.", words)
        self.assertIn("This browser will not let the page save anything.", words)
        for unknown in (None, "yes", 1):
            words = text_of(self.new_phone(protected=unknown).handle("about")["html"])
            self.assertIn("The page could not check whether this browser is applying its safety rules.", words, repr(unknown))
            self.assertIn("Bank sync stays switched off until the check passes.", words)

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
