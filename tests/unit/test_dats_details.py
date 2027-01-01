"""dats/store.py: what the mutation showed that was not proved (mutation_gate.sh, EVS-WO-008)."""

from __future__ import annotations

import json
import re
import time
import zipfile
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
        with pytest.raises(store.DatError) as refused:
            store._valid_name("a..b.dat")
        assert str(refused.value) == (
            "this name is not valid: 'a..b.dat' (letters, numbers, space, and ()[].,'&+_-!~; "
            "it ends in .dat or .xml)"
        )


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
        assert (row.source, row.ok, row.detail) == ("libretro", True, "1 file(s)")

    def test_check_with_a_missing_default_name(self, net: Net) -> None:
        net.api["https://api.github.com/repos/finalburnneo/FBNeo/contents/dats?ref=master"] = [
            {"name": "other.dat", "type": "file"}
        ]
        row = store.check(FBNEO)
        assert (row.source, row.ok) == ("fbneo", False)
        assert row.detail == "1 file(s), but the default is not in the list"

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
        assert row.detail == f"no file like {MAME.asset} in the latest releases"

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
        assert row.path == dats.root / "fbneo" / "a.dat" and row.state == "changed"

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
        assert not dest.parent.exists()  # clean at the end

    def test_a_bad_file_is_named_in_the_refusal(self, dats: store.DatStore, net: Net) -> None:
        net.files[_url()] = b"this is not xml"
        with pytest.raises(store.DatError) as info:
            dats.fetch(FBNEO)
        assert str(info.value).startswith(f"{NAME}: not a valid DAT (")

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
        assert asked == [(dats.root, 0), (dats.root, 2 * len(_dat()))]

    def test_a_source_without_folder_fetches_from_the_repository_root(
        self, dats: store.DatStore, net: Net
    ) -> None:
        source = manifest.DatSource(
            "x", "X", "repo-files", "owner/repo", ref="main", default_names=("a.dat",)
        )
        url = "https://raw.githubusercontent.com/owner/repo/main/a.dat"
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
        net.files[self.URL] = _zip({"README.txt": b"x"})
        with pytest.raises(store.DatError) as info:
            dats.fetch(MAME)
        assert str(info.value) == "the zip has no .xml and no .dat"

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
        assert str(info.value) == "the file in the zip is too large for a DAT"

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


GOOD = {"source": "fbneo", "name": "a.dat", "sha256": "0", "path": "fbneo/a.dat"}


