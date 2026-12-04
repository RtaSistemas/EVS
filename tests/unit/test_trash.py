"""Testes da lixeira (core/trash.py, core/state.py, emupipeline trash) — WO-001 T2."""

from __future__ import annotations

import errno
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from emupipeline.core import trash as trash_mod
from emupipeline.core.hashing import file_sha256
from emupipeline.core.trash import Trash, TrashError, list_runs, purge, restore
from emupipeline.core.verify import Verified

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

# WebP de verdade (o Clean decodifica antes de descartar o original — WO-001 T3).
_VALID_WEBP = (_FIXTURES / "valid.webp").read_bytes()


def _file(path: Path, data: bytes = b"conteudo original") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _manifest(run_dir: Path) -> list[dict]:
    lines = (run_dir / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines]


class TestDiscard:
    def test_moves_into_base_trash_and_records(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "images" / "sf2.png")
        digest = file_sha256(src)
        t = Trash(base, "20261204-010101-aaaaaa")

        held = t.discard(src, step="Clean", reason="convertido")

        assert not src.exists()
        assert held == base / ".emupipeline-trash" / t.run_id / "files" / "images" / "sf2.png"
        assert held is not None and file_sha256(held) == digest
        (entry,) = _manifest(base / ".emupipeline-trash" / t.run_id)
        assert entry["source"] == str(src)
        assert entry["sha256"] == digest
        assert entry["step"] == "Clean"
        assert entry["size"] == len(b"conteudo original")
        assert t.summary.files == 1
        assert t.summary.bytes == entry["size"]

    def test_file_in_home_goes_to_xdg_trash(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        base.mkdir()
        src = _file(Path.home() / "Emulation" / "videos" / "intro.mp4")
        held = Trash(base, "r1").discard(src, step="Optimize", reason="x")
        xdg = Path.home().parent / "xdg" / "data"  # ver conftest: XDG_DATA_HOME
        assert held is not None
        assert held.is_relative_to(xdg / "emupipeline" / "trash" / "r1" / "files")
        assert held.name == "intro.mp4"

    def test_external_disk_uses_its_own_volume_root(self, tmp_path: Path) -> None:
        """HD externo: a lixeira fica no próprio HD, nada é copiado para outro disco."""
        base = tmp_path / "base"
        base.mkdir()
        hd = tmp_path / "hd"
        src = _file(hd / "roms" / "psx" / "game.bin")

        def device(p: Path) -> int:
            return 2 if Path(p).is_relative_to(hd) else 1

        with (
            patch.object(trash_mod, "_device", device),
            patch.object(trash_mod, "volume_root", lambda p: hd),
        ):
            held = Trash(base, "r1").discard(src, step="Compress", reason="x")
        assert held == hd / ".emupipeline-trash" / "r1" / "files" / "roms" / "psx" / "game.bin"

    def test_no_candidate_on_same_disk_uses_folder_of_file(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        base.mkdir()
        src = _file(tmp_path / "solto" / "a.iso")
        with patch.object(trash_mod, "_device", lambda p: 7 if Path(p) == src else 1):
            held = Trash(base, "r1").discard(src, step="s", reason="x")
        assert held == tmp_path / "solto" / ".emupipeline-trash" / "r1" / "files" / "a.iso"

    def test_cross_device_error_keeps_source(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        exdev = OSError(errno.EXDEV, "Invalid cross-device link")
        with patch.object(Path, "replace", side_effect=exdev), pytest.raises(TrashError):
            Trash(base, "r1").discard(src, step="s", reason="x")
        assert src.read_bytes() == b"conteudo original"

    def test_same_file_twice_gets_suffix(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        first = t.discard(_file(base / "a.png", b"1"), step="s", reason="x")
        second = t.discard(_file(base / "a.png", b"2"), step="s", reason="x")
        assert first is not None and second is not None
        assert first.read_bytes() == b"1"
        assert second.name == "a.png.1"

    def test_permanent_mode_deletes_but_records(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        t = Trash(base, "r1", delete_mode="permanent")
        assert t.discard(src, step="s", reason="x") is None
        assert not src.exists()
        (entry,) = _manifest(base / ".emupipeline-trash" / "r1")
        assert entry["trash_path"] is None
        assert entry["mode"] == "permanent"
        assert t.summary.permanent == 1

    def test_invalid_mode_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="delete_mode"):
            Trash(tmp_path, "r1", delete_mode="shred")


class TestRestore:
    def test_restores_byte_identical(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        srcs = [_file(base / "imgs" / f"{n}.png", n.encode() * 50) for n in ("a", "b")]
        digests = [file_sha256(p) for p in srcs]
        t = Trash(base, "r1")
        for p in srcs:
            t.discard(p, step="s", reason="x")

        res = restore(base, "r1")

        assert sorted(res.restored) == sorted(str(p) for p in srcs)
        assert [file_sha256(p) for p in srcs] == digests
        assert restore(base, "r1").already == res.restored  # segunda vez: nada a fazer

    def test_dry_run_moves_nothing(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        Trash(base, "r1").discard(src, step="s", reason="x")
        res = restore(base, "r1", dry_run=True)
        assert res.restored == [str(src)]
        assert not src.exists()

    def test_existing_file_is_not_overwritten(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.mp4", b"antigo")
        Trash(base, "r1").discard(src, step="s", reason="x")
        src.write_bytes(b"novo")
        res = restore(base, "r1")
        assert res.conflicts == [str(src)]
        assert src.read_bytes() == b"novo"

    def test_replace_existing_sends_current_to_trash(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.mp4", b"antigo")
        Trash(base, "r1").discard(src, step="s", reason="x")
        src.write_bytes(b"novo")
        res = restore(base, "r1", replace_existing=True)
        assert res.replaced == [str(src)]
        assert src.read_bytes() == b"antigo"
        swap = [r for r in list_runs(base) if r.run_id.startswith("restore-r1-")]
        assert len(swap) == 1
        assert swap[0].files == 1  # o "novo" está guardado, também restaurável

    def test_changed_trash_file_is_not_restored(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        held = Trash(base, "r1").discard(src, step="s", reason="x")
        assert held is not None
        held.write_bytes(b"adulterado")
        res = restore(base, "r1")
        assert res.corrupt == [str(src)]
        assert not src.exists()

    def test_unknown_run(self, tmp_path: Path) -> None:
        with pytest.raises(TrashError, match="não encontrada"):
            restore(tmp_path, "nao-existe")


class TestListAndPurge:
    def _age(self, base: Path, run_id: str, created: str) -> None:
        from emupipeline.core import state

        with state.connect(base) as conn:
            conn.execute("UPDATE trash_dirs SET created = ? WHERE run_id = ?", (created, run_id))

    def test_list_counts_and_sizes(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        t.discard(_file(base / "a", b"12345"), step="s", reason="x")
        t.discard(_file(base / "b", b"123"), step="s", reason="x")
        (info,) = list_runs(base)
        assert (info.run_id, info.files, info.bytes) == ("r1", 2, 8)

    def test_disconnected_disk_is_reported(self, tmp_path: Path) -> None:
        import shutil

        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        run_dir = base / ".emupipeline-trash" / "r1"
        shutil.move(str(run_dir), str(tmp_path / "desligado"))
        (info,) = list_runs(base)
        assert info.missing_dirs == [run_dir]

    def test_purge_only_old_runs(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        Trash(base, "velho").discard(_file(base / "a"), step="s", reason="x")
        Trash(base, "novo").discard(_file(base / "b"), step="s", reason="x")
        self._age(base, "velho", "2020-01-01T00:00:00")

        assert [r.run_id for r in purge(base, older_than_days=30, dry_run=True)] == ["velho"]
        assert (base / ".emupipeline-trash" / "velho").exists()

        purged = purge(base, older_than_days=30)

        assert [r.run_id for r in purged] == ["velho"]
        assert not (base / ".emupipeline-trash" / "velho").exists()
        assert [r.run_id for r in list_runs(base)] == ["novo"]

    def test_newer_state_db_is_refused(self, tmp_path: Path) -> None:
        import sqlite3

        from emupipeline.core import state

        path = state.state_path(tmp_path)
        path.parent.mkdir(parents=True)
        with sqlite3.connect(path) as conn:
            conn.execute("PRAGMA user_version = 99")
        with pytest.raises(state.StateError, match="mais nova"), state.connect(tmp_path):
            pass


# ---------------------------------------------------------------------------
# Steps destrutivos: NORMAL → lixeira → restore → originais idênticos
# ---------------------------------------------------------------------------


class TestStepsUseTrash:
    def _restore_all(self, base: Path) -> list[str]:
        (info,) = [r for r in list_runs(base) if not r.run_id.startswith("restore-")]
        res = restore(base, info.run_id)
        assert not res.conflicts and not res.corrupt
        return res.restored

    def test_clean(self, config_factory, tmp_project: Path, fake_magick) -> None:
        config_factory()
        from emupipeline.steps.step_clean import OriginalCleaner

        out = tmp_project / "output" / "images"
        png = _file(out / "sf2.png", b"PNG" * 40)
        _file(out / "sf2.webp", _VALID_WEBP)
        digest = file_sha256(png)
        OriginalCleaner(confirmed=True).run()
        assert not png.exists()
        assert self._restore_all(tmp_project) == [str(png)]
        assert file_sha256(png) == digest

    def test_compress_cue_and_bin(self, config_factory, tmp_project: Path) -> None:
        config_factory({"compress": {"delete_original": True}})
        from emupipeline.steps.step_compress import RomCompressor

        ps1 = tmp_project / "source" / "roms" / "ps1"
        bin_ = _file(ps1 / "game.bin", b"B" * 3000)
        cue = _file(ps1 / "game.cue", b'FILE "game.bin" BINARY\n')
        digests = {p: file_sha256(p) for p in (bin_, cue)}
        rc = RomCompressor()

        def fake_compress(fmt, src, dest, **kw):
            dest.write_bytes(b"C" * 1000)
            return True

        with (
            patch("emupipeline.steps.step_compress.binary_path", return_value="/usr/bin/true"),
            patch.object(rc, "_compress", side_effect=fake_compress),
            patch(
                "emupipeline.steps.step_compress.verify.disc_image",
                return_value=Verified(),
            ),
        ):
            rc.run()
        assert not bin_.exists() and not cue.exists()
        assert rc.trashed_bytes == 3000 + len(b'FILE "game.bin" BINARY\n')
        self._restore_all(tmp_project)
        assert {p: file_sha256(p) for p in (bin_, cue)} == digests

    def _optimize(self, config_factory, tmp_project: Path, name: str) -> tuple[Path, str]:
        from tests.conftest import FakePrograms

        videos = tmp_project / "source" / "videos"
        src = _file(videos / name, b"VIDEO-ORIGINAL" * 100)
        digest = file_sha256(src)
        config_factory({"videos": {"delete_original": True, "extensions": [".mkv", ".mp4"]}})
        from emupipeline.steps.step_optimize import VideoOptimizer

        opt = VideoOptimizer()
        programs = FakePrograms()
        programs.on("ffprobe", out="h264\n")
        programs.on("ffmpeg", lambda cmd: Path(cmd[-1]).write_bytes(b"NOVO" * 50) and None)

        with (
            patch("emupipeline.core.exec.subprocess.run", programs),
            patch("emupipeline.steps.step_optimize.verify.video", return_value=Verified()),
        ):
            opt.run()
        assert opt.get_stats().get("optimized") == 1
        return src, digest

    def test_optimize_other_container(self, config_factory, tmp_project: Path) -> None:
        src, digest = self._optimize(config_factory, tmp_project, "intro.mkv")
        assert not src.exists()
        assert src.with_suffix(".mp4").read_bytes() == b"NOVO" * 50
        self._restore_all(tmp_project)
        assert file_sha256(src) == digest

    def test_optimize_mp4_in_place_keeps_original_in_trash(
        self, config_factory, tmp_project: Path
    ) -> None:
        src, digest = self._optimize(config_factory, tmp_project, "intro.mp4")
        assert src.read_bytes() == b"NOVO" * 50  # substituído no lugar
        (info,) = list_runs(tmp_project)
        res = restore(tmp_project, info.run_id)
        assert res.conflicts == [str(src)]  # não sobrescreve sem pedir
        res = restore(tmp_project, info.run_id, replace_existing=True)
        assert file_sha256(src) == digest

    def test_organize_overwrite(self, config_factory, tmp_project: Path, sample_dat: Path) -> None:
        config_factory({"images": {"overwrite": True, "organization_mode": "flat"}})
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        org = ImageOrganizer()
        org._dat = DatMaster(sample_dat)
        out = tmp_project / "output" / "images"
        old = _file(out / "sf2.png", b"IMAGEM-ANTIGA")
        digest = file_sha256(old)
        src = _file(tmp_project / "source" / "images" / "sf2.png", b"IMAGEM-NOVA")
        assert org._match_and_place(src, out) == "copied"
        assert old.read_bytes() == b"IMAGEM-NOVA"
        (info,) = list_runs(tmp_project)
        restore(tmp_project, info.run_id, replace_existing=True)
        assert file_sha256(old) == digest


# ---------------------------------------------------------------------------
# Resumo da execução e comando `emupipeline trash`
# ---------------------------------------------------------------------------


class TestSummaryAndCli:
    def test_pipeline_reports_trash(self, config_factory, tmp_project: Path) -> None:
        from emupipeline.core.execution_mode import ExecutionMode
        from emupipeline.core.pipeline import Pipeline
        from emupipeline.core.registry import get_step

        config_factory()
        target = _file(tmp_project / "output" / "lixo.txt", b"12345")

        def fake_run(self, **kw) -> None:
            self.discard(target, reason="teste")

        with patch.object(get_step("kpi_report"), "run", fake_run):
            result = Pipeline([get_step("kpi_report")], ExecutionMode.NORMAL).run()
        assert result.trash["files"] == 1
        assert result.trash["bytes"] == 5
        assert result.run_id
        restore(tmp_project, result.run_id)
        assert target.read_bytes() == b"12345"

    def test_summary_line(self) -> None:
        from emupipeline.core.pipeline import trash_summary_line

        assert trash_summary_line(0, 0, 0, "r") is None
        line = trash_summary_line(3, 2048, 0, "r1")
        assert line is not None
        assert "3 arquivo(s) na lixeira (2.0 KB)" in line
        assert "emupipeline trash restore r1" in line

    def test_cli_list_restore_purge(self, config_factory, tmp_project: Path, capsys) -> None:
        from emupipeline.trash.cli import main

        config_factory()
        src = _file(tmp_project / "a.png", b"x" * 10)
        Trash(tmp_project, "20200101-000000-abcdef").discard(src, step="s", reason="x")

        assert main(["list"]) == 0
        assert "20200101-000000-abcdef" in capsys.readouterr().out

        assert main(["restore", "20200101-000000-abcdef", "--dry-run"]) == 0
        assert "Restauraria" in capsys.readouterr().out
        assert not src.exists()

        assert main(["restore", "20200101-000000-abcdef"]) == 0
        assert src.exists()

        Trash(tmp_project, "velho").discard(src, step="s", reason="x")
        from emupipeline.core import state

        with state.connect(tmp_project) as conn:
            conn.execute("UPDATE trash_dirs SET created = '2020-01-01T00:00:00'")
        assert main(["purge", "--older-than", "1"]) == 0
        assert "Apagado: velho" in capsys.readouterr().out
        assert main(["restore", "nao-existe"]) == 2


class TestRemainingBranches:
    """Ramos de erro e casos raros: a meta de trash.py é 100% (WO-001 T14)."""

    def test_discard_refuses_directory(self, tmp_path: Path) -> None:
        (tmp_path / "pasta").mkdir()
        with pytest.raises(TrashError, match="Não é um arquivo"):
            Trash(tmp_path, "r1").discard(tmp_path / "pasta", step="s", reason="x")

    def test_unreadable_candidate_is_skipped(self, tmp_path: Path) -> None:
        from emupipeline.core import trash as trash_mod

        base = tmp_path / "base"
        # Numa subpasta: a lixeira de reserva (pasta do arquivo) não pode ser a do base_dir.
        src = _file(base / "sub" / "a.png")
        real = trash_mod._device

        def device(path: Path) -> int:
            if Path(path) == base:  # a lixeira do base_dir "some" (ex.: permissão)
                raise OSError("sem acesso")
            return real(path)

        with patch.object(trash_mod, "_device", device):
            root, _ = Trash(base, "r1").root_for(src)
        assert root != base / ".emupipeline-trash"

    def test_permanent_entries_are_listed_and_not_restored(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        Trash(base, "r1", delete_mode="permanent").discard(src, step="s", reason="x")
        manifest = base / ".emupipeline-trash" / "r1" / "manifest.jsonl"
        manifest.write_text(manifest.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        (info,) = list_runs(base)
        assert (info.permanent, info.files) == (1, 0)
        assert restore(base, "r1").permanent == [str(src)]

    def test_run_dir_without_manifest(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        (base / ".emupipeline-trash" / "r1" / "manifest.jsonl").unlink()
        (info,) = list_runs(base)
        assert info.files == 0

    def test_replace_existing_dry_run_touches_nothing(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.mp4", b"antigo")
        Trash(base, "r1").discard(src, step="s", reason="x")
        src.write_bytes(b"novo")
        res = restore(base, "r1", replace_existing=True, dry_run=True)
        assert res.replaced == res.restored == [str(src)]
        assert src.read_bytes() == b"novo"
        assert [r.run_id for r in list_runs(base)] == ["r1"]

    def test_purge_refuses_unexpected_folder(self, tmp_path: Path) -> None:
        from emupipeline.core import state

        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        odd = tmp_path / "meus-arquivos"
        odd.mkdir()
        with state.connect(base) as conn:
            conn.execute(
                "UPDATE trash_dirs SET trash_dir = ?, created = ?",
                (str(odd), "2020-01-01T00:00:00"),
            )
        with pytest.raises(TrashError, match="Recusei apagar"):
            purge(base, older_than_days=1)
        assert odd.exists()

    def test_other_move_error_keeps_source(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        with (
            patch.object(Path, "replace", side_effect=PermissionError("negado")),
            pytest.raises(TrashError, match="Não consegui mover"),
        ):
            Trash(base, "r1").discard(src, step="s", reason="x")
        assert src.read_bytes() == b"conteudo original"

    def test_replace_existing_uses_one_swap_run(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        srcs = [_file(base / f"{n}.mp4", b"antigo") for n in ("a", "b")]
        t = Trash(base, "r1")
        for p in srcs:
            t.discard(p, step="s", reason="x")
            p.write_bytes(b"novo")
        res = restore(base, "r1", replace_existing=True)
        assert sorted(res.replaced) == sorted(str(p) for p in srcs)
        swaps = [r for r in list_runs(base) if r.run_id.startswith("restore-")]
        assert len(swaps) == 1 and swaps[0].files == 2


class TestMutationGaps:
    """Lacunas achadas pelo teste de mutação (EVS-WO-003 T15): cada teste mata mutantes."""

    def test_volume_root_stops_at_the_mount_point(self, tmp_path: Path) -> None:
        hd = tmp_path / "hd"
        (hd / "a" / "b").mkdir(parents=True)
        with patch.object(trash_mod.os.path, "ismount", lambda p: Path(p) in (hd, Path("/"))):
            assert trash_mod.volume_root(hd / "a" / "b") == hd.resolve()

    def test_xdg_data_home_default(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)
        monkeypatch.setenv("HOME", str(tmp_path))
        assert trash_mod._xdg_data_home() == tmp_path / ".local" / "share"

    def test_summary_dict_and_counters(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        t.discard(_file(base / "a", b"12345"), step="s", reason="x")
        t.discard(_file(base / "b", b"123"), step="s", reason="x")
        assert t.summary.to_dict() == {
            "files": 2,
            "bytes": 8,
            "permanent": 0,
            "trash_dirs": [str(base / ".emupipeline-trash" / "r1")],
        }
        p = Trash(base, "r2", delete_mode="permanent")
        p.discard(_file(base / "c"), step="s", reason="x")
        p.discard(_file(base / "d"), step="s", reason="x")
        assert (p.summary.files, p.summary.permanent, p.summary.bytes) == (2, 2, 0)

    def test_folder_fallback_is_per_folder(self, tmp_path: Path) -> None:
        """Sem lixeira no mesmo disco: cada pasta tem a sua (o cache não mistura pastas)."""
        base = tmp_path / "base"
        base.mkdir()
        a, b = _file(tmp_path / "x" / "a.iso"), _file(tmp_path / "y" / "b.iso")
        with patch.object(trash_mod, "_device", lambda p: 7 if Path(p) in (a, b) else 1):
            t = Trash(base, "r1")
            held_a = t.discard(a, step="s", reason="x")
            held_b = t.discard(b, step="s", reason="x")
        assert held_a == tmp_path / "x" / ".emupipeline-trash" / "r1" / "files" / "a.iso"
        assert held_b == tmp_path / "y" / ".emupipeline-trash" / "r1" / "files" / "b.iso"

    def test_unusable_candidate_moves_on_to_the_next(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "sub" / "a.png")
        bad, good = tmp_path / "bad" / "trash", tmp_path / "good" / "trash"
        (tmp_path / "good").mkdir()
        real = trash_mod._device

        def device(p: Path) -> int:
            if Path(p).is_relative_to(tmp_path / "bad") or Path(p) == tmp_path:
                raise OSError("sem acesso")
            return real(p)

        t = Trash(base, "r1")
        with (
            patch.object(trash_mod, "_device", device),
            patch.object(t, "_candidates", lambda p: [(bad, base), (good, base)]),
        ):
            assert t.root_for(src) == (good, base)

    def test_dangling_symlink_is_moved_without_hash(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        base.mkdir()
        link = base / "link.png"
        link.symlink_to(base / "nao-existe.png")
        held = Trash(base, "r1").discard(link, step="s", reason="x")
        assert held is not None and held.is_symlink()
        (entry,) = _manifest(base / ".emupipeline-trash" / "r1")
        assert entry["sha256"] == ""

    def test_cross_device_message(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        exdev = OSError(errno.EXDEV, "Invalid cross-device link")
        with patch.object(Path, "replace", side_effect=exdev), pytest.raises(TrashError) as info:
            Trash(base, "r1").discard(src, step="s", reason="x")
        assert str(info.value) == (
            f"{src} e a lixeira {base / '.emupipeline-trash'} estão em discos diferentes; "
            "o arquivo não foi alterado."
        )

    def test_manifest_fields_are_readable(self, tmp_path: Path) -> None:
        import re

        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="convertido à mão")
        run_dir = base / ".emupipeline-trash" / "r1"
        (entry,) = _manifest(run_dir)
        assert entry["reason"] == "convertido à mão"
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", entry["time"])
        # Legível por gente: acento escrito como acento, não \u00e0.
        assert "convertido à mão" in (run_dir / "manifest.jsonl").read_text(encoding="utf-8")

    def test_free_name_counts_up_and_reserves(self, tmp_path: Path) -> None:
        t = Trash(tmp_path, "r1")
        wanted = tmp_path / "files" / "a.png"
        names = [t._free_name(wanted).name for _ in range(3)]
        assert names == ["a.png", "a.png.1", "a.png.2"]
        other = tmp_path / "files" / "b.png"
        _file(other)  # já existe no disco, sem reserva
        assert Trash(tmp_path, "r2")._free_name(other).name == "b.png.1"


class TestMutationGapsListRestorePurge:
    """Lista, restauração e limpeza (EVS-WO-003 T15)."""

    def test_list_is_newest_first_and_survives_a_missing_dir(self, tmp_path: Path) -> None:
        import shutil

        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a", b"123"), step="s", reason="x")
        Trash(base, "r2").discard(_file(base / "b"), step="s", reason="x")
        shutil.rmtree(base / ".emupipeline-trash" / "r2")  # o mais novo sumiu
        runs = list_runs(base)
        assert [r.run_id for r in runs] == ["r2", "r1"]
        assert (runs[1].files, runs[1].bytes) == (1, 3)

    def test_list_counts_permanent_and_entries_without_size(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        p = Trash(base, "r1", delete_mode="permanent")
        p.discard(_file(base / "a"), step="s", reason="x")
        p.discard(_file(base / "b"), step="s", reason="x")
        t = Trash(base, "r2")
        t.discard(_file(base / "c"), step="s", reason="x")
        manifest = base / ".emupipeline-trash" / "r2" / "manifest.jsonl"
        (entry,) = _manifest(manifest.parent)
        del entry["size"]
        manifest.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        info = {r.run_id: r for r in list_runs(base)}
        assert info["r1"].permanent == 2
        assert (info["r2"].files, info["r2"].bytes) == (1, 0)

    def test_restore_reports_missing_dirs(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        hd = tmp_path / "hd"
        src = _file(hd / "b")
        with (
            patch.object(trash_mod, "_device", lambda p: 2 if Path(p).is_relative_to(hd) else 1),
            patch.object(trash_mod, "volume_root", lambda p: hd),
        ):
            Trash(base, "r1").discard(src, step="s", reason="x")
        import shutil

        shutil.rmtree(hd / ".emupipeline-trash")  # HD desligado
        res = restore(base, "r1")
        assert res.missing_dirs == [str(hd / ".emupipeline-trash" / "r1")]
        assert res.restored == [str(base / "a")]

    @pytest.mark.parametrize("first", ["permanent", "conflict", "corrupt"])
    def test_one_skipped_entry_does_not_stop_the_rest(self, tmp_path: Path, first: str) -> None:
        base = tmp_path / "base"
        a, b = _file(base / "a"), _file(base / "b")
        mode = "permanent" if first == "permanent" else "trash"
        held = Trash(base, "r1", delete_mode=mode).discard(a, step="s", reason="x")
        if first == "conflict":
            _file(a, b"novo")
        if first == "corrupt":
            assert held is not None
            held.write_bytes(b"adulterado")
        Trash(base, "r1").discard(b, step="s", reason="x")
        assert restore(base, "r1").restored == [str(b)]

    def test_swap_entry_says_why(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.mp4", b"antigo")
        Trash(base, "r1").discard(src, step="s", reason="x")
        src.write_bytes(b"novo")
        restore(base, "r1", replace_existing=True)
        (swap,) = [r for r in list_runs(base) if r.run_id.startswith("restore-r1-")]
        (entry,) = _manifest(swap.trash_dirs[0])
        assert (entry["step"], entry["reason"]) == ("trash restore", "restaurar r1")

    def test_restore_recreates_missing_parent_folders(self, tmp_path: Path) -> None:
        import shutil

        base = tmp_path / "base"
        src = _file(base / "x" / "y" / "a.png")
        Trash(base, "r1").discard(src, step="s", reason="x")
        shutil.rmtree(base / "x")
        assert restore(base, "r1").restored == [str(src)]
        assert src.read_bytes() == b"conteudo original"

    def _created(self, base: Path, run_id: str) -> float:
        import time

        (info,) = [r for r in list_runs(base) if r.run_id == run_id]
        return time.mktime(time.strptime(info.created, "%Y-%m-%dT%H:%M:%S"))

    def test_purge_age_boundary(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        created = self._created(base, "r1")
        with patch.object(trash_mod.time, "time", lambda: created + 86400):
            assert purge(base, older_than_days=1, dry_run=True) == []  # exatamente 1 dia
        with patch.object(trash_mod.time, "time", lambda: created + 86400.5):
            assert [r.run_id for r in purge(base, older_than_days=1, dry_run=True)] == ["r1"]

    def test_purge_skips_new_runs_and_goes_on(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        Trash(base, "r2").discard(_file(base / "b"), step="s", reason="x")
        TestListAndPurge()._age(base, "r1", "2020-01-01T00:00:00")
        assert [r.run_id for r in purge(base, older_than_days=30)] == ["r1"]

    def test_purge_refuses_run_named_folder_outside_a_trash(self, tmp_path: Path) -> None:
        from emupipeline.core import state

        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        odd = tmp_path / "meus-arquivos" / "r1"  # nome certo, lugar errado
        odd.mkdir(parents=True)
        with state.connect(base) as conn:
            conn.execute(
                "UPDATE trash_dirs SET trash_dir = ?, created = ?",
                (str(odd), "2020-01-01T00:00:00"),
            )
        with pytest.raises(TrashError, match="Recusei apagar"):
            purge(base, older_than_days=1)
        assert odd.exists()

    def test_purge_empties_the_xdg_trash(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        base.mkdir()
        src = _file(Path.home() / "Emulation" / "a.mp4")
        held = Trash(base, "r1").discard(src, step="s", reason="x")
        assert held is not None and held.parents[2].parent.name == "trash"
        TestListAndPurge()._age(base, "r1", "2020-01-01T00:00:00")
        assert [r.run_id for r in purge(base, older_than_days=1)] == ["r1"]
        assert not held.exists()
