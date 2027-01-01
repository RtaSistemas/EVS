"""
Descobre a versão mais nova de uma ferramenta e o arquivo a baixar.

Fontes:
  github     — API de releases (https://api.github.com). Procura nas últimas 10
               releases a primeira com um arquivo que casa com o padrão. Se a API
               falhar (limite de 60 pedidos/hora sem token, rede), usa a URL fixa
               do manifesto quando existe. Com GITHUB_TOKEN no ambiente, o limite sobe.
  npm        — registro npm: versão, URL do .tgz e hash SHA-512 (campo integrity).

Só HTTPS, também nos redirecionamentos (um redirecionamento para http/ftp é
recusado) e o token do GitHub não segue para outro endereço. Os endereços vêm do
manifesto, nunca do usuário.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from emupipeline.tools.manifest import Source, ToolSpec

USER_AGENT = "emupipeline-tools"
TIMEOUT = 30


class SourceError(RuntimeError):
    """Não foi possível descobrir a versão ou o arquivo de uma ferramenta."""


@dataclass(frozen=True, slots=True)
class Release:
    """Um arquivo pronto para baixar."""

    tool_id: str
    version: str
    url: str
    filename: str
    format: str  # tar | zip | appimage | npm
    size: int | None = None
    checksum: tuple[str, str] | None = None  # (algoritmo, hex) — sha256 ou sha512
    checksum_url: str | None = None  # arquivo de checksums a baixar (ex.: checksums.sha256)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Representação para JSON."""
        return {
            "tool": self.tool_id,
            "version": self.version,
            "url": self.url,
            "filename": self.filename,
            "format": self.format,
            "size": self.size,
            "checksum": f"{self.checksum[0]}:{self.checksum[1]}" if self.checksum else None,
            "checksum_url": self.checksum_url,
            "note": self.note,
        }


def _request(url: str) -> urllib.request.Request:
    if not url.startswith("https://"):
        raise SourceError(f"Only HTTPS is accepted: {url}")
    headers = {"User-Agent": USER_AGENT}
    token = os.environ.get("GITHUB_TOKEN")
    if token and urllib.parse.urlparse(url).hostname == "api.github.com":
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(url, headers=headers)  # noqa: S310 — só https (validado antes do download)


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Segue redirecionamento só para HTTPS; para outro host, sem o Authorization."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        """O pedido para `newurl`, ou SourceError se não for HTTPS."""
        if not newurl.startswith("https://"):
            raise SourceError(f"Only HTTPS is accepted: {req.full_url} redirected to {newurl}")
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        old_host = urllib.parse.urlparse(req.full_url).hostname
        if new is not None and urllib.parse.urlparse(newurl).hostname != old_host:
            new.remove_header("Authorization")
        return new


def _urlopen(req: urllib.request.Request) -> Any:
    """Abre `req` (o único ponto de rede deste módulo), com o redirecionamento seguro."""
    opener = urllib.request.build_opener(_HttpsOnlyRedirect())
    return opener.open(req, timeout=TIMEOUT)


def fetch_text(url: str) -> str:
    """Baixa um texto pequeno (JSON, página HTML, lista de checksums)."""
    try:
        with _urlopen(_request(url)) as resp:
            data: bytes = resp.read(8 * 1024 * 1024)
            return data.decode("utf-8", errors="replace")
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
        raise SourceError(f"Cannot get {url}: {exc}") from exc


CHUNK = 256 * 1024
_PROGRESS_EVERY = 0.25  # segundos entre avisos de andamento


def download_file(
    url: str,
    dest: Path,
    *,
    size_hint: int | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    """
    Baixa `url` para `dest` (HTTPS só), por um arquivo `.part` que vira `dest` no fim.

    É o único lugar que baixa arquivo grande (ferramentas e DATs: D14). Em qualquer
    falha o `.part` é apagado e `dest` não existe. `on_progress(feito, total)` é
    chamado a cada ~0,25 s e no fim com o total igual ao feito.

    Raises:
        SourceError: URL que não é HTTPS (também num redirecionamento), falha de
            rede, ou corpo menor que o Content-Length anunciado.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    done = 0
    try:
        with _urlopen(_request(url)) as resp:
            announced = int(resp.headers.get("Content-Length") or 0)
            total = announced or size_hint or 0
            # Servidor que manda mais do que anunciou (ou sem parar) não enche o disco:
            # 10% de folga sobre o anunciado/estimado, mais 1 MiB.
            limit = int(total * 1.1) + 1024 * 1024 if total else None
            last = 0.0
            with tmp.open("wb") as fh:
                while chunk := resp.read(CHUNK):
                    done += len(chunk)
                    if limit is not None and done > limit:
                        raise SourceError(
                            f"The download of {url} is larger than its announced size "
                            f"({total} bytes); it was stopped."
                        )
                    fh.write(chunk)
                    now = time.monotonic()
                    if on_progress is not None and now - last > _PROGRESS_EVERY:
                        last = now
                        on_progress(done, total)
            if announced and done != announced:
                raise SourceError(
                    f"The download of {url} is not complete: {done} of {announced} bytes. Try "
                    "again."
                )
    except SourceError:
        tmp.unlink(missing_ok=True)
        raise
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        tmp.unlink(missing_ok=True)
        raise SourceError(f"The download of {url} failed: {exc}") from exc
    except BaseException:  # Ctrl-C, cancelamento: nada pela metade
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(dest)
    if on_progress is not None:
        on_progress(done, done)
    return dest


