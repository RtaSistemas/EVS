"""dats/: get DATs from the internet, check them, and keep versions (EVS-WO-008)."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from emupipeline.core import space
from emupipeline.dats import manifest, store

FBNEO = manifest.get_source("fbneo")
MAME = manifest.get_source("mame")
NAME = "FinalBurn Neo (ClrMame Pro XML, Arcade only).dat"


def _dat(version: str = "1.0", games: int = 2) -> bytes:
    rows = "".join(
        f'<game name="g{n}"><description>G{n}</description><rom name="a{n}.bin" size="{n}" crc="0000000{n}"/></game>'
        for n in range(1, games + 1)
    )
    return (
        f'<?xml version="1.0"?><datafile><header><name>FinalBurn Neo - Arcade</name>'
        f"<version>{version}</version></header>{rows}</datafile>"
    ).encode()


def _listxml() -> bytes:
    return b'<?xml version="1.0"?><mame build="0.271"><machine name="sf2"><rom name="a" size="1" crc="00000001"/></machine></mame>'


def _zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buf.getvalue()


class Net:
    """The simulated network: what each URL returns, and which URLs were requested."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.files: dict[str, bytes] = {}
        self.asked: list[str] = []
        self.api: dict[str, Any] = {}
        self.assets: Any = None  # what latest_asset returns
        self.fail: str | None = None
        monkeypatch.setattr(store, "download_file", self._download)
        monkeypatch.setattr(store, "fetch_json", self._json)
        monkeypatch.setattr(store, "latest_asset", lambda loc, pat: self.assets)

    def _download(self, url: str, dest: Path, **_: Any) -> Path:
        self.asked.append(url)
        if self.fail:
            raise store.SourceError(self.fail)
        dest.write_bytes(self.files[url])
        return dest

    def _json(self, url: str) -> Any:
        self.asked.append(url)
        if self.fail:
            raise store.SourceError(self.fail)
        return self.api[url]


@pytest.fixture
def net(monkeypatch: pytest.MonkeyPatch) -> Net:
    return Net(monkeypatch)


@pytest.fixture
def dats(tmp_path: Path) -> store.DatStore:
    return store.DatStore(tmp_path / "dats")


def _url(name: str = NAME) -> str:
    from urllib.parse import quote

    return f"https://raw.githubusercontent.com/finalburnneo/FBNeo/master/dats/{quote(name)}"


class TestManifest:
    def test_the_three_sources(self) -> None:
        assert [s.id for s in manifest.SOURCES] == ["fbneo", "libretro", "mame"]
        assert FBNEO.default_names == (NAME,)
        assert manifest.get_source("libretro").default_names == ()
        assert (FBNEO.kind, MAME.kind) == ("repo-files", "release-asset")

    def test_unknown_source(self) -> None:
        with pytest.raises(KeyError, match="nothing"):
            manifest.get_source("nothing")

    def test_every_location_is_a_github_repository(self) -> None:
        import re

        for source in manifest.SOURCES:
            assert re.fullmatch(r"[\w.-]+/[\w.-]+", source.location)


class TestNames:
    @pytest.mark.parametrize(
        "name",
        [
            "",
            "..",
            "a/b.dat",
            "a\\b.dat",
            "no-extension",
            ".hidden.dat",
            "x" * 300 + ".dat",
            "a;b.dat",
            "../x.dat",
        ],
    )
    def test_refused_without_touching_the_network(
        self, dats: store.DatStore, net: Net, name: str
    ) -> None:
        with pytest.raises(store.DatError, match="name is not valid"):
            dats.fetch(FBNEO, name)
        assert net.asked == []

    def test_usual_names_are_accepted(self, dats: store.DatStore, net: Net) -> None:
        for name in (NAME, "Sony - PlayStation.dat", "Nintendo - Game Boy (Private).dat", "x.XML"):
            net.files[_url(name)] = _dat()
            dats.fetch(FBNEO, name)


