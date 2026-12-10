"""The phone page's build (phone/build.py) and the page's own files (phone/).

Run with:  python3 -m unittest tests.test_phone_build

Most of these need Pyodide's files, which `npm ci --ignore-scripts` puts in node_modules/. Without them those tests
are skipped on your own computer, and fail where CI is set, so they cannot go missing there without anyone noticing.
"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finlib import look_page  # noqa: E402

PHONE = ROOT / "phone"
PYODIDE = ROOT / "node_modules" / "pyodide"
ORIGIN = "https://example-money.github.io"
REPO = "https://github.com/example-money/personal-finance-skill"
POLICY = ("default-src 'none'; script-src https://example-money.github.io 'wasm-unsafe-eval'; worker-src blob:; "
          "connect-src https://example-money.github.io https://*.simplefin.org; style-src https://example-money.github.io; "
          "img-src https://example-money.github.io data:; manifest-src https://example-money.github.io; "
          "form-action 'none'; base-uri 'none'")


def load_build():
    spec = importlib.util.spec_from_file_location("phone_build", PHONE / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = load_build()
HAVE_PYODIDE = (PYODIDE / "pyodide.asm.wasm").is_file()


def needs_pyodide(test):
    if HAVE_PYODIDE:
        return test
    if os.environ.get("CI"):
        def fail(self):
            self.fail("node_modules/pyodide is missing. The workflow has to run `npm ci --ignore-scripts` before these tests.")
        return fail
    return unittest.skip("needs `npm ci --ignore-scripts` (Pyodide's files)")(test)


class Scratch(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="phone-build-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)


class Rules(unittest.TestCase):
    """The page's rules are the main thing between a mistake in this code and someone's bank data leaving their phone."""

    def test_the_rules_are_exactly_these(self):
        # Loosening a rule has to show up here as a changed line that someone reads.
        self.assertEqual(build.policy(ORIGIN), POLICY)

    def test_the_address_cannot_smuggle_in_another_rule(self):
        for bad in ("https://a.example/path", "https://a.example/", "https://a.example; script-src *", "https://a.example 'unsafe-inline'",
                    "a.example", "*", "https://*.example", "https://a.example:port", "javascript:alert(1)", "https://a.example\nx", "", None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                build.policy(bad)
        self.assertIn("script-src http://localhost:8767 'wasm-unsafe-eval'", build.policy(" HTTP://LocalHost:8767 "))

    def test_the_page_carries_no_script_or_style_of_its_own_in_its_markup(self):
        page = (PHONE / "index.html").read_text(encoding="utf-8")
        self.assertEqual(page.count("__POLICY__"), 1)
        self.assertLess(page.index("Content-Security-Policy"), page.index("<link"), "the rules come before anything is loaded")
        self.assertLess(page.index("Content-Security-Policy"), page.index("<script"))
        self.assertEqual(re.findall(r"<script(?![^>]*\ssrc=)[^>]*>", page), [], "no script written into the page")
        self.assertNotRegex(page, r"<style|\sstyle=|\son[a-z]+=")
        self.assertIn('<meta name="referrer" content="no-referrer">', page)

    def test_the_pages_own_code_names_no_other_site_and_takes_no_shortcuts(self):
        for name in ("app.js", "worker.mjs", "engine.mjs", "index.html", "style.css"):
            text = (PHONE / name).read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"[a-z]+://[A-Za-z0-9]", text), [], f"{name} names an address")
            self.assertNotRegex(text, r"\beval\(|new Function|\.loadPackage\(|serviceWorker\.register|localStorage|sessionStorage|document\.cookie|importScripts",
                                f"{name} uses something this page does without")
        app = (PHONE / "app.js").read_text(encoding="utf-8")
        self.assertEqual(app.count("innerHTML"), 1, "the one place a screen made by Python is put on the page")
        self.assertIn("window.top !== window.self", app)


class Lock(Scratch):
    def test_the_lock_names_the_version_package_json_pins(self):
        lock = json.loads((PHONE / "pyodide.lock.json").read_text(encoding="utf-8"))
        package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["devDependencies"]["pyodide"], lock["version"], "an exact version, the same in both files")
        self.assertEqual(sorted(lock["files"]), ["pyodide-lock.json", "pyodide.asm.mjs", "pyodide.asm.wasm", "pyodide.mjs", "python_stdlib.zip"])
        for entry in lock["files"].values():
            self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")

    def test_missing_files_say_how_to_get_them(self):
        with self.assertRaises(ValueError) as caught:
            build.pyodide_files(self.root / "nothing-here")
        self.assertIn("npm ci --ignore-scripts", str(caught.exception))

    @needs_pyodide
    def test_a_changed_file_stops_the_build(self):
        copy = self.root / "pyodide"
        shutil.copytree(PYODIDE, copy)
        self.assertEqual(build.pyodide_files(copy)[0], json.loads((PHONE / "pyodide.lock.json").read_text(encoding="utf-8"))["version"])
        with open(copy / "pyodide.mjs", "ab") as f:
            f.write(b"\n// one more line\n")
        with self.assertRaises(ValueError) as caught:
            build.build(self.root / "out", ORIGIN, REPO, "", copy)
        self.assertIn("is not the file phone/pyodide.lock.json expects", str(caught.exception))
        self.assertFalse((self.root / "out").exists(), "nothing is written when a file does not match")


@needs_pyodide
class Built(Scratch):
    def setUp(self):
        super().setUp()
        self.out = self.root / "page"
        self.manifest = build.build(self.out, ORIGIN, REPO, "0123456789abcdef0123456789abcdef01234567")

    def test_what_is_in_the_folder(self):
        names = sorted(p.relative_to(self.out).as_posix() for p in self.out.rglob("*") if p.is_file())
        self.assertEqual(names, ["NOTICE.txt", "app.js", "build.json", "config.mjs", "engine.mjs", "finlib.zip", "index.html",
                                 "pyodide/pyodide-lock.json", "pyodide/pyodide.asm.mjs", "pyodide/pyodide.asm.wasm",
                                 "pyodide/pyodide.mjs", "pyodide/python_stdlib.zip", "style.css", "worker.mjs"])

    def test_the_rules_are_written_into_the_page(self):
        page = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn(f'<meta http-equiv="Content-Security-Policy" content="{POLICY}">', page)
        self.assertNotIn("__POLICY__", page)

    def test_the_program_is_exactly_finlib(self):
        with zipfile.ZipFile(self.out / "finlib.zip") as z:
            self.assertEqual(z.namelist(), [f"finlib/{p.name}" for p in sorted((ROOT / "finlib").glob("*.py"))])
            for info in z.infolist():
                self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
                self.assertEqual(info.date_time, build.STAMP)
                self.assertEqual(z.read(info), (ROOT / info.filename).read_bytes().replace(b"\r\n", b"\n"))

    def test_the_page_knows_where_its_code_is_and_which_code_it_is(self):
        text = (self.out / "config.mjs").read_text(encoding="utf-8")
        config = json.loads(text[text.index("{"): text.rindex("}") + 1])
        lock = json.loads((PHONE / "pyodide.lock.json").read_text(encoding="utf-8"))["files"]
        self.assertEqual(config, {"commit": "0123456789abcdef0123456789abcdef01234567", "repo": REPO, "test": build.TEST, "version": build.VERSION,
                                  "python_bytes": sum(lock[n]["bytes"] for n in ("pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json"))})
        self.assertIn(REPO, (self.out / "NOTICE.txt").read_text(encoding="utf-8"))
        self.assertIn("Mozilla Public License 2.0", (self.out / "NOTICE.txt").read_text(encoding="utf-8"))

    def test_the_styles_are_the_look_pages_then_the_phones(self):
        css = (self.out / "style.css").read_text(encoding="utf-8")
        self.assertTrue(css.startswith(look_page.CSS.strip()))
        self.assertIn(".btn{", css)

    def test_every_file_has_its_fingerprint(self):
        listed = json.loads((self.out / "build.json").read_text(encoding="utf-8"))
        self.assertEqual(listed, self.manifest)
        self.assertEqual((listed["origin"], listed["commit"][:7], listed["version"]), (ORIGIN, "0123456", build.VERSION))
        on_disk = {p.relative_to(self.out).as_posix() for p in self.out.rglob("*") if p.is_file()} - {"build.json"}
        self.assertEqual(set(listed["files"]), on_disk)
        for name, entry in listed["files"].items():
            data = (self.out / name).read_bytes()
            self.assertEqual((entry["bytes"], entry["sha256"]), (len(data), hashlib.sha256(data).hexdigest()), name)

    def test_the_same_code_builds_the_same_bytes(self):
        again = self.root / "again"
        self.assertEqual(build.build(again, ORIGIN, REPO, "0123456789abcdef0123456789abcdef01234567"), self.manifest)
        other = build.build(self.root / "other", "http://localhost:8767", REPO, "")
        changed = {n for n in self.manifest["files"] if self.manifest["files"][n] != other["files"][n]}
        self.assertEqual(changed, {"index.html", "config.mjs"}, "only the page's address and the commit differ")

    def test_building_again_replaces_a_build_and_nothing_else(self):
        (self.out / "left-over.txt").write_text("from an older build", encoding="utf-8")
        build.build(self.out, ORIGIN, REPO, "")
        self.assertFalse((self.out / "left-over.txt").exists())
        mine = self.root / "mine"
        mine.mkdir()
        (mine / "keep.txt").write_text("not a build", encoding="utf-8")
        with self.assertRaises(ValueError):
            build.build(mine, ORIGIN, REPO, "")
        self.assertEqual((mine / "keep.txt").read_text(encoding="utf-8"), "not a build")

    def test_odd_options_are_refused(self):
        for repo, commit in (("http://github.com/x/y", ""), ('https://github.com/x/y"><script>', ""), ("https://github.com/x/y", "not-a-commit")):
            with self.assertRaises(ValueError):
                build.build(self.root / "refused", ORIGIN, repo, commit)
        self.assertFalse((self.root / "refused").exists())


if __name__ == "__main__":
    unittest.main()
