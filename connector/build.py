#!/usr/bin/env python3
"""Put together the folder a web host needs to run Money Check's connector for Claude (finlib/connector.py).

    python3 connector/build.py --address https://NAME.vercel.app/mcp --runs "Who runs this copy"

It writes dist/connector/ (or --out):

    finlib/            the parts of the program the connector loads, as they are in this checkout
    dashboard/         the dashboard's page files, which the connector puts together into the screens Claude shows
                       under an answer (finlib/screens_page.py)
    api/index.py       the one entry file: every request goes to finlib.connector
    vercel.json        sends every address to that file and sets how long a request may run (the settings Vercel
                       reads; other hosts ignore it)
    public/robots.txt  asks search engines to stay out
    requirements.txt   the one package the server installs (connector/requirements.txt): cryptography, which locks
                       each person's saved choices with their own key
    build.json         who runs this copy, its address, and the commit it was built from. The setup page shows them.

People are told which version of the public code a copy runs, so a copy is built from exactly one commit: with a file
in finlib/, dashboard/ or connector/ changed or added, nothing is built. --allow-changed builds anyway, for trying something
out, and the setup page then says the copy is not the public code.

A build into a folder that holds an earlier build replaces those seven things and leaves anything else there alone,
such as the .vercel folder that ties it to a project at the host.

Nothing in the folder is a secret. Saving people's choices (finlib/locked_box.py) needs three settings at the host,
never in the folder: MONEY_CHECK_SECRET (a long random secret of this copy's own) and the address and token of a
Redis database at Upstash (KV_REST_API_URL and KV_REST_API_TOKEN, which Vercel's Upstash integration sets). Without
them the connector saves nothing and says so. To put it online with Vercel:

    cd dist/connector && vercel deploy --prod --project NAME --create-if-missing

Any host that runs a Python WSGI app can run it too: the app is finlib.connector:app.
"""
from __future__ import annotations

import argparse
import ast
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
# maxDuration: the longest the host lets one request run. A request the host stops cannot tidy up after itself, so
# this is the most Vercel's free plan allows, well past what the connector lets itself take (BUDGET in connector.py).
HOST_SETTINGS = {"$schema": "https://openapi.vercel.sh/vercel.json",
                 "rewrites": [{"source": "/(.*)", "destination": "/api/index"}],
                 "functions": {"api/index.py": {"maxDuration": 300}}}
ROBOTS = "User-agent: *\nDisallow: /\n"
WRITTEN = ("finlib", "dashboard", "api", "public", "vercel.json", "requirements.txt", "build.json")   # what a build writes, and all a rebuild removes
PAGE_FILES = ("index.html", "style.css", "chat.css", "charts.js", "app.js", "chat.js")   # what screens_page.py puts together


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
    return head + ("-changed" if _git("status", "--porcelain", "--untracked-files=all", "--", "finlib", "dashboard", "connector") else "")


def needed() -> list[str]:
    """The files of finlib/ the connector loads, itself among them, found by reading what each one imports.
    Only these go to the host: what is not there cannot be run there."""
    found: set[str] = set()
    todo = ["connector"]
    while todo:
        name = todo.pop()
        path = ROOT / "finlib" / f"{name}.py"
        if name in found or not path.is_file():
            continue
        found.add(name)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.level == 1:      # from . import a, b   or   from .a import b
                todo += [node.module.split(".")[0]] if node.module else [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").split(".")[0] == "finlib":
                todo += (node.module.split(".")[1:2] or [alias.name for alias in node.names])
            elif isinstance(node, ast.Import):
                todo += [alias.name.split(".")[1] for alias in node.names if alias.name.startswith("finlib.")]
    return sorted(found)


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
    for name in WRITTEN:      # an earlier build goes; anything else in the folder, such as .vercel, stays
        old = out / name
        if old.is_dir() and not old.is_symlink():
            shutil.rmtree(old)
        elif old.exists() or old.is_symlink():
            old.unlink()
    (out / "finlib").mkdir(parents=True)
    for name in ["__init__", *needed()]:
        source = ROOT / "finlib" / f"{name}.py"
        if source.is_file():
            shutil.copyfile(source, out / "finlib" / source.name)
    (out / "dashboard").mkdir()
    for name in PAGE_FILES:
        shutil.copyfile(ROOT / "dashboard" / name, out / "dashboard" / name)
    (out / "api").mkdir()
    (out / "api" / "index.py").write_text(ENTRY, encoding="utf-8", newline="\n")
    (out / "public").mkdir()
    (out / "public" / "robots.txt").write_text(ROBOTS, encoding="utf-8", newline="\n")
    (out / "vercel.json").write_text(json.dumps(HOST_SETTINGS, indent=2) + "\n", encoding="utf-8", newline="\n")
    shutil.copyfile(ROOT / "connector" / "requirements.txt", out / "requirements.txt")
    made = {"address": address, "runs": runs, "repo": repo, "commit": commit() if built_from is None else built_from}
    (out / "build.json").write_text(json.dumps(made, indent=2) + "\n", encoding="utf-8", newline="\n")
    return made


def main() -> None:
    ap = argparse.ArgumentParser(description="Build the folder a web host needs to run the connector for Claude.")
    ap.add_argument("--address", required=True, metavar="URL", help="the address Claude will be given, such as https://NAME.vercel.app/mcp")
    ap.add_argument("--runs", required=True, metavar="NAME", help="who runs this copy. The setup page shows it.")
    ap.add_argument("--out", metavar="DIR", default=str(ROOT / "dist" / "connector"), help="folder to write (default: dist/connector/)")
    ap.add_argument("--repo-url", metavar="URL", default=REPO, help="where the setup page says the code is")
    ap.add_argument("--allow-changed", action="store_true",
                    help="build even when this checkout is not exactly one commit. The setup page then says so.")
    args = ap.parse_args()
    here = commit()
    if not args.allow_changed and (not here or here.endswith("-changed")):
        sys.exit("Nothing was built. A copy is built from exactly one commit, because its setup page tells people which "
                 "version of the public code it runs. This checkout is "
                 + (f"{here[:12]} with a file in finlib/, dashboard/ or connector/ changed or added" if here else "not a git checkout")
                 + ". Commit the changes, or add --allow-changed to try something out: the page then says the copy is "
                 "not the public code.")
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