class TestFetchRepoFile:
    def test_new_file(self, dats: store.DatStore, net: Net, tmp_path: Path) -> None:
        net.files[_url()] = _dat("7.1")
        result = dats.fetch(FBNEO)  # without a name: the default of the source
        current = tmp_path / "dats" / "fbneo" / NAME
        assert (result.status, result.path) == ("new", current)
        assert current.read_bytes() == _dat("7.1")
        assert net.asked == [_url()]
        entry = result.entry
        import hashlib

        assert entry["sha256"] == hashlib.sha256(_dat("7.1")).hexdigest()
        assert (entry["source"], entry["name"], entry["url"]) == ("fbneo", NAME, _url())
        assert (entry["size"], entry["games"]) == (len(_dat("7.1")), 2)
        assert (entry["dat_name"], entry["dat_version"]) == ("FinalBurn Neo - Arcade", "7.1")
        assert entry["path"] == f"fbneo/{NAME}"
        assert entry["fetched_at"].endswith("Z") and entry["checked_at"] == entry["fetched_at"]

    def test_the_lock_file_is_written(self, dats: store.DatStore, net: Net, tmp_path: Path) -> None:
        net.files[_url()] = _dat()
        dats.fetch(FBNEO)
        lock = json.loads((tmp_path / "dats" / "dats.lock.json").read_text(encoding="utf-8"))
        assert lock["schema_version"] == 1
        assert list(lock["entries"]) == [f"fbneo/{NAME}"]

    def test_unchanged_touches_nothing_but_the_check_time(
        self, dats: store.DatStore, net: Net, tmp_path: Path
    ) -> None:
        net.files[_url()] = _dat()
        first = dats.fetch(FBNEO)
        second = dats.fetch(FBNEO)
        assert second.status == "unchanged" and second.path == first.path
        assert second.entry["fetched_at"] == first.entry["fetched_at"]
        assert second.entry["checked_at"] >= first.entry["checked_at"]
        assert not (tmp_path / "dats" / "fbneo" / "versions").exists()

    def test_a_new_version_keeps_the_old_one(
        self, dats: store.DatStore, net: Net, tmp_path: Path
    ) -> None:
        import hashlib

        net.files[_url()] = _dat("1.0")
        first = dats.fetch(FBNEO)
        net.files[_url()] = _dat("2.0", games=3)
        second = dats.fetch(FBNEO)
        assert second.status == "updated"
        current = tmp_path / "dats" / "fbneo" / NAME
        assert current.read_bytes() == _dat("2.0", games=3)
        old_sha = hashlib.sha256(_dat("1.0")).hexdigest()
        stamp = first.entry["fetched_at"].replace(":", "").replace("-", "")
        kept = (
            tmp_path
            / "dats"
            / "fbneo"
            / "versions"
            / Path(NAME).stem
            / f"{stamp}-{old_sha[:8]}.dat"
        )
        assert kept.read_bytes() == _dat("1.0")
        assert second.entry["games"] == 3 and second.entry["dat_version"] == "2.0"
        assert second.entry["sha256"] != old_sha

    def test_fetching_again_repairs_a_damaged_file(
        self, dats: store.DatStore, net: Net, tmp_path: Path
    ) -> None:
        """`dats status` told "changed": a new download must bring the correct file."""
        net.files[_url()] = _dat()
        dats.fetch(FBNEO)
        current = tmp_path / "dats" / "fbneo" / NAME
        current.write_bytes(b"<datafile>cut")
        import os

        os.utime(
            current, (1_700_000_000, 1_700_000_000)
        )  # date of the file ≠ the one of the record
        first_stamp = dats.entries()[f"fbneo/{NAME}"]["fetched_at"]
        result = dats.fetch(FBNEO)
        assert result.status == "updated" and current.read_bytes() == _dat()
        kept = list((tmp_path / "dats" / "fbneo" / "versions").rglob("*.dat"))
        assert [k.read_bytes() for k in kept] == [b"<datafile>cut"]  # nothing is lost
        # With a record, the copy has the date of the download of that version.
        assert kept[0].name.startswith(first_stamp.replace(":", "").replace("-", ""))

    def test_without_the_lock_the_current_file_is_kept_aside(
        self, dats: store.DatStore, net: Net, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Lock deleted by hand: the DAT that was there goes to versions/ and is not lost.

        Without a record, the date in the name of the copy is the one of the file (in UTC, as the
        others).
        """
        import hashlib
        import os
        import time

        monkeypatch.setenv("TZ", "America/Sao_Paulo")
        time.tzset()
        net.files[_url()] = _dat("1.0")
        dats.fetch(FBNEO)
        (tmp_path / "dats" / "dats.lock.json").unlink()
        current = tmp_path / "dats" / "fbneo" / NAME
        os.utime(current, (1_700_000_000, 1_700_000_000))  # 2023-11-14 22:13:20 UTC
        net.files[_url()] = _dat("2.0")
        result = dats.fetch(FBNEO)
        assert result.status == "updated"
        sha8 = hashlib.sha256(_dat("1.0")).hexdigest()[:8]
        kept = tmp_path / "dats" / "fbneo" / "versions" / Path(NAME).stem
        assert [k.name for k in kept.iterdir()] == [f"20231114T221320Z-{sha8}.dat"]
        monkeypatch.delenv("TZ")
        time.tzset()

    def test_an_unreadable_lock_is_not_overwritten(
        self, dats: store.DatStore, net: Net, tmp_path: Path
    ) -> None:
        """Damaged lock: refuse to write (a new write would delete the record of the other DATs)."""
        net.files[_url()] = _dat()
        dats.fetch(FBNEO)
        lock = tmp_path / "dats" / "dats.lock.json"
        lock.write_text("{ this is not json", encoding="utf-8")
        with pytest.raises(store.DatError) as info:
            dats.fetch(FBNEO)
        assert str(info.value) == (
            f"cannot read {lock}; repair or delete the file before you download again."
        )
        assert lock.read_text(encoding="utf-8") == "{ this is not json"

    def test_two_updates_keep_both_old_versions(
        self, dats: store.DatStore, net: Net, tmp_path: Path
    ) -> None:
        for version in ("1", "2", "3"):
            net.files[_url()] = _dat(version)
            dats.fetch(FBNEO)
        kept = list((tmp_path / "dats" / "fbneo" / "versions" / Path(NAME).stem).iterdir())
        assert len(kept) == 2

    def test_a_deleted_current_file_is_fetched_again(
        self, dats: store.DatStore, net: Net, tmp_path: Path
    ) -> None:
        net.files[_url()] = _dat()
        dats.fetch(FBNEO)
        (tmp_path / "dats" / "fbneo" / NAME).unlink()
        assert dats.fetch(FBNEO).status == "new"
        assert (tmp_path / "dats" / "fbneo" / NAME).is_file()

    def test_progress_is_forwarded(
        self, dats: store.DatStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[Any] = []

        def fake(url: str, dest: Path, *, size_hint: Any = None, on_progress: Any = None) -> Path:
            dest.write_bytes(_dat())
            on_progress(5, 10)
            return dest

        monkeypatch.setattr(store, "download_file", fake)
        dats.fetch(FBNEO, on_progress=lambda *a: seen.append(a))
        assert seen == [(5, 10)]


class TestRefusals:
    def _nothing_changed(self, tmp_path: Path) -> None:
        root = tmp_path / "dats"
        assert not (root / "fbneo").exists() or list((root / "fbneo").iterdir()) == []
        assert not (root / "dats.lock.json").exists()
        assert [p.name for p in root.iterdir() if p.name.startswith(".download")] == []

    def test_html_instead_of_a_dat(self, dats: store.DatStore, net: Net, tmp_path: Path) -> None:
        net.files[_url()] = b"<html><body>Rate limit</body></html>"
        with pytest.raises(store.DatError, match=r"not a valid DAT"):
            dats.fetch(FBNEO)
        self._nothing_changed(tmp_path)

    def test_a_dat_without_games(self, dats: store.DatStore, net: Net, tmp_path: Path) -> None:
        net.files[_url()] = b"<datafile><header><name>x</name></header></datafile>"
        with pytest.raises(store.DatError, match="has no games"):
            dats.fetch(FBNEO)
        self._nothing_changed(tmp_path)

    def test_garbage_does_not_replace_a_good_file(
        self, dats: store.DatStore, net: Net, tmp_path: Path
    ) -> None:
        net.files[_url()] = _dat("1.0")
        dats.fetch(FBNEO)
        net.files[_url()] = b"this is not xml"
        with pytest.raises(store.DatError):
            dats.fetch(FBNEO)
        assert (tmp_path / "dats" / "fbneo" / NAME).read_bytes() == _dat("1.0")
        assert not (tmp_path / "dats" / "fbneo" / "versions").exists()

    def test_download_failure(self, dats: store.DatStore, net: Net, tmp_path: Path) -> None:
        net.fail = "The download of x failed: network down"
        with pytest.raises(store.DatError, match="network down"):
            dats.fetch(FBNEO)
        self._nothing_changed(tmp_path)

    def test_not_enough_space(
        self, dats: store.DatStore, net: Net, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        net.files[_url()] = _dat()
        monkeypatch.setattr(space, "free_bytes", lambda path: 0)
        with pytest.raises(space.NotEnoughSpace):
            dats.fetch(FBNEO)
        self._nothing_changed(tmp_path)


class TestFetchMame:
    URL = "https://github.com/mamedev/mame/releases/download/mame0271/mame0271lx.zip"

    def _asset(self) -> Any:
        return (
            {"tag_name": "mame0271", "published_at": "2026-11-26T00:00:00Z"},
            {"name": "mame0271lx.zip", "size": 100, "browser_download_url": self.URL},
        )

    def test_extracts_the_xml_and_records_the_version(
        self, dats: store.DatStore, net: Net, tmp_path: Path
    ) -> None:
        net.assets = self._asset()
        net.files[self.URL] = _zip({"mame0271.xml": _listxml(), "README.txt": b"x"})
        result = dats.fetch(MAME)
        assert result.status == "new" and result.path == tmp_path / "dats" / "mame" / "mame.xml"
        assert result.path.read_bytes() == _listxml()
        assert result.entry["url"] == self.URL
        assert (result.entry["name"], result.entry["version"]) == ("mame.xml", "0271")
        assert (result.entry["dat_name"], result.entry["dat_version"]) == ("MAME", "0.271")

    def test_no_asset_in_the_latest_releases(self, dats: store.DatStore, net: Net) -> None:
        net.assets = None
        with pytest.raises(store.DatError, match="dats check"):
            dats.fetch(MAME)

    def test_a_zip_without_a_dat(self, dats: store.DatStore, net: Net) -> None:
        net.assets = self._asset()
        net.files[self.URL] = _zip({"README.txt": b"x"})
        with pytest.raises(store.DatError, match="the zip has no .xml and no .dat"):
            dats.fetch(MAME)

    def test_a_broken_zip(self, dats: store.DatStore, net: Net) -> None:
        net.assets = self._asset()
        net.files[self.URL] = b"not a zip"
        with pytest.raises(store.DatError, match="the zip is not valid"):
            dats.fetch(MAME)

    def test_an_oversized_member_is_refused(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        net.assets = self._asset()
        net.files[self.URL] = _zip({"mame.xml": _listxml()})
        monkeypatch.setattr(store, "MAX_UNZIPPED", 10)
        with pytest.raises(store.DatError, match="too large"):
            dats.fetch(MAME)

    def test_a_github_api_failure(
        self, dats: store.DatStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(loc: str, pat: Any) -> Any:
            raise store.SourceError("API limit")

        monkeypatch.setattr(store, "latest_asset", boom)
        with pytest.raises(store.DatError, match="API limit"):
            dats.fetch(MAME)


class TestRemote:
    def test_list_names(self, dats: store.DatStore, net: Net) -> None:
        net.api["https://api.github.com/repos/finalburnneo/FBNeo/contents/dats?ref=master"] = [
            {"name": "b.dat", "type": "file"},
            {"name": "A.dat", "type": "file"},
            {"name": "leia.txt", "type": "file"},
            {"name": "sub", "type": "dir"},
            {"name": "c.XML", "type": "file"},
        ]
        assert store.list_remote(FBNEO) == ["A.dat", "b.dat", "c.XML"]

    def test_list_names_for_a_release_source(self, dats: store.DatStore, net: Net) -> None:
        net.assets = TestFetchMame()._asset()
        assert store.list_remote(MAME) == ["mame0271lx.zip"]
        net.assets = None
        assert store.list_remote(MAME) == []

    def test_unexpected_listing(self, dats: store.DatStore, net: Net) -> None:
        net.api["https://api.github.com/repos/finalburnneo/FBNeo/contents/dats?ref=master"] = {
            "message": "x"
        }
        with pytest.raises(store.DatError, match="unexpected answer"):
            store.list_remote(FBNEO)

    def test_check_reports_each_source(self, dats: store.DatStore, net: Net) -> None:
        net.api["https://api.github.com/repos/finalburnneo/FBNeo/contents/dats?ref=master"] = [
            {"name": NAME, "type": "file"},
            {"name": "other.dat", "type": "file"},
        ]
        row = store.check(FBNEO)
        assert (row.ok, row.detail) == (True, "2 file(s); the default is in the list")
        net.api["https://api.github.com/repos/finalburnneo/FBNeo/contents/dats?ref=master"] = [
            {"name": "z.dat", "type": "file"}
        ]
        row = store.check(FBNEO)
        assert (row.ok, row.detail) == (False, "1 file(s), but the default is not in the list")
        net.fail = "no network"
        row = store.check(FBNEO)
        assert (row.ok, row.detail) == (False, "no network")

    def test_check_a_release_source(self, dats: store.DatStore, net: Net) -> None:
        net.assets = TestFetchMame()._asset()
        assert store.check(MAME) == store.CheckRow("mame", True, "mame0271lx.zip (mame0271)")
        net.assets = None
        row = store.check(MAME)
        assert row.ok is False and "no file" in row.detail


class TestStatus:
    def test_integrity(self, dats: store.DatStore, net: Net, tmp_path: Path) -> None:
        net.files[_url()] = _dat()
        dats.fetch(FBNEO)
        (row,) = dats.status()
        assert (row.source, row.name, row.state) == ("fbneo", NAME, "ok")
        assert row.dat_version == "1.0" and row.games == 2
        (tmp_path / "dats" / "fbneo" / NAME).write_bytes(b"changed")
        assert dats.status()[0].state == "changed"
        (tmp_path / "dats" / "fbneo" / NAME).unlink()
        assert dats.status()[0].state == "missing"

    def test_empty(self, dats: store.DatStore) -> None:
        assert dats.status() == []

    def test_a_broken_lock_file_reads_as_empty(self, dats: store.DatStore, tmp_path: Path) -> None:
        (tmp_path / "dats").mkdir()
        (tmp_path / "dats" / "dats.lock.json").write_text("{not json", encoding="utf-8")
        assert dats.entries() == {}  # the status tells that it is unreadable (test_dats_details)


class TestRoot:
    def test_default_and_configured(self, config_factory: Any, tmp_project: Path) -> None:
        cfg = config_factory()
        assert store.dats_root(cfg) == tmp_project / "dats"
        cfg = config_factory({"paths": {"dats_dir": str(tmp_project / "my-dats")}})
        assert store.dats_root(cfg) == tmp_project / "my-dats"
