"""Testes para emupipeline.tools.sources (rede simulada)."""

from __future__ import annotations

import base64
import hashlib
from typing import Any
from unittest.mock import patch

import pytest

from emupipeline.tools import sources as src_mod
from emupipeline.tools.manifest import get_tool
from emupipeline.tools.sources import SourceError, checksum_from_list, latest_release


def _gh_release(tag: str, assets: list[str], **extra: Any) -> dict[str, Any]:
    return {
        "tag_name": tag,
        "published_at": "2026-12-01T10:00:00Z",
        **extra,
        "assets": [
            {"name": n, "size": 10, "browser_download_url": f"https://gh/{n}"} for n in assets
        ],
    }


class TestGithub:
    def test_picks_release_branch_asset_and_checksums(self) -> None:
        rel = _gh_release(
            "latest",
            [
                "ffmpeg-master-latest-linux64-gpl.tar.xz",
                "ffmpeg-n8.1-latest-linux64-gpl-8.1.tar.xz",
                "checksums.sha256",
            ],
        )
        with (
            patch.object(src_mod, "fetch_json", return_value=[rel]),
            patch("emupipeline.tools.manifest.machine_arch", return_value="x86_64"),
        ):
            r = latest_release(get_tool("ffmpeg"))
        assert r.version == "8.1"
        assert r.url == "https://gh/ffmpeg-n8.1-latest-linux64-gpl-8.1.tar.xz"
        assert r.checksum_url == "https://gh/checksums.sha256"

    def test_skips_prereleases_and_uses_tag(self) -> None:
        releases = [
            _gh_release("v3.0.0", ["realesrgan-ncnn-vulkan-20990101-ubuntu.zip"], prerelease=True),
            _gh_release("v0.2.5.0", ["realesrgan-ncnn-vulkan-20220424-ubuntu.zip"]),
        ]
        with patch.object(src_mod, "fetch_json", return_value=releases):
            r = latest_release(get_tool("realesrgan"))
        assert r.version == "20220424" and r.format == "zip"

    def test_tag_version_and_latest_tag_date(self) -> None:
        with patch.object(
            src_mod,
            "fetch_json",
            return_value=[_gh_release("v5.7.0", ["igir-5.7.0-Linux-x64.tar.gz"])],
        ):
            assert latest_release(get_tool("igir")).version == "5.7.0"

    def test_api_failure_uses_fallback_url(self) -> None:
        with patch.object(src_mod, "fetch_json", side_effect=SourceError("403")):
            r = latest_release(get_tool("ffmpeg"))
        assert r.version == "master" and "ffmpeg-master-latest" in r.url
        assert r.checksum_url and r.checksum_url.endswith("/checksums.sha256")
        assert "403" in r.note

    def test_api_failure_without_fallback(self) -> None:
        with (
            patch.object(src_mod, "fetch_json", side_effect=SourceError("403")),
            pytest.raises(SourceError, match="403"),
        ):
            latest_release(get_tool("7zip"))

    def test_no_matching_asset(self) -> None:
        with (
            patch.object(src_mod, "fetch_json", return_value=[_gh_release("v1", ["x.exe"])]),
            pytest.raises(SourceError, match="Nenhum arquivo"),
        ):
            latest_release(get_tool("7zip"))

    def test_unexpected_api_shape(self) -> None:
        with (
            patch.object(src_mod, "fetch_json", return_value={"message": "x"}),
            pytest.raises(SourceError),
        ):
            latest_release(get_tool("7zip"))


class TestNpmAndHtml:
    def test_npm_integrity(self) -> None:
        digest = hashlib.sha512(b"x").digest()
        meta = {
            "version": "0.289.0",
            "dist": {
                "tarball": "https://registry.npmjs.org/@emmercm/chdman-linux-x64/-/c-0.289.0.tgz",
                "integrity": "sha512-" + base64.b64encode(digest).decode(),
            },
        }
        with patch.object(src_mod, "fetch_json", return_value=meta) as fj:
            r = latest_release(get_tool("chdman"))
        assert "%2F" in fj.call_args[0][0] or "%2f" in fj.call_args[0][0]
        assert r.version == "0.289.0" and r.checksum == ("sha512", digest.hex())

    def test_npm_incomplete(self) -> None:
        with (
            patch.object(src_mod, "fetch_json", return_value={"version": "1"}),
            pytest.raises(SourceError, match="incompletos"),
        ):
            latest_release(get_tool("maxcso"))

    def test_html_index_picks_highest_version(self) -> None:
        page = (
            '<a href="ImageMagick-7.1.2-9-x86_64.AppImage">a</a>'
            '<a href="ImageMagick-7.1.2-35-x86_64.AppImage">b</a>'
            '<a href="ImageMagick-7.1.2-35-aarch64.AppImage">c</a>'
        )
        with (
            patch.object(src_mod, "fetch_text", return_value=page),
            patch("emupipeline.tools.manifest.machine_arch", return_value="x86_64"),
        ):
            r = latest_release(get_tool("imagemagick"))
        assert r.version == "7.1.2-35"
        assert (
            r.url == "https://imagemagick.org/download/linux/ImageMagick-7.1.2-35-x86_64.AppImage"
        )

    def test_html_index_empty(self) -> None:
        with (
            patch.object(src_mod, "fetch_text", return_value="<html></html>"),
            pytest.raises(SourceError),
        ):
            latest_release(get_tool("imagemagick"))

    def test_tool_without_source(self) -> None:
        with pytest.raises(SourceError, match="sistema"):
            latest_release(get_tool("wine"))


class TestHelpers:
    def test_checksum_from_list(self) -> None:
        text = f"{'A' * 64}  a.tar.xz\n{'b' * 64} *b.zip\nlixo\n"
        assert checksum_from_list(text, "a.tar.xz") == "a" * 64
        assert checksum_from_list(text, "b.zip") == "b" * 64
        assert checksum_from_list(text, "c") is None

    def test_only_https(self) -> None:
        with pytest.raises(SourceError, match="HTTPS"):
            src_mod.fetch_text("http://example.org")

    def test_fetch_errors_become_source_errors(self) -> None:
        with (
            patch.object(src_mod.urllib.request, "urlopen", side_effect=OSError("x")),
            pytest.raises(SourceError, match="Falha ao acessar"),
        ):
            src_mod.fetch_text("https://example.org")
        with (
            patch.object(src_mod, "fetch_text", return_value="{nope"),
            pytest.raises(SourceError, match="inválida"),
        ):
            src_mod.fetch_json("https://example.org")

    def test_github_token_header(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "t0k")
        req = src_mod._request("https://api.github.com/repos/x/y/releases")
        assert req.get_header("Authorization") == "Bearer t0k"
        assert src_mod._request("https://example.org").get_header("Authorization") is None

    def test_release_to_dict(self) -> None:
        r = src_mod.Release("x", "1", "https://e/a", "a", "tar", checksum=("sha256", "ab"))
        assert r.to_dict()["checksum"] == "sha256:ab"
