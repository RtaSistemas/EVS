"""
Descobre a versão mais nova de uma ferramenta e o arquivo a baixar.

Fontes:
  github     — API de releases (https://api.github.com). Procura nas últimas 10
               releases a primeira com um arquivo que casa com o padrão. Se a API
               falhar (limite de 60 pedidos/hora sem token, rede), usa a URL fixa
               do manifesto quando existe. Com GITHUB_TOKEN no ambiente, o limite sobe.
  npm        — registro npm: versão, URL do .tgz e hash SHA-512 (campo integrity).
  html_index — página com lista de arquivos (ImageMagick): pega a maior versão.

Só HTTPS. Os endereços vêm do manifesto, nunca do usuário.
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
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
        raise SourceError(f"Só HTTPS é aceito: {url}")
    headers = {"User-Agent": USER_AGENT}
    token = os.environ.get("GITHUB_TOKEN")
    if token and urllib.parse.urlparse(url).hostname == "api.github.com":
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(url, headers=headers)  # noqa: S310 — só https (validado antes do download)


def fetch_text(url: str) -> str:
    """Baixa um texto pequeno (JSON, página HTML, lista de checksums)."""
    try:
        with urllib.request.urlopen(_request(url), timeout=TIMEOUT) as resp:  # noqa: S310 — só URLs https (checado em fetch)
            data: bytes = resp.read(8 * 1024 * 1024)
            return data.decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise SourceError(f"Falha ao acessar {url}: {exc}") from exc


def fetch_json(url: str) -> Any:
    """Baixa e lê um JSON."""
    try:
        return json.loads(fetch_text(url))
    except ValueError as exc:
        raise SourceError(f"Resposta inválida de {url}") from exc


def _version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", text))


# ---------------------------------------------------------------------------
# GitHub
# ---------------------------------------------------------------------------


def _github(tool: ToolSpec, src: Source) -> Release:
    pattern = re.compile(src.asset)
    try:
        releases = fetch_json(f"https://api.github.com/repos/{src.location}/releases?per_page=10")
        if not isinstance(releases, list):
            raise SourceError(f"Resposta inesperada da API do GitHub para {src.location}")
    except SourceError as exc:
        if src.fallback_url:
            return _fallback(tool, src, reason=str(exc))
        raise

    for rel in releases:
        if rel.get("draft") or rel.get("prerelease"):
            continue
        assets = rel.get("assets") or []
        by_name = {a.get("name", ""): a for a in assets}
        for asset in assets:
            name = asset.get("name", "")
            match = pattern.search(name)
            if not match:
                continue
            version = match.groupdict().get("version") or rel.get("tag_name") or "?"
            if version == "latest":
                version = (rel.get("published_at") or "")[:10].replace("-", "") or "latest"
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
    if src.fallback_url:
        return _fallback(tool, src, reason="nenhum arquivo compatível nas últimas releases")
    raise SourceError(f"Nenhum arquivo para esta máquina nas últimas releases de {src.location}.")


def _fallback(tool: ToolSpec, src: Source, reason: str) -> Release:
    if src.fallback_url is None:
        raise RuntimeError("estado interno inválido: src.fallback_url é None")
    base = src.fallback_url.rsplit("/", 1)[0]
    return Release(
        tool_id=tool.id,
        version=src.fallback_version,
        url=src.fallback_url,
        filename=src.fallback_url.rsplit("/", 1)[1],
        format=src.format,
        checksum_url=f"{base}/{src.checksums_asset}" if src.checksums_asset else None,
        note=f"Usando a URL fixa da última versão ({reason}).",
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
        raise SourceError(f"Metadados npm incompletos para {src.location}") from exc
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


# ---------------------------------------------------------------------------
# Página com lista de arquivos
# ---------------------------------------------------------------------------


def _html_index(tool: ToolSpec, src: Source) -> Release:
    page = fetch_text(src.location)
    pattern = re.compile(src.asset)
    found: dict[str, str] = {}
    for match in pattern.finditer(page):
        found[match.group(0)] = match.groupdict().get("version") or match.group(0)
    if not found:
        raise SourceError(f"Nenhum arquivo para esta máquina em {src.location}")
    filename = max(found, key=lambda n: _version_tuple(found[n]))
    return Release(
        tool_id=tool.id,
        version=found[filename],
        url=urllib.parse.urljoin(src.location, filename),
        filename=filename,
        format=src.format,
        note="A fonte não publica checksum; o arquivo é conferido só pelo HTTPS.",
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
        note="versão testada (pin do manifesto)",
    )


def latest_release(tool: ToolSpec) -> Release:
    """
    Versão mais nova da ferramenta e o arquivo a baixar.

    Raises:
        SourceError: ferramenta sem fonte, ou fonte fora do ar.
    """
    src = tool.source
    if src is None:
        raise SourceError(f"{tool.label} não tem download automático. Instale pelo sistema.")
    if src.kind == "github":
        return _github(tool, src)
    if src.kind == "npm":
        return _npm(tool, src)
    if src.kind == "html_index":
        return _html_index(tool, src)
    raise SourceError(f"Tipo de fonte desconhecido: {src.kind}")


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
