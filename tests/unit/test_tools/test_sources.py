"""Testes para emupipeline.tools.sources (rede simulada)."""

from __future__ import annotations

import base64
import hashlib
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from emupipeline.tools import sources as src_mod
from emupipeline.tools.manifest import get_tool
from emupipeline.tools.sources import SourceError, checksum_from_list, latest_release

if TYPE_CHECKING:
    from pathlib import Path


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
            _gh_release(
                "20990101-000000", ["upscayl-bin-20990101-000000-linux.zip"], prerelease=True
            ),
            _gh_release("20240601-103425", ["upscayl-bin-20240601-103425-linux.zip"]),
        ]
        with patch.object(src_mod, "fetch_json", return_value=releases):
            r = latest_release(get_tool("upscayl"))
        assert r.version == "20240601-103425" and r.format == "zip"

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


class _Body:
    """Resposta HTTP simulada para urlopen (`with`, headers, read em pedaços)."""

    def __init__(self, data: bytes, length: bool = True) -> None:
        import io

        self._io = io.BytesIO(data)
        self.headers = {"Content-Length": str(len(data))} if length else {}

    def __enter__(self) -> _Body:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self, n: int = -1) -> bytes:
        return self._io.read(n)


class TestDownloadFile:
    """Um só lugar para baixar um arquivo (ferramentas e DATs): D14."""

    def test_writes_the_file_atomically(self, tmp_path: Path) -> None:
        dest = tmp_path / "sub" / "a.bin"
        with patch.object(src_mod.urllib.request, "urlopen", return_value=_Body(b"x" * 1000)):
            assert src_mod.download_file("https://exemplo/a.bin", dest) == dest
        assert dest.read_bytes() == b"x" * 1000
        assert not dest.with_name("a.bin.part").exists()

    def test_progress_ends_with_the_whole_size(self, tmp_path: Path) -> None:
        seen: list[tuple[int, int]] = []
        with patch.object(src_mod.urllib.request, "urlopen", return_value=_Body(b"y" * 600_000)):
            src_mod.download_file(
                "https://exemplo/a", tmp_path / "a", on_progress=lambda d, t: seen.append((d, t))
            )
        assert seen[-1] == (600_000, 600_000)

    def test_size_hint_when_the_server_gives_no_length(self, tmp_path: Path) -> None:
        seen: list[tuple[int, int]] = []
        body = _Body(b"z" * 10, length=False)
        with patch.object(src_mod.urllib.request, "urlopen", return_value=body):
            src_mod.download_file(
                "https://exemplo/a",
                tmp_path / "a",
                size_hint=99,
                on_progress=lambda d, t: seen.append((d, t)),
            )
        assert seen[0] == (10, 99) or seen[-1] == (10, 10)

    def test_failure_leaves_nothing_and_says_why(self, tmp_path: Path) -> None:
        dest = tmp_path / "a.bin"
        with (
            patch.object(src_mod.urllib.request, "urlopen", side_effect=OSError("rede caiu")),
            pytest.raises(
                SourceError, match="Falha no download de https://exemplo/a.bin: rede caiu"
            ),
        ):
            src_mod.download_file("https://exemplo/a.bin", dest)
        assert not dest.exists() and not dest.with_name("a.bin.part").exists()

    def test_a_cut_connection_removes_the_partial_file(self, tmp_path: Path) -> None:
        class Cut(_Body):
            def read(self, n: int = -1) -> bytes:
                if self._io.tell() > 0:
                    raise OSError("conexão cortada")
                return super().read(10)

        dest = tmp_path / "a.bin"
        with (
            patch.object(src_mod.urllib.request, "urlopen", return_value=Cut(b"q" * 100)),
            pytest.raises(SourceError, match="conexão cortada"),
        ):
            src_mod.download_file("https://exemplo/a.bin", dest)
        assert list(tmp_path.iterdir()) == []

    def test_a_server_that_sends_more_than_it_said_is_cut(self, tmp_path: Path) -> None:
        """Content-Length diz 1 MB e o servidor manda sem parar: o disco não enche."""

        class Endless(_Body):
            def read(self, n: int = -1) -> bytes:
                return b"e" * n

        body = Endless(b"")
        body.headers = {"Content-Length": str(1024 * 1024)}
        dest = tmp_path / "a.bin"
        with (
            patch.object(src_mod.urllib.request, "urlopen", return_value=body),
            pytest.raises(SourceError, match="maior que o anunciado"),
        ):
            src_mod.download_file("https://exemplo/a.bin", dest)
        assert list(tmp_path.iterdir()) == []

    def test_a_little_over_the_hint_is_fine(self, tmp_path: Path) -> None:
        """size_hint é estimativa (versão nova pode ser um pouco maior)."""
        body = _Body(b"z" * 1000, length=False)
        with patch.object(src_mod.urllib.request, "urlopen", return_value=body):
            src_mod.download_file("https://exemplo/a", tmp_path / "a", size_hint=900)
        assert (tmp_path / "a").stat().st_size == 1000

    def test_only_https(self, tmp_path: Path) -> None:
        with pytest.raises(SourceError, match="Só HTTPS"):
            src_mod.download_file("http://exemplo/a", tmp_path / "a")


class TestLatestAsset:
    """Achar o arquivo de uma release do GitHub: ferramentas e DATs usam o mesmo código."""

    def _patch(self, releases: Any) -> Any:
        return patch.object(src_mod, "fetch_json", return_value=releases)

    def test_first_matching_asset_of_the_newest_release(self) -> None:
        import re

        newest = _gh_release("v2", ["x.txt", "mame0271lx.zip"])
        older = _gh_release("v1", ["mame0270lx.zip"])
        with self._patch([newest, older]):
            release, asset = src_mod.latest_asset("mamedev/mame", re.compile(r"^mame\d+lx\.zip$"))
        assert release["tag_name"] == "v2" and asset["name"] == "mame0271lx.zip"

    def test_asks_the_releases_api_of_that_repository(self) -> None:
        import re

        with patch.object(src_mod, "fetch_json", return_value=[]) as fetch:
            src_mod.latest_asset("dono/repo", re.compile("x"))
        fetch.assert_called_once_with("https://api.github.com/repos/dono/repo/releases?per_page=10")

    def test_drafts_and_prereleases_are_skipped(self) -> None:
        import re

        releases = [
            _gh_release("rc", ["a.zip"], prerelease=True),
            _gh_release("d", ["a.zip"], draft=True),
            _gh_release("ok", ["a.zip"]),
        ]
        with self._patch(releases):
            release, _ = src_mod.latest_asset("o/r", re.compile(r"a\.zip"))
        assert release["tag_name"] == "ok"

    def test_nothing_matches(self) -> None:
        import re

        with self._patch([_gh_release("v1", ["b.zip"])]):
            assert src_mod.latest_asset("o/r", re.compile(r"a\.zip")) is None

    def test_unexpected_answer(self) -> None:
        import re

        with self._patch({"message": "limite"}), pytest.raises(SourceError, match="o/r"):
            src_mod.latest_asset("o/r", re.compile("x"))
