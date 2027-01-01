"""`emupipeline archive …`: pack and check the backup of what was downloaded (EVS-WO-008)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from emupipeline.archive.cli import main
from emupipeline.core import runlock, space
from emupipeline.tools.installer import cache_dir

if TYPE_CHECKING:
    from pathlib import Path


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture
def downloaded(config_factory: Any, tmp_project: Path) -> Path:
    """A downloaded DAT and a package of a tool in the cache."""
    config_factory()
    dats = tmp_project / "dats"
    (dats / "fbneo").mkdir(parents=True)
    (dats / "fbneo" / "A.dat").write_bytes(b"<datafile/>")
    tool = cache_dir() / "ffmpeg" / "f.tar.xz"
    tool.parent.mkdir(parents=True)
    tool.write_bytes(b"x" * 2048)
    return tmp_project


class TestPack:
    def test_dry_run_lists_and_writes_nothing(self, downloaded: Path, capsys: Any) -> None:
        code, out, _ = _run(capsys, "pack", "--dry-run")
        assert code == 0
        assert "tool" in out and "dat" in out and "2 file(s)" in out
        assert "no record" in out  # the tool has no tools.lock.json in the test
        assert not (downloaded / "archive").exists()

    def test_an_unreadable_registry_is_reported(self, downloaded: Path, capsys: Any) -> None:
        lock = downloaded / "dats" / "dats.lock.json"
        lock.write_text("{broken", encoding="utf-8")
        code, out, _ = _run(capsys, "pack", "--dry-run")
        assert code == 0
        assert f"cannot read the record: {lock}" in out and "without their source" in out

    def test_skipped_links_are_reported(
        self, downloaded: Path, tmp_path: Path, capsys: Any
    ) -> None:
        (tmp_path / "secret").write_text("x", encoding="utf-8")
        (downloaded / "dats" / "fbneo" / "notes.dat").symlink_to(tmp_path / "secret")
        code, out, _ = _run(capsys, "pack", "--dry-run")
        assert code == 0 and "2 file(s)" in out
        assert "skipped: dats/fbneo/notes.dat (symbolic link)" in out
        code, out, _ = _run(capsys, "pack", "--out", str(tmp_path / "b"))
        assert code == 0 and "skipped: dats/fbneo/notes.dat (symbolic link)" in out
        assert not (tmp_path / "b" / "dats" / "fbneo" / "notes.dat").exists()

    def test_pack_to_a_folder(self, downloaded: Path, tmp_path: Path, capsys: Any) -> None:
        dest = tmp_path / "meu-backup"
        code, out, _ = _run(capsys, "pack", "--out", str(dest))
        assert code == 0 and "✓ checked" in out and "Nothing was sent" in out
        manifest = json.loads((dest / "MANIFEST.json").read_text(encoding="utf-8"))
        assert manifest["totals"]["files"] == 2
        assert (dest / "dats" / "fbneo" / "A.dat").read_bytes() == b"<datafile/>"

    def test_default_folder_is_inside_base_dir(self, downloaded: Path, capsys: Any) -> None:
        code, out, _ = _run(capsys, "pack")
        assert code == 0
        (made,) = (downloaded / "archive").iterdir()
        assert made.name.startswith("emupipeline-backup-") and (made / "MANIFEST.json").is_file()
        assert str(made) in out

    def test_nothing_downloaded(self, config_factory: Any, capsys: Any) -> None:
        config_factory()
        code, out, _ = _run(capsys, "pack")
        assert code == 0 and "Nothing is downloaded yet" in out

    def test_existing_folder_is_refused(
        self, downloaded: Path, tmp_path: Path, capsys: Any
    ) -> None:
        dest = tmp_path / "busy"
        dest.mkdir()
        (dest / "x").write_text("x", encoding="utf-8")
        code, _, err = _run(capsys, "pack", "--out", str(dest))
        assert code == 2 and "exists" in err

    def test_refused_while_another_run_holds_the_lock(
        self, downloaded: Path, tmp_path: Path, capsys: Any
    ) -> None:
        with runlock.hold(downloaded, "run in the panel"):
            code, _, err = _run(capsys, "pack", "--out", str(tmp_path / "b"))
        assert code == 2 and "run in the panel" in err

    def test_not_enough_space(
        self, downloaded: Path, tmp_path: Path, capsys: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(space, "free_bytes", lambda p: 0)
        code, _, err = _run(capsys, "pack", "--out", str(tmp_path / "b"))
        assert code == 2 and "no disk space" in err

    def test_a_pack_that_does_not_verify_is_reported(
        self, downloaded: Path, tmp_path: Path, capsys: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from emupipeline.archive import pack as pack_mod

        monkeypatch.setattr(pack_mod, "verify", lambda out: ["changed: dats/fbneo/A.dat"])
        code, _, err = _run(capsys, "pack", "--out", str(tmp_path / "b"))
        assert code == 2 and "changed: dats/fbneo/A.dat" in err

    def test_nothing_configured(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
    ) -> None:
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        code, _, err = _run(capsys, "pack")
        assert code == 2 and "Settings" in err


class TestVerify:
    def test_ok_and_broken(self, downloaded: Path, tmp_path: Path, capsys: Any) -> None:
        dest = tmp_path / "b"
        _run(capsys, "pack", "--out", str(dest))
        code, out, _ = _run(capsys, "verify", str(dest))
        assert code == 0 and "✓ 2 file(s) checked" in out
        (dest / "dats" / "fbneo" / "A.dat").unlink()
        code, out, err = _run(capsys, "verify", str(dest))
        assert code == 1 and "missing: dats/fbneo/A.dat" in err

    def test_not_a_pack(self, tmp_path: Path, capsys: Any) -> None:
        code, _, err = _run(capsys, "verify", str(tmp_path))
        assert code == 2 and "MANIFEST.json" in err
