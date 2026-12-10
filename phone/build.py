#!/usr/bin/env python3
"""Build the phone page into one folder that any web host can serve.

    python3 phone/build.py --origin https://NAME.github.io             writes dist/phone/
    python3 phone/build.py --origin http://localhost:8767 --out DIR    a copy to try on your own computer

The phone page runs this program inside a phone's browser, so checking your money needs no computer and no AI plan
(docs/phone-page.md). This script gathers what the page needs:

- the page's own files from phone/, with the page's rules (its Content-Security-Policy) written into index.html.
  The rules name the one address the page is served from, which is why --origin has to be given;
- finlib.zip: the Python program, every .py file in finlib/ as it is on this computer;
- pyodide/: Python built to run in a browser. Its five files come from the npm package pinned in package.json
  (run `npm ci --ignore-scripts` first) and are copied only if each matches its fingerprint in phone/pyodide.lock.json;
- build.json: the fingerprint of every file, so a published page can be compared with this code.

The same sources and the same options give the same bytes on any computer: the order, dates, line endings and
file attributes written here are fixed, and nothing is compressed. build.json also names the commit that was
built, with "-changed" after it when the folder was not exactly that commit. That is found by comparing every
file that goes into the page with the commit's own copy of it, not by asking git whether anything changed.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PHONE = ROOT / "phone"
LOCK = PHONE / "pyodide.lock.json"
VERSION = "0.1.0"
TEST = True       # shows "Test version" on the page. It comes off when the page is launched.
STAMP = (2020, 1, 1, 0, 0, 0)   # one fixed date for every file in finlib.zip, so a rebuild changes nothing
PAGE_FILES = ("index.html", "app.js", "worker.mjs", "engine.mjs", "screen.mjs")
DOWNLOADED = ("pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")   # what Pyodide fetches as it starts
_NAME = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
ORIGIN_RULE = re.compile(rf"(https)://({_NAME}(?:\.{_NAME})*)(?::([0-9]{{1,5}}))?"
                         r"|(http)://(localhost|127\.0\.0\.1)(?::([0-9]{1,5}))?")
REPO_RULE = re.compile(r"https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9._~-]+)*/?")

# What the page may do, enforced by the browser. Nothing is allowed unless a line here allows it:
# scripts and styles only from the page's own address, and requests only to that address.
# The worker that runs Python is started from a blob (phone/app.js), which is the only thing worker-src allows.
POLICY = ("default-src 'none'; script-src {origin} 'wasm-unsafe-eval'; worker-src blob:; "
          "connect-src {connect}; style-src {origin}; img-src {origin} data:; "
          "manifest-src {origin}; form-action 'none'; base-uri 'none'")
# Bank sync is not in this version of the page, so its rules do not let it reach SimpleFIN either. Only the test
# that proves a browser can talk to SimpleFIN (tests/phone_live/) is built with this added.
BANK = "https://*.simplefin.org"

NOTICE = """Money Check, the phone page of the personal finance skill.
Source code: {repo}

This page includes Pyodide {pyodide}, which is Python built to run in a web browser. The files in pyodide/ are
unchanged copies from the npm package "pyodide". Pyodide is licensed under the Mozilla Public License 2.0, and
its source code is at https://github.com/pyodide/pyodide. Python itself is under the Python Software Foundation
License. Pyodide's own notices for everything it bundles are in its source repository.
"""


def check_origin(origin: str) -> str:
    """The page's address, as it goes into the rules: https://host, or http:// for this computer only, and nothing more."""
    origin = (origin or "").strip()
    found = ORIGIN_RULE.fullmatch(origin.lower()) if origin.isascii() else None    # plain letters only, before any are lowered
    port = found and (found.group(3) or found.group(6))
    if not found or (port and not 0 < int(port) < 65536):
        raise ValueError("--origin has to be the address the page is served from, like https://name.github.io, "
                         "with no path after it. Only this computer may use http, like http://localhost:8767.")
    return origin.lower()


