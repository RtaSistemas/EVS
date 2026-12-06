"""dats/store.py: o que a mutação mostrou que faltava provar (mutation_gate.sh, EVS-WO-008)."""

from __future__ import annotations

import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from emupipeline.core import space
from emupipeline.dats import manifest, store
from tests.unit.test_dats import FBNEO, MAME, NAME, Net, _dat, _listxml, _url, _zip


@pytest.fixture
def net(monkeypatch: pytest.MonkeyPatch) -> Net:
    return Net(monkeypatch)


@pytest.fixture
def dats(tmp_path: Path) -> store.DatStore:
    return store.DatStore(tmp_path / "dats")


class TestNow:
    def test_is_utc_whatever_the_machine_timezone(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TZ", "Pacific/Auckland")
        time.tzset()
        try:
            stamp = store._now()
        finally:
            monkeypatch.delenv("TZ")
            time.tzset()
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", stamp)
        parsed = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        assert abs((datetime.now(UTC) - parsed).total_seconds()) < 60


class TestNameLimits:
    def test_two_hundred_characters_are_fine_and_one_more_is_not(self) -> None:
        assert store._valid_name("x" * 196 + ".dat") == "x" * 196 + ".dat"
        with pytest.raises(store.DatError):
            store._valid_name("x" * 197 + ".dat")

    def test_two_dots_in_a_row_are_refused(self) -> None:
        with pytest.raises(store.DatError):
            store._valid_name("a..b.dat")


class TestListAndCheck:
    URL = "https://api.github.com/repos/libretro/libretro-database/contents/dat?ref=master"

    def test_names_are_sorted_ignoring_case(self, net: Net) -> None:
        net.api[self.URL] = [
            {"name": "B.dat", "type": "file"},
            {"name": "a.dat", "type": "file"},
            {"name": "c.txt", "type": "file"},
            {"type": "file"},
            {"name": "d.dat", "type": "dir"},
        ]
        assert store.list_remote(manifest.get_source("libretro")) == ["a.dat", "B.dat"]

    def test_check_without_default_names_counts_the_files(self, net: Net) -> None:
        net.api[self.URL] = [{"name": "a.dat", "type": "file"}]
        row = store.check(manifest.get_source("libretro"))
        assert (row.source, row.ok, row.detail) == ("libretro", True, "1 arquivo(s)")

    def test_check_with_a_missing_default_name(self, net: Net) -> None:
        net.api["https://api.github.com/repos/finalburnneo/FBNeo/contents/dats?ref=master"] = [
            {"name": "outro.dat", "type": "file"}
        ]
        row = store.check(FBNEO)
        assert (row.source, row.ok) == ("fbneo", False)
        assert row.detail == "1 arquivo(s), mas o padrão não está na lista"

    def test_check_release_asset_found_and_missing(self, net: Net) -> None:
        net.assets = (
            {"tag_name": "mame0271"},
            {"name": "mame0271lx.zip", "browser_download_url": "https://x"},
        )
        row = store.check(MAME)
        assert (row.source, row.ok, row.detail) == ("mame", True, "mame0271lx.zip (mame0271)")
        net.assets = None
        row = store.check(MAME)
        assert not row.ok
        assert row.detail == f"nenhum arquivo como {MAME.asset} nas últimas releases"

    def test_the_release_is_asked_with_the_repository_and_the_pattern(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[Any] = []
        monkeypatch.setattr(store, "latest_asset", lambda loc, pat: seen.append((loc, pat)))
        store.list_remote(MAME)
        assert seen == [("mamedev/mame", re.compile(MAME.asset))]


class TestLockFile:
    def test_a_registry_that_is_not_a_map_is_empty(self, dats: store.DatStore) -> None:
        dats.root.mkdir(parents=True)
        dats.lock_path.write_text(json.dumps({"entries": ["x"]}), encoding="utf-8")
        assert dats.entries() == {}

    def test_the_temporary_file_is_written_beside_and_renamed(
        self, dats: store.DatStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dats.root.mkdir(parents=True)
        moved: list[tuple[str, str]] = []
        real = Path.replace

        def spy(self: Path, target: Any) -> Path:
            moved.append((self.name, Path(target).name))
            return real(self, target)

        monkeypatch.setattr(Path, "replace", spy)
        dats._write_lock({})
        assert moved == [("dats.lock.json.tmp", "dats.lock.json")]

    def test_status_of_a_sparse_entry_uses_empty_defaults(self, dats: store.DatStore) -> None:
        dats.root.mkdir(parents=True)
        (dats.root / "fbneo").mkdir()
        (dats.root / "fbneo" / "a.dat").write_bytes(b"x")
        entry = {"source": "fbneo", "name": "a.dat", "sha256": "0", "path": "fbneo/a.dat"}
        dats.lock_path.write_text(json.dumps({"entries": {"fbneo/a.dat": entry}}), encoding="utf-8")
        (row,) = dats.status()
        assert (row.dat_version, row.games, row.fetched_at) == ("", 0, "")
        assert row.path == dats.root / "fbneo" / "a.dat" and row.state == "alterado"

    def test_status_of_a_full_entry_is_copied(self, dats: store.DatStore, net: Net) -> None:
        net.files[_url()] = _dat("4.2", games=3)
        result = dats.fetch(FBNEO)
        (row,) = dats.status()
        assert (row.dat_version, row.games, row.fetched_at) == (
            "4.2",
            3,
            result.entry["fetched_at"],
        )


class TestFetchDetails:
    def test_the_dats_folder_is_created_with_its_parents(self, tmp_path: Path, net: Net) -> None:
        deep = store.DatStore(tmp_path / "a" / "b" / "dats")
        net.files[_url()] = _dat()
        assert deep.fetch(FBNEO).status == "new"

    def test_the_download_goes_to_a_temporary_folder_inside_the_dats_folder(
        self, dats: store.DatStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[Path] = []

        def fake(url: str, dest: Path, **_: Any) -> Path:
            seen.append(dest)
            dest.write_bytes(_dat())
            return dest

        monkeypatch.setattr(store, "download_file", fake)
        dats.fetch(FBNEO)
        (dest,) = seen
        assert dest.parent.parent == dats.root
        assert dest.parent.name.startswith(".download-") and dest.name == "download"
        assert not dest.parent.exists()  # limpo no fim

    def test_a_bad_file_is_named_in_the_refusal(self, dats: store.DatStore, net: Net) -> None:
        net.files[_url()] = b"isto nao e xml"
        with pytest.raises(store.DatError) as info:
            dats.fetch(FBNEO)
        assert str(info.value).startswith(f"{NAME}: não é um DAT válido (")

    def test_unchanged_records_the_new_check_time_only(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stamps = iter(["T1", "T2"])
        monkeypatch.setattr(store, "_now", lambda: next(stamps))
        net.files[_url()] = _dat()
        dats.fetch(FBNEO)
        second = dats.fetch(FBNEO)
        assert (second.source, second.name, second.status) == ("fbneo", NAME, "unchanged")
        assert (second.entry["fetched_at"], second.entry["checked_at"]) == ("T1", "T2")
        saved = dats.entries()[f"fbneo/{NAME}"]
        assert (saved["fetched_at"], saved["checked_at"]) == ("T1", "T2")

    def test_space_for_the_new_file_and_the_one_that_leaves(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[tuple[Path, int]] = []
        monkeypatch.setattr(space, "require", lambda path, n: asked.append((path, n)))
        net.files[_url()] = _dat()
        dats.fetch(FBNEO)
        assert asked == [(dats.root, 2 * len(_dat()))]

    def test_a_source_without_folder_fetches_from_the_repository_root(
        self, dats: store.DatStore, net: Net
    ) -> None:
        source = manifest.DatSource(
            "x", "X", "repo-files", "dono/repo", ref="main", default_names=("a.dat",)
        )
        url = "https://raw.githubusercontent.com/dono/repo/main/a.dat"
        net.files[url] = _dat()
        result = dats.fetch(source)
        assert net.asked == [url] and result.entry["version"] == ""


class TestMameDetails:
    URL = "https://example.org/odd.zip"

    def test_the_version_falls_back_to_the_release_tag(
        self, dats: store.DatStore, net: Net
    ) -> None:
        net.assets = (
            {"tag_name": "mame0271"},
            {"name": "odd.zip", "browser_download_url": self.URL},
        )
        net.files[self.URL] = _zip({"x.xml": _listxml()})
        assert dats.fetch(MAME).entry["version"] == "mame0271"

    def test_the_messages_are_exact(self, dats: store.DatStore, net: Net) -> None:
        net.assets = (
            {"tag_name": "t"},
            {"name": "mame0271lx.zip", "browser_download_url": self.URL},
        )
        net.files[self.URL] = _zip({"LEIAME.txt": b"x"})
        with pytest.raises(store.DatError) as info:
            dats.fetch(MAME)
        assert str(info.value) == "o zip não tem .xml nem .dat"

    def test_a_member_of_exactly_the_limit_is_accepted(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        net.assets = (
            {"tag_name": "t"},
            {"name": "mame0271lx.zip", "browser_download_url": self.URL},
        )
        net.files[self.URL] = _zip({"x.xml": _listxml()})
        monkeypatch.setattr(store, "MAX_UNZIPPED", len(_listxml()))
        assert dats.fetch(MAME).status == "new"

    def test_the_limit_counts_every_chunk(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        net.assets = (
            {"tag_name": "t"},
            {"name": "mame0271lx.zip", "browser_download_url": self.URL},
        )
        big = _listxml() + b"\n" * (3 * 1024 * 1024 // 2)
        net.files[self.URL] = _zip({"x.xml": big})
        monkeypatch.setattr(store, "MAX_UNZIPPED", 1024 * 1024 + len(_listxml()))
        with pytest.raises(store.DatError) as info:
            dats.fetch(MAME)
        assert str(info.value) == "o arquivo dentro do zip é grande demais para um DAT"

    def test_the_extracted_file_is_what_gets_validated(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        net.assets = (
            {"tag_name": "t"},
            {"name": "mame0271lx.zip", "browser_download_url": self.URL},
        )
        net.files[self.URL] = _zip({"x.xml": _listxml()})
        names: list[str] = []
        real = store.DatStore._validate

        def spy(self: store.DatStore, payload: Path, name: str) -> Any:
            names.append(name)
            return real(self, payload, name)

        monkeypatch.setattr(store.DatStore, "_validate", spy)
        dats.fetch(MAME)
        assert names == ["mame.xml"]
