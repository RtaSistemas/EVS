"""
Proteções do painel web (EVS-WO-001, T15).

O painel escuta só em 127.0.0.1 e o TrustedHostMiddleware já barra DNS rebinding.
Falta uma página qualquer, aberta no mesmo navegador, mandar um POST para o
painel (ex.: /api/cancel, que não tem corpo e por isso passa sem preflight). E
faltam cabeçalhos que impedem o painel de carregar código de fora.

`SecurityMiddleware` (ASGI puro, por fora de tudo):

- recusa com 403 todo pedido que não seja GET/HEAD/OPTIONS cujo `Origin` não
  seja o próprio painel (mesma origem do `Host`) nem um endereço local na mesma
  porta. Sem `Origin` (terminal, curl) o pedido passa;
- põe CSP, nosniff e Referrer-Policy em toda resposta, inclusive erros 500. Os
  relatórios (/api/reports/<nome>) ganham uma CSP própria, com `sandbox`.

Na rede (`--host` que não é loopback) o painel tem também um token por execução
(`token=`): o endereço mostrado no terminal traz `?token=…`, trocado por um cookie
HttpOnly e SameSite=Strict; sem ele, todo pedido a /api responde 401. Assim nem uma
página que reaponta o DNS (DNS rebinding) nem outra máquina da rede usam a API sem
ter visto o terminal.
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

# Tudo do próprio painel: sem CDN, sem fontes externas, sem estilos ou scripts inline.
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
# Relatório servido pelo painel (/api/reports/<nome>): documento à parte, numa origem
# opaca (sandbox sem allow-same-origin nem allow-scripts). Um HTML na pasta de
# relatórios não roda script nem fala com a API; o <style> e as miniaturas data: valem.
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
    """True se o pedido vem do próprio painel (ou não diz de onde vem)."""
    if origin is None:
        return True  # terminal, curl, testes: não é um navegador em outra página
    allowed = {f"http://{name}:{port}" for name in LOOPBACK_NAMES} if port else set()
    if host:
        allowed.add(f"http://{host}")  # mesma origem (ex.: painel aberto pelo IP da rede)
    return origin in allowed


def _same_token(given: str | None, token: str) -> bool:
    return given is not None and hmac.compare_digest(given.encode(), token.encode())


def session_cookie(scope: Scope) -> str:
    """
    Nome do cookie do token: um por porta (`emupipeline_token_<porta>`).

    Cookies não separam portas: dois painéis no mesmo host com o mesmo nome se sobrepunham
    e o navegador mandava as duas cópias.
    """
    port = (scope.get("server") or (None, None))[1]
    return f"{SESSION_COOKIE}_{port}" if port else SESSION_COOKIE


def _cookies(scope: Scope, name: str) -> list[str]:
    """Todas as cópias do cookie `name` (o navegador pode mandar mais de uma)."""
    found: list[str] = []
    for part in (_header(scope, b"cookie") or "").split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and key == name:
            found.append(value)
    return found


def _any_same_token(given: list[str], token: str) -> bool:
    """True se alguma cópia confere; compara todas (tempo constante por cópia)."""
    matches = [_same_token(value, token) for value in given]
    return any(matches)


class SecurityMiddleware:
    """Checagem de Origin, token (só na rede) e cabeçalhos de segurança, para HTTP."""

    def __init__(self, app: ASGIApp, token: str | None = None) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET")).upper()
        # Leitura da API pedida por outra página (até outra porta do localhost): uma
        # <img> apontando para /api/triage/thumb rodaria o ImageMagick à vontade. O
        # navegador diz de onde vem (Sec-Fetch-Site); abrir o painel por um link vale.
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
        """Na rede: troca `?token=` pelo cookie, ou recusa /api sem ele. True se respondeu."""
        query = parse_qsl(bytes(scope.get("query_string", b"")).decode("latin-1"), True)
        given = [v for k, v in query if k == "token"]
        if given and _same_token(given[-1], token):
            # O token sai da barra de endereço (e do histórico) e vira cookie.
            rest = urlencode([(k, v) for k, v in query if k != "token"])
            # Só um caminho deste painel: `//outro.site/x` viraria um endereço de outro site.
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
        """Repassa o pedido pondo os cabeçalhos de segurança (e 500 limpo se quebrar)."""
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
    """303 para `location` (sem o token na URL), com o cookie `name` do token."""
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