def fetch_json(url: str) -> Any:
    """Baixa e lê um JSON."""
    try:
        return json.loads(fetch_text(url))
    except ValueError as exc:
        raise SourceError(f"The answer from {url} is not valid") from exc


def _version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", text))


# ---------------------------------------------------------------------------
# GitHub
# ---------------------------------------------------------------------------


def latest_asset(
    location: str, pattern: re.Pattern[str]
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """
    (release, arquivo) do primeiro arquivo que casa com `pattern` nas últimas 10 releases.

    Ignora rascunhos e pré-lançamentos. None se nenhum casa. É o único lugar que lê a
    API de releases do GitHub (ferramentas e DATs).

    Raises:
        SourceError: a API não respondeu ou a resposta não é uma lista de releases.
    """
    releases = fetch_json(f"https://api.github.com/repos/{location}/releases?per_page=10")
    if not isinstance(releases, list):
        raise SourceError(f"Unexpected answer from the GitHub API for {location}")
    for rel in releases:
        if rel.get("draft") or rel.get("prerelease"):
            continue
        for asset in rel.get("assets") or []:
            if pattern.search(asset.get("name", "")):
                return rel, asset
    return None


def _github(tool: ToolSpec, src: Source) -> Release:
    pattern = re.compile(src.asset)
    try:
        found = latest_asset(src.location, pattern)
    except SourceError as exc:
        if src.fallback_url:
            return _fallback(tool, src, reason=str(exc))
        raise
    if found is None:
        if src.fallback_url:
            return _fallback(tool, src, reason="no compatible file in the latest releases")
        raise SourceError(
            f"There is no file for this computer in the latest releases of {src.location}."
        )
    rel, asset = found
    name = asset["name"]
    match = pattern.search(name)
    version = (match.groupdict().get("version") if match else None) or rel.get("tag_name") or "?"
    if version == "latest":
        version = (rel.get("published_at") or "")[:10].replace("-", "") or "latest"
    by_name = {a.get("name", ""): a for a in rel.get("assets") or []}
    sums = by_name.get(src.checksums_asset or "")
    return Release(
        tool_id=tool.id,
        version=str(version).lstrip("v"),
        url=asset["browser_download_url"],
        filename=name,
        format=src.format,
        size=asset.get("size"),
        checksum_url=sums["browser_download_url"] if sums else None,
    )


def _fallback(tool: ToolSpec, src: Source, reason: str) -> Release:
    if src.fallback_url is None:
        raise RuntimeError("invalid internal state: src.fallback_url is None")
    base = src.fallback_url.rsplit("/", 1)[0]
    return Release(
        tool_id=tool.id,
        version=src.fallback_version,
        url=src.fallback_url,
        filename=src.fallback_url.rsplit("/", 1)[1],
        format=src.format,
        checksum_url=f"{base}/{src.checksums_asset}" if src.checksums_asset else None,
        note=f"The fixed URL of the latest version is in use ({reason}).",
    )


# ---------------------------------------------------------------------------
# npm
# ---------------------------------------------------------------------------


def _npm(tool: ToolSpec, src: Source) -> Release:
    name = urllib.parse.quote(src.location, safe="@")
    meta = fetch_json(f"https://registry.npmjs.org/{name.replace('/', '%2f')}/latest")
    try:
        dist = meta["dist"]
        url = dist["tarball"]
        version = meta["version"]
    except (KeyError, TypeError) as exc:
        raise SourceError(f"The npm metadata is not complete for {src.location}") from exc
    checksum = None
    integrity = str(dist.get("integrity") or "")
    if integrity.startswith("sha512-"):
        checksum = ("sha512", base64.b64decode(integrity[7:]).hex())
    return Release(
        tool_id=tool.id,
        version=str(version),
        url=url,
        filename=url.rsplit("/", 1)[1],
        format="npm",
        size=dist.get("unpackedSize"),
        checksum=checksum,
    )


def pinned_release(tool: ToolSpec) -> Release | None:
    """O arquivo da versão testada (manifesto), ou None se a ferramenta não tem pin."""
    pin = tool.pinned
    if pin is None or tool.source is None:
        return None
    return Release(
        tool_id=tool.id,
        version=pin.version,
        url=pin.url,
        filename=pin.filename,
        format=tool.source.format,
        checksum=("sha256", pin.sha256),
        note="tested version (set in the manifest)",
    )


def latest_release(tool: ToolSpec) -> Release:
    """
    Versão mais nova da ferramenta e o arquivo a baixar.

    Raises:
        SourceError: ferramenta sem fonte, ou fonte fora do ar.
    """
    src = tool.source
    if src is None:
        raise SourceError(f"{tool.label} has no automatic download. Install it with the system.")
    if src.kind == "github":
        return _github(tool, src)
    if src.kind == "npm":
        return _npm(tool, src)
    raise SourceError(f"Unknown type of source: {src.kind}")


def checksum_from_list(text: str, filename: str) -> str | None:
    """SHA-256 de `filename` numa lista no formato `<hex>  <nome>` (sha256sum)."""
    for line in text.splitlines():
        parts = line.strip().split()
        if (
            len(parts) >= 2
            and parts[-1].lstrip("*") == filename
            and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0])
        ):
            return parts[0].lower()
    return None
