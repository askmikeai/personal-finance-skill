"""The page Claude shows under a Money Check answer: the desktop dashboard's own screens, in one file.

Claude can show a page from a connector inside the chat (MCP Apps). It asks the connector for the page
(resources/read), puts it in a sandboxed frame under the answer, and hands the answer to the page. This builds that
page from the dashboard's own files, as they are: index.html, style.css, charts.js and app.js, with chat.js in
front of them. chat.js stands in for the dashboard's server: it answers the dashboard's request for its data with
the data that came with the answer (connector._pack), and answers every save with a note that choices are saved on
the computer. The page asks no address of its own, so it needs nothing allowed in Claude's content rules.

What is changed for the chat, here and in the CSS at the end of the page:
- Claude's light or dark theme wins over the device's (the dashboard follows the device's alone).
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
FOOTER = ("Read from your banks through SimpleFIN by Money Check, just now, and kept nowhere: these screens come with "
          "this answer. To save choices, continue on the dashboard on your computer.")
# The dashboard's dark colors, which it uses when the device is dark: in the chat they are used when Claude is dark.
_DARK = re.compile(r'@media \(prefers-color-scheme: dark\) \{\s*:root:where\(:not\(\[data-theme="light"\]\)\) '
                   r'\.viz-root \{(?P<colors>[^{}]*)\}\s*\}')
CHAT_CSS = """
/* ---------- in a Claude chat (finlib/screens_page.py): the chat is the page */
html, body { background: transparent; }
.viz-root { background: transparent; max-width: none; min-height: 0;
  padding: calc(6px + var(--inset-top, 0px)) calc(8px + var(--inset-right, 0px)) calc(10px + var(--inset-bottom, 0px)) calc(8px + var(--inset-left, 0px)); }
.top { margin-bottom: 14px; gap: 8px 12px; }
.top h1 { font-size: 20px; margin: 0; }
#greet { display: none; }
:root[data-capped] .top h1 { display: none; }
#settings-btn, #request-status, #load-error .btn { display: none !important; }
[data-chat-hidden] { display: none !important; }
.top .chat-whole { grid-area: settings; white-space: nowrap; border-radius: 999px; padding: 7px 14px; font-weight: 600; }
.chat-parts { display: flex; gap: 6px; overflow-x: auto; scrollbar-width: none; margin: -4px 0 12px; padding-bottom: 2px; }
.chat-parts::-webkit-scrollbar { display: none; }
.chat-parts button { flex: none; white-space: nowrap; border: 1px solid var(--border); background: var(--surface-1);
  color: var(--text-secondary); border-radius: 999px; padding: 6px 12px; font: inherit; font-size: 13px; font-weight: 600; cursor: pointer; }
.chat-parts button[aria-pressed="true"] { background: var(--text-primary); color: var(--surface-1); border-color: var(--text-primary); }
:root[data-capped] #app { max-height: var(--chat-room, none); overflow: hidden; }
:root[data-cut] #app { -webkit-mask-image: linear-gradient(to bottom, #000 calc(100% - 48px), transparent);
  mask-image: linear-gradient(to bottom, #000 calc(100% - 48px), transparent); }
.chat-more { display: none; margin: 6px 0 0; }
:root[data-cut] .chat-more { display: block; }
:root[data-capped] footer { display: none; }
.viz-root { position: relative; }
.chat-note { position: absolute; left: 12px; right: 12px; z-index: 30; margin: 0; padding: 10px 12px; border-radius: 10px;
  background: var(--text-primary); color: var(--surface-1); font-size: 13px; box-shadow: var(--shadow); }
"""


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
    css += CHAT_CSS + ':root[data-theme="dark"] .viz-root {' + dark.group("colors") + "}\n"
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
