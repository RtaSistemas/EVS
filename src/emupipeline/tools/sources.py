"""
Find the newest version of a tool and the file to download.

Sources:
  github     — API of releases (https://api.github.com). Searches the last 10 releases for the first
               one with a file that matches the pattern. If the API fails (limit of 60 requests each
               hour without a token, network), uses the fixed URL of the manifest when there is one.
               With GITHUB_TOKEN in the environment, the limit is higher.
  npm        — npm registry: version, URL of the .tgz, and SHA-512 hash (field integrity).

Only HTTPS, also in redirects (a redirect to http/ftp is refused), and the GitHub token does not go
to a different address. The addresses come from the manifest, never from the user.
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
    """The version or the file of a tool could not be found."""


@dataclass(frozen=True, slots=True)
class Release:
    """A file ready to download."""

    tool_id: str
    version: str
    url: str
    filename: str
    format: str  # tar | zip | appimage | npm
    size: int | None = None
    checksum: tuple[str, str] | None = None  # (algorithm, hex) — sha256 or sha512
    checksum_url: str | None = None  # checksum file to download (example: checksums.sha256)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Representation for JSON."""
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
    return urllib.request.Request(url, headers=headers)  # noqa: S310 — only https (validated before the download)


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to HTTPS; to a different host, without the Authorization."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        """The request for `newurl`, or SourceError if it is not HTTPS."""
        if not newurl.startswith("https://"):
            raise SourceError(f"Only HTTPS is accepted: {req.full_url} redirected to {newurl}")
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        old_host = urllib.parse.urlparse(req.full_url).hostname
        if new is not None and urllib.parse.urlparse(newurl).hostname != old_host:
            new.remove_header("Authorization")
        return new


def _urlopen(req: urllib.request.Request) -> Any:
    """Open `req` (the only network point of this module), with the safe redirect."""
    opener = urllib.request.build_opener(_HttpsOnlyRedirect())
    return opener.open(req, timeout=TIMEOUT)


def fetch_text(url: str) -> str:
    """Download a small text (JSON, HTML page, list of checksums)."""
    try:
        with _urlopen(_request(url)) as resp:
            data: bytes = resp.read(8 * 1024 * 1024)
            return data.decode("utf-8", errors="replace")
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
        raise SourceError(f"Cannot get {url}: {exc}") from exc


CHUNK = 256 * 1024
_PROGRESS_EVERY = 0.25  # seconds between progress messages


def download_file(
    url: str,
    dest: Path,
    *,
    size_hint: int | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    """
    Download `url` to `dest` (only HTTPS), through a `.part` file that becomes `dest` at the end.

    The only place that downloads a large file (tools and DATs: D14). In any failure the `.part` is
    deleted and `dest` does not exist. `on_progress(done, total)` is called each ~0.25 s, and at the
    end with the total equal to what was done.

    Raises:
        SourceError: a URL that is not HTTPS (also in a redirect), a network failure, or a body
            smaller than the declared Content-Length.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    done = 0
    try:
        with _urlopen(_request(url)) as resp:
            announced = int(resp.headers.get("Content-Length") or 0)
            total = announced or size_hint or 0
            # A server that sends more than it declared (or never stops) does not fill the disk: a
            # margin of 10% on the declared/estimated size, and 1 MiB.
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
    except BaseException:  # Ctrl-C, cancel: nothing stays half done
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(dest)
    if on_progress is not None:
        on_progress(done, done)
    return dest


def fetch_json(url: str) -> Any:
    """Download and read a JSON."""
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
    (release, file) of the first file that matches `pattern` in the last 10 releases.

    Ignore drafts and pre-releases. None if nothing matches. The only place that reads the API of
    releases of GitHub (tools and DATs).

    Raises:
        SourceError: the API did not answer, or the answer is not a list of releases.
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
    """The file of the tested version (manifest), or None if the tool has no pin."""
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
    Newest version of the tool and the file to download.

    Raises:
        SourceError: a tool without a source, or a source that does not answer.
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
    """SHA-256 of `filename` in a list with the format `<hex>  <name>` (sha256sum)."""
    for line in text.splitlines():
        parts = line.strip().split()
        if (
            len(parts) >= 2
            and parts[-1].lstrip("*") == filename
            and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0])
        ):
            return parts[0].lower()
    return None