class TestMalformedLockEntries:
    """A damaged line in dats.lock.json made `dats status` print "✗ path" and end with 2."""

    @staticmethod
    def _lock(dats: store.DatStore, entries: dict[str, Any]) -> None:
        dats.root.mkdir(parents=True, exist_ok=True)
        dats.lock_path.write_text(json.dumps({"entries": entries}), encoding="utf-8")

    @pytest.mark.parametrize(
        ("entry", "why"),
        [
            ("x", "it is not a record"),
            (["fbneo"], "it is not a record"),
            ({k: v for k, v in GOOD.items() if k != "source"}, "source is missing"),
            ({k: v for k, v in GOOD.items() if k != "name"}, "name is missing"),
            ({k: v for k, v in GOOD.items() if k != "sha256"}, "sha256 is missing"),
            ({k: v for k, v in GOOD.items() if k != "path"}, "path is missing"),
            ({**GOOD, "source": 1}, "source is missing"),
            ({**GOOD, "name": None}, "name is missing"),
            ({**GOOD, "sha256": 0}, "sha256 is missing"),
            ({**GOOD, "path": ["fbneo"]}, "path is missing"),
            ({**GOOD, "path": "/etc/passwd"}, "the path is not in the folder of the DATs"),
            ({**GOOD, "path": "../outside.dat"}, "the path is not in the folder of the DATs"),
            (
                {**GOOD, "path": "fbneo/../../outside.dat"},
                ("the path is not in the folder of the DATs"),
            ),
            ({**GOOD, "path": ""}, "the path is not in the folder of the DATs"),
            ({**GOOD, "games": "3"}, "games is not a number"),
            ({**GOOD, "games": True}, "games is not a number"),
            ({**GOOD, "dat_version": 1}, "dat_version is not text"),
            ({**GOOD, "fetched_at": None}, "fetched_at is not text"),
        ],
    )
    def test_flagged_not_raised(self, dats: store.DatStore, entry: Any, why: str) -> None:
        self._lock(dats, {"fbneo/a.dat": entry})
        (row,) = dats.status()
        assert row == store.StatusRow(
            source="?",
            name="fbneo/a.dat",
            state="not valid",
            dat_version="",
            games=0,
            fetched_at="",
            path=dats.lock_path,
            detail=(
                f"a record in dats.lock.json is not valid ({why}); download again with: "
                "emupipeline dats fetch"
            ),
        )

    @pytest.mark.parametrize(
        "entry",
        [
            GOOD,
            {**GOOD, "games": 3, "dat_version": "1", "fetched_at": "x"},
            {**GOOD, "path": "fbneo/sub/a.dat"},
            {**GOOD, "path": "a..b.dat"},  # ".." only as a folder goes out
        ],
    )
    def test_good_entries_are_read(self, dats: store.DatStore, entry: Any) -> None:
        self._lock(dats, {"k": entry})
        (row,) = dats.status()
        assert row.state == "missing" and row.detail == ""
        assert row.path == dats.root / entry["path"]

    def test_good_rows_stay_beside_a_bad_one(self, dats: store.DatStore) -> None:
        self._lock(dats, {"a": GOOD, "b": {"path": 1}})
        assert [r.state for r in dats.status()] == ["missing", "not valid"]

    def test_a_bad_row_first_does_not_hide_the_rest(self, dats: store.DatStore) -> None:
        self._lock(dats, {"a": {"path": 1}, "b": GOOD})
        assert [r.state for r in dats.status()] == ["not valid", "missing"]

    def test_fetch_replaces_a_bad_entry(self, dats: store.DatStore, net: Net) -> None:
        self._lock(dats, {f"fbneo/{NAME}": {"sha256": 5}})
        net.files[_url()] = _dat("2.0")
        result = dats.fetch(FBNEO)
        assert result.status == "new"
        (row,) = dats.status()
        assert (row.state, row.dat_version) == ("ok", "2.0")

    def test_fetch_over_a_bad_entry_keeps_the_old_file(
        self, dats: store.DatStore, net: Net
    ) -> None:
        self._lock(dats, {f"fbneo/{NAME}": {**GOOD, "fetched_at": 7}})
        (dats.root / "fbneo").mkdir()
        (dats.root / "fbneo" / NAME).write_bytes(_dat("1.0"))
        net.files[_url()] = _dat("2.0")
        assert dats.fetch(FBNEO).status == "updated"
        kept = list((dats.root / "fbneo" / "versions").rglob("*.dat"))
        assert len(kept) == 1 and kept[0].read_bytes() == _dat("1.0")

    def test_fetch_over_an_entry_without_date_uses_the_file_date(
        self, dats: store.DatStore, net: Net
    ) -> None:
        import os

        self._lock(dats, {f"fbneo/{NAME}": {**GOOD, "path": f"fbneo/{NAME}"}})
        (dats.root / "fbneo").mkdir()
        current = dats.root / "fbneo" / NAME
        current.write_bytes(_dat("1.0"))
        os.utime(current, (1_700_000_000, 1_700_000_000))
        net.files[_url()] = _dat("2.0")
        assert dats.fetch(FBNEO).status == "updated"
        (kept,) = (dats.root / "fbneo" / "versions").rglob("*.dat")
        assert kept.name.startswith("20231114T221320Z-")