def policy(origin: str, *, bank: bool = False) -> str:
    origin = check_origin(origin)
    return POLICY.format(origin=origin, connect=f"{origin} {BANK}" if bank else origin)


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")    # the same text on every system, whatever line endings git checked out


def pyodide_files(folder: Path) -> tuple[str, dict[str, bytes]]:
    """(version, {name: bytes}) for the five Pyodide files, each checked against phone/pyodide.lock.json."""
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    out = {}
    for name, want in lock["files"].items():
        path = Path(folder) / name
        if not path.is_file():
            raise ValueError(f"{path} is missing. Run `npm ci --ignore-scripts` in {ROOT} first.")
        data = path.read_bytes()
        if len(data) != want["bytes"] or hashlib.sha256(data).hexdigest() != want["sha256"]:
            raise ValueError(f"{path} is not the file phone/pyodide.lock.json expects (Pyodide {lock['version']}). "
                             "Nothing was built. Run `npm ci --ignore-scripts` again, and if it still differs, do not use it.")
        out[name] = data
    return lock["version"], out


def program_zip() -> bytes:
    """finlib/ as one file. Not compressed: compressed bytes can differ from one computer to the next."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as z:
        for path in sorted((ROOT / "finlib").glob("*.py")):
            info = zipfile.ZipInfo(f"finlib/{path.name}", STAMP)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3    # "made on Unix", wherever it was made: Python writes 0 on Windows otherwise
            info.external_attr = 0o644 << 16
            z.writestr(info, _lf(path.read_bytes()))
    return buffer.getvalue()


def _styles() -> bytes:
    sys.path.insert(0, str(ROOT))
    try:
        from finlib import look_page    # the look page's own styles come first, so both pages look the same
    finally:
        sys.path.remove(str(ROOT))
    own = _lf((PHONE / "style.css").read_bytes()).decode("utf-8")
    return (look_page.CSS.strip() + "\n" + own).encode("utf-8")


def _git(*args: str, given: bytes | None = None) -> subprocess.CompletedProcess:
    """git, asked about the checkout this file is in and no other, whatever GIT_DIR and the like say."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, timeout=60, env=env, input=given)


def _committed(names: list[str]) -> dict[str, bytes]:
    """The contents of the commit's files that git knows by these names. One git cannot give is left out."""
    asked = _git("cat-file", "--batch", given="\n".join(names).encode("ascii") + b"\n")
    out, at, found = asked.stdout, 0, {}
    try:
        while at < len(out):
            end = out.index(b"\n", at)
            about = out[at:end].split(b" ")     # "<name> blob <size>", then the contents and a line end; or "<name> missing"
            at = end + 1
            if len(about) == 3:
                size = int(about[2])
                if about[1] == b"blob":
                    found[about[0].decode("ascii")] = out[at:at + size]
                at += size + 1
    except ValueError:
        pass
    return found


def sources() -> dict[str, Path]:
    """Every file of this repository that goes into the page, or decides what does: {its path in the repository: where it is}."""
    paths = [PHONE / name for name in (*PAGE_FILES, "style.css", LOCK.name, "build.py")] + sorted((ROOT / "finlib").glob("*.py"))
    return {path.relative_to(ROOT).as_posix(): path for path in paths}


