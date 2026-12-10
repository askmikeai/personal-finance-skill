#!/usr/bin/env python3
"""Pack the money-look skill as a ZIP file for the Claude apps.

    python3 skills/build_zip.py              writes dist/money-look.zip
    python3 skills/build_zip.py --out DIR    writes DIR/money-look.zip

The ZIP holds one folder, money-look/, with SKILL.md and a copy of the program under scripts/ (fin.py and
finlib/). That way the skill runs where there is no copy of this repository and no internet. The same
sources always give the same bytes, so two builds can be compared.
"""
from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = "money-look"
# Limits the Claude apps apply to an uploaded skill.
NAME_RULE = re.compile(r"[a-z0-9-]{1,64}")
DESCRIPTION_LIMIT = 200
STAMP = (2020, 1, 1, 0, 0, 0)   # one fixed date for every entry, so a rebuild changes nothing


def front_matter(text: str) -> dict[str, str]:
    """The name: and description: lines between the two --- markers at the top of SKILL.md."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---" or "---" not in [line.strip() for line in lines[1:]]:
        raise ValueError("SKILL.md has to start with a block between two --- lines.")
    end = [line.strip() for line in lines[1:]].index("---") + 1
    fields = {}
    for line in lines[1:end]:
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


def problems(text: str) -> list[str]:
    """What would stop the apps from accepting this SKILL.md. Empty when it is fine."""
    try:
        fields = front_matter(text)
    except ValueError as exc:
        return [str(exc)]
    found = []
    name, description = fields.get("name", ""), fields.get("description", "")
    if name != SKILL:
        found.append(f"name is \"{name}\"; it has to match the folder name, \"{SKILL}\".")
    if not NAME_RULE.fullmatch(name) or "claude" in name or "anthropic" in name:
        found.append("name may only use lowercase letters, digits and hyphens, 64 at most, and neither \"claude\" nor \"anthropic\".")
    if not description:
        found.append("description is empty.")
    if len(description) > DESCRIPTION_LIMIT:
        found.append(f"description is {len(description)} characters; the limit is {DESCRIPTION_LIMIT}.")
    if "<" in description or ">" in description:
        found.append("description may not hold < or >.")
    return found


def members() -> list[tuple[str, Path]]:
    """(name inside the ZIP, file on disk), in a fixed order."""
    out = [(f"{SKILL}/SKILL.md", ROOT / "skills" / SKILL / "SKILL.md"),
           (f"{SKILL}/scripts/fin.py", ROOT / "fin.py")]
    out += [(f"{SKILL}/scripts/finlib/{p.name}", p) for p in sorted((ROOT / "finlib").glob("*.py"))]
    return out


def build(out_dir: Path) -> Path:
    found = problems((ROOT / "skills" / SKILL / "SKILL.md").read_text(encoding="utf-8"))
    if found:
        raise ValueError("skills/" + SKILL + "/SKILL.md: " + " ".join(found))
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{SKILL}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for name, path in members():
            info = zipfile.ZipInfo(name, STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            # The same text on every system, whatever line endings git checked out.
            z.writestr(info, path.read_bytes().replace(b"\r\n", b"\n"))
    return target


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", metavar="DIR", default=str(ROOT / "dist"), help="folder to write the ZIP into (default: dist/)")
    args = ap.parse_args()
    try:
        target = build(Path(args.out).expanduser())
    except ValueError as exc:
        sys.exit(str(exc))
    with zipfile.ZipFile(target) as z:
        count = len(z.namelist())
    print(f"Wrote {target} ({target.stat().st_size / 1024:.0f} KB, {count} files).")
    print("Add it in the Claude app: Customize, Skills, +, Create skill, Upload a skill.")


if __name__ == "__main__":
    main()