class TestSpaceBeforeWriting:
    """The space was checked only after the download and after up to 2 GB were extracted to the
    folder."""

    URL = "https://github.com/mamedev/mame/releases/download/mame0271/mame0271lx.zip"

    def _asset(self, size: Any = 100) -> Any:
        asset = {"name": "mame0271lx.zip", "browser_download_url": self.URL}
        if size is not None:
            asset["size"] = size
        return ({"tag_name": "mame0271"}, asset)

    def test_release_order(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        events: list[Any] = []
        monkeypatch.setattr(space, "require", lambda path, n: events.append((path, n)))
        real = net._download
        monkeypatch.setattr(store, "download_file", lambda u, d, **k: (events.append("downloaded"),
                            real(u, d, **k))[1])  # fmt: skip
        net.assets = self._asset(12345)
        net.files[self.URL] = _zip({"mame0271.xml": _listxml(), "z.dat": b"x" * 99})
        dats.fetch(MAME)
        n = len(_listxml())
        assert events == [(dats.root, 12345), "downloaded", (dats.root, n), (dats.root, 2 * n)]

    @pytest.mark.parametrize("size", [None, "100", True, -5])
    def test_release_without_a_usable_size(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch, size: Any
    ) -> None:
        asked: list[int] = []
        monkeypatch.setattr(space, "require", lambda path, n: asked.append(n))
        net.assets = self._asset(size)
        net.files[self.URL] = _zip({"mame0271.xml": _listxml()})
        dats.fetch(MAME)
        assert asked[0] == 0

    def test_no_space_for_the_zip_downloads_nothing(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(space, "free_bytes", lambda path: space.RESERVE + 99)
        net.assets = self._asset(100)
        net.files[self.URL] = _zip({"mame0271.xml": _listxml()})
        with pytest.raises(space.NotEnoughSpace):
            dats.fetch(MAME)
        assert self.URL not in net.asked
        assert [p.name for p in dats.root.iterdir()] == []

    def test_exactly_enough_for_the_zip_downloads(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(space, "free_bytes", lambda path: space.RESERVE + 100)
        net.assets = self._asset(100)
        net.files[self.URL] = _zip({"mame0271.xml": b"y" * 101})
        with pytest.raises(space.NotEnoughSpace) as info:  # the member (101) does not fit
            dats.fetch(MAME)
        assert self.URL in net.asked
        assert "101 B necessary" in str(info.value)
        assert [p.name for p in dats.root.iterdir()] == []  # nothing extracted is left

    def test_no_space_for_the_member_extracts_nothing(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        opened: list[str] = []
        monkeypatch.setattr(space, "free_bytes", lambda path: space.RESERVE + 100)
        real_open = zipfile.ZipFile.open

        def spy(self: Any, name: Any, *a: Any, **k: Any) -> Any:
            opened.append(getattr(name, "filename", name))
            return real_open(self, name, *a, **k)

        net.assets = self._asset(50)
        net.files[self.URL] = _zip({"mame0271.xml": b"y" * 500})
        monkeypatch.setattr(zipfile.ZipFile, "open", spy)
        with pytest.raises(space.NotEnoughSpace):
            dats.fetch(MAME)
        assert opened == []

    def test_declared_member_size_over_the_limit_is_refused_before_extracting(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[int] = []
        monkeypatch.setattr(space, "require", lambda path, n: asked.append(n))
        monkeypatch.setattr(store, "MAX_UNZIPPED", len(_listxml()) - 1)
        net.assets = self._asset(1)
        net.files[self.URL] = _zip({"mame0271.xml": _listxml()})
        with pytest.raises(store.DatError) as info:
            dats.fetch(MAME)
        assert str(info.value) == "the file in the zip is too large for a DAT"
        assert asked == [1]

    def test_member_at_the_limit_is_accepted(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(store, "MAX_UNZIPPED", len(_listxml()))
        net.assets = self._asset(1)
        net.files[self.URL] = _zip({"mame0271.xml": _listxml()})
        assert dats.fetch(MAME).status == "new"

    def test_raw_file_needs_the_reserve_before_downloading(
        self, dats: store.DatStore, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(space, "free_bytes", lambda path: space.RESERVE - 1)
        net.files[_url()] = _dat()
        with pytest.raises(space.NotEnoughSpace):
            dats.fetch(FBNEO)
        assert net.asked == []


class TestUnreadableLock:
    @pytest.mark.parametrize("content", ["{broken", "[]", '{"entries": ["x"]}'])
    def test_status_says_so(self, dats: store.DatStore, content: str) -> None:
        """Before: "No DAT downloaded yet", with the DATs in the folder."""
        dats.root.mkdir(parents=True)
        dats.lock_path.write_text(content, encoding="utf-8")
        (row,) = dats.status()
        assert row == store.StatusRow(
            "?",
            store.LOCK_FILE,
            "unreadable",
            "",
            0,
            "",
            dats.lock_path,
            f"cannot read {dats.lock_path}: the downloaded files are not known. Repair or "
            "delete the file and download again; the DATs in the folder are not deleted.",
        )
        with pytest.raises(store.DatError, match="cannot read"):
            dats._entries_for_writing()

    def test_no_lock_and_an_empty_lock_are_not_a_problem(self, dats: store.DatStore) -> None:
        assert dats.status() == []
        dats.root.mkdir(parents=True)
        dats.lock_path.write_text('{"entries": {}}', encoding="utf-8")
        assert dats.status() == []
