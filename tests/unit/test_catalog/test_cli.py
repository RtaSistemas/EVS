"""Tests for emupipeline.catalog.cli (command `emupipeline catalog`)."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from emupipeline.catalog import cli as catalog_cli
from emupipeline.catalog import scanner as scanner_mod
from emupipeline.catalog.volume import VolumeInfo

from .conftest import TETRIS, write_dat

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _no_findmnt() -> Any:
    with patch.object(scanner_mod, "volume_info", return_value=VolumeInfo(None, None, None, None)):
        yield


def run(*argv: str) -> int:
    return catalog_cli.main(list(argv))


class TestCommands:
    def test_full_flow(self, tmp_path: Path, library: Path, capsys: Any) -> None:
        db = str(tmp_path / "c.db")
        dat = write_dat(tmp_path / "gb.dat", "Nintendo - Game Boy", {"T": [("t.gb", TETRIS)]})

        assert run("--db", db, "init") == 0
        assert run("--db", db, "import-dat", str(dat)) == 0
        assert "imported" in capsys.readouterr().out
        assert run("--db", db, "import-dat", str(dat)) == 0
        assert "no change" in capsys.readouterr().out

        assert run("--db", db, "scan", str(library), "--device", "steamdeck") == 0
        out = capsys.readouterr().out
        assert "New 4" in out and "steamdeck" in out

        assert run("--db", db, "devices") == 0
        assert "steamdeck" in capsys.readouterr().out

        assert run("--db", db, "status") == 0
        out = capsys.readouterr().out
        assert "Nintendo - Game Boy" in out and "100%" in out

    def test_dry_run_creates_no_catalog(self, tmp_path: Path, library: Path, capsys: Any) -> None:
        db = tmp_path / "c.db"
        assert run("--db", str(db), "scan", str(library), "--device", "d", "--dry-run") == 0
        assert "SIMULATION" in capsys.readouterr().out
        assert not db.exists()

    def test_bad_dat_returns_error(self, tmp_path: Path, capsys: Any) -> None:
        bad = tmp_path / "bad.dat"
        bad.write_text("<datafile>", encoding="utf-8")
        assert run("--db", str(tmp_path / "c.db"), "import-dat", str(bad)) == 1
        assert "bad.dat" in capsys.readouterr().err

    def test_scan_missing_folder(self, tmp_path: Path, capsys: Any) -> None:
        assert (
            run("--db", str(tmp_path / "c.db"), "scan", str(tmp_path / "x"), "--device", "d") == 2
        )
        assert "Cannot find" in capsys.readouterr().err

    def test_scan_refused_while_another_scan_holds_the_catalog(
        self, tmp_path: Path, library: Path, capsys: Any
    ) -> None:
        """The panel runs the same command: the lock of the terminal is valid for the two."""
        import fcntl
        import os

        db = tmp_path / "c.db"
        assert run("--db", str(db), "init") == 0
        fd = os.open(f"{db}.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert run("--db", str(db), "scan", str(library), "--device", "d") == 2
        finally:
            os.close(fd)
        assert "different scan" in capsys.readouterr().err

    def test_non_utf8_paths_are_printed_escaped(
        self, tmp_path: Path, library: Path, strict_stdio: Any
    ) -> None:
        """Before: a folder or DAT with a latin-1 name stopped the command at the print."""
        import os

        root = library.rename(library.with_name(os.fsdecode(b"games (c\xf3py)")))
        bad = tmp_path / os.fsdecode(b"bad\xe9.dat")
        bad.write_text("<datafile>", encoding="utf-8")
        with strict_stdio() as read:
            db = str(tmp_path / "c.db")
            assert run("--db", db, "scan", str(root), "--device", "d", "--dry-run") == 0
            assert run("--db", str(tmp_path / "c.db"), "import-dat", str(bad)) == 1
        out, err = read()
        assert "games (c\\xf3py)" in out
        assert "bad\\xe9.dat" in err

    def test_real_scan_of_non_utf8_names_and_listing(
        self, tmp_path: Path, library: Path, strict_stdio: Any
    ) -> None:
        """Before: the real scan failed in SQLite (surrogates not allowed)."""
        import os

        root = library.rename(library.with_name(os.fsdecode(b"games (c\xf3py)")))
        gb = root / "Emulation" / "roms" / os.fsdecode(b"gb-pok\xe9mon")
        gb.mkdir(parents=True)
        (gb / os.fsdecode(b"Pok\xe9mon.gb")).write_bytes(b"pk")
        db = str(tmp_path / "c.db")
        with strict_stdio() as read:
            assert run("--db", db, "scan", str(root), "--device", "d") == 0
            assert run("--db", db, "scan", str(root), "--device", "d") == 0
            assert run("--db", db, "devices") == 0
            assert run("--db", db, "status") == 0
        out, _err = read()
        assert "games (c\\xf3py)" in out  # devices: the folder, escaped
        assert "gbpokémon" in out  # status: the system (latin-1 read as text)

    def test_status_without_catalog(self, tmp_path: Path, capsys: Any) -> None:
        assert run("--db", str(tmp_path / "none.db"), "status") == 2
        assert "Cannot find" in capsys.readouterr().err

    def test_status_empty_and_without_dats(self, tmp_path: Path, capsys: Any) -> None:
        db = str(tmp_path / "c.db")
        run("--db", db, "init")
        capsys.readouterr()
        assert run("--db", db, "status") == 0
        out = capsys.readouterr().out
        assert "No DAT" in out and "There are no files" in out
        assert run("--db", db, "devices") == 0
        assert "No device" in capsys.readouterr().out

    def test_invalid_threads(self, tmp_path: Path, capsys: Any) -> None:
        assert run("--db", "x.db", "scan", str(tmp_path), "--device", "d", "--threads", "0") == 2


class TestSettings:
    def test_uses_config_db_and_options(self, config_factory: Any, tmp_project: Path) -> None:
        config_factory(
            {
                "catalog": {
                    "full_hash_max_mb": 5,
                    "system_aliases": {"x": "psx"},
                    "ignore_dirs": ["Junk"],
                    "ignore_extensions": ["bak"],
                    "ignore_files": ["*(Beta)*"],
                }
            }
        )
        s = catalog_cli._settings(None)
        assert s.db == tmp_project / "output" / "catalog.db"
        assert s.full_hash_max_mb == 5 and s.aliases == {"x": "psx"}
        assert "junk" in s.ignore_dirs and ".bak" in s.ignore_exts
        assert s.ignore_files == ("*(Beta)*",)

    def test_paths_catalog_db_from_config(self, config_factory: Any, tmp_project: Path) -> None:
        config_factory({"paths": {"catalog_db": str(tmp_project / "meu.db")}})
        assert catalog_cli._settings(None).db == tmp_project / "meu.db"

    @pytest.mark.parametrize("command", [["init"], ["status"], ["devices"]])
    def test_without_config_needs_db(
        self, monkeypatch: Any, tmp_path: Path, capsys: Any, command: list[str]
    ) -> None:
        """Nothing configured: code 2, as in the other cases (before, SystemExit with a text = 1)."""
        # Empty settings database: get_config() raises NotConfigured (EVS-WO-006).
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        assert catalog_cli._settings(None).db is None
        assert run(*command) == 2
        err = capsys.readouterr().err
        assert "Nothing is configured" in err and "--db" in err

    def test_invalid_config_is_reported_not_ignored(
        self, monkeypatch: Any, tmp_path: Path, capsys: Any
    ) -> None:
        """ConfigError is a SystemExit: before, it was hidden and the catalog used the defaults."""
        bad = tmp_path / "config.yaml"
        bad.write_text("videos: {crf: much}\n", encoding="utf-8")
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(bad))
        assert run("--db", str(tmp_path / "c.db"), "init") == 2
        assert "crf" in capsys.readouterr().err
        assert not (tmp_path / "c.db").exists()

    def test_missing_legacy_config_file_is_reported(
        self, monkeypatch: Any, tmp_path: Path, capsys: Any
    ) -> None:
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(tmp_path / "gone.yaml"))
        assert run("--db", str(tmp_path / "c.db"), "init") == 2
        assert "gone.yaml" in capsys.readouterr().err


class TestDispatch:
    def test_emupipeline_catalog_goes_to_catalog_cli(self, monkeypatch: Any) -> None:
        from emupipeline import cli

        monkeypatch.setattr(sys, "argv", ["emupipeline", "catalog", "devices"])
        with (
            patch.object(catalog_cli, "main", return_value=0) as main,
            pytest.raises(SystemExit) as exc,
        ):
            cli.main()
        main.assert_called_once_with(["devices"])
        assert exc.value.code == 0


class TestNothingIsSkippedInSilence:
    def test_scan_says_what_it_left_out(self, tmp_path: Path, capsys: Any) -> None:
        lib = tmp_path / "lib"
        (lib / "snes" / "titles").mkdir(parents=True)
        (lib / "snes" / "a.sfc").write_bytes(b"a")
        (lib / "snes" / "a.png").write_bytes(b"p")
        (lib / "snes" / "volta").symlink_to(lib)
        for n in range(12):
            (lib / "snes" / f"x{n}.sfc").symlink_to(tmp_path / f"nothing{n}")
        assert (
            catalog_cli.main(["--db", str(tmp_path / "c.db"), "scan", str(lib), "--device", "pc"])
            == 0
        )
        out = capsys.readouterr().out
        assert "ignored: 1 (.png 1)" in out
        assert "Skipped folders: titles 1" in out and "!titles" in out
        assert "snes/volta: " in out and "… and 3 more" in out

    def test_an_error_retried_is_shown(self, tmp_path: Path, capsys: Any) -> None:
        lib = tmp_path / "lib"
        (lib / "psx").mkdir(parents=True)
        (lib / "psx" / "f.chd").write_bytes(b"bad")
        cmd = ["--db", str(tmp_path / "c.db"), "scan", str(lib), "--device", "pc"]
        catalog_cli.main(cmd)
        capsys.readouterr()
        catalog_cli.main(cmd)
        out = capsys.readouterr().out
        assert "read again after an error 1" in out and "not a CHD" in out

    def test_zero_means_only_the_quick_fingerprint(self, config_factory: Any) -> None:
        config_factory({"catalog": {"full_hash_max_mb": 0}})
        assert catalog_cli._settings(None).full_hash_max_mb == 0

    def test_an_exclamation_mark_reads_a_default_ignored_name(self, config_factory: Any) -> None:
        config_factory(
            {"catalog": {"ignore_dirs": ["!Titles", "junk"], "ignore_extensions": ["!ogg", "bak"]}}
        )
        got = catalog_cli._settings(None)
        assert "titles" not in got.ignore_dirs and {"junk", "covers"} <= got.ignore_dirs
        assert ".ogg" not in got.ignore_exts and {".bak", ".png"} <= got.ignore_exts
