"""`emupipeline dats …`: list, download, see the status, and check the sources (EVS-WO-008)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from emupipeline.core import runlock
from emupipeline.dats.cli import main
from tests.unit.test_dats import NAME, Net, _dat, _url

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def net(monkeypatch: pytest.MonkeyPatch) -> Net:
    return Net(monkeypatch)


LISTING = "https://api.github.com/repos/finalburnneo/FBNeo/contents/dats?ref=master"
LIBRETRO = "https://api.github.com/repos/libretro/libretro-database/contents/dat?ref=master"


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


class TestList:
    def test_sources(self, capsys: Any) -> None:
        code, out, _ = _run(capsys, "list")
        assert code == 0
        for text in ("fbneo", "FinalBurn Neo", "libretro", "mame", "release-asset"):
            assert text in out

    def test_names_of_one_source(self, capsys: Any, net: Net) -> None:
        net.api[LISTING] = [{"name": NAME, "type": "file"}, {"name": "x.dat", "type": "file"}]
        code, out, _ = _run(capsys, "list", "fbneo")
        assert code == 0 and NAME in out and "x.dat" in out

    def test_unknown_source(self, capsys: Any) -> None:
        code, _, err = _run(capsys, "list", "nothing")
        assert code == 2 and "unknown DAT source: nothing" in err

    def test_remote_failure(self, capsys: Any, net: Net) -> None:
        net.fail = "no network"
        code, _, err = _run(capsys, "list", "fbneo")
        assert code == 2 and "no network" in err


class TestFetch:
    def test_default_name(
        self, config_factory: Any, tmp_project: Path, capsys: Any, net: Net
    ) -> None:
        config_factory()
        net.files[_url()] = _dat("3.0")
        code, out, _ = _run(capsys, "fetch", "fbneo")
        assert code == 0 and f"✓ new: fbneo/{NAME}" in out
        assert (tmp_project / "dats" / "fbneo" / NAME).is_file()
        assert "paths.dat_file" in out  # it tells where to point

    def test_second_time_is_unchanged_then_updated(
        self, config_factory: Any, capsys: Any, net: Net
    ) -> None:
        config_factory()
        net.files[_url()] = _dat("1")
        _run(capsys, "fetch", "fbneo")
        assert "no change" in _run(capsys, "fetch", "fbneo")[1]
        net.files[_url()] = _dat("2")
        assert "updated" in _run(capsys, "fetch", "fbneo")[1]

    def test_named_files_and_match(self, config_factory: Any, capsys: Any, net: Net) -> None:
        from urllib.parse import quote

        config_factory()
        net.api[LIBRETRO] = [
            {"name": "Sony - PlayStation.dat", "type": "file"},
            {"name": "Sony - PlayStation 2.dat", "type": "file"},
            {"name": "Nintendo - SNES.dat", "type": "file"},
        ]
        base = "https://raw.githubusercontent.com/libretro/libretro-database/master/dat/"
        for n in ("Sony - PlayStation.dat", "Sony - PlayStation 2.dat", "Nintendo - SNES.dat"):
            net.files[base + quote(n)] = _dat()
        code, out, _ = _run(capsys, "fetch", "libretro", "Nintendo - SNES.dat")
        assert code == 0 and out.count("✓ new") == 1
        code, out, _ = _run(capsys, "fetch", "libretro", "--match", "sony")
        assert code == 0 and out.count("✓ new") == 2

    def test_libretro_needs_a_name_or_match(self, config_factory: Any, capsys: Any) -> None:
        config_factory()
        code, _, err = _run(capsys, "fetch", "libretro")
        assert code == 2 and "give the name" in err

    def test_match_without_hits(self, config_factory: Any, capsys: Any, net: Net) -> None:
        config_factory()
        net.api[LIBRETRO] = [{"name": "a.dat", "type": "file"}]
        code, _, err = _run(capsys, "fetch", "libretro", "--match", "zzz")
        assert code == 2 and "no name contains 'zzz'" in err

    def test_match_is_capped(self, config_factory: Any, capsys: Any, net: Net) -> None:
        config_factory()
        net.api[LIBRETRO] = [{"name": f"s{n}.dat", "type": "file"} for n in range(26)]
        code, _, err = _run(capsys, "fetch", "libretro", "--match", "s")
        assert code == 2 and "26 files" in err and "the maximum is 25" in err

    def test_a_bad_file_is_reported_and_the_others_continue(
        self, config_factory: Any, capsys: Any, net: Net
    ) -> None:
        config_factory()
        from urllib.parse import quote

        base = "https://raw.githubusercontent.com/libretro/libretro-database/master/dat/"
        net.files[base + quote("a.dat")] = b"<html/>"
        net.files[base + quote("b.dat")] = _dat()
        code, out, err = _run(capsys, "fetch", "libretro", "a.dat", "b.dat")
        assert code == 2
        assert "✗ a.dat" in err and "not a valid DAT" in err
        assert "✓ new: libretro/b.dat" in out

    def test_unknown_source_and_bad_name(self, config_factory: Any, capsys: Any) -> None:
        config_factory()
        assert _run(capsys, "fetch", "nothing")[0] == 2
        code, _, err = _run(capsys, "fetch", "fbneo", "../x.dat")
        assert code == 2 and "name is not valid" in err

    def test_refused_while_another_run_holds_the_lock(
        self, config_factory: Any, tmp_project: Path, capsys: Any, net: Net
    ) -> None:
        config_factory()
        net.files[_url()] = _dat()
        with runlock.hold(tmp_project, "run in the panel"):
            code, _, err = _run(capsys, "fetch", "fbneo")
        assert code == 2 and "run in the panel" in err and net.asked == []

    def test_not_enough_space(
        self, config_factory: Any, capsys: Any, net: Net, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from emupipeline.core import space

        config_factory()
        net.files[_url()] = _dat()
        monkeypatch.setattr(space, "free_bytes", lambda p: 0)
        code, _, err = _run(capsys, "fetch", "fbneo")
        assert code == 2 and "no disk space" in err

    def test_nothing_configured(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
    ) -> None:
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        code, _, err = _run(capsys, "fetch", "fbneo")
        assert code == 2 and "Settings" in err


class TestStatusAndCheck:
    def test_empty_status(self, config_factory: Any, capsys: Any) -> None:
        config_factory()
        code, out, _ = _run(capsys, "status")
        assert code == 0 and "No DAT is downloaded yet" in out

    def test_status_table(
        self, config_factory: Any, tmp_project: Path, capsys: Any, net: Net
    ) -> None:
        config_factory()
        net.files[_url()] = _dat("9.9")
        _run(capsys, "fetch", "fbneo")
        code, out, _ = _run(capsys, "status")
        assert code == 0 and NAME in out and "9.9" in out and "ok" in out
        (tmp_project / "dats" / "fbneo" / NAME).write_bytes(b"x")
        code, out, _ = _run(capsys, "status")
        assert code == 1 and "changed" in out  # integrity failure: exit code 1

    def test_check_all_sources(self, config_factory: Any, capsys: Any, net: Net) -> None:
        config_factory()
        net.api[LISTING] = [{"name": NAME, "type": "file"}]
        net.api[LIBRETRO] = [{"name": "a.dat", "type": "file"}]
        net.assets = (
            {"tag_name": "mame0271"},
            {"name": "mame0271lx.zip", "browser_download_url": "https://x"},
        )
        code, out, _ = _run(capsys, "check")
        assert code == 0 and out.count("✓") == 3
        net.assets = None
        code, out, _ = _run(capsys, "check")
        assert code == 1 and "✗ mame" in out

    def test_check_one_source(self, config_factory: Any, capsys: Any, net: Net) -> None:
        config_factory()
        net.fail = "no network"
        code, out, _ = _run(capsys, "check", "fbneo")
        assert code == 1 and "✗ fbneo" in out and "no network" in out and "libretro" not in out


def test_status_with_a_bad_lock_entry(
    config_factory: Any, tmp_project: Path, capsys: Any, net: Net
) -> None:
    import json

    config_factory()
    net.files[_url()] = _dat("9.9")
    _run(capsys, "fetch", "fbneo")
    lock = tmp_project / "dats" / "dats.lock.json"
    data = json.loads(lock.read_text(encoding="utf-8"))
    data["entries"]["damaged"] = {"name": "x"}
    lock.write_text(json.dumps(data), encoding="utf-8")
    code, out, err = _run(capsys, "status")
    assert code == 1 and err == ""
    assert NAME in out and "not valid" in out
    assert "damaged: a record in dats.lock.json is not valid (source is missing)" in out
