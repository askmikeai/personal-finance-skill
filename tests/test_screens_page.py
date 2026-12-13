"""The page Claude shows under a Money Check answer: the dashboard's own files, put together into one page."""
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from finlib import screens_page  # noqa: E402


class Page(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="screens-page-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.folder = self.tmp / "dashboard"
        shutil.copytree(screens_page.DASHBOARD, self.folder)

    def change(self, name: str, old: str, new: str) -> None:
        path = self.folder / name
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def test_one_page_that_asks_for_nothing_else(self):
        page = screens_page.build()
        self.assertEqual(page, screens_page.html())
        self.assertIsNone(re.search(r'\s(?:src|href)="(?:/|https?:)', page), "everything it needs is inside it")
        self.assertNotIn("<link", page)
        self.assertIn('<meta name="color-scheme" content="light dark">', page)
        self.assertIn(f"<title>{screens_page.TITLE}</title>", page)
        self.assertIn(f"<h1>{screens_page.TITLE}</h1>", page)
        self.assertIn(screens_page.FOOTER, page)
        self.assertNotIn("on your computer", screens_page.FOOTER, "a tap on these screens is saved by Money Check itself")
        self.assertIn(':root[data-theme="dark"] .viz-root {', page, "the chat's dark theme gets the dashboard's dark colors")
        # chat.js stands in for the dashboard's server, so it runs before app.js asks that server for anything
        order = [page.index(f"\n{(screens_page.DASHBOARD / name).read_text(encoding='utf-8')}\n")
                 for name in ("chat.js", "charts.js", "app.js")]
        self.assertEqual(order, sorted(order))
        self.assertLess(len(page), 400_000)

    def test_a_dashboard_file_it_cannot_put_inside_the_page_as_it_is_stops_the_build(self):
        self.change("app.js", "\n", '\nconst x = "</script>";\n')
        with self.assertRaisesRegex(ValueError, "app.js holds a closing script tag"):
            screens_page.build(self.folder)

    def test_a_changed_index_page_stops_the_build_rather_than_leaving_it_half_made(self):
        self.change("index.html", '<script src="/app.js"></script>', '<script src="/app.js" defer></script>')
        with self.assertRaisesRegex(ValueError, "index.html no longer has"):
            screens_page.build(self.folder)

    def test_a_new_file_the_index_page_loads_stops_the_build(self):
        self.change("index.html", "</head>", '<link rel="icon" href="/icon.png">\n</head>')
        with self.assertRaisesRegex(ValueError, "loads a file this does not put inside the page"):
            screens_page.build(self.folder)

    def test_dark_colors_moved_in_style_css_stop_the_build(self):
        self.change("style.css", "@media (prefers-color-scheme: dark)", "@media (prefers-color-scheme: dim)")
        with self.assertRaisesRegex(ValueError, "dark colors"):
            screens_page.build(self.folder)


if __name__ == "__main__":
    unittest.main()