def _differences() -> list[str] | None:
    """How the files that go into the page differ from the commit checked out here. [] when each is, byte for byte,
    the commit's own file. None when that cannot be told.

    This reads the files and the commit themselves. `git status` is asked too (_commit), but it can be told to
    overlook a file: one named in .git/info/exclude, or one marked "assume unchanged".

    Line endings do not count, on either side: the page is built with one kind whatever the folder holds (_lf), so
    a file that differs from the commit's in nothing else builds the same page."""
    listed = _git("ls-tree", "-r", "-z", "HEAD", "--", "finlib", "phone")
    if listed.returncode != 0:
        return None
    committed = {}
    for entry in listed.stdout.split(b"\0"):
        if entry:
            about, _, name = entry.partition(b"\t")
            committed[name.decode("utf-8", "surrogateescape")] = about.split(b" ")[-1].decode("ascii")
    mine = sources()
    found = [f"{name} is in the commit and not in this folder" for name in sorted(committed)
             if re.fullmatch(r"finlib/[^/]+\.py", name) and name not in mine]
    unsure = {}
    for name, path in mine.items():
        if name not in committed:
            found.append(f"{name} is not in the commit")
            continue
        try:
            data = _lf(path.read_bytes())
        except OSError:
            found.append(f"{name} cannot be read")
            continue
        # git's own name for a file's contents: a hash of its length and its bytes (sha256 in newer repositories)
        hashed = hashlib.new("sha1" if len(committed[name]) == 40 else "sha256", b"blob %d\0" % len(data) + data).hexdigest()
        if path.is_symlink():
            found.append(f"{name} is not as it is in the commit")
        elif hashed != committed[name]:
            unsure[name] = data
    if unsure:
        # Not the commit's bytes with one kind of line ending. A commit made on Windows can hold the other kind, so
        # the commit's own contents are read and compared the way the page is built.
        theirs = _committed(sorted({committed[name] for name in unsure}))
        for name, data in unsure.items():
            contents = theirs.get(committed[name])
            if contents is None or _lf(contents) != data:
                found.append(f"{name} is not as it is in the commit")
    return found


def _commit() -> str:
    """The commit being built, when this is a git checkout, with "-changed" after it when the checkout is not
    exactly that commit: a file was changed, or one is there that git does not know. This build would ship a new
    file in finlib/ like any other, so one of those counts too. What goes into the page is compared with the
    commit byte for byte (_differences), so a change git was told to overlook counts as well."""
    try:
        head = _git("rev-parse", "HEAD")
        if head.returncode != 0:
            return ""
        dirty = _git("status", "--porcelain", "--untracked-files=all")
        differences = _differences()
        changed = dirty.returncode != 0 or dirty.stdout.strip() or differences is None or differences
        return head.stdout.decode("ascii", "replace").strip() + ("-changed" if changed else "")
    except (OSError, subprocess.SubprocessError):
        return ""


def files(origin: str, repo: str, commit: str, pyodide_dir: Path) -> tuple[str, dict[str, bytes]]:
    """(Pyodide version, {path in the output folder: bytes}) for everything but build.json."""
    if not REPO_RULE.fullmatch(repo or ""):
        raise ValueError("--repo-url has to be an https address, like https://github.com/name/personal-finance-skill.")
    if not re.fullmatch(r"[0-9a-f]{0,40}(-changed)?", commit or ""):
        raise ValueError("--commit has to be a git commit id.")
    version, pyodide = pyodide_files(pyodide_dir)
    out: dict[str, bytes] = {}
    for name in PAGE_FILES:
        out[name] = _lf((PHONE / name).read_bytes())
    page = out["index.html"].decode("utf-8")
    if page.count("__POLICY__") != 1:
        raise ValueError("phone/index.html has to hold __POLICY__ exactly once.")
    out["index.html"] = page.replace("__POLICY__", policy(origin)).encode("utf-8")
    out["style.css"] = _styles()
    config = {"commit": commit, "repo": repo.rstrip("/"), "test": TEST, "version": VERSION,
              "python_bytes": sum(len(pyodide[name]) for name in DOWNLOADED)}    # for the page's "Loading Python… 40%"
    out["config.mjs"] = ("// Written by phone/build.py.\nexport default " + json.dumps(config, sort_keys=True) + ";\n").encode("utf-8")
    out["finlib.zip"] = program_zip()
    out["NOTICE.txt"] = NOTICE.format(repo=repo.rstrip("/"), pyodide=version).encode("utf-8")
    for name, data in pyodide.items():
        out[f"pyodide/{name}"] = data
    return version, out


