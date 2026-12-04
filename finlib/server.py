"""A small local web server for the dashboard. Listens on 127.0.0.1 only."""
from __future__ import annotations

import json
import mimetypes
from datetime import date, timedelta
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import threading

from . import budget, db, quadrants, report, simplefin
from .categorize import CATEGORY_GROUPS
from .importer import recategorize
from .config import ConfigError, load_json

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
_SYNC_LOCK = threading.Lock()   # one bank sync at a time
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


def make_handler(db_path: Path, rules_path: Path, static_dir: Path, demo: bool, config_dir: Path | None = None):
    static_dir = static_dir.resolve()

    class Handler(BaseHTTPRequestHandler):
        server_version = "Finances/1.0"

        def log_message(self, fmt, *args):  # keep the terminal quiet
            pass

        def _local(self) -> bool:
            # Refuse other host names, so a web page cannot read this data by pointing its own domain here.
            host = (self.headers.get("Host") or "").strip()
            host = host[: host.find("]") + 1] if host.startswith("[") else host.split(":")[0]
            return host in LOCAL_HOSTS

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, status: int = 200) -> None:
            self._send(status, json.dumps(obj).encode(), "application/json; charset=utf-8")

        def do_GET(self):
            try:
                return self._get()
            except ConfigError as exc:
                return self._json({"error": f"Configuration error: {exc}", "code": "invalid_config"}, 422)

        def _get(self):
            if not self._local():
                return self._send(403, b"Forbidden", "text/plain")
            path = urlparse(self.path).path
            if path == "/api/data":
                with closing(db.connect(db_path)) as conn:
                    data = report.build(conn, demo=demo, config_dir=config_dir)
                    data["connection"] = ({"available": True, **simplefin.status(conn, db_path.parent, config_dir)}
                                          if config_dir and not demo else {"available": False, "connected": False})
                    # logos you saved yourself (dashboard/icons/<charge key>.png or .svg) replace the lettered tiles
                    data["icons"] = sorted(f.name for f in (static_dir / "icons").glob("*")
                                           if f.suffix.lower() in (".png", ".svg", ".jpg", ".jpeg", ".webp")) if (static_dir / "icons").is_dir() else []
                    return self._json(data)
            if path.startswith("/reports/") and path.endswith(".md"):
                reports = (static_dir.parent / "reports").resolve()
                doc = (reports / path[len("/reports/"):]).resolve()
                if doc.is_relative_to(reports) and doc.is_file():
                    return self._send(200, doc.read_bytes(), "text/plain; charset=utf-8")
                return self._send(404, b"Not found", "text/plain")
            target = (static_dir / ("index.html" if path in ("/", "") else path.lstrip("/"))).resolve()
            if not target.is_relative_to(static_dir) or not target.is_file():
                return self._send(404, b"Not found", "text/plain")
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "text/javascript"):
                ctype += "; charset=utf-8"
            return self._send(200, target.read_bytes(), ctype)

        def do_POST(self):
            try:
                return self._post()
            except ConfigError as exc:
                return self._json({"error": f"Configuration error: {exc}", "code": "invalid_config"}, 422)

        def _post(self):
            # The custom header makes browsers refuse cross-site requests to this server.
            if not self._local() or self.headers.get("X-Finances") != "1":
                return self._send(403, b"Forbidden", "text/plain")
            length = int(self.headers.get("Content-Length") or 0)
            if length > 100_000:
                return self._send(413, b"Too large", "text/plain")
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return self._json({"error": "bad JSON"}, 400)
            path = urlparse(self.path).path
            with closing(db.connect(db_path)) as conn:
                if path == "/api/status":
                    key, status = str(body.get("key", "")), body.get("status")
                    if not key or status not in report.STATUSES:
                        return self._json({"error": "bad status"}, 400)
                    conn.execute(
                        "INSERT INTO recurring_status(stream_key, status, note, updated_at) VALUES(?, ?, ?, ?) "
                        "ON CONFLICT(stream_key) DO UPDATE SET status = excluded.status, "
                        "note = COALESCE(excluded.note, recurring_status.note), updated_at = excluded.updated_at",
                        (key, status, body.get("note"), db.now_iso()))
                    conn.commit()
                    return self._json({"ok": True})
                if path == "/api/action":
                    aid, status = str(body.get("id", "")), body.get("status")
                    if not aid or status not in ("done", "later", "undo"):
                        return self._json({"error": "bad action"}, 400)
                    if status == "undo":
                        conn.execute("DELETE FROM action_status WHERE id = ?", (aid,))
                    else:
                        today = date.today()
                        until = (today + timedelta(days=1)).isoformat() if status == "later" else None
                        info = {"title": str(body.get("title") or "")[:200]}
                        t = body.get("transfer")
                        if status == "done" and isinstance(t, dict) and t.get("from") and t.get("to"):
                            info.update({"type": "transfer", "from": str(t["from"]), "to": str(t["to"]),
                                         "amount_cents": int(t.get("amount_cents") or 0), "date": today.isoformat()})
                        data = json.dumps(info)
                        conn.execute(
                            "INSERT INTO action_status(id, status, until, data, updated_at) VALUES(?, ?, ?, ?, ?) "
                            "ON CONFLICT(id) DO UPDATE SET status = excluded.status, until = excluded.until, "
                            "data = excluded.data, updated_at = excluded.updated_at",
                            (aid, status, until, data, db.now_iso()))
                    conn.commit()
                    return self._json({"ok": True})
                if path in ("/api/connect", "/api/match", "/api/sync", "/api/disconnect"):
                    if config_dir is None or demo:
                        return self._json({"error": "Bank sync is off in demo mode."}, 400)
                    data_dir = db_path.parent
                    try:
                        if path == "/api/connect":
                            return self._json({"ok": True, **simplefin.connect(data_dir, config_dir, str(body.get("token") or ""))})
                        if path == "/api/match":
                            choices = body.get("choices")
                            if not isinstance(choices, dict):
                                return self._json({"error": "Nothing to save."}, 400)
                            simplefin.set_matches(config_dir, {str(k): str(v) for k, v in choices.items()})
                            db.set_meta(conn, "simplefin_matches_changed", "1")   # lets the next sync run right away
                            conn.commit()
                            return self._json({"ok": True})
                        if path == "/api/disconnect":
                            simplefin.disconnect(data_dir)
                            return self._json({"ok": True})
                        if not simplefin.is_connected(data_dir):
                            return self._json({"error": "Not connected to SimpleFIN yet."}, 400)
                        if not _SYNC_LOCK.acquire(blocking=False):
                            return self._json({"ok": True, "skipped": True, "reason": "A sync is already running."})
                        try:
                            return self._json({"ok": True, **simplefin.sync(conn, data_dir, config_dir, rules_path,
                                                                            force=bool(body.get("force")), auto=bool(body.get("auto")))})
                        finally:
                            _SYNC_LOCK.release()
                    except simplefin.SimpleFinError as e:
                        return self._json({"error": str(e)}, 400)
                if path == "/api/balances":
                    incoming = body.get("accounts")
                    known = {r["id"] for r in conn.execute("SELECT id FROM accounts")}
                    ok = config_dir is not None and isinstance(incoming, dict) and incoming and all(
                        k in known and isinstance(v, (int, float)) and not isinstance(v, bool) and -1e7 < v < 1e7
                        for k, v in incoming.items())
                    if not ok:
                        return self._json({"error": "bad balances"}, 400)
                    bal_path = Path(config_dir) / "balances.json"
                    current = load_json(bal_path, {})
                    previous_time = current.get("as_of_time") or current.get("as_of")
                    times = current.setdefault("as_of_by_account", {})
                    for account_id in current.get("accounts", {}):
                        times.setdefault(account_id, previous_time)
                    current.setdefault("accounts", {}).update({k: round(float(v), 2) for k, v in incoming.items()})
                    current["as_of"] = date.today().isoformat()
                    current["as_of_time"] = db.now_iso()
                    times.update({k: current["as_of_time"] for k in incoming})
                    bank_ids = {r["id"] for r in conn.execute("SELECT id FROM accounts WHERE type = 'bank'")}
                    observed = [times.get(k) for k in bank_ids if k in current["accounts"]]
                    oldest = min(observed) if observed and all(observed) else None
                    current["as_of_time"] = oldest if oldest and "T" in oldest else None
                    current["as_of"] = oldest[:10] if oldest else None
                    current["source"] = "you"
                    current.setdefault("source_by_account", {}).update({k: {"source": "you"} for k in incoming})
                    for account_id in incoming:
                        current.get("remap_warnings", {}).pop(account_id, None)
                    current.pop("note", None)
                    # A manual edit invalidates bank metadata only for the edited account.
                    for stale in ("posted", "invested"):
                        if stale in current:
                            current[stale] = {k: v for k, v in current[stale].items() if k not in incoming}
                    if "pending" in current:
                        current["pending"] = [p for p in current["pending"] if p["account_id"] not in incoming]
                    tmp = bal_path.with_name("balances.json.tmp")
                    tmp.write_text(json.dumps(current, indent=2) + "\n")
                    tmp.replace(bal_path)
                    return self._json({"ok": True})
                if path == "/api/quadrant":
                    if config_dir is None or demo:
                        return self._json({"error": "not in the demo"}, 400)
                    txns = [dict(r) for r in conn.execute("SELECT account_id, date, description, merchant, merchant_key, amount_cents, kind FROM transactions")]
                    known = set(quadrants.build(txns, {}, date.today())["keys"])
                    try:
                        quadrants.save(Path(config_dir), str(body.get("key", "")), body.get("quadrant"), known)
                    except ConfigError:
                        raise
                    except ValueError as e:
                        return self._json({"error": str(e)}, 400)
                    return self._json({"ok": True})
                if path == "/api/budget":
                    if config_dir is None or demo:
                        return self._json({"error": "no budget in the demo"}, 400)
                    try:
                        saved = budget.save_limits(Path(config_dir), body.get("limits"), set(budget.flexible_categories()))
                    except ConfigError:
                        raise
                    except ValueError as e:
                        return self._json({"error": str(e)}, 400)
                    return self._json({"ok": True, "limits": saved})
                if path == "/api/category":
                    key, category = str(body.get("merchant_key", "")), body.get("category")
                    if not key or category not in CATEGORY_GROUPS:
                        return self._json({"error": "bad category"}, 400)
                    conn.execute(
                        "INSERT INTO merchant_rules(merchant_key, category, updated_at) VALUES(?, ?, ?) "
                        "ON CONFLICT(merchant_key) DO UPDATE SET category = excluded.category, updated_at = excluded.updated_at",
                        (key, category, db.now_iso()))
                    recategorize(conn, rules_path)
                    conn.commit()
                    return self._json({"ok": True})
            return self._json({"error": "not found"}, 404)

    return Handler


def serve(db_path: Path, rules_path: Path, static_dir: Path, port: int, demo: bool = False,
          config_dir: Path | None = None) -> None:
    with closing(db.connect(db_path)):
        pass  # create the file and tables if this is the first run
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(db_path, rules_path, static_dir, demo, config_dir))
    print(f"Finances dashboard{' (DEMO DATA)' if demo else ''}: http://127.0.0.1:{port}   Ctrl+C stops it.", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
