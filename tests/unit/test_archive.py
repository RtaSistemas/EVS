"""archive/: pack what was downloaded from the internet for a backup (EVS-WO-008).

It only packs (files, manifest, and checksums). Nothing is sent anywhere.
"""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any

import pytest

from emupipeline import __version__
from emupipeline.archive import pack
from emupipeline.core import runlock, space
from emupipeline.tools.installer import cache_dir
from emupipeline.tools.prefix import resolve_prefix

if TYPE_CHECKING:
    from pathlib import Path


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def downloads() -> Path:
    """The folder of downloads of the tools (the simulated computer of the test)."""
    return cache_dir()


def _tool(downloads: Path, tool: str, filename: str, data: bytes) -> Path:
    path = downloads / tool / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _register(tool: str, data: bytes, version: str, url: str, kind: str = "user") -> None:
    lock = resolve_prefix(kind).root / "tools.lock.json"
    lock.parent.mkdir(parents=True, exist_ok=True)
    known = json.loads(lock.read_text(encoding="utf-8")) if lock.exists() else {}
    known[tool] = {"version": version, "url": url, "sha256": _sha(data), "verified": True,
                   "installed_at": "2026-12-01T10:00:00"}  # fmt: skip
    lock.write_text(json.dumps(known), encoding="utf-8")


@pytest.fixture
def dats_root(tmp_path: Path) -> Path:
    root = tmp_path / "dats"
    (root / "fbneo" / "versions" / "A").mkdir(parents=True)
    (root / "fbneo" / "A.dat").write_bytes(b"<datafile>new</datafile>")
    (root / "fbneo" / "versions" / "A" / "20261101T000000Z-abcd1234.dat").write_bytes(
        b"<datafile>old</datafile>"
    )
    (root / ".download-x").mkdir()
    (root / ".download-x" / "temp").write_bytes(b"junk")
    (root / "dats.lock.json").write_text(
        json.dumps({"schema_version": 1, "entries": {"fbneo/A.dat": {
            "source": "fbneo", "name": "A.dat", "url": "https://u/A.dat", "sha256": _sha(b"<datafile>new</datafile>"),
            "version": "", "dat_version": "7", "path": "fbneo/A.dat", "fetched_at": "2026-12-01T10:00:00Z"}}}),
        encoding="utf-8",
    )  # fmt: skip
    return root


class TestUnreadableRegistries:
    """A damaged record does not go away without a message: the pack would have no source in it."""

    def test_good_or_missing_registries_say_nothing(self, dats_root: Path, tmp_path: Path) -> None:
        assert pack.unreadable_registries(tmp_path / "does-not-exist") == []
        _register("ffmpeg", b"x", "7", "https://u/f")
        assert pack.unreadable_registries(dats_root) == []

    @pytest.mark.parametrize("text", ["{broken", "[]"])
    def test_each_bad_registry_is_named(self, dats_root: Path, text: str) -> None:
        dats_lock = dats_root / "dats.lock.json"
        locks = [resolve_prefix(kind).root / "tools.lock.json" for kind in ("user", "system")]
        for lock in (*locks, dats_lock):
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock.write_text(text, encoding="utf-8")
        assert pack.unreadable_registries(dats_root) == [*locks, dats_lock]


