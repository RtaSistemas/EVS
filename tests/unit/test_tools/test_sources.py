"""Tests for emupipeline.tools.sources (simulated network)."""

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
            pytest.raises(SourceError, match="There is no file"),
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
            pytest.raises(SourceError, match="not complete"),
        ):
            latest_release(get_tool("maxcso"))

    def test_tool_without_source(self) -> None:
        with pytest.raises(SourceError, match="system"):
            latest_release(get_tool("wine"))


class TestHelpers:
    def test_checksum_from_list(self) -> None:
        text = f"{'A' * 64}  a.tar.xz\n{'b' * 64} *b.zip\njunk\n"
        assert checksum_from_list(text, "a.tar.xz") == "a" * 64
        assert checksum_from_list(text, "b.zip") == "b" * 64
        assert checksum_from_list(text, "c") is None

    def test_only_https(self) -> None:
        with pytest.raises(SourceError, match="HTTPS"):
            src_mod.fetch_text("http://example.org")

    def test_fetch_errors_become_source_errors(self) -> None:
        with (
            patch.object(src_mod, "_urlopen", side_effect=OSError("x")),
            pytest.raises(SourceError, match="Cannot get"),
        ):
            src_mod.fetch_text("https://example.org")
        with (
            patch.object(src_mod, "fetch_text", return_value="{nope"),
            pytest.raises(SourceError, match="is not valid"),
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
    """Simulated HTTP answer for urlopen (`with`, headers, read in pieces)."""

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
    """One place only to download a file (tools and DATs): D14."""

    def test_writes_the_file_atomically(self, tmp_path: Path) -> None:
        dest = tmp_path / "sub" / "a.bin"
        with patch.object(src_mod, "_urlopen", return_value=_Body(b"x" * 1000)):
            assert src_mod.download_file("https://example/a.bin", dest) == dest
        assert dest.read_bytes() == b"x" * 1000
        assert not dest.with_name("a.bin.part").exists()

    def test_progress_ends_with_the_whole_size(self, tmp_path: Path) -> None:
        seen: list[tuple[int, int]] = []
        with patch.object(src_mod, "_urlopen", return_value=_Body(b"y" * 600_000)):
            src_mod.download_file(
                "https://example/a", tmp_path / "a", on_progress=lambda d, t: seen.append((d, t))
            )
        assert seen[-1] == (600_000, 600_000)

    def test_size_hint_when_the_server_gives_no_length(self, tmp_path: Path) -> None:
        seen: list[tuple[int, int]] = []
        body = _Body(b"z" * 10, length=False)
        with patch.object(src_mod, "_urlopen", return_value=body):
            src_mod.download_file(
                "https://example/a",
                tmp_path / "a",
                size_hint=99,
                on_progress=lambda d, t: seen.append((d, t)),
            )
        assert seen[0] == (10, 99) or seen[-1] == (10, 10)

    def test_failure_leaves_nothing_and_says_why(self, tmp_path: Path) -> None:
        dest = tmp_path / "a.bin"
        with (
            patch.object(src_mod, "_urlopen", side_effect=OSError("network down")),
            pytest.raises(
                SourceError, match="The download of https://example/a.bin failed: network down"
            ),
        ):
            src_mod.download_file("https://example/a.bin", dest)
        assert not dest.exists() and not dest.with_name("a.bin.part").exists()

    def test_a_cut_connection_removes_the_partial_file(self, tmp_path: Path) -> None:
        class Cut(_Body):
            def read(self, n: int = -1) -> bytes:
                if self._io.tell() > 0:
                    raise OSError("connection cut")
                return super().read(10)

        dest = tmp_path / "a.bin"
        with (
            patch.object(src_mod, "_urlopen", return_value=Cut(b"q" * 100)),
            pytest.raises(SourceError, match="connection cut"),
        ):
            src_mod.download_file("https://example/a.bin", dest)
        assert list(tmp_path.iterdir()) == []

    def test_a_server_that_sends_more_than_it_said_is_cut(self, tmp_path: Path) -> None:
        """Content-Length tells 1 MB and the server sends without end: the disk does not become
        full."""

        class Endless(_Body):
            def read(self, n: int = -1) -> bytes:
                return b"e" * n

        body = Endless(b"")
        body.headers = {"Content-Length": str(1024 * 1024)}
        dest = tmp_path / "a.bin"
        with (
            patch.object(src_mod, "_urlopen", return_value=body),
            pytest.raises(SourceError, match="larger than its announced size"),
        ):
            src_mod.download_file("https://example/a.bin", dest)
        assert list(tmp_path.iterdir()) == []

    def test_a_little_over_the_hint_is_fine(self, tmp_path: Path) -> None:
        """size_hint is an estimate (a new version can be a little larger)."""
        body = _Body(b"z" * 1000, length=False)
        with patch.object(src_mod, "_urlopen", return_value=body):
            src_mod.download_file("https://example/a", tmp_path / "a", size_hint=900)
        assert (tmp_path / "a").stat().st_size == 1000

    def test_only_https(self, tmp_path: Path) -> None:
        with pytest.raises(SourceError, match="Only HTTPS"):
            src_mod.download_file("http://example/a", tmp_path / "a")


class TestLatestAsset:
    """Find the file of a GitHub release: tools and DATs use the same code."""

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
            src_mod.latest_asset("owner/repo", re.compile("x"))
        fetch.assert_called_once_with(
            "https://api.github.com/repos/owner/repo/releases?per_page=10"
        )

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

        with self._patch({"message": "limit"}), pytest.raises(SourceError, match="o/r"):
            src_mod.latest_asset("o/r", re.compile("x"))


_REAL_URLOPEN = src_mod.urllib.request.urlopen  # before the network guard of the conftest
_REAL_OPENER_OPEN = src_mod.urllib.request.OpenerDirector.open


class _FakeNet:
    """Simulated network in urllib: the routes answer, the rest of urllib is real.

    Each route is (code, headers, body). `seen` keeps (url, Authorization) of each request that got
    to the "network".
    """

    def __init__(self, routes: dict[str, tuple[int, dict[str, str], bytes]]) -> None:
        import io
        import urllib.request
        import urllib.response
        from email.message import Message

        self.seen: list[tuple[str, str | None]] = []
        net = self

        def answer(req: urllib.request.Request) -> Any:
            net.seen.append((req.full_url, req.get_header("Authorization")))
            code, headers, body = routes[req.full_url]
            msg = Message()
            for k, v in headers.items():
                msg[k] = v
            resp = urllib.response.addinfourl(io.BytesIO(body), msg, req.full_url, code)
            resp.msg = "Found" if code != 200 else "OK"  # type: ignore[attr-defined]  # — urllib reads .msg
            return resp

        class FakeHTTPS(urllib.request.HTTPSHandler):
            def https_open(self, req: urllib.request.Request) -> Any:
                return answer(req)

        class FakeHTTP(urllib.request.HTTPHandler):
            def http_open(self, req: urllib.request.Request) -> Any:
                return answer(req)

        class FakeFTP(urllib.request.FTPHandler):
            def ftp_open(self, req: urllib.request.Request) -> Any:
                return answer(req)

        self.handlers = (FakeHTTPS(), FakeHTTP(), FakeFTP())

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import urllib.request

        real_build = urllib.request.build_opener
        monkeypatch.setattr(urllib.request, "urlopen", _REAL_URLOPEN)
        monkeypatch.setattr(urllib.request.OpenerDirector, "open", _REAL_OPENER_OPEN)
        monkeypatch.setattr(urllib.request, "_opener", None)
        monkeypatch.setattr(
            urllib.request, "build_opener", lambda *h: real_build(*h, *self.handlers)
        )


class TestRedirects:
    """A redirect only to HTTPS; the token does not go to a different address (D14)."""

    API = "https://api.github.com/repos/x/y/releases"

    def test_a_redirect_to_http_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        net = _FakeNet({self.API: (302, {"Location": "http://evil.example/x"}, b"")})
        net.install(monkeypatch)
        with pytest.raises(SourceError, match="HTTPS"):
            src_mod.fetch_text(self.API)
        assert [url for url, _ in net.seen] == [self.API]  # the http was never requested

    def test_a_download_redirected_to_ftp_leaves_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        url = "https://github.com/a/b/releases/download/1/x.tgz"
        net = _FakeNet({url: (301, {"Location": "ftp://mirror.example/x.tgz"}, b"")})
        net.install(monkeypatch)
        with pytest.raises(SourceError, match="HTTPS"):
            src_mod.download_file(url, tmp_path / "x.tgz")
        assert list(tmp_path.iterdir()) == []
        assert [u for u, _ in net.seen] == [url]  # the ftp was never requested

    def test_the_token_is_not_sent_to_another_host(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "t0k")
        other = "https://objects.example/blob"
        net = _FakeNet(
            {
                self.API: (302, {"Location": other}, b""),
                other: (200, {"Content-Length": "2"}, b"ok"),
            }
        )
        net.install(monkeypatch)
        assert src_mod.fetch_text(self.API) == "ok"
        assert net.seen == [(self.API, "Bearer t0k"), (other, None)]

    def test_the_token_stays_on_the_same_host(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "t0k")
        same = "https://api.github.com/repositories/1/releases"
        net = _FakeNet(
            {
                self.API: (302, {"Location": same}, b""),
                same: (200, {}, b"[]"),
            }
        )
        net.install(monkeypatch)
        assert src_mod.fetch_text(self.API) == "[]"
        assert net.seen == [(self.API, "Bearer t0k"), (same, "Bearer t0k")]


class TestIncompleteDownloads:
    """Body smaller than announced, connection cut in the middle, Ctrl-C: nothing stays half done."""

    def test_a_short_body_with_a_known_length_is_an_error(self, tmp_path: Path) -> None:
        body = _Body(b"x" * 500)
        body.headers = {"Content-Length": "1000"}
        dest = tmp_path / "a.bin"
        with (
            patch.object(src_mod, "_urlopen", return_value=body),
            pytest.raises(SourceError, match="not complete: 500 of 1000 bytes"),
        ):
            src_mod.download_file("https://example/a.bin", dest)
        assert list(tmp_path.iterdir()) == []

    def test_a_short_body_against_the_hint_alone_is_fine(self, tmp_path: Path) -> None:
        """size_hint is an estimate: only the Content-Length of the server is enforced."""
        body = _Body(b"x" * 500, length=False)
        with patch.object(src_mod, "_urlopen", return_value=body):
            src_mod.download_file("https://example/a", tmp_path / "a", size_hint=1000)
        assert (tmp_path / "a").stat().st_size == 500

    def test_a_cut_chunked_response_is_a_source_error(self, tmp_path: Path) -> None:
        import http.client

        class Cut(_Body):
            def read(self, n: int = -1) -> bytes:
                if self._io.tell() > 0:
                    raise http.client.IncompleteRead(b"q")
                return super().read(10)

        dest = tmp_path / "a.bin"
        with (
            patch.object(src_mod, "_urlopen", return_value=Cut(b"q" * 100, False)),
            pytest.raises(SourceError, match="The download of"),
        ):
            src_mod.download_file("https://example/a.bin", dest)
        assert list(tmp_path.iterdir()) == []

    def test_ctrl_c_removes_the_partial_file(self, tmp_path: Path) -> None:
        class Interrupted(_Body):
            def read(self, n: int = -1) -> bytes:
                if self._io.tell() > 0:
                    raise KeyboardInterrupt
                return super().read(10)

        dest = tmp_path / "a.bin"
        with (
            patch.object(src_mod, "_urlopen", return_value=Interrupted(b"q" * 100)),
            pytest.raises(KeyboardInterrupt),
        ):
            src_mod.download_file("https://example/a.bin", dest)
        assert list(tmp_path.iterdir()) == []
