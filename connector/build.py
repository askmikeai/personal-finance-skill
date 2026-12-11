#!/usr/bin/env python3
"""Put together the folder a web host needs to run Money Check's connector for Claude (finlib/connector.py).

    python3 connector/build.py --address https://NAME.vercel.app/mcp --runs "Who runs this copy"

It writes dist/connector/ (or --out):

    finlib/            the program, as it is in this checkout
    api/index.py       the one entry file: every request goes to finlib.connector
    vercel.json        sends every address to that file (the settings Vercel reads; other hosts ignore it)
    public/robots.txt  asks search engines to stay out
    build.json         who runs this copy, its address, and the commit it was built from. The setup page shows them.

Nothing in the folder is a secret: the connector holds no key of its own. To put it online with Vercel:

    cd dist/connector && vercel deploy --prod --project NAME --create-if-missing

Any host that runs a Python WSGI app can run it too: the app is finlib.connector:app.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/askmikeai/personal-finance-skill"
ADDRESS_RULE = re.compile(r"https://[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?/mcp")
ENTRY = '''"""Every request to this host comes here, and goes to the connector (finlib/connector.py)."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from finlib import connector  # noqa: E402

BUILD = json.loads((HERE / "build.json").read_text(encoding="utf-8"))


def app(environ, start_response):
    return connector.app(environ, start_response, build=BUILD)
'''
HOST_SETTINGS = {"$schema": "https://openapi.vercel.sh/vercel.json",
                 "rewrites": [{"source": "/(.*)", "destination": "/api/index"}]}
ROBOTS = "User-agent: *\nDisallow: /\n"


def _git(*args: str) -> str:
    try:
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else ""


def commit() -> str:
    """The commit this checkout is at, with "-changed" after it when a file differs from that commit or is new."""
    head = _git("rev-parse", "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40,64}", head):
        return ""
    return head + ("-changed" if _git("status", "--porcelain", "--untracked-files=all", "--", "finlib", "connector") else "")


def build(out: Path, address: str, runs: str, repo: str = REPO, built_from: str | None = None) -> dict:
    if not ADDRESS_RULE.fullmatch(address):
        raise ValueError("--address has to be the https address Claude will be given, ending in /mcp, such as "
                         "https://NAME.vercel.app/mcp. Claude only connects over https.")
    runs = " ".join(runs.split())
    if not runs or len(runs) > 80:
        raise ValueError("--runs has to say who runs this copy, in 80 letters or fewer. People are trusting that name.")
    if not re.fullmatch(r"https://[^\s\"<>]{4,200}", repo):
        raise ValueError("--repo-url has to be an https address.")
    out = Path(out).resolve()
    if out.exists() and (not out.is_dir() or (any(out.iterdir()) and not (out / "build.json").is_file())):
        raise ValueError(f"{out} is there already and is not an earlier build of the connector. Give --out a folder of its own.")
    shutil.rmtree(out, ignore_errors=True)
    (out / "finlib").mkdir(parents=True)
    for source in sorted((ROOT / "finlib").glob("*.py")):
        shutil.copyfile(source, out / "finlib" / source.name)
    (out / "api").mkdir()
    (out / "api" / "index.py").write_text(ENTRY, encoding="utf-8", newline="\n")
    (out / "public").mkdir()
    (out / "public" / "robots.txt").write_text(ROBOTS, encoding="utf-8", newline="\n")
    (out / "vercel.json").write_text(json.dumps(HOST_SETTINGS, indent=2) + "\n", encoding="utf-8", newline="\n")
    made = {"address": address, "runs": runs, "repo": repo, "commit": commit() if built_from is None else built_from}
    (out / "build.json").write_text(json.dumps(made, indent=2) + "\n", encoding="utf-8", newline="\n")
    return made


def main() -> None:
    ap = argparse.ArgumentParser(description="Build the folder a web host needs to run the connector for Claude.")
    ap.add_argument("--address", required=True, metavar="URL", help="the address Claude will be given, such as https://NAME.vercel.app/mcp")
    ap.add_argument("--runs", required=True, metavar="NAME", help="who runs this copy. The setup page shows it.")
    ap.add_argument("--out", metavar="DIR", default=str(ROOT / "dist" / "connector"), help="folder to write (default: dist/connector/)")
    ap.add_argument("--repo-url", metavar="URL", default=REPO, help="where the setup page says the code is")
    ap.add_argument("--exact", action="store_true", help="refuse to build unless this checkout is exactly one commit")
    args = ap.parse_args()
    here = commit()
    if args.exact and (not here or here.endswith("-changed")):
        sys.exit("Nothing was built. --exact needs a git checkout that is exactly one commit, with no file in finlib/ or "
                 f"connector/ changed or added. This one is: {here or 'not a git checkout'}.")
    try:
        made = build(Path(args.out), args.address, args.runs, args.repo_url, here)
    except ValueError as exc:
        sys.exit(f"Nothing was built. {exc}")
    print(f"Built {args.out}")
    for key in ("address", "runs", "repo", "commit"):
        print(f"  {key}: {made[key] or '(not a git checkout)'}")
    print("To put it online with Vercel:  cd " + str(args.out) + " && vercel deploy --prod --project NAME --create-if-missing")


if __name__ == "__main__":
    main()