class TestCollect:
    def test_tools_with_their_registration(self, downloads: Path, dats_root: Path) -> None:
        data = b"appimage"
        _tool(downloads, "ffmpeg", "ffmpeg-7.tar.xz", data)
        _register("ffmpeg", data, "7.0", "https://u/ffmpeg-7.tar.xz")
        items = {i.rel: i for i in pack.collect(dats_root)}
        item = items["tools/ffmpeg/ffmpeg-7.tar.xz"]
        assert (item.kind, item.size, item.sha256) == ("tool", len(data), _sha(data))
        assert item.meta == {
            "tool": "ffmpeg",
            "version": "7.0",
            "url": "https://u/ffmpeg-7.tar.xz",
            "registered": True,
        }

    def test_a_tool_file_without_registration_is_kept_and_flagged(
        self, downloads: Path, dats_root: Path
    ) -> None:
        _tool(downloads, "chdman", "chdman.zip", b"x")
        item = next(i for i in pack.collect(dats_root) if i.kind == "tool")
        assert item.meta == {"tool": "chdman", "version": None, "url": None, "registered": False}

    def test_a_registration_for_other_content_does_not_match(
        self, downloads: Path, dats_root: Path
    ) -> None:
        _tool(downloads, "ffmpeg", "new.tar.xz", b"new contents")
        _register("ffmpeg", b"old contents", "6.0", "https://u/old")
        item = next(i for i in pack.collect(dats_root) if i.kind == "tool")
        assert item.meta["registered"] is False and item.meta["url"] is None

    def test_system_prefix_registration_also_counts(self, downloads: Path, dats_root: Path) -> None:
        _tool(downloads, "igir", "igir.tgz", b"igir")
        _register("igir", b"igir", "4.0", "https://u/igir.tgz", kind="system")
        item = next(i for i in pack.collect(dats_root) if i.kind == "tool")
        assert item.meta["registered"] is True and item.meta["version"] == "4.0"

    def test_partial_downloads_are_left_out(self, downloads: Path, dats_root: Path) -> None:
        _tool(downloads, "ffmpeg", "x.tar.xz.part", b"a half")
        assert [i for i in pack.collect(dats_root) if i.kind == "tool"] == []

    def test_dats_current_old_versions_and_the_registry(self, dats_root: Path) -> None:
        items = {i.rel: i for i in pack.collect(dats_root)}
        assert sorted(items) == [
            "dats/dats.lock.json",
            "dats/fbneo/A.dat",
            "dats/fbneo/versions/A/20261101T000000Z-abcd1234.dat",
        ]  # the folder of temporary files (.download-) does not go in
        current = items["dats/fbneo/A.dat"]
        assert current.kind == "dat"
        assert current.meta == {
            "source": "fbneo",
            "name": "A.dat",
            "url": "https://u/A.dat",
            "dat_version": "7",
            "current": True,
        }
        old = items["dats/fbneo/versions/A/20261101T000000Z-abcd1234.dat"]
        assert old.meta["current"] is False and old.meta["source"] == "fbneo"
        assert items["dats/dats.lock.json"].kind == "registry"

    def test_nothing_downloaded(self, tmp_path: Path) -> None:
        assert pack.collect(tmp_path / "does-not-exist") == []

    def test_sorted_by_path(self, downloads: Path, dats_root: Path) -> None:
        _tool(downloads, "b", "x", b"1")
        _tool(downloads, "a", "x", b"2")
        rels = [i.rel for i in pack.collect(dats_root)]
        assert rels == sorted(rels)


