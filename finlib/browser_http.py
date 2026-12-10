"""SimpleFIN from inside a web browser, where Python has no sockets.

The phone page runs this program in the browser (docs/phone-page.md). There only the browser can make a request.
install() gives simplefin a sender that asks the browser, with the same promises as the usual one: only https,
only simplefin.org, and no error message that could carry the login. One promise is new: the page checks at
start-up that the browser is applying its rules (phone/worker.mjs), and unless that check passed, nothing is sent.

What a browser adds, and this follows:
- It reads a web address its own way, so the address is checked a second time as the browser reads it.
- A page may send SimpleFIN one extra header, Authorization, and nothing else. No User-Agent.
- The setup token's one request has to be a plain POST with no body and no headers. With anything more, the
  browser first asks SimpleFIN for permission, and SimpleFIN says no.
"""
from __future__ import annotations

from . import simplefin
from .simplefin import SimpleFinError

LIMIT = 20_000_000
UNREACHABLE = "Couldn't reach SimpleFIN. Check your internet connection and try again."
NOT_SIMPLEFIN = "That doesn't look like a SimpleFIN address (it must be an https://…simplefin.org link)."
MOVED = "SimpleFIN answered from an address this page does not trust, so the answer was thrown away. Try again later."
NO_RULES = "This browser is not applying the page's safety rules, so bank sync is switched off here."

_rules_on = False    # what the page's check of its own rules found. install() sets it; send() sends nothing without it.


def _browser_url(url: str) -> tuple[str, str, str, str, str]:
    """The address as this browser reads it: (whole address, scheme, host, user, password)."""
    from js import URL    # exists only inside a browser
    u = URL.new(url)
    return str(u.href), str(u.protocol), str(u.hostname), str(u.username), str(u.password)


def _browser_request():
    from js import XMLHttpRequest    # exists only inside a browser
    return XMLHttpRequest.new()


def _is_simplefin(host: str) -> bool:
    host = host.lower()
    return host == "simplefin.org" or host.endswith(".simplefin.org")


def send(req, timeout: int = 90, *, xhr_factory=None, parse_url=None) -> bytes:
    """Make one request through the browser and wait for it. Raises SimpleFinError with a message safe to show.

    req is the urllib Request simplefin built. Its address may hold the setup token, and its Authorization header
    the login, so nothing from it, and nothing the browser says about it, is ever put in an error."""
    if _rules_on is not True:
        raise SimpleFinError(NO_RULES)
    parse_url = parse_url or _browser_url
    python_host = (simplefin._checked(req.full_url).hostname or "").lower()
    try:
        href, scheme, host, user, password = parse_url(req.full_url)
    except Exception:
        raise SimpleFinError(NOT_SIMPLEFIN) from None
    # Python and the browser have to agree on where this goes, and the login never travels inside the address.
    if scheme != "https:" or not _is_simplefin(host) or host.lower() != python_host or user or password:
        raise SimpleFinError(NOT_SIMPLEFIN)
    method = req.get_method()
    if method not in ("GET", "POST"):
        raise SimpleFinError(UNREACHABLE)
    try:
        xhr = (xhr_factory or _browser_request)()
        xhr.open(method, href, False)    # False: wait for the answer. A browser allows that away from the screen's thread.
        try:
            xhr.timeout = int(timeout) * 1000
        except Exception:
            pass                         # some browsers refuse a time limit on a request that waits
        login = req.get_header("Authorization")
        if login:
            xhr.setRequestHeader("Authorization", login)
        xhr.send()
        status = int(xhr.status or 0)
        landed = str(xhr.responseURL or "")
        text = str(xhr.responseText or "") if 200 <= status < 300 else ""
    except Exception:
        raise SimpleFinError(UNREACHABLE) from None
    if status == 0:
        raise SimpleFinError(UNREACHABLE)
    try:
        _, landed_scheme, landed_host, _, _ = parse_url(landed or href)
    except Exception:
        raise SimpleFinError(MOVED) from None
    if landed_scheme != "https:" or not _is_simplefin(landed_host):
        raise SimpleFinError(MOVED)
    if not 200 <= status < 300:
        raise SimpleFinError(simplefin._http_message(status))
    if len(text) > LIMIT:
        raise SimpleFinError("SimpleFIN sent something unexpected. Try again later.")
    return text.encode("utf-8")


def install(rules_on: bool = False) -> None:
    """Called once by the phone page when the program starts inside a browser.

    rules_on is what the page's check of its own rules found. Only True lets a request out."""
    global _rules_on
    _rules_on = rules_on is True
    simplefin._browser_send = send
