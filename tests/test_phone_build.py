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
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finlib import look_page  # noqa: E402

PHONE = ROOT / "phone"
PYODIDE = ROOT / "node_modules" / "pyodide"
ORIGIN = "https://example-money.github.io"
REPO = "https://github.com/example-money/personal-finance-skill"
# The one address in here that is not the page's own is SimpleFIN's, which bank sync asks for balances and transactions.
POLICY = ("default-src 'none'; script-src https://example-money.github.io 'wasm-unsafe-eval'; worker-src blob:; "
          "connect-src https://example-money.github.io https://*.simplefin.org; style-src https://example-money.github.io; "
          "img-src https://example-money.github.io data:; manifest-src https://example-money.github.io; "
          "form-action 'none'; base-uri 'none'")
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def load_build(phone: Path = PHONE):
    spec = importlib.util.spec_from_file_location("phone_build", phone / "build.py")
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
        # Requests may go to two places and no third: the page's own address and SimpleFIN's.
        self.assertEqual(re.findall(r"connect-src ([^;]*);", build.policy(ORIGIN)), [f"{ORIGIN} https://*.simplefin.org"])
        self.assertEqual(sorted(set(re.findall(r"[a-z]+://[^ ;]+", build.policy(ORIGIN)))), ["https://*.simplefin.org", ORIGIN])
        self.assertEqual(build.BANK, "https://*.simplefin.org")
        with self.assertRaises(TypeError):
            build.policy(ORIGIN, bank=False)    # there is one set of rules, and no switch that makes another

    def test_the_address_cannot_smuggle_in_another_rule(self):
        for bad in ("https://a.example/path", "https://a.example/", "https://a.example; script-src *", "https://a.example 'unsafe-inline'",
                    "a.example", "*", "https://*.example", "https://a.example:port", "javascript:alert(1)", "https://a.example\nx", "", None,
                    # letters that only look plain: a long s, a Kelvin sign, a dotless i. Lowering them must not let them in.
                    "https://example\u017f.io", "https://\u212aelvin.example", "https://m\u0131ke.example", "https://\u0430.example",
                    "https://a..example", "https://.example", "https://a.example.", "https://-a.example", "https://a-.example",
                    "https://a.example:0", "https://a.example:65536", "https://a.example:99999", "https://a.example:",
                    # http is for this computer only
                    "http://a.example", "http://a.example:8767", "http://192.168.1.5:8000", "http://localhost.evil.example",
                    "ftp://a.example", "https://user@a.example", "https://[::1]:8767", "https://a.example#x", "https://a.example?x"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                build.policy(bad)
        self.assertIn("script-src http://localhost:8767 'wasm-unsafe-eval'", build.policy(" HTTP://LocalHost:8767 "))
        for good, written in (("https://A.Example", "https://a.example"), ("https://a.example:8443", "https://a.example:8443"),
                              ("http://127.0.0.1:5000", "http://127.0.0.1:5000"), ("http://localhost", "http://localhost"),
                              ("https://xn--bcher-kva.example", "https://xn--bcher-kva.example"), ("https://a-b.c-d.example:65535", "https://a-b.c-d.example:65535")):
            self.assertEqual(build.check_origin(good), written)

    def test_the_page_carries_no_script_or_style_of_its_own_in_its_markup(self):
        page = (PHONE / "index.html").read_text(encoding="utf-8")
        self.assertEqual(page.count("__POLICY__"), 1)
        self.assertLess(page.index("Content-Security-Policy"), page.index("<link"), "the rules come before anything is loaded")
        self.assertLess(page.index("Content-Security-Policy"), page.index("<script"))
        self.assertEqual(re.findall(r"<script(?![^>]*\ssrc=)[^>]*>", page), [], "no script written into the page")
        self.assertNotRegex(page, r"<style|\sstyle=|\son[a-z]+=")
        self.assertIn('<meta name="referrer" content="no-referrer">', page)

    def test_the_pages_own_code_names_no_other_site_and_takes_no_shortcuts(self):
        self.assertEqual(sorted(p.name for p in PHONE.iterdir() if p.suffix in (".js", ".mjs", ".html", ".css")),
                         sorted((*build.PAGE_FILES, "style.css")), "every file of the page is built into it, and checked here")
        for name in (*build.PAGE_FILES, "style.css"):
            text = (PHONE / name).read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"[a-z]+://[A-Za-z0-9]", text), [], f"{name} names an address")
            self.assertNotRegex(text, r"\beval\(|new Function|\.loadPackage\(|serviceWorker\.register|localStorage|sessionStorage|document\.cookie|importScripts",
                                f"{name} uses something this page does without")
        app = (PHONE / "app.js").read_text(encoding="utf-8")
        self.assertIn("window.top !== window.self", app)

    def test_a_screen_reaches_the_page_through_one_door(self):
        # Python's screens are HTML. They are read in one place (screen.mjs), apart from the page, and checked there
        # before app.js shows them. No other file turns text into markup, by any of the ways a page has.
        ways = r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|DOMParser|createContextualFragment|setHTMLUnsafe|parseHTMLUnsafe|srcdoc"
        found = {name: re.findall(ways, (PHONE / name).read_text(encoding="utf-8")) for name in build.PAGE_FILES}
        self.assertEqual({name: hits for name, hits in found.items() if hits}, {"screen.mjs": ["innerHTML"]})
        door = (PHONE / "screen.mjs").read_text(encoding="utf-8")
        self.assertIn('document.createElement("template")', door, "a template's contents are not part of the page while they are read")
        app = (PHONE / "app.js").read_text(encoding="utf-8")
        self.assertEqual(app.count("screenFrom("), 1)
        self.assertRegex(app, r"const made = screenFrom\(out\.html, links\);\s+if \(!made\) \{\s+stopped\(\);\s+return false;\s+\}\s+screen\.replaceChildren\(made\);")

    def test_the_bank_sender_is_told_what_the_rules_check_found(self):
        # The page checks at start-up that the browser applies its rules. What it found has to reach the one piece
        # of code that can send anything to a bank (finlib/browser_http.py), or the check decides nothing.
        engine = (PHONE / "engine.mjs").read_text(encoding="utf-8")
        self.assertIn('pyodide.globals.set("_rules_on", rulesOn === true);', engine)
        self.assertIn("browser_http.install(_rules_on)", engine)
        self.assertNotIn("browser_http.install()", engine)
        worker = (PHONE / "worker.mjs").read_text(encoding="utf-8")
        self.assertRegex(worker, r"protectedHere = await rulesAreOn\([^;]+\);[\s\S]+startEngine\(\{[^}]*rulesOn: protectedHere")
        self.assertEqual(engine.count("async function rulesAreOn("), 1)
        live = (ROOT / "tests" / "phone_live" / "live-worker.mjs").read_text(encoding="utf-8")
        self.assertNotIn("function rulesAreOn", live, "the live check uses the page's own check, not a copy of it")
        self.assertRegex(live, r'import \{ rulesAreOn, startEngine \} from "\.\./engine\.mjs";')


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
        self.manifest = build.build(self.out, ORIGIN, REPO, COMMIT)

    def test_what_is_in_the_folder(self):
        names = sorted(p.relative_to(self.out).as_posix() for p in self.out.rglob("*") if p.is_file())
        self.assertEqual(names, ["NOTICE.txt", "app.js", "build.json", "config.mjs", "engine.mjs", "finlib.zip", "index.html",
                                 "pyodide/pyodide-lock.json", "pyodide/pyodide.asm.mjs", "pyodide/pyodide.asm.wasm",
                                 "pyodide/pyodide.mjs", "pyodide/python_stdlib.zip", "screen.mjs", "style.css", "worker.mjs"])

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
                self.assertEqual((info.create_system, info.external_attr, info.extra, info.comment), (3, 0o644 << 16, b"", b""))
                self.assertEqual(z.read(info), (ROOT / info.filename).read_bytes().replace(b"\r\n", b"\n"))

    def test_the_program_is_the_same_bytes_whichever_system_built_it(self):
        # Python marks a zip with the system it was made on, 0 on Windows and 3 everywhere else, unless told.
        with mock.patch.object(sys, "platform", "win32"):
            self.assertEqual(zipfile.ZipInfo("x").create_system, 0, "this test no longer imitates Windows")
            on_windows = build.program_zip()
        with mock.patch.object(sys, "platform", "linux"):
            on_linux = build.program_zip()
        self.assertEqual(hashlib.sha256(on_windows).hexdigest(), hashlib.sha256(on_linux).hexdigest())
        self.assertEqual(on_linux, (self.out / "finlib.zip").read_bytes())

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
        self.assertEqual(build.build(again, ORIGIN, REPO, COMMIT), self.manifest)
        other = build.build(self.root / "other", "http://localhost:8767", REPO, "")
        changed = {n for n in self.manifest["files"] if self.manifest["files"][n] != other["files"][n]}
        self.assertEqual(changed, {"index.html", "config.mjs"}, "only the page's address and the commit differ")

    def test_building_again_replaces_a_build_and_nothing_else(self):
        (self.out / "NOTICE.txt").unlink()
        self.assertEqual(build.build(self.out, ORIGIN, REPO, COMMIT), self.manifest)
        self.assertEqual((self.out / "app.js").read_bytes(), (PHONE / "app.js").read_bytes().replace(b"\r\n", b"\n"))
        self.assertTrue((self.out / "NOTICE.txt").is_file())

    def test_a_build_someone_changed_by_hand_is_theirs_and_is_not_emptied(self):
        # A list of file names is not enough to be taken for a build: each file has to be the one the list describes.
        (self.out / "app.js").write_text("changed by hand", encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            build.build(self.out, ORIGIN, REPO, COMMIT)
        self.assertIn("not an earlier build of this page", str(caught.exception))
        self.assertEqual((self.out / "app.js").read_text(encoding="utf-8"), "changed by hand")
        self.assertTrue((self.out / "finlib.zip").is_file(), "nothing in it was deleted")
        mine = self.root / "mine"
        mine.mkdir()
        (mine / "index.html").write_text("my own page", encoding="utf-8")
        (mine / "photo.jpg").write_bytes(b"a picture")
        for listing in ({"index.html": {}, "photo.jpg": {}}, {"index.html": {"bytes": 11, "sha256": "0" * 64}, "photo.jpg": {"bytes": 9, "sha256": "0" * 64}}):
            (mine / "build.json").write_text(json.dumps({"files": listing}), encoding="utf-8")
            with self.assertRaises(ValueError):
                build.build(mine, ORIGIN, REPO, COMMIT)
            self.assertEqual((mine / "photo.jpg").read_bytes(), b"a picture")

    def test_a_folder_holding_anything_else_is_never_emptied(self):
        # Building empties the folder it writes to. A file called build.json is not enough to be taken for a build.
        def refused(folder: Path) -> None:
            before = sorted((p.relative_to(folder).as_posix(), p.read_bytes() if p.is_file() else None) for p in folder.rglob("*"))
            with self.assertRaises(ValueError) as caught:
                build.build(folder, ORIGIN, REPO, "")
            self.assertRegex(str(caught.exception), "not an earlier build of this page|is not a folder")
            self.assertEqual(sorted((p.relative_to(folder).as_posix(), p.read_bytes() if p.is_file() else None) for p in folder.rglob("*")), before)

        mine = self.root / "mine"
        mine.mkdir()
        (mine / "keep.txt").write_text("not a build", encoding="utf-8")
        refused(mine)
        for listing in ('{"files": {}}', '{"files": ["keep.txt"]}', "{}", "[]", "not json", '{"files": null}'):
            (mine / "build.json").write_text(listing, encoding="utf-8")
            refused(mine)
        (self.out / "left-over.txt").write_text("someone's own file, put in an earlier build's folder", encoding="utf-8")
        refused(self.out)
        (self.out / "left-over.txt").unlink()
        (self.out / "photos").mkdir()
        (self.out / "photos" / "one.jpg").write_bytes(b"a picture")
        refused(self.out)
        shutil.rmtree(self.out / "photos")
        a_file = self.root / "a-file"
        a_file.write_text("not a folder", encoding="utf-8")
        with self.assertRaises(ValueError):
            build.build(a_file, ORIGIN, REPO, "")
        self.assertEqual(a_file.read_text(encoding="utf-8"), "not a folder")
        empty = self.root / "empty"
        empty.mkdir()
        self.assertEqual(build.build(empty, ORIGIN, REPO, COMMIT), self.manifest, "an empty folder is fine")

    def test_a_link_in_the_folder_is_never_followed(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("somewhere else", encoding="utf-8")
        try:
            (self.out / "linked").symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("this computer does not let the test make a link")
        with self.assertRaises(ValueError):
            build.build(self.out, ORIGIN, REPO, "")
        self.assertEqual((outside / "keep.txt").read_text(encoding="utf-8"), "somewhere else")
        self.assertTrue((self.out / "build.json").is_file())

    def test_odd_options_are_refused(self):
        for repo, commit in (("http://github.com/x/y", ""), ('https://github.com/x/y"><script>', ""), ("https://github.com/x/y", "not-a-commit")):
            with self.assertRaises(ValueError):
                build.build(self.root / "refused", ORIGIN, repo, commit)
        self.assertFalse((self.root / "refused").exists())


class Publishing(unittest.TestCase):
    """What .github/workflows/pages.yml promises about how the page reaches the public. Read as text: Python has no YAML reader."""

    def setUp(self):
        self.text = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        self.lines = [line for line in self.text.splitlines() if line.strip() and not line.strip().startswith("#")]
        starts = [n for n, line in enumerate(self.lines) if re.fullmatch(r"  [a-z-]+:", line)]
        self.jobs = {self.lines[a].strip(" :"): self.lines[a + 1:b] for a, b in zip(starts, [*starts[1:], len(self.lines)])
                     if a > self.lines.index("jobs:")}

    def test_nothing_is_published_before_the_browser_tests_pass(self):
        self.assertEqual(list(self.jobs), ["test", "build", "publish"])
        self.assertIn("    needs: test", self.jobs["build"])
        self.assertIn("    needs: build", self.jobs["publish"])
        ran = [line.split("run:", 1)[1].strip() for line in self.jobs["test"] if "run:" in line]
        self.assertEqual(ran, ["npm ci --ignore-scripts", "npx playwright install $DEPS chromium webkit", "python -m unittest discover -s tests",
                               "node --test tests/phone_pyodide.test.mjs", "node --test tests/phone_worker.test.mjs", "npm run test:phone"])
        self.assertEqual([line.split("os:", 1)[1].strip() for line in self.jobs["test"] if "- os:" in line], ["ubuntu-24.04", "macos-15"],
                         "Chrome's engine and Safari's, on Linux and on a Mac")
        self.assertNotIn("continue-on-error", self.text)

    def test_the_build_machine_runs_the_build_and_nothing_else(self):
        ran = [line.split("run:", 1)[1].strip() for line in self.jobs["build"] if "run:" in line]
        self.assertEqual(len(ran), 2, "installing the pinned Pyodide, then the build")
        self.assertEqual(ran[0], "npm ci --ignore-scripts")
        self.assertRegex(ran[1], r'^python phone/build\.py --exact --commit "\$GITHUB_SHA" --origin "\$ORIGIN" ')
        self.assertNotIn("playwright", " ".join(self.jobs["build"]), "no test browser is installed where the page is built")
        steps = [line.strip() for line in self.jobs["build"] if line.startswith("      - ")]
        self.assertRegex(steps[-2], r"^- name: Build the page")
        self.assertRegex(steps[-1], r"^- uses: actions/upload-pages-artifact@", "nothing runs between building the page and handing it over")

    def block(self, lines: list[str], key: str) -> list[str]:
        """The lines under `key:` in a list of lines, as far as they are indented more than it is."""
        at = next(n for n, line in enumerate(lines) if line.strip() == key + ":")
        depth = len(lines[at]) - len(lines[at].lstrip())
        under = []
        for line in lines[at + 1:]:
            if len(line) - len(line.lstrip()) <= depth:
                break
            under.append(line.strip())
        return under

    def test_it_starts_when_main_changes_and_from_nothing_else(self):
        self.assertEqual(self.block(self.lines, "on"), ["push:", "branches: [main]"])
        for other in ("workflow_dispatch", "pull_request", "workflow_run", "workflow_call", "schedule", "repository_dispatch"):
            self.assertNotIn(other, self.text, "nothing else starts a publish")

    def test_each_machine_may_do_only_what_its_job_needs(self):
        self.assertEqual(self.block(self.lines, "permissions"), ["contents: read"], "by default a job may read the code and nothing more")
        self.assertNotIn("    permissions:", self.jobs["test"], "the machines that run the test browsers get no more than that")
        self.assertEqual(self.block(self.jobs["build"], "permissions"), ["contents: read", "pages: read"],
                         "the machine that builds the page cannot publish it, and cannot write to the repository")
        self.assertEqual(self.block(self.jobs["publish"], "permissions"), ["pages: write", "id-token: write"])
        self.assertEqual(sum(line.count("write") for line in self.lines), 2, "and those two are the only things anything here may change")
        self.assertEqual([line.strip() for line in self.lines if line.strip() == "permissions:"], ["permissions:"] * 3)

    def test_no_step_is_skipped_and_what_was_built_is_what_is_handed_over(self):
        conditions = [line.strip() for line in self.lines if re.match(r"\s*(- )?if:", line)]
        self.assertEqual(conditions, ["if: github.ref == 'refs/heads/main'"], "the one condition is the one on publishing")
        self.assertNotIn("continue-on-error", self.text)
        self.assertNotRegex(self.text, r"\|\|\s*true|set \+e", "no command's failure is waved through")
        build_step = next(line for line in self.jobs["build"] if "phone/build.py" in line)
        self.assertTrue(build_step.endswith(" --out dist/phone"), build_step)
        at = next(n for n, line in enumerate(self.jobs["build"]) if "upload-pages-artifact@" in line)
        self.assertEqual([line.strip() for line in self.jobs["build"][at + 1:]], ["with:", "path: dist/phone"],
                         "the folder handed over is the folder the build wrote, and it is the job's last step")
        steps = self.block(self.jobs["publish"], "steps")
        self.assertEqual(len(steps), 2, "publishing is one step")
        self.assertEqual(steps[0], "- id: deployment")
        self.assertRegex(steps[1], r"^uses: actions/deploy-pages@[0-9a-f]{40}( # v[0-9.]+)?$")
        self.assertNotIn("run:", " ".join(self.jobs["publish"]), "and it runs nothing of this repository's")

    def test_only_main_is_published_and_no_action_can_change_under_it(self):
        self.assertIn("    if: github.ref == 'refs/heads/main'", self.jobs["publish"])
        self.assertEqual([line.strip() for line in self.lines[self.lines.index("permissions:") + 1:self.lines.index("concurrency:")]], ["contents: read"])
        used = re.findall(r"uses: (\S+)", self.text)
        self.assertGreaterEqual(len(used), 9)
        for action in used:
            self.assertRegex(action, r"^actions/[a-z-]+@[0-9a-f]{40}$", "pinned to a full commit id, not to a tag that can move")
        for line in self.lines:
            if "run:" in line:
                self.assertNotIn("${{", line, "nothing from the event is pasted into a command")
        self.assertEqual(sorted(set(re.findall(r"\$\{\{ *([^} ]+) *\}\}", self.text))),
                         ["matrix.deps", "matrix.os", "steps.deployment.outputs.page_url", "steps.pages.outputs.origin"])


@needs_pyodide
@unittest.skipUnless(shutil.which("git"), "needs git")
class Exact(Scratch):
    """What a build says about the commit it came from, in a small repository made for the test."""

    def setUp(self):
        super().setUp()
        self.repo = self.root / "repo"
        shutil.copytree(PHONE, self.repo / "phone")
        (self.repo / "finlib").mkdir()
        for source in sorted((ROOT / "finlib").glob("*.py")):
            shutil.copy(source, self.repo / "finlib" / source.name)
        # One kind of line ending in the made-up commit on every system: Windows may have checked these out with its own.
        for path in [*(self.repo / "phone").iterdir(), *(self.repo / "finlib").iterdir()]:
            if path.is_file():
                path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
        (self.repo / ".gitignore").write_bytes(b"__pycache__/\n*.pyc\ndist/\nnode_modules/\n")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "a made-up commit")
        self.head = self.git("rev-parse", "HEAD").strip()

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                               "-c", "core.autocrlf=false", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout

    def run_build(self, *options: str) -> tuple[int, str, Path]:
        out = self.root / "built"
        done = subprocess.run([sys.executable, str(self.repo / "phone" / "build.py"), "--origin", ORIGIN, "--repo-url", REPO,
                               "--pyodide", str(PYODIDE), "--out", str(out), *options], cwd=self.repo, capture_output=True, text=True,
                              env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        return done.returncode, done.stdout + done.stderr, out

    def commit_of(self, out: Path) -> str:
        return json.loads((out / "build.json").read_text(encoding="utf-8"))["commit"]

    def test_an_untouched_checkout_builds_as_its_commit(self):
        code, said, out = self.run_build("--exact")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.commit_of(out), self.head)
        code, said, out = self.run_build("--exact", "--commit", self.head)
        self.assertEqual((code, self.commit_of(out)), (0, self.head), said)

    def test_a_new_file_the_build_would_ship_is_never_passed_off_as_the_commit(self):
        (self.repo / "finlib" / "extra.py").write_text("# not part of any commit\n", encoding="utf-8")
        code, said, out = self.run_build()
        self.assertEqual(code, 0, said)
        self.assertEqual(self.commit_of(out), self.head + "-changed")
        with zipfile.ZipFile(out / "finlib.zip") as z:
            self.assertIn("finlib/extra.py", z.namelist(), "a build by hand ships the folder as it is, and says so")
        shutil.rmtree(out)
        for options in (("--exact",), ("--exact", "--commit", self.head)):
            code, said, out = self.run_build(*options)
            self.assertNotEqual(code, 0)
            self.assertIn("Nothing was built.", said)
            self.assertFalse(out.exists())

    def test_a_changed_file_or_the_wrong_commit_stops_an_exact_build(self):
        code, said, out = self.run_build("--exact", "--commit", COMMIT)
        self.assertNotEqual(code, 0, "the commit named is not the one checked out")
        self.assertFalse(out.exists())
        with open(self.repo / "phone" / "app.js", "a", encoding="utf-8") as f:
            f.write("// one more line\n")
        code, said, out = self.run_build()
        self.assertEqual((code, self.commit_of(out)), (0, self.head + "-changed"), said)
        shutil.rmtree(out)
        code, said, out = self.run_build("--exact")
        self.assertNotEqual(code, 0)
        self.assertIn(self.head + "-changed", said)
        self.assertFalse(out.exists())

    def test_a_change_git_was_told_to_overlook_still_counts(self):
        # `git status` says nothing about any of these. The build compares what it ships with the commit itself.
        def refused(what: str) -> None:
            code, said, out = self.run_build()
            self.assertEqual((code, self.commit_of(out)), (0, self.head + "-changed"), what + ": " + said)
            shutil.rmtree(out)
            code, said, out = self.run_build("--exact")
            self.assertNotEqual(code, 0, what)
            self.assertIn("Nothing was built.", said)
            self.assertFalse(out.exists())

        # a new file the build would ship, named in the checkout's own private ignore list
        (self.repo / ".git" / "info").mkdir(exist_ok=True)
        (self.repo / ".git" / "info" / "exclude").write_text("finlib/extra.py\n", encoding="utf-8")
        (self.repo / "finlib" / "extra.py").write_text("# not part of any commit\n", encoding="utf-8")
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all").strip(), "", "git status sees nothing")
        refused("a file in .git/info/exclude")
        (self.repo / "finlib" / "extra.py").unlink()

        # a file of the page that git was told to take as unchanged
        for flag, name in (("--assume-unchanged", "phone/app.js"), ("--skip-worktree", "finlib/look.py")):
            original = (self.repo / name).read_bytes()
            self.git("update-index", flag, name)
            (self.repo / name).write_bytes(original + b"\n# one more line\n")
            self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all").strip(), "", "git status sees nothing")
            refused(name + " marked " + flag)
            (self.repo / name).write_bytes(original)
            self.git("update-index", flag.replace("--", "--no-"), name)

        # a file of the program that is in the commit and gone from the folder, again kept from git status
        self.git("update-index", "--assume-unchanged", "finlib/server.py")    # one the build itself does not need in order to run
        (self.repo / "finlib" / "server.py").unlink()
        refused("a file missing from the folder")
        self.git("update-index", "--no-assume-unchanged", "finlib/server.py")
        self.git("checkout", "--", "finlib/server.py")

        code, said, out = self.run_build("--exact")
        self.assertEqual((code, self.commit_of(out)), (0, self.head), "and put back as it was, it builds as its commit again: " + said)

    def test_the_build_asks_about_its_own_checkout_whatever_the_environment_says(self):
        other = self.root / "other"
        other.mkdir()
        subprocess.run(["git", "init", "-q", str(other)], check=True, capture_output=True)
        out = self.root / "built"
        done = subprocess.run([sys.executable, str(self.repo / "phone" / "build.py"), "--origin", ORIGIN, "--repo-url", REPO,
                               "--pyodide", str(PYODIDE), "--out", str(out), "--exact"], cwd=self.repo, capture_output=True, text=True,
                              env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)})
        self.assertEqual((done.returncode, self.commit_of(out)), (0, self.head), done.stdout + done.stderr)

    NAMES = ("phone/app.js", "finlib/look.py")

    def windows_endings(self, name: str) -> bytes:
        data = (self.repo / name).read_bytes()
        self.assertNotIn(b"\r\n", data)
        changed = data.replace(b"\n", b"\r\n")
        (self.repo / name).write_bytes(changed)
        return changed

    def test_line_endings_a_checkout_changed_do_not_count(self):
        # Windows can check text files out with its own line endings. The page is built with one kind either way.
        for name in self.NAMES:
            self.windows_endings(name)
        self.assertEqual(load_build(self.repo / "phone")._differences(), [])

    def test_a_commit_that_holds_windows_line_endings_is_still_itself(self):
        # A commit made on Windows can hold them. This is what the first version of this check got wrong.
        kept = {name: self.windows_endings(name) for name in self.NAMES}
        self.git("commit", "-q", "-a", "-m", "the same files with Windows line endings")
        self.head = self.git("rev-parse", "HEAD").strip()
        for name, data in kept.items():
            held = subprocess.run(["git", "cat-file", "blob", f"HEAD:{name}"], cwd=self.repo, check=True, capture_output=True).stdout
            self.assertEqual(held, data, "the test's commit holds the Windows line endings")
        build = load_build(self.repo / "phone")
        self.assertEqual(build._differences(), [])
        code, said, out = self.run_build("--exact")
        self.assertEqual((code, self.commit_of(out)), (0, self.head), said)
        with mock.patch.object(build, "_committed", return_value={}):
            self.assertEqual(sorted(build._differences()), sorted(f"{name} is not as it is in the commit" for name in self.NAMES),
                             "when git cannot give the commit's own contents, a file is not taken on trust")

        # the folder with the other kind of line ending builds the same page, so it is the commit too
        for name, data in kept.items():
            (self.repo / name).write_bytes(data.replace(b"\r\n", b"\n"))
        self.assertEqual(build._differences(), [])

        # and a change that is not a line ending still counts, in either kind of file
        for name, data in kept.items():
            (self.repo / name).write_bytes(data + b"# one more line\r\n")
            self.assertEqual(build._differences(), [f"{name} is not as it is in the commit"])
            (self.repo / name).write_bytes(data)
        self.assertEqual(build._differences(), [])

    def test_a_file_git_is_told_to_ignore_does_not_count(self):
        (self.repo / "finlib" / "__pycache__").mkdir()
        (self.repo / "finlib" / "__pycache__" / "look.cpython-312.pyc").write_bytes(b"made by running the tests")
        code, said, out = self.run_build("--exact")
        self.assertEqual((code, self.commit_of(out)), (0, self.head), said)
        with zipfile.ZipFile(out / "finlib.zip") as z:
            self.assertEqual([n for n in z.namelist() if not n.endswith(".py")], [])


if __name__ == "__main__":
    unittest.main()