class TestBuild:
    def _items(self, downloads: Path, dats_root: Path) -> list[pack.Item]:
        data = b"appimage"
        _tool(downloads, "ffmpeg", "ffmpeg-7.tar.xz", data)
        _register("ffmpeg", data, "7.0", "https://u/ffmpeg-7.tar.xz")
        return pack.collect(dats_root)

    def test_layout_manifest_and_sums(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        items = self._items(downloads, dats_root)
        out = tmp_path / "out" / "backup"
        manifest = pack.build(items, out, created="2026-12-06T12:00:00Z")
        for item in items:
            assert (out / item.rel).read_bytes() == item.source.read_bytes()
        on_disk = json.loads((out / "MANIFEST.json").read_text(encoding="utf-8"))
        assert on_disk == manifest
        assert manifest["schema_version"] == 1 and manifest["created"] == "2026-12-06T12:00:00Z"
        assert manifest["generator"] == f"emupipeline {__version__}"
        assert manifest["totals"] == {"files": len(items), "bytes": sum(i.size for i in items)}
        first = manifest["items"][0]
        assert set(first) == {"kind", "path", "sha256", "size", "meta"}
        sums = (out / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
        assert sums == [f"{i.sha256}  {i.rel}" for i in sorted(items, key=lambda i: i.rel)]

    def test_readme_says_what_it_is_and_that_nothing_was_sent(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        out = tmp_path / "out" / "backup"
        pack.build(self._items(downloads, dats_root), out, created="2026-12-06T12:00:00Z")
        text = (out / "README.txt").read_text(encoding="utf-8")
        assert "EmuPipeline" in text and "MANIFEST.json" in text and "SHA256SUMS" in text
        assert "does not grant any license" in text  # the pack gives no license

    def test_hard_links_when_possible(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        items = self._items(downloads, dats_root)
        out = tmp_path / "out" / "backup"
        pack.build(items, out, created="x")
        dat = next(i for i in items if i.rel == "dats/fbneo/A.dat")
        same_device = (dat.source).stat().st_dev == (out / dat.rel).stat().st_dev
        assert ((dat.source).stat().st_ino == (out / dat.rel).stat().st_ino) is same_device

    def test_copies_when_linking_is_not_possible(
        self, downloads: Path, dats_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def no_link(*a: Any, **k: Any) -> None:
            raise OSError(18, "Invalid cross-device link")

        monkeypatch.setattr(pack.os, "link", no_link)
        items = self._items(downloads, dats_root)
        out = tmp_path / "out" / "backup"
        pack.build(items, out, created="x")
        for item in items:
            assert (out / item.rel).read_bytes() == item.source.read_bytes()
            assert (out / item.rel).stat().st_ino != (item.source).stat().st_ino

    def test_refuses_an_existing_folder(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        out = tmp_path / "out"
        out.mkdir()
        (out / "algo").write_text("x", encoding="utf-8")
        with pytest.raises(pack.PackError, match="exists"):
            pack.build(self._items(downloads, dats_root), out, created="x")
        assert [p.name for p in out.iterdir()] == ["algo"]

    def test_an_empty_existing_folder_is_fine(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        out = tmp_path / "out"
        out.mkdir()
        pack.build(self._items(downloads, dats_root), out, created="x")
        assert (out / "MANIFEST.json").is_file()

    def test_a_file_that_changed_after_collecting_is_refused(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        items = self._items(downloads, dats_root)
        items[0].source.write_bytes(b"changed after the list")
        with pytest.raises(pack.PackError, match="changed"):
            pack.build(items, tmp_path / "out", created="x")


class TestVerify:
    def _built(self, downloads: Path, dats_root: Path, tmp_path: Path) -> Path:
        _tool(downloads, "ffmpeg", "f.tar.xz", b"abc")
        out = tmp_path / "out"
        pack.build(pack.collect(dats_root), out, created="x")
        return out

    def test_a_good_pack(self, downloads: Path, dats_root: Path, tmp_path: Path) -> None:
        assert pack.verify(self._built(downloads, dats_root, tmp_path)) == []

    def test_altered_and_missing_files(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        out = self._built(downloads, dats_root, tmp_path)
        (out / "tools" / "ffmpeg" / "f.tar.xz").unlink()
        (out / "dats" / "fbneo" / "A.dat").unlink()
        (out / "dats" / "fbneo" / "A.dat").write_bytes(b"something else")
        problems = pack.verify(out)
        assert problems == [
            "changed: dats/fbneo/A.dat",
            "missing: tools/ffmpeg/f.tar.xz",
        ]

    def test_no_manifest(self, tmp_path: Path) -> None:
        with pytest.raises(pack.PackError, match="MANIFEST.json"):
            pack.verify(tmp_path)

    @pytest.mark.parametrize("bad", ["../outside.txt", "/etc/hostname", "dats/../../outside.txt"])
    def test_a_manifest_cannot_point_outside_the_pack(
        self, downloads: Path, dats_root: Path, tmp_path: Path, bad: str
    ) -> None:
        """Changed manifest that points to outside: it does not "check" files of others."""
        import hashlib
        import json

        out = self._built(downloads, dats_root, tmp_path)
        outside = tmp_path / "outside.txt"
        outside.write_bytes(b"x")
        manifest = json.loads((out / "MANIFEST.json").read_text(encoding="utf-8"))
        manifest["items"].insert(0, {"path": bad, "sha256": hashlib.sha256(b"x").hexdigest()})
        (out / "MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
        (out / "dats" / "fbneo" / "A.dat").write_bytes(b"changed")  # after the bad item
        assert pack.verify(out) == [
            f"not in the pack: {bad}",
            "changed: dats/fbneo/A.dat",
            "SHA256SUMS does not agree with the manifest",  # the added item is not in the checksums
        ]

    def test_a_file_not_in_the_manifest_is_reported(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        out = self._built(downloads, dats_root, tmp_path)
        (out / "dats" / "intruder.dat").write_bytes(b"?")
        assert pack.verify(out) == ["not in the manifest: dats/intruder.dat"]

    @pytest.mark.parametrize(
        "body",
        ["{}", '{"items": [{"path": 1}]}', "[]", '{"items": [{"path": "a", "sha256": 1}]}'],
    )
    def test_a_malformed_manifest_is_a_clear_error(self, tmp_path: Path, body: str) -> None:
        (tmp_path / "MANIFEST.json").write_text(body, encoding="utf-8")
        with pytest.raises(pack.PackError) as info:
            pack.verify(tmp_path)
        assert str(info.value) == (
            f"{tmp_path / 'MANIFEST.json'} does not have the correct format."
        )


class TestVerifyTampering:
    """Changed pack: a hidden name, a modified SHA256SUMS, and a symbolic link do not pass."""

    def _built(self, downloads: Path, dats_root: Path, tmp_path: Path) -> Path:
        _tool(downloads, "ffmpeg", "f.tar.xz", b"abc")
        out = tmp_path / "out"
        pack.build(pack.collect(dats_root), out, created="x")
        return out

    def test_hidden_extra_files_are_reported(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        out = self._built(downloads, dats_root, tmp_path)
        (out / ".payload.sh").write_text("rm -rf ~\n", encoding="utf-8")
        (out / "dats" / ".hidden").mkdir()
        (out / "dats" / ".hidden" / "evil.dat").write_bytes(b"x")
        assert pack.verify(out) == [
            "not in the manifest: .payload.sh",
            ("not in the manifest: dats/.hidden/evil.dat"),
        ]

    @pytest.mark.parametrize(
        "sums",
        [
            "0" * 64 + "  dats/fbneo/A.dat\n",  # only one line, with a different hash
            None,  # one more line (below)
        ],
    )
    def test_sha256sums_must_match_the_manifest(
        self, downloads: Path, dats_root: Path, tmp_path: Path, sums: str | None
    ) -> None:
        out = self._built(downloads, dats_root, tmp_path)
        path = out / "SHA256SUMS"
        if sums is None:
            sums = path.read_text(encoding="utf-8") + "0" * 64 + "  extra\n"
        path.write_text(sums, encoding="utf-8")
        assert pack.verify(out) == ["SHA256SUMS does not agree with the manifest"]

    def test_missing_sha256sums(self, downloads: Path, dats_root: Path, tmp_path: Path) -> None:
        out = self._built(downloads, dats_root, tmp_path)
        (out / "SHA256SUMS").unlink()
        assert pack.verify(out) == ["missing: SHA256SUMS"]

    def test_a_listed_file_replaced_by_a_link_is_refused(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        out = self._built(downloads, dats_root, tmp_path)
        target = out / "dats" / "fbneo" / "A.dat"
        copy = tmp_path / "elsewhere.dat"
        copy.write_bytes(target.read_bytes())  # same contents, outside the pack
        target.unlink()
        target.symlink_to(copy)
        assert pack.verify(out) == ["symbolic link: dats/fbneo/A.dat"]

    def test_a_listed_file_inside_a_linked_folder_is_refused(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        import shutil

        out = self._built(downloads, dats_root, tmp_path)
        moved = tmp_path / "tools-outside"
        shutil.move(out / "tools", moved)
        (out / "tools").symlink_to(moved, target_is_directory=True)
        assert pack.verify(out) == [
            "symbolic link: tools/ffmpeg/f.tar.xz",
            "symbolic link: tools",
        ]

    @pytest.mark.parametrize("name", ["extra-link", "README.txt"])
    def test_an_unlisted_link_is_refused(
        self, downloads: Path, dats_root: Path, tmp_path: Path, name: str
    ) -> None:
        out = self._built(downloads, dats_root, tmp_path)
        (tmp_path / "target").write_text("x", encoding="utf-8")
        (out / name).unlink(missing_ok=True)
        (out / name).symlink_to(tmp_path / "target")
        assert pack.verify(out) == [f"symbolic link: {name}"]

    def test_a_broken_link_is_refused(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        out = self._built(downloads, dats_root, tmp_path)
        (out / "dats" / ".broken").symlink_to(tmp_path / "does_not_exist")
        assert pack.verify(out) == ["symbolic link: dats/.broken"]


class TestVerifyTamperingDetails:
    """The two sides of each new condition of verify (module with a mutation test)."""

    def _built(self, downloads: Path, dats_root: Path, tmp_path: Path) -> Path:
        _tool(downloads, "ffmpeg", "f.tar.xz", b"abc")
        out = tmp_path / "out"
        pack.build(pack.collect(dats_root), out, created="x")
        return out

    def test_a_link_to_a_file_inside_the_pack_is_still_a_link(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        out = self._built(downloads, dats_root, tmp_path)
        target = out / "dats" / "fbneo" / "A.dat"
        (out / "copy.dat").write_bytes(target.read_bytes())
        target.unlink()
        target.symlink_to(out / "copy.dat")
        assert pack.verify(out) == [
            "symbolic link: dats/fbneo/A.dat",
            ("not in the manifest: copy.dat"),
        ]

    def test_sha256sums_as_a_link_is_reported_once(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        out = self._built(downloads, dats_root, tmp_path)
        (tmp_path / "sums").write_text("other contents\n", encoding="utf-8")
        (out / "SHA256SUMS").unlink()
        (out / "SHA256SUMS").symlink_to(tmp_path / "sums")
        assert pack.verify(out) == ["symbolic link: SHA256SUMS"]

    def test_unreadable_sha256sums_does_not_match(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        out = self._built(downloads, dats_root, tmp_path)
        (out / "SHA256SUMS").write_bytes(b"\xff\xfe not utf-8")
        assert pack.verify(out) == ["SHA256SUMS does not agree with the manifest"]

    def test_sha256sums_as_a_folder_does_not_match(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        out = self._built(downloads, dats_root, tmp_path)
        (out / "SHA256SUMS").unlink()
        (out / "SHA256SUMS").mkdir()
        assert pack.verify(out) == ["SHA256SUMS does not agree with the manifest"]

    def test_sums_are_sorted_by_path_whatever_the_item_order(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        _tool(downloads, "ffmpeg", "f.tar.xz", b"abc")
        items = list(reversed(pack.collect(dats_root)))
        out = tmp_path / "out"
        pack.build(items, out, created="x")
        lines = (out / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
        assert [line.split("  ", 1)[1] for line in lines] == sorted(i.rel for i in items)
        assert pack.verify(out) == []


class TestLinksAreNotPacked:
    """A symbolic link in the folder of downloads or DATs does not bring an outside file to the
    pack."""

    def _secret(self, tmp_path: Path) -> Path:
        secret = tmp_path / "home" / "secret.txt"
        secret.parent.mkdir(parents=True, exist_ok=True)
        secret.write_text("PRIVATE KEY\n", encoding="utf-8")
        return secret

    def test_a_linked_dat_is_skipped_and_reported(self, dats_root: Path, tmp_path: Path) -> None:
        (dats_root / "fbneo" / "notes.dat").symlink_to(self._secret(tmp_path))
        skipped: list[str] = []
        rels = [i.rel for i in pack.collect(dats_root, skipped)]
        assert "dats/fbneo/notes.dat" not in rels and "dats/fbneo/A.dat" in rels
        assert skipped == ["dats/fbneo/notes.dat (symbolic link)"]

    def test_a_linked_tool_download_is_skipped(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        _tool(downloads, "ffmpeg", "real.tar.xz", b"r")
        (downloads / "ffmpeg" / "link.tar.xz").symlink_to(self._secret(tmp_path))
        skipped: list[str] = []
        tools = [i.rel for i in pack.collect(dats_root, skipped) if i.kind == "tool"]
        assert tools == ["tools/ffmpeg/real.tar.xz"]
        assert skipped == ["tools/ffmpeg/link.tar.xz (symbolic link)"]

    def test_a_linked_tool_folder_is_skipped(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        elsewhere = self._secret(tmp_path).parent
        downloads.mkdir(parents=True, exist_ok=True)
        (downloads / "ffmpeg").symlink_to(elsewhere, target_is_directory=True)
        skipped: list[str] = []
        assert [i for i in pack.collect(dats_root, skipped) if i.kind == "tool"] == []
        assert skipped == ["tools/ffmpeg (symbolic link)"]

    def test_without_a_list_links_are_still_skipped(self, dats_root: Path, tmp_path: Path) -> None:
        (dats_root / "fbneo" / "notes.dat").symlink_to(self._secret(tmp_path))
        assert "dats/fbneo/notes.dat" not in [i.rel for i in pack.collect(dats_root)]

    def test_build_refuses_a_link_given_as_source(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        secret = self._secret(tmp_path)
        link = tmp_path / "link"
        link.symlink_to(secret)
        data = secret.read_bytes()
        item = pack.Item("dat", "dats/x.dat", link, _sha(data), len(data))
        with pytest.raises(pack.PackError, match="symbolic link"):
            pack.build([item], tmp_path / "out", created="x")
        assert not (tmp_path / "out").exists()


class TestDefaults:
    def test_stamp(self) -> None:
        assert pack.pack_name("2026-12-06T12:34:56Z") == "emupipeline-backup-20261206-123456"

    def test_space_is_checked_for_a_copy(
        self, downloads: Path, dats_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _tool(downloads, "ffmpeg", "f", b"x" * 100)
        monkeypatch.setattr(space, "free_bytes", lambda p: 0)
        with pytest.raises(space.NotEnoughSpace):
            pack.build(pack.collect(dats_root), tmp_path / "out", created="x")
        assert not (tmp_path / "out").exists()

    def test_lock_name_is_stable(self) -> None:
        assert pack.LOCK_WHAT == "creation of a backup pack"
        assert runlock is not None


class TestMutationDetails:
    """What the mutation showed that was not proved in the pack."""

    def test_partial_download_does_not_hide_the_ones_after_it(
        self, downloads: Path, tmp_path: Path
    ) -> None:
        _tool(downloads, "t", "0.part", b"partial")
        _tool(downloads, "t", "z.tar", b"inteiro")
        assert [i.rel for i in pack.collect(tmp_path / "nothing")] == ["tools/t/z.tar"]

    def test_only_the_files_directly_in_the_tool_folder(
        self, downloads: Path, tmp_path: Path
    ) -> None:
        _tool(downloads, "t", "a.tar", b"a")
        _tool(downloads, "t", "sub/b.tar", b"b")
        assert [i.rel for i in pack.collect(tmp_path / "nothing")] == ["tools/t/a.tar"]

    def test_old_version_meta_names_the_source_folder(self, dats_root: Path) -> None:
        old = next(i for i in pack.collect(dats_root) if "versions" in i.rel)
        assert old.meta == {"source": "fbneo", "current": False}

    def test_a_registered_dat_without_version_has_an_empty_one(self, tmp_path: Path) -> None:
        root = tmp_path / "dats"
        (root / "fbneo").mkdir(parents=True)
        (root / "fbneo" / "A.dat").write_bytes(b"x")
        entry = {"source": "fbneo", "name": "A.dat", "path": "fbneo/A.dat", "sha256": "0"}
        (root / "dats.lock.json").write_text(
            json.dumps({"entries": {"fbneo/A.dat": entry}}), encoding="utf-8"
        )
        dat = next(i for i in pack.collect(root) if i.rel == "dats/fbneo/A.dat")
        assert dat.meta["dat_version"] == "" and dat.meta["url"] is None

    def test_two_files_in_the_same_folder_are_placed(self, downloads: Path, tmp_path: Path) -> None:
        _tool(downloads, "t", "a.tar", b"a")
        _tool(downloads, "t", "b.tar", b"b")
        out = tmp_path / "out" / "p"
        pack.build(pack.collect(tmp_path / "nothing"), out, created="x")
        assert (out / "tools/t/a.tar").read_bytes() == b"a"
        assert (out / "tools/t/b.tar").read_bytes() == b"b"

    def test_readme_text_is_exact(self) -> None:
        text = pack._readme("2026-12-06T10:00:00Z")
        assert text == pack.README_TEXT.format(version=__version__, created="2026-12-06T10:00:00Z")
        assert text.startswith("EmuPipeline backup\n==================\n\n")
        assert "This pack does not grant any license. Every file keeps the license of its" in text
        assert text.endswith(f"Made by emupipeline {__version__} on 2026-12-06T10:00:00Z.\n")


class TestLinksDoNotStopTheRest:
    """A skipped link does not stop the collection: the items after it are still in the pack."""

    def test_a_linked_tool_folder_before_a_real_one(
        self, downloads: Path, dats_root: Path, tmp_path: Path
    ) -> None:
        elsewhere = tmp_path / "outside"
        elsewhere.mkdir()
        _tool(downloads, "ffmpeg", "f.tar.xz", b"abc")
        (downloads / "aaa-link").symlink_to(elsewhere, target_is_directory=True)
        tools = [i.rel for i in pack.collect(dats_root) if i.kind == "tool"]
        assert tools == ["tools/ffmpeg/f.tar.xz"]

    def test_a_partial_download_before_a_finished_one(
        self, downloads: Path, dats_root: Path
    ) -> None:
        _tool(downloads, "ffmpeg", "a.tar.xz.part", b"half")
        _tool(downloads, "ffmpeg", "b.tar.xz", b"inteiro")
        tools = [i.rel for i in pack.collect(dats_root) if i.kind == "tool"]
        assert tools == ["tools/ffmpeg/b.tar.xz"]

    def test_a_linked_dat_before_a_real_one(self, dats_root: Path, tmp_path: Path) -> None:
        secret = tmp_path / "secret.txt"
        secret.write_text("x", encoding="utf-8")
        (dats_root / "fbneo" / "0-link.dat").symlink_to(secret)
        rels = [i.rel for i in pack.collect(dats_root)]
        assert "dats/fbneo/0-link.dat" not in rels and "dats/fbneo/A.dat" in rels


class TestEmptyPackSums:
    def test_an_unreadable_sums_file_does_not_match_an_empty_manifest(self, tmp_path: Path) -> None:
        """An unreadable one never passes, also with an empty manifest (with "" as its SHA256SUMS)."""
        out = tmp_path / "out"
        (out / "SHA256SUMS").mkdir(parents=True)
        assert pack._check_sums(out, []) == ["SHA256SUMS does not agree with the manifest"]
