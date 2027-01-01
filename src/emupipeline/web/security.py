"""
Protection of the web panel (EVS-WO-001, T15).

The panel listens only on 127.0.0.1, and the TrustedHostMiddleware already blocks DNS rebinding.
What is left is any page, open in the same browser, that sends a POST to the panel (example:
/api/cancel, which has no body and thus passes without a preflight). Headers that prevent the panel
from loading code from outside are also necessary.

`SecurityMiddleware` (pure ASGI, outside all the others):

- refuses with 403 each request that is not GET/HEAD/OPTIONS when its `Origin` is not the panel
  itself (same origin as the `Host`) or a local address on the same port. Without an `Origin`
  (terminal, curl) the request passes;
- puts CSP, nosniff, and Referrer-Policy in each response, also in errors 500. The reports
  (/api/reports/<name>) get their own CSP, with `sandbox`.

On the network (`--host` that is not loopback) the panel also has a token for each run (`token=`).
The address in the terminal has `?token=…`, which is replaced by a cookie with HttpOnly and
SameSite=Strict. Without it, each request to /api answers 401. Thus a page that changes the DNS (DNS
rebinding), or a different computer of the network, cannot use the API if it did not see the
terminal.
"""

from __future__ import annotations

import hmac
import json
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, quote, urlencode

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, MutableMapping

    Scope = MutableMapping[str, Any]
    Message = MutableMapping[str, Any]
    Receive = Callable[[], Awaitable[Message]]
    Send = Callable[[Message], Awaitable[None]]
    ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

# All from the panel itself: no CDN, no external fonts, no inline styles or scripts.
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'self'"
)
SECURITY_HEADERS: list[tuple[bytes, bytes]] = [
    (b"content-security-policy", CSP.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
]
# Report that the panel serves (/api/reports/<name>): a separate document, in an opaque origin
# (sandbox without allow-same-origin and allow-scripts). An HTML in the folder of reports runs no
# script and does not speak to the API; the <style> and the data: thumbnails are valid.
REPORT_CSP = (
    "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
REPORT_PREFIX = "/api/reports/"
REPORT_HEADERS: list[tuple[bytes, bytes]] = [
    (b"content-security-policy", REPORT_CSP.encode()),
    *SECURITY_HEADERS[1:],
]
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
FOREIGN_SITES = frozenset({"cross-site", "same-site"})
LOOPBACK_NAMES = ("127.0.0.1", "localhost", "[::1]")
SESSION_COOKIE = "emupipeline_token"
LOGIN_HINT = "Open the panel with the address and the token that the terminal shows."


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return bytes(value).decode("latin-1")
    return None


def origin_allowed(origin: str | None, host: str | None, port: int | None) -> bool:
    """True if the request comes from the panel itself (or does not tell where it comes from)."""
    if origin is None:
        return True  # terminal, curl, tests: it is not a browser on a different page
    allowed = {f"http://{name}:{port}" for name in LOOPBACK_NAMES} if port else set()
    if host:
        allowed.add(
            f"http://{host}"
        )  # same origin (example: panel opened with the IP of the network)
    return origin in allowed


def _same_token(given: str | None, token: str) -> bool:
    return given is not None and hmac.compare_digest(given.encode(), token.encode())


def session_cookie(scope: Scope) -> str:
    """
    Name of the cookie of the token: one for each port (`emupipeline_token_<port>`).

    Cookies do not separate ports: two panels on the same host with the same name replaced each
    other, and the browser sent the two copies.
    """
    port = (scope.get("server") or (None, None))[1]
    return f"{SESSION_COOKIE}_{port}" if port else SESSION_COOKIE


def _cookies(scope: Scope, name: str) -> list[str]:
    """All the copies of the cookie `name` (the browser can send more than one)."""
    found: list[str] = []
    for part in (_header(scope, b"cookie") or "").split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and key == name:
            found.append(value)
    return found


def _any_same_token(given: list[str], token: str) -> bool:
    """True if a copy agrees; compare all of them (constant time for each copy)."""
    matches = [_same_token(value, token) for value in given]
    return any(matches)


class SecurityMiddleware:
    """Check of the Origin, token (only on the network), and security headers, for HTTP."""

    def __init__(self, app: ASGIApp, token: str | None = None) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET")).upper()
        # A read of the API that a different page asks for (also a different port of localhost): an
        # <img> that points to /api/triage/thumb would run ImageMagick without a limit. The browser
        # tells where it comes from (Sec-Fetch-Site); to open the panel from a link is permitted.
        site = _header(scope, b"sec-fetch-site")
        if site in FOREIGN_SITES and str(scope.get("path", "")).startswith("/api/"):
            await _json(send, 403, {"detail": "Request from a different site refused."})
            return
        if self.token is not None and await self._token_gate(scope, send, self.token):
            return
        if method not in SAFE_METHODS:
            server = scope.get("server") or (None, None)
            if not origin_allowed(_header(scope, b"origin"), _header(scope, b"host"), server[1]):
                await _json(send, 403, {"detail": "Request from a different origin refused."})
                return

        await self._with_headers(scope, receive, send)

    async def _token_gate(self, scope: Scope, send: Send, token: str) -> bool:
        """On the network: replace `?token=` with the cookie, or refuse /api without it. True if it
        answered."""
        query = parse_qsl(bytes(scope.get("query_string", b"")).decode("latin-1"), True)
        given = [v for k, v in query if k == "token"]
        if given and _same_token(given[-1], token):
            # The token goes out of the address bar (and of the history) and becomes a cookie.
            rest = urlencode([(k, v) for k, v in query if k != "token"])
            # Only a path of this panel: `//other.site/x` would become an address of a different
            # site.
            location = quote("/" + str(scope.get("path", "/")).lstrip("/"))
            target = f"{location}?{rest}" if rest else location
            await _token_cookie(send, target, session_cookie(scope), token)
            return True
        if str(scope.get("path", "")).startswith("/api/") and not _any_same_token(
            _cookies(scope, session_cookie(scope)), token
        ):
            await _json(send, 401, {"detail": LOGIN_HINT})
            return True
        return False

    async def _with_headers(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Give the request to the app and put the security headers (and a clean 500 if it breaks)."""
        started = False
        extra = (
            REPORT_HEADERS
            if str(scope.get("path", "")).startswith(REPORT_PREFIX)
            else SECURITY_HEADERS
        )

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() not in {name for name, _ in SECURITY_HEADERS}
                ]
                message["headers"] = headers + extra
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            if started:
                raise
            await _json(send, 500, {"detail": "Internal error of the panel."})


async def _json(send: Send, status: int, body: dict[str, Any]) -> None:
    payload = json.dumps(body).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode()),
                *SECURITY_HEADERS,
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


async def _token_cookie(send: Send, location: str, name: str, token: str) -> None:
    """303 to `location` (without the token in the URL), with the cookie `name` of the token."""
    cookie = f"{name}={token}; HttpOnly; SameSite=Strict; Path=/"
    await send(
        {
            "type": "http.response.start",
            "status": 303,
            "headers": [
                (b"location", location.encode("latin-1")),
                (b"set-cookie", cookie.encode("latin-1")),
                (b"cache-control", b"no-store"),
                (b"content-length", b"0"),
                *SECURITY_HEADERS,
            ],
        }
    )
    await send({"type": "http.response.body", "body": b""})