def _earlier_build(folder: Path) -> bool:
    """Whether everything in the folder is what an earlier build wrote, unchanged since: build.json, and the files
    it lists, each still the size and the fingerprint it lists for it."""
    try:
        listed = json.loads((folder / "build.json").read_text(encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if not isinstance(listed, dict) or "index.html" not in listed:
        return False
    for path in folder.rglob("*"):
        if path.is_symlink():
            return False    # a build never writes a link, and what a link points at is not this folder's to delete
        name = path.relative_to(folder).as_posix()
        if path.is_dir() or name == "build.json":
            continue
        said = listed.get(name)
        try:
            data = path.read_bytes()
        except OSError:
            return False
        if not isinstance(said, dict) or said.get("bytes") != len(data) or said.get("sha256") != hashlib.sha256(data).hexdigest():
            return False    # a file no build listed, or one changed since: someone's own, and not this script's to delete
    return True


def build(out_dir: Path, origin: str, repo: str, commit: str = "", pyodide_dir: Path | None = None) -> dict:
    """Write the page into out_dir and return what build.json says."""
    out_dir = Path(out_dir)
    version, made = files(origin, repo, commit, Path(pyodide_dir or ROOT / "node_modules" / "pyodide"))
    if out_dir.is_symlink() or (out_dir.exists() and not out_dir.is_dir()):
        raise ValueError(f"{out_dir} is not a folder. Pick an empty folder.")
    if out_dir.exists() and any(out_dir.iterdir()):
        # The folder is emptied first. Only an earlier build is ever emptied, never a folder holding anything else.
        if not _earlier_build(out_dir):
            raise ValueError(f"{out_dir} holds something that is not an earlier build of this page. Pick an empty folder.")
        shutil.rmtree(out_dir)
    manifest = {"commit": commit, "origin": check_origin(origin), "pyodide": version, "version": VERSION,
                "files": {name: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                          for name, data in sorted(made.items())}}
    made["build.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    for name, data in made.items():
        target = out_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return manifest


def main() -> None:
    sys.path.insert(0, str(ROOT))
    from finlib.phone import REPO
    sys.path.remove(str(ROOT))
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--origin", required=True, metavar="ADDRESS",
                    help="where the page will be served from, like https://name.github.io (no path)")
    ap.add_argument("--out", metavar="DIR", default=str(ROOT / "dist" / "phone"), help="folder to write (default: dist/phone/)")
    ap.add_argument("--repo-url", metavar="URL", default=REPO, help="where the page says its code is")
    ap.add_argument("--commit", metavar="ID", default=None, help="the commit being built (default: read from git)")
    ap.add_argument("--exact", action="store_true",
                    help="stop unless this folder is exactly one commit, with nothing changed and nothing added (for publishing)")
    ap.add_argument("--pyodide", metavar="DIR", default=str(ROOT / "node_modules" / "pyodide"), help="the installed pyodide package")
    args = ap.parse_args()
    commit = _commit() if args.commit is None else args.commit
    if args.exact:
        here = _commit()
        if not re.fullmatch(r"[0-9a-f]{40}", here) or commit != here:
            why = _differences() or []
            sys.exit("Nothing was built. --exact needs a git checkout that is exactly one commit, with no file changed "
                     f"and none added, and --commit (if given) naming that commit. This one is: {here or 'not a git checkout'}."
                     + (" " + "; ".join(why[:5]) + "." if why else ""))
    try:
        manifest = build(Path(args.out).expanduser(), args.origin, args.repo_url, commit, Path(args.pyodide).expanduser())
    except ValueError as exc:
        sys.exit(str(exc))
    total = sum(f["bytes"] for f in manifest["files"].values())
    print(f"Wrote {args.out} ({len(manifest['files']) + 1} files, {total / 1_000_000:.1f} MB) for {manifest['origin']}.")
    print(f"Pyodide {manifest['pyodide']}, checked against phone/pyodide.lock.json.")


if __name__ == "__main__":
    main()
