"""The page Claude shows under a Money Check answer: the desktop dashboard's own screens, in one file.

Claude can show a page from a connector inside the chat (MCP Apps). It asks the connector for the page
(resources/read), puts it in a sandboxed frame under the answer, and hands the answer to the page. This builds that
page from the dashboard's own files, as they are: index.html, style.css, charts.js and app.js, with chat.js in
front of them. chat.js stands in for the dashboard's server: it answers the dashboard's request for its data with
the data that came with the answer (connector._pack), and sends every save through the chat to the connector's
save_from_screens tool, which keeps it locked with the person's key where saving is set up, and says so where it
is not. The page asks no address of its own, so it needs nothing allowed in Claude's content rules.

What is changed for the chat, here and in chat.css, which goes at the end of the page's CSS:
- Claude's light or dark theme wins over the device's (the dashboard follows the device's alone), and Claude's
  own colors, fonts and corners are used where Claude gives them (chat.js).
- The page is see-through, so it sits on the chat, and its height is the height of what it shows.
- Settings, which saves to the computer, is not shown, and the footer says where the numbers came from.
- A screen taller than the chat will show is shown a part at a time (chat.js).
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

DASHBOARD = Path(__file__).resolve().parents[1] / "dashboard"
TITLE = "Money Check"
FOOTER = ("Read from your banks through SimpleFIN by Money Check up to about 10 minutes before this answer, or before "
          "your latest save here. Money Check reuses a read from its memory for up to 10 minutes, then drops it at its "
          "next read or when its server stops. While it answers, it keeps a temporary copy on its server's disk, "
          "deleted before the answer goes out. The data behind these screens came with this answer, or with your "
          "latest save here, through your Claude chat. A keep-or-cancel, done-or-later, budget or category choice you "
          "tap here is sent to Money Check to be saved, locked with your key, where the copy you use has saving set "
          "up; a note says whether it was saved.")
# The dashboard's dark colors, which it uses when the device is dark: in the chat they are used when Claude is dark.
_DARK = re.compile(r'@media \(prefers-color-scheme: dark\) \{\s*:root:where\(:not\(\[data-theme="light"\]\)\) '
                   r'\.viz-root \{(?P<colors>[^{}]*)\}\s*\}')


def _inline_script(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if re.search(r"</script", text, re.I):
        raise ValueError(f"{path.name} holds a closing script tag, so it cannot be put inside the page as it is")
    return f"<script>\n{text}\n</script>"


def build(folder: Path = DASHBOARD) -> str:
    """The page, put together from the dashboard's files in folder. Raises ValueError when one of them is not the way
    this expects, so that a change to the dashboard cannot quietly leave the chat's copy half made."""
    folder = Path(folder)
    page = (folder / "index.html").read_text(encoding="utf-8")
    css = (folder / "style.css").read_text(encoding="utf-8")
    dark = _DARK.search(css)
    if not dark:
        raise ValueError("style.css no longer has its dark colors where this looks for them")
    # the dashboard's dark colors for when Claude is dark, then the chat's own look (chat.css), which comes last
    css += ':root[data-theme="dark"] .viz-root {' + dark.group("colors") + "}\n" + (folder / "chat.css").read_text(encoding="utf-8")
    if re.search(r"</style", css, re.I):
        raise ValueError("style.css holds a closing style tag")

    def swap(old: str, new: str) -> None:
        nonlocal page
        if page.count(old) != 1:
            raise ValueError(f"index.html no longer has {old!r} once")
        page = page.replace(old, new)

    swap('<link rel="stylesheet" href="/style.css">', f"<style>\n{css}</style>")
    swap('<meta name="viewport" content="width=device-width, initial-scale=1">',
         '<meta name="viewport" content="width=device-width, initial-scale=1">\n  <meta name="color-scheme" content="light dark">')
    page, titles = re.subn(r"<title>[^<]*</title>", f"<title>{TITLE}</title>", page, count=1)
    page, names = re.subn(r"<h1>[^<]*</h1>", f"<h1>{TITLE}</h1>", page, count=1)
    page, feet = re.subn(r'<footer class="muted">[^<]*</footer>', f'<footer class="muted">{FOOTER}</footer>', page, count=1)
    if (titles, names, feet) != (1, 1, 1):
        raise ValueError("index.html no longer has its title, heading or footer where this looks for them")
    swap('<script src="/charts.js"></script>', "\n".join(_inline_script(folder / name) for name in ("chat.js", "charts.js")))
    swap('<script src="/app.js"></script>', _inline_script(folder / "app.js"))
    if re.search(r'\s(?:src|href)="/', page):
        raise ValueError("index.html loads a file this does not put inside the page")
    return page


@lru_cache(maxsize=1)
def html() -> str:
    """The page as the connector hands it to Claude, made once per running copy."""
    return build(DASHBOARD)
