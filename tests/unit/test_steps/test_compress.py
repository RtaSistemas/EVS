"""
Testes para RomCompressor.

Cobertura: sistema não reconhecido, binário ausente, arquivo já comprimido,
DRY_RUN, AUDIT (com/sem AuditReport), NORMAL (sucesso/falha/timeout),
delete_original, output_dir separado, helpers _build_cmd e _delete_originals.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode

# Binário real que existe mas não faz nada útil (para testes de shutil.which)
_REAL_BIN = "/usr/bin/true"


def _tool_writes_output(cmd, **kw):
    """Ferramenta simulada que grava a saída (o argumento depois de -o)."""
    Path(cmd[cmd.index("-o") + 1]).write_bytes(b"COMPRIMIDO" * 10)
    return MagicMock(returncode=0, stderr="")


def _verified(*a, **kw):
    from emupipeline.core.verify import Verified

    return Verified("simulado")


def _make_iso(path: Path) -> None:
    path.write_bytes(b"\x00" * 32)


# ---------------------------------------------------------------------------
# Sistema não reconhecido
# ---------------------------------------------------------------------------


class TestUnknownSystem:
    def test_unknown_system_dir_is_skipped(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "source" / "roms" / "snes").mkdir()
        (tmp_project / "source" / "roms" / "snes" / "game.sfc").write_bytes(b"ROM")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()
        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run") as mock_run,
        ):
            rc.run()
            mock_run.assert_not_called()

    def test_unknown_system_leaves_stats_empty(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "source" / "roms" / "nes").mkdir()

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()
        with patch("shutil.which", return_value=_REAL_BIN):
            rc.run()
        assert rc.get_stats() == {}


# ---------------------------------------------------------------------------
# Binário ausente
# ---------------------------------------------------------------------------


class TestBinaryNotFound:
    def test_missing_chdman_skips_ps1(self, config_factory, tmp_project):
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "game.iso")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        def mock_which(name: str) -> str | None:
            return None if "chdman" in name else _REAL_BIN

        with (
            patch("shutil.which", side_effect=mock_which),
            patch("emupipeline.core.exec.subprocess.run") as mock_run,
        ):
            rc.run()
            mock_run.assert_not_called()

        assert rc.get_stats().get("skipped_no_bin", 0) >= 1

    def test_missing_dolphin_skips_wii(self, config_factory, tmp_project):
        config_factory()
        wii_dir = tmp_project / "source" / "roms" / "wii"
        wii_dir.mkdir()
        _make_iso(wii_dir / "game.iso")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        with patch("shutil.which", return_value=None):
            rc.run()

        assert rc.get_stats().get("skipped_no_bin", 0) >= 1


# ---------------------------------------------------------------------------
# Arquivo já comprimido (destino existe)
# ---------------------------------------------------------------------------


class TestAlreadyCompressed:
    def test_existing_chd_is_skipped(self, config_factory, tmp_project):
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "game.iso")
        (ps1_dir / "game.chd").write_bytes(b"CHD")  # já existe

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run") as mock_run,
        ):
            rc.run()
            mock_run.assert_not_called()

        assert rc.get_stats().get("skipped_exists", 0) >= 1


# ---------------------------------------------------------------------------
# Modo DRY_RUN
# ---------------------------------------------------------------------------


class TestDryRunMode:
    def test_dry_run_does_not_call_subprocess(self, config_factory, tmp_project):
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "game.iso")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor(mode=ExecutionMode.DRY_RUN)

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run") as mock_run,
        ):
            rc.run()
            mock_run.assert_not_called()

    def test_dry_run_increments_dry_run_stat(self, config_factory, tmp_project):
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "game.iso")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor(mode=ExecutionMode.DRY_RUN)

        with patch("shutil.which", return_value=_REAL_BIN):
            rc.run()

        assert rc.get_stats().get("dry_run", 0) >= 1

    def test_dry_run_does_not_create_chd(self, config_factory, tmp_project):
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "game.iso")

        from emupipeline.steps.step_compress import RomCompressor

        RomCompressor(mode=ExecutionMode.DRY_RUN).run()

        assert not (ps1_dir / "game.chd").exists()


# ---------------------------------------------------------------------------
# Modo AUDIT
# ---------------------------------------------------------------------------


class TestAuditMode:
    def test_audit_records_compress_action(self, config_factory, tmp_project):
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "game.iso")

        audit = AuditReport()
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor(mode=ExecutionMode.AUDIT, audit=audit)

        with patch("shutil.which", return_value=_REAL_BIN):
            rc.run()

        assert audit.total >= 1
        assert audit.entries()[0].action == "compress_chd"

    def test_audit_does_not_call_subprocess(self, config_factory, tmp_project):
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "game.iso")

        audit = AuditReport()
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor(mode=ExecutionMode.AUDIT, audit=audit)

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run") as mock_run,
        ):
            rc.run()
            mock_run.assert_not_called()

    def test_audit_does_not_create_file(self, config_factory, tmp_project):
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "game.iso")

        audit = AuditReport()
        from emupipeline.steps.step_compress import RomCompressor

        RomCompressor(mode=ExecutionMode.AUDIT, audit=audit).run()

        assert not (ps1_dir / "game.chd").exists()

    def test_audit_records_rvz_for_gamecube(self, config_factory, tmp_project):
        config_factory()
        gc_dir = tmp_project / "source" / "roms" / "gamecube"
        gc_dir.mkdir()
        _make_iso(gc_dir / "game.iso")

        audit = AuditReport()
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor(mode=ExecutionMode.AUDIT, audit=audit)

        with patch("shutil.which", return_value=_REAL_BIN):
            rc.run()

        actions = [e.action for e in audit.entries()]
        assert "compress_rvz" in actions

    def test_audit_records_cso_for_psp(self, config_factory, tmp_project):
        config_factory()
        psp_dir = tmp_project / "source" / "roms" / "psp"
        psp_dir.mkdir()
        _make_iso(psp_dir / "game.iso")

        audit = AuditReport()
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor(mode=ExecutionMode.AUDIT, audit=audit)

        with patch("shutil.which", return_value=_REAL_BIN):
            rc.run()

        actions = [e.action for e in audit.entries()]
        assert "compress_cso" in actions

    def test_audit_without_report_object_returns_early(self, config_factory, tmp_project):
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "game.iso")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor(mode=ExecutionMode.AUDIT, audit=None)

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run") as mock_run,
        ):
            rc.run()  # não deve levantar exceção
            mock_run.assert_not_called()


# ---------------------------------------------------------------------------
# Modo NORMAL — subprocess mockado
# ---------------------------------------------------------------------------


class TestNormalMode:
    def _setup_ps1(self, config_factory, tmp_project) -> Path:
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "game.iso")
        return ps1_dir

    def test_success_increments_compressed_stat(self, config_factory, tmp_project):
        ps1 = self._setup_ps1(config_factory, tmp_project)
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run", side_effect=_tool_writes_output),
            patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
        ):
            rc.run()

        assert rc.get_stats().get("compressed", 0) == 1
        assert (ps1 / "game.chd").read_bytes() == b"COMPRIMIDO" * 10
        assert not list(ps1.glob(".emupipeline-partial-*"))

    def test_exit_zero_without_output_is_error(self, config_factory, tmp_project):
        """E4: código 0 sem arquivo de saída é erro, e o original fica (WO-001 T3b).

        Antes este cenário contava como "compressed" (e apagava o original com
        delete_original); o teste antigo afirmava esse comportamento.
        """
        ps1 = self._setup_ps1(config_factory, tmp_project)
        config_factory({"compress": {"delete_original": True}})
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()
        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch(
                "emupipeline.core.exec.subprocess.run",
                return_value=MagicMock(returncode=0, stderr=""),
            ),
        ):
            rc.run()
        assert rc.get_stats() == {"error": 1}
        assert (ps1 / "game.iso").exists()
        assert not (ps1 / "game.chd").exists()

    def test_failed_verification_keeps_original_and_removes_partial(
        self, config_factory, tmp_project
    ):
        from emupipeline.core.verify import Failed

        ps1 = self._setup_ps1(config_factory, tmp_project)
        config_factory({"compress": {"delete_original": True}})
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()
        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run", side_effect=_tool_writes_output),
            patch(
                "emupipeline.steps.step_compress.verify.disc_image",
                return_value=Failed("hash do CHD não confere"),
            ),
        ):
            rc.run()
        assert rc.get_stats() == {"error": 1}
        assert (ps1 / "game.iso").exists()
        assert not (ps1 / "game.chd").exists()
        assert not list(ps1.glob(".emupipeline-partial-*"))

    def test_tool_writes_partial_with_final_extension(self, config_factory, tmp_project):
        self._setup_ps1(config_factory, tmp_project)
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()
        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run", side_effect=_tool_writes_output) as run,
            patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
        ):
            rc.run()
        cmd = run.call_args[0][0]
        assert Path(cmd[cmd.index("-o") + 1]).name == ".emupipeline-partial-game.chd"

    def test_stale_partial_from_crash_is_redone(self, config_factory, tmp_project):
        import os
        import time

        ps1 = self._setup_ps1(config_factory, tmp_project)
        stale = ps1 / ".emupipeline-partial-game.chd"
        stale.write_bytes(b"pela metade")
        user = ps1 / "Outro (Disc 1).partial.sav"
        user.write_bytes(b"do usuario")
        old = time.time() - 7200
        os.utime(stale, (old, old))
        os.utime(user, (old, old))
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()
        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run", side_effect=_tool_writes_output),
            patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
        ):
            rc.run()
        assert rc.get_stats().get("compressed") == 1
        assert (ps1 / "game.chd").read_bytes() == b"COMPRIMIDO" * 10
        assert not stale.exists()
        assert user.read_bytes() == b"do usuario"

    def test_failure_increments_error_stat(self, config_factory, tmp_project):
        self._setup_ps1(config_factory, tmp_project)
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch(
                "emupipeline.core.exec.subprocess.run",
                return_value=MagicMock(returncode=1, stderr="error detail"),
            ),
        ):
            rc.run()

        assert rc.get_stats().get("error", 0) >= 1

    def test_timeout_increments_error_stat(self, config_factory, tmp_project):
        self._setup_ps1(config_factory, tmp_project)
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch(
                "emupipeline.core.exec.subprocess.run",
                side_effect=subprocess.TimeoutExpired("chdman", 3600),
            ),
        ):
            rc.run()

        assert rc.get_stats().get("error", 0) >= 1

    def test_subprocess_cmd_contains_createcd_for_chd(self, config_factory, tmp_project):
        self._setup_ps1(config_factory, tmp_project)
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch(
                "emupipeline.core.exec.subprocess.run",
                return_value=MagicMock(returncode=0, stderr=""),
            ) as mock_run,
        ):
            rc.run()

        cmd = mock_run.call_args[0][0]
        assert "createcd" in cmd
        assert "-o" in cmd

    def test_subprocess_cmd_contains_convert_for_rvz(self, config_factory, tmp_project):
        config_factory()
        gc_dir = tmp_project / "source" / "roms" / "gamecube"
        gc_dir.mkdir()
        _make_iso(gc_dir / "game.iso")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch(
                "emupipeline.core.exec.subprocess.run",
                return_value=MagicMock(returncode=0, stderr=""),
            ) as mock_run,
        ):
            rc.run()

        cmd = mock_run.call_args[0][0]
        assert "convert" in cmd
        assert "rvz" in cmd

    def test_nonexistent_roms_dir_returns_early(self, config_factory, tmp_project):
        import shutil as _shutil

        config_factory()
        _shutil.rmtree(tmp_project / "source" / "roms")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()
        rc.run()  # não deve levantar exceção
        assert rc.get_stats() == {}

    def test_bin_skipped_when_cue_exists(self, config_factory, tmp_project):
        """BIN com CUE acompanhante não deve gerar CHD separado — o CUE fará isso."""
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        (ps1_dir / "game.bin").write_bytes(b"\x00" * 32)
        (ps1_dir / "game.cue").write_text('FILE "game.bin" BINARY\n')

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        call_count = 0

        def mock_run(cmd, **kw):
            nonlocal call_count
            call_count += 1
            # Verifica que o input é o CUE, não o BIN
            assert ".cue" in cmd[cmd.index("-i") + 1]
            return MagicMock(returncode=0, stderr="")

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run", side_effect=mock_run),
        ):
            rc.run()

        assert call_count == 1  # apenas UMA compressão (do CUE), não do BIN

    @pytest.mark.parametrize(
        ("sheet", "text"),
        [
            ("game.cue", 'FILE "game (Track 1).bin" BINARY\nFILE "game (Track 2).bin" BINARY\n'),
            ("game.gdi", "2\n1 0 4 2352 game (Track 1).bin 0\n2 600 0 2352 game (Track 2).bin 0\n"),
        ],
    )
    def test_tracks_of_a_multi_track_game_are_not_compressed_alone(
        self, config_factory, tmp_project, sheet: str, text: str
    ):
        """Redump: `Game (Track 1).bin` não tem `.cue` de mesmo nome, mas é faixa do CUE/GDI."""
        config_factory()
        system = "ps1" if sheet.endswith(".cue") else "dreamcast"
        folder = tmp_project / "source" / "roms" / system
        folder.mkdir()
        (folder / "game (Track 1).bin").write_bytes(b"\x00" * 32)
        (folder / "game (Track 2).bin").write_bytes(b"\x01" * 32)
        (folder / sheet).write_text(text)

        from emupipeline.steps.step_compress import RomCompressor

        inputs: list[str] = []

        def mock_run(cmd, **kw):
            inputs.append(Path(cmd[cmd.index("-i") + 1]).name)
            return MagicMock(returncode=0, stderr="")

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run", side_effect=mock_run),
        ):
            RomCompressor().run()

        assert inputs == [sheet]


# ---------------------------------------------------------------------------
# delete_original
# ---------------------------------------------------------------------------


class TestDeleteOriginal:
    def test_delete_original_removes_iso_on_success(self, config_factory, tmp_project):
        config_factory({"compress": {"delete_original": True}})
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        iso = ps1_dir / "game.iso"
        _make_iso(iso)

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run", side_effect=_tool_writes_output),
            patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
        ):
            rc.run()

        assert not iso.exists()  # foi para a lixeira (WO-001 T2)

    @pytest.mark.parametrize(("delete", "level"), [(True, "full"), (False, "basic")])
    def test_psp_is_fully_checked_before_the_iso_goes(
        self, config_factory, tmp_project, delete: bool, level: str
    ):
        """CSO só pelo cabeçalho não basta para descartar a ISO: maxcso cortado passaria."""
        config_factory({"compress": {"delete_original": delete, "verify_level": "basic"}})
        psp = tmp_project / "source" / "roms" / "psp"
        psp.mkdir()
        _make_iso(psp / "game.iso")

        from emupipeline.steps.step_compress import RomCompressor

        levels: list[str] = []

        def record(fmt, path, source=None, *, level="basic"):
            levels.append(level)
            return _verified(fmt, path, source, level=level)

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch("emupipeline.core.exec.subprocess.run", side_effect=_tool_writes_output),
            patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=record),
        ):
            RomCompressor().run()

        assert levels == [level]

    def test_delete_original_false_keeps_iso(self, config_factory, tmp_project):
        config_factory({"compress": {"delete_original": False}})
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        iso = ps1_dir / "game.iso"
        _make_iso(iso)

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch(
                "emupipeline.core.exec.subprocess.run",
                return_value=MagicMock(returncode=0, stderr=""),
            ),
        ):
            rc.run()

        assert iso.exists()

    def test_delete_original_not_called_on_failure(self, config_factory, tmp_project):
        config_factory({"compress": {"delete_original": True}})
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        iso = ps1_dir / "game.iso"
        _make_iso(iso)

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch(
                "emupipeline.core.exec.subprocess.run",
                return_value=MagicMock(returncode=1, stderr="fail"),
            ),
        ):
            rc.run()

        assert iso.exists()  # original preservado após falha


# ---------------------------------------------------------------------------
# output_dir separado
# ---------------------------------------------------------------------------


class TestSeparateOutputDir:
    def test_output_dir_creates_chd_in_separate_location(self, config_factory, tmp_project):
        out_dir = tmp_project / "compressed"
        config_factory({"compress": {"output_dir": str(out_dir)}})
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "game.iso")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch(
                "emupipeline.core.exec.subprocess.run",
                return_value=MagicMock(returncode=0, stderr=""),
            ) as mock_run,
        ):
            rc.run()

        cmd = mock_run.call_args[0][0]
        dest_arg = cmd[cmd.index("-o") + 1]
        # Destino deve estar no output_dir separado, não dentro de ps1/
        assert str(out_dir) in dest_arg


# ---------------------------------------------------------------------------
# _build_cmd
# ---------------------------------------------------------------------------


class TestBuildCmd:
    def _rc(self, config_factory):
        config_factory()
        from emupipeline.steps.step_compress import RomCompressor

        return RomCompressor()

    def test_chd_cmd_uses_createcd(self, config_factory, tmp_path):
        rc = self._rc(config_factory)
        src = tmp_path / "game.iso"
        dest = tmp_path / "game.chd"
        cmd = rc._build_cmd("chd", src, dest, "chdman", "zstd", 5, "cso")
        assert cmd is not None
        assert "createcd" in cmd
        assert str(src) in cmd
        assert str(dest) in cmd

    def test_rvz_cmd_uses_convert(self, config_factory, tmp_path):
        rc = self._rc(config_factory)
        src = tmp_path / "game.iso"
        dest = tmp_path / "game.rvz"
        cmd = rc._build_cmd("rvz", src, dest, "DolphinTool", "zstd", 5, "cso")
        assert cmd is not None
        assert "convert" in cmd
        assert "rvz" in cmd
        assert "zstd" in cmd
        assert "5" in cmd

    def test_cso_cmd_default(self, config_factory, tmp_path):
        rc = self._rc(config_factory)
        src = tmp_path / "game.iso"
        dest = tmp_path / "game.cso"
        cmd = rc._build_cmd("cso", src, dest, "maxcso", "zstd", 5, "cso")
        assert cmd is not None
        assert str(src) in cmd
        assert str(dest) in cmd

    def test_zso_cmd_uses_format_flag(self, config_factory, tmp_path):
        """maxcso não tem --zst (o teste antigo afirmava o comando quebrado)."""
        rc = self._rc(config_factory)
        src = tmp_path / "game.iso"
        dest = tmp_path / "game.zso"
        cmd = rc._build_cmd("cso", src, dest, "maxcso", "zstd", 5, "zso")
        assert cmd is not None
        assert "--format=zso" in cmd
        assert "--zst" not in cmd

    def test_unknown_format_returns_none(self, config_factory, tmp_path):
        rc = self._rc(config_factory)
        src = tmp_path / "game.iso"
        dest = tmp_path / "game.xyz"
        cmd = rc._build_cmd("xyz", src, dest, "tool", "zstd", 5, "cso")
        assert cmd is None

    def test_bin_with_cue_uses_cue_as_input(self, config_factory, tmp_path):
        rc = self._rc(config_factory)
        bin_file = tmp_path / "game.bin"
        bin_file.write_bytes(b"\x00")
        cue_file = tmp_path / "game.cue"
        cue_file.write_text('FILE "game.bin" BINARY\n')
        dest = tmp_path / "game.chd"
        cmd = rc._build_cmd("chd", bin_file, dest, "chdman", "zstd", 5, "cso")
        assert cmd is not None
        assert str(cue_file) in cmd


# ---------------------------------------------------------------------------
# _delete_originals
# ---------------------------------------------------------------------------


class TestDeleteOriginals:
    def _rc(self, config_factory):
        config_factory()
        from emupipeline.steps.step_compress import RomCompressor

        return RomCompressor()

    def test_deletes_single_iso(self, config_factory, tmp_path):
        rc = self._rc(config_factory)
        iso = tmp_path / "game.iso"
        _make_iso(iso)
        rc._delete_originals(iso)
        assert not iso.exists()

    def test_cue_deletes_bin_companions(self, config_factory, tmp_path):
        rc = self._rc(config_factory)
        bin_file = tmp_path / "game.bin"
        bin_file.write_bytes(b"\x00" * 32)
        cue_file = tmp_path / "game.cue"
        cue_file.write_text('FILE "game.bin" BINARY\n  TRACK 01 MODE2/2352\n')
        rc._delete_originals(cue_file)
        assert not cue_file.exists()
        assert not bin_file.exists()

    def test_missing_companion_does_not_raise(self, config_factory, tmp_path):
        rc = self._rc(config_factory)
        cue_file = tmp_path / "game.cue"
        cue_file.write_text('FILE "missing.bin" BINARY\n')
        rc._delete_originals(cue_file)  # não deve levantar exceção

    def test_gdi_deletes_track_companions(self, config_factory, tmp_path):
        rc = self._rc(config_factory)
        track1 = tmp_path / "track01.bin"
        track2 = tmp_path / "track02.raw"
        track1.write_bytes(b"\x00" * 32)
        track2.write_bytes(b"\x00" * 32)
        gdi_file = tmp_path / "game.gdi"
        gdi_file.write_text("2\n1 0 4 2048 track01.bin 0\n2 300 0 2048 track02.raw 0\n")
        rc._delete_originals(gdi_file)
        assert not gdi_file.exists()
        assert not track1.exists()
        assert not track2.exists()

    def test_oserror_on_unlink_logs_warning(self, config_factory, tmp_path):
        rc = self._rc(config_factory)
        iso = tmp_path / "game.iso"
        _make_iso(iso)

        with patch.object(iso.__class__, "unlink", side_effect=OSError("locked")):
            rc._delete_originals(iso)  # não deve levantar exceção


class TestFileDetails:
    def test_sizes_include_cue_companions(self, config_factory, tmp_project):
        config_factory()
        ps1 = tmp_project / "source" / "roms" / "ps1"
        ps1.mkdir()
        (ps1 / "game.bin").write_bytes(b"B" * 3000)
        (ps1 / "game.cue").write_text('FILE "game.bin" BINARY\n', encoding="utf-8")
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()

        def fake_compress(fmt, src, dest, **kw):
            dest.write_bytes(b"C" * 1000)
            return True

        with (
            patch("emupipeline.steps.step_compress.binary_path", return_value=_REAL_BIN),
            patch.object(rc, "_compress", side_effect=fake_compress),
            patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
        ):
            rc.run()

        stats = rc.get_stats()
        assert stats["compressed"] == 1
        cue_size = (ps1 / "game.cue").stat().st_size
        assert stats["bytes_before"] == 3000 + cue_size
        assert stats["bytes_after"] == 1000
        assert rc.last_file_report is not None
        assert rc.last_metrics is not None
        assert rc.last_metrics.files_total == 1

    def test_progress_counts_skips(self, config_factory, tmp_project):
        from emupipeline.core.progress import progress_sink

        config_factory()
        ps1 = tmp_project / "source" / "roms" / "ps1"
        ps1.mkdir()
        _make_iso(ps1 / "a.iso")
        _make_iso(ps1 / "b.iso")
        (ps1 / "b.chd").write_bytes(b"x")
        from emupipeline.steps.step_compress import RomCompressor

        snaps: list[dict] = []
        rc = RomCompressor(mode=ExecutionMode.DRY_RUN)
        with (
            patch("emupipeline.steps.step_compress.binary_path", return_value=_REAL_BIN),
            progress_sink(snaps.append),
        ):
            rc.run()
        assert snaps[-1]["counts"] == {"dry_run": 1, "skipped_exists": 1}
        assert rc.last_file_report is None


class TestBreaker:
    """O laço próprio do Compress também para quando tudo falha (WO-001 T8)."""

    def test_stops_after_failures(self, config_factory, tmp_project):
        config_factory()
        ps1 = tmp_project / "source" / "roms" / "ps1"
        ps1.mkdir()
        for i in range(15):
            _make_iso(ps1 / f"game{i:02}.iso")
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()
        with (
            patch("emupipeline.steps.step_compress.binary_path", return_value=_REAL_BIN),
            patch.object(rc, "_compress", return_value=False) as compress,
        ):
            rc.run()
        assert compress.call_count == 3  # 3 de 3 tentados falharam: parou
        assert rc.get_stats() == {"error": 3}
        assert rc.aborted_by_breaker is not None


class TestOriginalsFolderIgnored:
    """EVS-WO-004 T0: o original guardado em .emupipeline-original não é comprimido de novo."""

    def test_kept_original_is_not_work(self, config_factory, tmp_project):
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        kept = ps1_dir / ".emupipeline-original" / "r1" / "files"
        kept.mkdir(parents=True)
        _make_iso(ps1_dir / "game.iso")
        _make_iso(kept / "velho.iso")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor(mode=ExecutionMode.DRY_RUN)
        with patch("shutil.which", return_value=_REAL_BIN):
            rc.run()
        assert rc.get_stats()["dry_run"] == 1
