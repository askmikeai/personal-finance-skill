"""The locked box: where the Money Check connector keeps a person's saved choices, locked with their own key.

What is kept is what the person chose (finlib/connector.py, save_my_settings): which accounts to leave out and what
each one is, nicknames, card details, keep or cancel, done or later (a to-do marked done can hold a transfer's
amount), category fixes and budget limits, with the day of the latest save and of each subscription or to-do choice,
and the days of the last two checks. Never a balance or the list of transactions.

Each person's record sits in a Redis database (Upstash, on Vercel's Marketplace) under a name and in a form that
need both their SimpleFIN key and this server's secret:

- Its name is HMAC-SHA256 of the key, with the server's secret. It cannot be turned back into the key, and the
  database cannot tell whose it is.
- What it holds is encrypted with AES-256-GCM. The encryption key is derived from the person's key with HKDF-SHA256,
  the server's secret being the salt, so the record cannot be read without both. The record's name is bound in as
  associated data, so a record copied under another name does not open.
- A record holds at most 64 KB and deletes itself 13 months after it was last written: by a save, or by a money
  check noting its day (connector._checked).

What this does not protect against: whoever runs the server sees each key while it answers (as for every tool), so
this guards against a leak of the database, not against a broken-into server. A new SimpleFIN key starts a new,
empty record.

The server's secret is the environment variable MONEY_CHECK_SECRET. The database is named by KV_REST_API_URL and
KV_REST_API_TOKEN (what Vercel's Marketplace sets) or UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN. With
any of them missing, nothing is kept and the connector says so.

The encryption is the cryptography package's, loaded only here and only when a box is used: nothing else in this
program needs a package."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request

MOST = 64 * 1024                      # bytes a record may hold, before encryption
KEEP_SECONDS = 396 * 24 * 3600        # a record not written for 13 months deletes itself (a save or a check's day)
WAIT = 10                             # seconds to wait for the database
VERSION = "v1"
_INFO = b"money-check settings v1"    # what the derived key is for (HKDF info)


class Unavailable(Exception):
    """The box cannot be used right now: not set up on this server, or the database did not answer. The words are
    fit to pass on and hold nothing secret."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Upstash:
    """The database: Upstash's REST interface, one command per request, over https to the one address set up."""

    def __init__(self, url: str, token: str):
        parts = urllib.parse.urlsplit(url or "")
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not host.endswith(".upstash.io") or parts.username or parts.password or not token:
            raise Unavailable("The database for saved choices is not set up right on this server.")
        self._url, self._token = f"https://{host}", token
        self._open = urllib.request.build_opener(_NoRedirects)

    def _do(self, *command) -> object:
        body = json.dumps([str(c) for c in command]).encode("utf-8")
        req = urllib.request.Request(self._url, data=body, method="POST", headers={
            "Authorization": f"Bearer {self._token}", "Content-Type": "application/json"})
        try:
            with self._open.open(req, timeout=WAIT) as res:
                answer = json.loads(res.read(2 * MOST).decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError):
            raise Unavailable("The database for saved choices did not answer.") from None
        if not isinstance(answer, dict) or "error" in answer:
            raise Unavailable("The database for saved choices turned that away.")
        return answer.get("result")

    def get(self, name: str) -> str | None:
        found = self._do("GET", name)
        return found if isinstance(found, str) else None

    def put(self, name: str, value: str, seconds: int) -> None:
        self._do("SET", name, value, "EX", seconds)

    def drop(self, name: str) -> bool:
        return bool(self._do("DEL", name))


class Box:
    """Saved choices, one record a key. store: anything with get, put and drop (Upstash, or a stand-in in tests)."""

    def __init__(self, store, secret: str):
        if not isinstance(secret, str) or len(secret) < 32:
            raise Unavailable("Saved choices are not set up on this server.")
        self._store, self._secret = store, secret.encode("utf-8")

    def name(self, access: str) -> str:
        """The record's name: a one-way scramble of the key with this server's secret."""
        return "mc1:" + hmac.new(self._secret, b"record\x00" + access.encode("utf-8"), hashlib.sha256).hexdigest()

    def _lock(self, access: str):
        try:
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        except ImportError:
            raise Unavailable("Saved choices are not set up on this server.") from None
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=self._secret, info=_INFO).derive(access.encode("utf-8"))
        return AESGCM(key)

    def read(self, access: str) -> dict | None:
        """The person's saved choices, or None when nothing is saved. A record that does not open (the server's
        secret was changed) counts as nothing saved."""
        name = self.name(access)
        stored = self._store.get(name)
        if not stored:
            return None
        try:
            version, packed = stored.split(".", 1)
            raw = _unb64(packed)
            if version != VERSION or len(raw) < 12 + 16:
                return None
            plain = self._lock(access).decrypt(raw[:12], raw[12:], name.encode("ascii"))
            found = json.loads(plain.decode("utf-8"))
        except Unavailable:
            raise
        except Exception:               # a wrong secret, a damaged record: it cannot be read, and is not guessed at
            return None
        return found if isinstance(found, dict) else None

    def write(self, access: str, settings: dict) -> int:
        """Lock and keep the person's choices. Returns their size in bytes. Raises ValueError when they are more
        than a record holds."""
        plain = json.dumps(settings, separators=(",", ":"), sort_keys=True).encode("utf-8")
        if len(plain) > MOST:
            raise ValueError(f"That is more than Money Check keeps for one person ({MOST // 1024} KB).")
        name = self.name(access)
        nonce = secrets.token_bytes(12)
        sealed = self._lock(access).encrypt(nonce, plain, name.encode("ascii"))
        self._store.put(name, f"{VERSION}.{_b64(nonce + sealed)}", KEEP_SECONDS)
        return len(plain)

    def forget(self, access: str) -> bool:
        """Delete the person's record. True when there was one."""
        return self._store.drop(self.name(access))


def from_env(environ=None) -> Box | None:
    """The box this server is set up with, or None when saving is not set up here."""
    env = os.environ if environ is None else environ
    secret = env.get("MONEY_CHECK_SECRET", "")
    url = env.get("KV_REST_API_URL") or env.get("UPSTASH_REDIS_REST_URL") or ""
    token = env.get("KV_REST_API_TOKEN") or env.get("UPSTASH_REDIS_REST_TOKEN") or ""
    if not (secret and url and token):
        return None
    try:
        return Box(Upstash(url, token), secret)
    except Unavailable:
        return None


class Kept:
    """A stand-in database that keeps records in memory, for tests and for trying the connector on a computer."""

    def __init__(self):
        self.records: dict[str, tuple[str, int]] = {}

    def get(self, name: str) -> str | None:
        found = self.records.get(name)
        return found[0] if found else None

    def put(self, name: str, value: str, seconds: int) -> None:
        self.records[name] = (value, seconds)

    def drop(self, name: str) -> bool:
        return self.records.pop(name, None) is not None
