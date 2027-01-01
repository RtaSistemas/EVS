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

    return Verified("simulated")


def _make_iso(path: Path) -> None:
    """Um setor de zeros, com as marcas de disco de GameCube e de Wii (o step as confere)."""
    data = bytearray(2048)
    data[0x18:0x20] = bytes.fromhex("5d1c9ea3c2339f3d")
    path.write_bytes(bytes(data))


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

    @pytest.mark.parametrize("mode", list(ExecutionMode))
    def test_files_that_need_a_missing_tool_fail_the_step(self, config_factory, tmp_project, mode):
        """D13: ROM que precisa do chdman ausente → erro com a instrução, em todo modo.

        Antes: aviso "Pulando sistema", depois "Nenhuma ROM para comprimir." e sucesso.
        """
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "a.iso")
        _make_iso(ps1_dir / "b.iso")
        psp_dir = tmp_project / "source" / "roms" / "psp"
        psp_dir.mkdir()
        _make_iso(psp_dir / "c.iso")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor(mode=mode, audit=AuditReport())

        def mock_which(name: str) -> str | None:
            return None if "chdman" in name else _REAL_BIN

        with (
            patch("shutil.which", side_effect=mock_which),
            patch("emupipeline.core.exec.subprocess.run") as mock_run,
            patch.object(rc.logger, "error") as error,
            patch.object(rc.logger, "info") as info,
        ):
            rc.run()
        mock_run.assert_not_called()  # nem o PSP (com maxcso): para antes de qualquer arquivo
        messages = [str(c.args[0]) for c in error.call_args_list]
        assert len(messages) == 1, messages
        assert "2 ROM(s)" in messages[0] and "ps1" in messages[0]
        assert "emupipeline tools install chdman" in messages[0]
        assert not any("There are no ROMs" in str(c.args[0]) for c in info.call_args_list)
        assert rc.get_stats().get("skipped_no_bin") == 2

    def test_missing_tool_without_files_for_it_is_not_an_error(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "source" / "roms" / "ps1").mkdir()  # pasta vazia

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()
        with (
            patch("shutil.which", return_value=None),
            patch.object(rc.logger, "error") as error,
        ):
            rc.run()
        error.assert_not_called()

    def test_already_compressed_rom_does_not_need_the_tool(self, config_factory, tmp_project):
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        ps1_dir.mkdir()
        _make_iso(ps1_dir / "a.iso")
        (ps1_dir / "a.chd").write_bytes(b"CHD")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()
        with (
            patch("shutil.which", return_value=None),
            patch.object(rc.logger, "error") as error,
        ):
            rc.run()
        error.assert_not_called()
        assert rc.get_stats().get("skipped_exists") == 1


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
                return_value=Failed("the hash of the CHD is not correct"),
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
        legacy = ps1 / "game.partial.chd"  # nome da versão anterior (aparecia no ES-DE)
        legacy.write_bytes(b"pela metade")
        user = ps1 / "Other (Disc 1).partial.sav"
        user.write_bytes(b"do usuario")
        old = time.time() - 7200
        for f in (stale, legacy, user):
            os.utime(f, (old, old))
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
        assert not stale.exists() and not legacy.exists()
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
        (ps1_dir / "game.cue").write_text('FILE "game.bin" BINARY\n  TRACK 01 MODE2/2352\n')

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
            (
                "game.cue",
                'FILE "game (Track 1).bin" BINARY\nFILE "game (Track 2).bin" BINARY\n  TRACK 01 MODE2/2352\n',
            ),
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
        assert cmd[cmd.index("-b") + 1] == "131072"  # sem o tamanho do bloco ele recusa
        assert "zstd" in cmd
        assert "5" in cmd

    def test_dolphin_gets_its_own_user_folder(self, config_factory, tmp_project):
        """Sem -u, o dolphin-tool grava na pasta do emulador Dolphin do usuário."""
        config_factory()
        gc = tmp_project / "source" / "roms" / "gc"
        gc.mkdir()
        _make_iso(gc / "game.iso")
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor()
        seen = []

        def fake(cmd, **kw):
            seen.append((cmd, Path(cmd[cmd.index("-u") + 1]).is_dir()))
            return False

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch.object(rc, "run_subprocess", side_effect=fake),
        ):
            rc.run()
        ((cmd, existed),) = seen
        assert existed and not Path(cmd[cmd.index("-u") + 1]).exists()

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
        cue_file.write_text('FILE "game.bin" BINARY\n  TRACK 01 MODE2/2352\n')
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
        cue_file.write_text('FILE "missing.bin" BINARY\n  TRACK 01 MODE2/2352\n')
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
        (ps1 / "game.cue").write_text(
            'FILE "game.bin" BINARY\n  TRACK 01 MODE2/2352\n', encoding="utf-8"
        )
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


class TestCancel:
    """Cancelar no painel: o laço próprio para entre uma ROM e outra."""

    def test_cancel_stops_before_the_next_rom(self, config_factory, tmp_project):
        config_factory()
        ps1 = tmp_project / "source" / "roms" / "ps1"
        ps1.mkdir()
        for i in range(5):
            _make_iso(ps1 / f"game{i}.iso")
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor(mode=ExecutionMode.DRY_RUN)

        def cancel_on_first(msg, *a, **kw):
            if msg.startswith("[DRY]"):
                rc.context.cancel.set()

        with (
            patch("emupipeline.steps.step_compress.binary_path", return_value=_REAL_BIN),
            patch.object(rc.logger, "info", side_effect=cancel_on_first),
        ):
            rc.run()
        assert rc.get_stats() == {"dry_run": 1}
        assert rc.stopped_by_cancel is True


class TestOriginalsFolderIgnored:
    """EVS-WO-004 T0: o original guardado em .emupipeline-original não é comprimido de novo."""

    def test_kept_original_is_not_work(self, config_factory, tmp_project):
        config_factory()
        ps1_dir = tmp_project / "source" / "roms" / "ps1"
        kept = ps1_dir / ".emupipeline-original" / "r1" / "files"
        kept.mkdir(parents=True)
        _make_iso(ps1_dir / "game.iso")
        _make_iso(kept / "old.iso")

        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor(mode=ExecutionMode.DRY_RUN)
        with patch("shutil.which", return_value=_REAL_BIN):
            rc.run()
        assert rc.get_stats()["dry_run"] == 1


# ---------------------------------------------------------------------------
# Formatos que o chdman não lê; CD × DVD
# ---------------------------------------------------------------------------


def _chdman_writes(inputs: list[str]):
    """chdman simulado: guarda `subcomando nome-da-entrada` e grava a saída."""

    def run(cmd, **kw):
        inputs.append(f"{cmd[1]} {Path(cmd[cmd.index('-i') + 1]).name}")
        Path(cmd[cmd.index("-o") + 1]).write_bytes(b"CHD" * 10)
        return MagicMock(returncode=0, stderr="")

    return run


def _run_compress(**cfg):
    from emupipeline.steps.step_compress import RomCompressor

    rc = RomCompressor()
    with patch("emupipeline.steps.step_compress.binary_path", return_value=_REAL_BIN):
        rc.run()
    return rc


class TestUnsupportedFormats:
    def test_cdi_is_skipped_and_does_not_stop_the_other_systems(self, config_factory, tmp_project):
        """Antes: 3 CDIs falhavam no chdman, o disjuntor parava e o PS2 nunca era feito."""
        config_factory()
        roms = tmp_project / "source" / "roms"
        (roms / "dreamcast").mkdir()
        for n in "ABC":
            _make_iso(roms / "dreamcast" / f"{n}.cdi")
        (roms / "ps2").mkdir()
        for n in range(3):
            _make_iso(roms / "ps2" / f"g{n}.iso")
        inputs: list[str] = []
        with (
            patch("emupipeline.core.exec.subprocess.run", side_effect=_chdman_writes(inputs)),
            patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
        ):
            rc = _run_compress()
        stats = {k: v for k, v in rc.get_stats().items() if not k.startswith("bytes_")}
        assert stats == {"skipped_unsupported": 3, "compressed": 3}, stats
        assert rc.aborted_by_breaker is None
        assert not [i for i in inputs if i.endswith(".cdi")]

    @pytest.mark.parametrize("ext", [".img", ".mdf", ".pbp"])
    def test_ps1_formats_chdman_cannot_read(self, config_factory, tmp_project, ext):
        config_factory()
        ps1 = tmp_project / "source" / "roms" / "ps1"
        ps1.mkdir()
        _make_iso(ps1 / f"game{ext}")
        with patch("emupipeline.core.exec.subprocess.run") as run:
            rc = _run_compress()
        assert rc.get_stats() == {"skipped_unsupported": 1}
        run.assert_not_called()
        assert (ps1 / f"game{ext}").exists()

    def test_img_cited_by_a_cue_goes_through_the_cue(self, config_factory, tmp_project):
        config_factory()
        ps1 = tmp_project / "source" / "roms" / "ps1"
        ps1.mkdir()
        (ps1 / "game.img").write_bytes(b"\0" * 32)
        (ps1 / "game.cue").write_text('FILE "game.img" BINARY\n  TRACK 01 MODE2/2352\n')
        inputs: list[str] = []
        with (
            patch("emupipeline.core.exec.subprocess.run", side_effect=_chdman_writes(inputs)),
            patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
        ):
            rc = _run_compress()
        assert inputs == ["createcd game.cue"]
        assert "skipped_unsupported" not in rc.get_stats()


class TestCdOrDvd:
    @pytest.mark.parametrize(
        ("system", "files", "expected"),
        [
            ("ps2", {"game.iso": bytes(2048)}, ["createdvd game.iso"]),
            ("ps2", {"game.cue": b'FILE "game.bin" BINARY\n  TRACK 01 MODE2/2352\n', "game.bin": b"\0"},
             ["createcd game.cue"]),
            ("ps1", {"game.iso": bytes(2048)}, ["createcd game.iso"]),
            ("dreamcast", {"game.gdi": b"1\n1 0 4 2352 t1.bin 0\n", "t1.bin": b"\0"},
             ["createcd game.gdi"]),
        ],
    )  # fmt: skip
    def test_subcommand(self, config_factory, tmp_project, system, files, expected):
        """A ISO de PS2 é DVD (createdvd); jogos de PS2 em CD vêm em CUE/BIN."""
        config_factory()
        folder = tmp_project / "source" / "roms" / system
        folder.mkdir()
        for name, data in files.items():
            (folder / name).write_bytes(data)
        inputs: list[str] = []
        with (
            patch("emupipeline.core.exec.subprocess.run", side_effect=_chdman_writes(inputs)),
            patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
        ):
            _run_compress()
        assert inputs == expected

    def test_build_cmd_without_system_is_a_cd(self, config_factory, tmp_path):
        config_factory()
        from emupipeline.steps.step_compress import RomCompressor

        cmd = RomCompressor()._build_cmd(
            "chd", tmp_path / "g.iso", tmp_path / "g.chd", "chdman", "zstd", 5, "cso"
        )
        assert cmd is not None and cmd[1] == "createcd"


# ---------------------------------------------------------------------------
# Faixas citadas por CUE e GDI
# ---------------------------------------------------------------------------


class TestSheetParsing:
    def _companions(self, config_factory, tmp_path, sheet: str, text: str, tracks: list[str]):
        config_factory()
        from emupipeline.steps.step_compress import RomCompressor

        for t in tracks:
            (tmp_path / t).write_bytes(b"\0")
        (tmp_path / sheet).write_text(text, encoding="utf-8")
        return [p.name for p in RomCompressor()._companions(tmp_path / sheet)]

    def test_gdi_quoted_names_with_spaces(self, config_factory, tmp_path):
        """Antes: `"Track 01.bin"` virava `"Track` (split por espaço) e a faixa ficava."""
        text = '2\n1 0 4 2352 "Track 01.bin" 0\n2 756 0 2352 "Track 02.raw" 0\n'
        names = self._companions(
            config_factory, tmp_path, "g.gdi", text, ["Track 01.bin", "Track 02.raw"]
        )
        assert names == ["g.gdi", "Track 01.bin", "Track 02.raw"]

    def test_gdi_unquoted_names_with_spaces_and_apostrophe(self, config_factory, tmp_path):
        text = "1\n1 0 4 2352 Rock'n Roll (Track 1).bin 0\n"
        names = self._companions(
            config_factory, tmp_path, "g.gdi", text, ["Rock'n Roll (Track 1).bin"]
        )
        assert names == ["g.gdi", "Rock'n Roll (Track 1).bin"]

    def test_gdi_plain_names(self, config_factory, tmp_path):
        text = "2\r\n1 0 4 2352 track01.bin 0\r\n2 600 0 2352 track02.raw 0\r\n"
        names = self._companions(
            config_factory, tmp_path, "g.gdi", text, ["track01.bin", "track02.raw"]
        )
        assert names == ["g.gdi", "track01.bin", "track02.raw"]

    def test_cue_unquoted_file(self, config_factory, tmp_path):
        """Antes: `FILE track.bin BINARY` (sem aspas) era ignorado."""
        text = "FILE track01.bin BINARY\n  TRACK 01 MODE2/2352\nfile track02.bin binary\n"
        names = self._companions(
            config_factory, tmp_path, "g.cue", text, ["track01.bin", "track02.bin"]
        )
        assert names == ["g.cue", "track01.bin", "track02.bin"]

    def test_cue_quoted_file_with_spaces(self, config_factory, tmp_path):
        text = '  FILE "Game (Track 1).bin" BINARY\n  TRACK 01 MODE2/2352\n'
        names = self._companions(config_factory, tmp_path, "g.cue", text, ["Game (Track 1).bin"])
        assert names == ["g.cue", "Game (Track 1).bin"]

    def test_other_lines_and_missing_tracks_are_ignored(self, config_factory, tmp_path):
        text = 'REM FILE "x.bin" BINARY\nTITLE "FILE"\nFILE "missing.bin" BINARY\nFILE\n'
        assert self._companions(config_factory, tmp_path, "g.cue", text, ["x.bin"]) == ["g.cue"]
        gdi = "2\n1 0 4 2352\n2 0 0 2352 missing.bin 0\n"
        assert self._companions(config_factory, tmp_path, "h.gdi", gdi, []) == ["h.gdi"]

    def test_unquoted_cue_track_is_not_compressed_alone(self, config_factory, tmp_project):
        """Antes: track01.bin (sem CUE de mesmo nome) ia sozinho para o chdman."""
        config_factory()
        ps1 = tmp_project / "source" / "roms" / "ps1"
        ps1.mkdir()
        (ps1 / "track01.bin").write_bytes(b"\0" * 32)
        (ps1 / "game.cue").write_text("FILE track01.bin BINARY\n  TRACK 01 MODE2/2352\n")
        inputs: list[str] = []
        with (
            patch("emupipeline.core.exec.subprocess.run", side_effect=_chdman_writes(inputs)),
            patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
        ):
            _run_compress()
        assert inputs == ["createcd game.cue"]

    def test_delete_original_takes_the_quoted_gdi_tracks(self, config_factory, tmp_project):
        config_factory({"compress": {"delete_original": True}})
        dc = tmp_project / "source" / "roms" / "dreamcast"
        dc.mkdir()
        (dc / "Track 01.bin").write_bytes(b"\0" * 32)
        (dc / "Track 02.raw").write_bytes(b"\1" * 32)
        (dc / "game.gdi").write_text(
            '2\n1 0 4 2352 "Track 01.bin" 0\n2 756 0 2352 "Track 02.raw" 0\n'
        )
        inputs: list[str] = []
        with (
            patch("emupipeline.core.exec.subprocess.run", side_effect=_chdman_writes(inputs)),
            patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
        ):
            _run_compress()
        assert sorted(p.name for p in dc.iterdir() if p.is_file()) == ["game.chd"]


# ---------------------------------------------------------------------------
# Pastas do EmuDeck e listas de discos (.m3u)
# ---------------------------------------------------------------------------


def _compress_with_fakes(mode=ExecutionMode.NORMAL, audit=None):
    from emupipeline.steps.step_compress import RomCompressor

    rc = RomCompressor(mode=mode, audit=audit)
    with (
        patch("shutil.which", return_value=_REAL_BIN),
        patch("emupipeline.core.exec.subprocess.run", side_effect=_tool_writes_output),
        patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
    ):
        rc.run()
    return rc


class TestEmuDeckFolders:
    """O EmuDeck usa gc e megacd; antes o step só conhecia gamecube e segacd, e calava."""

    @pytest.mark.parametrize(
        ("folder", "ext"),
        [
            ("gc", "rvz"),
            ("gamecube", "rvz"),
            ("primehacks", "rvz"),
            ("megacd", "chd"),
            ("megacdjp", "chd"),
            ("saturnjp", "chd"),
            ("neogeocdjp", "chd"),
            ("tg-cd", "chd"),
            ("pcfx", "chd"),
            ("amigacd32", "chd"),
            ("cd32", "chd"),
            ("PSX", "chd"),
        ],
    )
    def test_folder_is_known(self, config_factory, tmp_project, folder, ext):
        config_factory()
        roms = tmp_project / "source" / "roms" / folder
        roms.mkdir()
        _make_iso(roms / "game.iso")
        assert _compress_with_fakes().get_stats().get("compressed") == 1
        assert (roms / f"game.{ext}").exists()

    def test_the_users_own_folder_name_counts(self, config_factory, tmp_project):
        config_factory({"catalog": {"system_aliases": {"Cube games": "gc"}}})
        roms = tmp_project / "source" / "roms" / "Cube games"
        roms.mkdir()
        _make_iso(roms / "game.iso")
        assert _compress_with_fakes().get_stats().get("compressed") == 1

    def test_ps2_iso_is_still_a_dvd_under_another_folder_name(self, config_factory, tmp_project):
        config_factory()
        roms = tmp_project / "source" / "roms" / "playstation2"
        roms.mkdir()
        _make_iso(roms / "game.iso")
        from emupipeline.steps.step_compress import RomCompressor

        with (
            patch("shutil.which", return_value=_REAL_BIN),
            patch(
                "emupipeline.core.exec.subprocess.run", side_effect=_tool_writes_output
            ) as mock_run,
            patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
        ):
            RomCompressor().run()
        assert "createdvd" in mock_run.call_args.args[0]


class TestPlaylists:
    """O .m3u de um jogo de vários discos acompanha o disco comprimido."""

    def _game(self, config_factory, tmp_project, playlist: bytes, **compress) -> Path:
        config_factory({"compress": {"delete_original": True, **compress}})
        psx = tmp_project / "source" / "roms" / "psx"
        psx.mkdir()
        for n in (1, 2):
            (psx / f"G (Disc {n}).bin").write_bytes(b"\x00" * 32)
            (psx / f"G (Disc {n}).cue").write_text(
                f'FILE "G (Disc {n}).bin" BINARY\n  TRACK 01 MODE2/2352\n'
            )
        (psx / "G.m3u").write_bytes(playlist)
        return psx

    def test_points_to_the_compressed_discs(self, config_factory, tmp_project):
        psx = self._game(config_factory, tmp_project, b"G (Disc 1).cue\nG (Disc 2).cue\n")
        rc = _compress_with_fakes()
        assert (psx / "G.m3u").read_bytes() == b"G (Disc 1).chd\nG (Disc 2).chd\n"
        assert rc.get_stats()["playlists_updated"] == 1
        assert not (psx / "G (Disc 1).cue").exists()

    def test_the_rest_of_the_file_stays_the_same(self, config_factory, tmp_project):
        text = "\ufeff#EXTM3U\r\n./G (Disc 1).CUE|Disc é 1\r\n\r\nG (Disc 9).cue".encode()
        psx = self._game(config_factory, tmp_project, text)
        (psx / "G (Disc 1).cue").rename(psx / "G (Disc 1).CUE")
        _compress_with_fakes()
        assert (psx / "G.m3u").read_bytes() == text.replace(b"1).CUE", b"1).chd")

    def test_restore_brings_back_the_old_playlist(self, config_factory, tmp_project):
        from emupipeline.core.trash import list_runs, restore

        psx = self._game(config_factory, tmp_project, b"G (Disc 1).cue\nG (Disc 2).cue\n")
        _compress_with_fakes()
        (run,) = list_runs(tmp_project)
        restore(tmp_project, run.run_id)
        assert (psx / "G.m3u").read_bytes() == b"G (Disc 1).cue\nG (Disc 2).cue\n"
        assert (psx / "G (Disc 1).cue").exists()

    def test_nothing_changes_while_the_original_stays(self, config_factory, tmp_project):
        psx = self._game(config_factory, tmp_project, b"G (Disc 1).cue\n", delete_original=False)
        rc = _compress_with_fakes()
        assert (psx / "G.m3u").read_bytes() == b"G (Disc 1).cue\n"
        assert "playlists_updated" not in rc.get_stats()

    def test_a_list_broken_before_is_repaired(self, config_factory, tmp_project):
        """Comprimido por uma versão antiga (ou pelo EmuDeck): só a lista ficou para trás."""
        config_factory()
        psx = tmp_project / "source" / "roms" / "psx"
        psx.mkdir()
        (psx / "G.chd").write_bytes(b"chd")
        (psx / "G.m3u").write_bytes(b"G.cue\n")
        _compress_with_fakes()
        assert (psx / "G.m3u").read_bytes() == b"G.chd\n"

    def test_a_disc_in_a_subfolder(self, config_factory, tmp_project):
        config_factory()
        psx = tmp_project / "source" / "roms" / "psx"
        (psx / "discs").mkdir(parents=True)
        (psx / "discs" / "G.chd").write_bytes(b"chd")
        (psx / "G.m3u").write_bytes(b"discs\\G.cue\n")
        _compress_with_fakes()
        assert (psx / "G.m3u").read_bytes() == b"discs\\G.chd\n"

    def test_separate_output_folder_leaves_the_list(self, config_factory, tmp_project):
        psx = self._game(
            config_factory,
            tmp_project,
            b"G (Disc 1).cue\n",
            output_dir=str(tmp_project / "output" / "chd"),
        )
        _compress_with_fakes()
        assert (psx / "G.m3u").read_bytes() == b"G (Disc 1).cue\n"

    def test_a_failure_is_an_error_and_keeps_the_list(self, config_factory, tmp_project):
        psx = self._game(config_factory, tmp_project, b"G (Disc 1).cue\n")
        from emupipeline.steps.step_compress import RomCompressor

        with patch.object(RomCompressor, "replace_in_place", side_effect=OSError("full")):
            rc = _compress_with_fakes()
        assert (psx / "G.m3u").read_bytes() == b"G (Disc 1).cue\n"
        assert rc.get_stats()["error"] == 1

    def test_dry_run_only_tells(self, config_factory, tmp_project, caplog):
        from emupipeline.core.logger import add_global_handler, remove_global_handler

        psx = self._game(config_factory, tmp_project, b"G (Disc 1).cue\n")
        add_global_handler(caplog.handler)
        try:
            _compress_with_fakes(ExecutionMode.DRY_RUN)
        finally:
            remove_global_handler(caplog.handler)
        assert (psx / "G.m3u").read_bytes() == b"G (Disc 1).cue\n"
        assert "G.m3u" in caplog.text

    def test_audit_records_it(self, config_factory, tmp_project):
        psx = self._game(config_factory, tmp_project, b"G (Disc 1).cue\n")
        audit = AuditReport()
        _compress_with_fakes(ExecutionMode.AUDIT, audit)
        assert (psx / "G.m3u").read_bytes() == b"G (Disc 1).cue\n"
        assert [e.source for e in audit.entries() if e.action == "update_playlist"] == [
            str(psx / "G.m3u")
        ]


class TestUnknownFoldersAreTold:
    def test_disc_images_in_an_unsupported_system(self, config_factory, tmp_project, caplog):
        """Pasta de sistema sem formato era pulada sem uma palavra (foi assim com o gc)."""
        from emupipeline.core.logger import add_global_handler, remove_global_handler

        config_factory()
        for rel in ("xbox/h.iso", "xbox/g.iso", "snes/a.sfc", "psx/ok.iso"):
            path = tmp_project / "source" / "roms" / rel
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"x")
        add_global_handler(caplog.handler)
        try:
            _compress_with_fakes()
        finally:
            remove_global_handler(caplog.handler)
        assert "No format to compress: xbox (2 disc image(s))" in caplog.text
        assert "snes" not in caplog.text


def _said(rc, level: str = "warning"):
    """Roda o step (sem programa de verdade) e devolve o que ele disse neste nível."""
    with (
        patch("emupipeline.steps.step_compress.binary_path", return_value=_REAL_BIN),
        patch.object(rc.logger, level) as logged,
        patch.object(rc.logger, "log") as log,
    ):
        rc.run()
    said = [str(c.args[0]) for c in logged.call_args_list]
    return "\n".join([*said, *(str(c.args[1]) for c in log.call_args_list)])


class TestWhatIsNotCompressedIsTold:
    def test_other_formats_and_loose_discs(self, config_factory, tmp_project):
        """Antes: só "Nenhuma ROM para comprimir"."""
        config_factory()
        roms = tmp_project / "source" / "roms"
        for name in (
            "psx/a.zip",
            "psx/b.ecm",
            "psx/ready.chd",
            "psx/.hidden/c.iso",
            "dreamcast/s.bin",
            "loose.iso",
            "sf2.zip",
        ):
            (roms / name).parent.mkdir(parents=True, exist_ok=True)
            (roms / name).write_bytes(b"x")
        from emupipeline.steps.step_compress import RomCompressor

        said = _said(RomCompressor(mode=ExecutionMode.DRY_RUN))
        assert "psx: not compressed by this step: 1 .ecm, 1 .zip" in said
        assert "dreamcast: not compressed by this step: 1 .bin" in said
        assert "extract" in said
        assert "loose.iso" in said and "folder of a system" in said
        assert "psx/.hidden (hidden)" in said
        assert ".chd" not in said and "sf2.zip" not in said

    def test_a_disc_outside_and_something_to_do(self, config_factory, tmp_project):
        """Com trabalho a fazer, os avisos vão no resumo."""
        config_factory()
        psx = tmp_project / "source" / "roms" / "psx"
        psx.mkdir()
        _make_iso(psx / "a.iso")
        (psx / "b.zip").write_bytes(b"x")
        from emupipeline.steps.step_compress import RomCompressor

        said = _said(RomCompressor(mode=ExecutionMode.DRY_RUN))
        assert "psx: not compressed by this step: 1 .zip" in said


class TestTwoDiscsOneName:
    def test_the_other_one_is_named_and_not_said_to_be_done(self, config_factory, tmp_project):
        """a.cue e a.iso: o segundo saía como "o comprimido já existe"."""
        config_factory()
        psx = tmp_project / "source" / "roms" / "psx"
        psx.mkdir()
        _make_iso(psx / "a.iso")
        (psx / "a.bin").write_bytes(b"x")
        (psx / "a.cue").write_text('FILE "a.bin" BINARY\n  TRACK 01 MODE2/2352\n')
        from emupipeline.steps.step_compress import RomCompressor

        rc = RomCompressor(mode=ExecutionMode.DRY_RUN)
        said = _said(rc)
        assert "a.iso: a.cue also becomes a.chd" in said
        assert rc.get_stats() == {"skipped_collision": 1, "dry_run": 1}


class TestTimeLimit:
    @pytest.mark.parametrize(("minutes", "seconds"), [(None, 3600), (0, None), (5, 300)])
    def test_comes_from_the_config(self, programs, config_factory, tmp_project, minutes, seconds):
        config_factory({} if minutes is None else {"compress": {"timeout_min": minutes}})
        from emupipeline.steps.step_compress import RomCompressor

        src = tmp_project / "a.iso"
        RomCompressor()._compress("chd", src, src, "chdman", "zstd", 5, "cso")
        assert [k["timeout"] for k in programs.kwargs] == [seconds]


class TestSheetWithMissingTracks:
    """D33: o chdman gira para sempre num .cue cuja faixa não está na pasta."""

    @pytest.mark.parametrize(
        ("name", "text", "said"),
        [
            ("a.cue", 'FILE "a.bin" BINARY\n', "TRACK"),
            ("a.cue", 'FILE "missing.bin" BINARY\n  TRACK 01 MODE2/2352\n', "missing.bin"),
            ("a.cue", "junk", "no track"),
            ("a.gdi", "1\n1 0 4 2352 track01.bin 0\n", "track01.bin"),
        ],
    )
    def test_is_told_before_the_program_runs(
        self, config_factory, tmp_project, programs, name, text, said
    ):
        config_factory()
        system = "dreamcast" if name.endswith(".gdi") else "psx"
        folder = tmp_project / "source" / "roms" / system
        folder.mkdir(parents=True)
        (folder / name).write_text(text)
        from emupipeline.steps.step_compress import RomCompressor

        step = RomCompressor()
        with (
            patch("emupipeline.steps.step_compress.binary_path", return_value="/bin/chdman"),
            patch.object(step.logger, "warning") as warning,
        ):
            step.run()
        assert programs.called("chdman") == []
        # Pulado, e não erro: três destes paravam o lote inteiro (disjuntor).
        assert step.get_stats() == {"skipped_bad_disc": 1}
        assert any(said in c.args[0] for c in warning.call_args_list)
        assert (folder / name).read_text() == text


_SYNC = b"\0" + b"\xff" * 10 + b"\0" + b"\0\2\0"  # começo de um setor bruto de CD


def _sector(mode: int) -> bytes:
    return (_SYNC + bytes([mode])).ljust(2352, b"\0")


def _compress_folder(config_factory, tmp_project, system, files, **compress):
    """Roda o step numa pasta com `files`; devolve o step, os comandos e o que foi lido."""
    config_factory({"compress": compress})
    from emupipeline.steps.step_compress import RomCompressor

    folder = tmp_project / "source" / "roms" / system
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    commands: list[list[str]] = []
    sheets: list[str] = []

    def run(cmd, **kw):
        commands.append([Path(a).name if "/" in a else a for a in cmd[1:]])
        source = Path(cmd[cmd.index("-i") + 1] if "-i" in cmd else cmd[1])
        if source.suffix == ".cue":
            sheets.append(source.read_bytes().decode())
        Path(cmd[cmd.index("-o") + 1]).write_bytes(b"CHD" * 10)
        return MagicMock(returncode=0, stderr="")

    step = RomCompressor()
    with (
        patch("emupipeline.core.exec.subprocess.run", side_effect=run),
        patch("emupipeline.steps.step_compress.binary_path", return_value=_REAL_BIN),
        patch("emupipeline.steps.step_compress.verify.disc_image", side_effect=_verified),
    ):
        said = _said(step)
    return step, commands, sheets, said


def _states(step) -> dict[str, int]:
    return {k: v for k, v in step.get_stats().items() if not k.startswith("bytes_")}


class TestBinWithoutCue:
    """O chdman gira para sempre com um .bin direto: cada um segurava o step por 60 minutos."""

    @pytest.mark.parametrize(
        ("data", "track"),
        [
            (_sector(1), "TRACK 01 MODE1/2352"),
            (_sector(2), "TRACK 01 MODE2/2352"),
            (b"\0" * 32768 + b"\1CD001" + b"\0" * 2042, "TRACK 01 MODE1/2048"),
        ],
    )
    def test_goes_through_a_cue_made_for_it(self, config_factory, tmp_project, data, track):
        step, commands, sheets, _ = _compress_folder(
            config_factory, tmp_project, "psx", {"game.bin": data}
        )
        assert _states(step) == {"compressed": 1}
        assert commands[0][0] == "createcd" and commands[0][2].endswith(".cue")
        assert sheets == [f'FILE "game.bin" BINARY\n  {track}\n    INDEX 01 00:00:00\n']
        names = sorted(p.name for p in (tmp_project / "source/roms/psx").iterdir())
        assert names == ["game.bin", "game.chd"]  # o .cue era temporário

    @pytest.mark.parametrize(
        ("name", "data", "why"),
        [
            ("scph1001.bin", b"\x5a" * 524288, "BIOS"),
            ("short.bin", _sector(2)[:-1], "BIOS"),
            ("Game (Track 1).bin", _sector(2), ".cue"),
            ('a"b.bin', _sector(2), "quotation marks"),
        ],
    )
    def test_what_is_not_a_disc_stays(self, config_factory, tmp_project, name, data, why):
        step, commands, _, said = _compress_folder(
            config_factory, tmp_project, "psx", {name: data}, delete_original=True
        )
        assert commands == [] and _states(step) == {"skipped_bad_disc": 1}
        assert name in said and why in said
        assert (tmp_project / "source/roms/psx" / name).read_bytes() == data


class TestBadDiscsDoNotStopTheRest:
    def test_empty_and_cut_files(self, config_factory, tmp_project):
        """Vazio: o chdman trava. Cortado: falha; três paravam o lote inteiro."""
        files = {f"bad{n}.iso": b"x" * (2048 * n + 7) for n in range(3)}
        files |= {"empty.iso": b"", "zz.iso": bytes(2048)}
        step, commands, _, said = _compress_folder(config_factory, tmp_project, "psx", files)
        assert _states(step) == {"skipped_bad_disc": 4, "compressed": 1}
        assert [c[2] for c in commands] == ["zz.iso"]
        assert "empty.iso: is empty" in said and "bad1.iso: " in said and "cut" in said

    @pytest.mark.parametrize(("system", "ok"), [("psx", 1), ("ps2", 0)])
    def test_raw_sectors_are_a_cd_and_never_a_dvd(self, config_factory, tmp_project, system, ok):
        step, _, _, _ = _compress_folder(
            config_factory, tmp_project, system, {"a.iso": bytes(2352)}
        )
        assert _states(step) == ({"compressed": 1} if ok else {"skipped_bad_disc": 1})

    @pytest.mark.parametrize("name", ["a.iso", "a.gcm"])
    def test_not_a_gamecube_disc(self, config_factory, tmp_project, name):
        step, commands, _, said = _compress_folder(
            config_factory, tmp_project, "gc", {name: bytes(2048)}
        )
        assert commands == [] and _states(step) == {"skipped_bad_disc": 1}
        assert "GameCube" in said

    def test_an_unreadable_file(self, config_factory, tmp_project):
        from emupipeline.steps.step_compress import _disc_problem

        assert "cannot read it" in _disc_problem(tmp_project / "gone.iso", "chd", dvd=True)

    def test_dry_run_says_the_same(self, config_factory, tmp_project):
        from emupipeline.steps.step_compress import RomCompressor

        config_factory()
        folder = tmp_project / "source/roms/psx"
        folder.mkdir()
        (folder / "empty.iso").write_bytes(b"")
        step = RomCompressor(mode=ExecutionMode.DRY_RUN)
        with patch("emupipeline.steps.step_compress.binary_path", return_value=_REAL_BIN):
            _said(step)
        assert _states(step) == {"skipped_bad_disc": 1}


class TestLikeEmuDeck:
    """O que o EmuDeck faz melhor: zstd no DVD, PSP em CHD, .cue de Dreamcast, CD-i e CDTV."""

    @pytest.mark.parametrize(
        ("system", "compress", "expected"),
        [
            ("ps2", {}, ["-c", "zstd"]),
            ("ps2", {"dvd_codec": "chdman"}, []),
            ("psp", {"psp_format": "chd"}, ["-hs", "2048", "-c", "zstd"]),
            ("psp", {"psp_format": "chd", "dvd_codec": "chdman"}, ["-hs", "2048"]),
        ],
    )
    def test_dvd_options(self, config_factory, tmp_project, system, compress, expected):
        step, commands, _, _ = _compress_folder(
            config_factory, tmp_project, system, {"a.iso": bytes(2048)}, **compress
        )
        ((create, _, source, _, _, *options),) = commands
        assert (create, source, options) == ("createdvd", "a.iso", expected)
        assert (tmp_project / "source/roms" / system / "a.chd").exists()

    def test_cds_keep_the_codecs_of_chdman(self, config_factory, tmp_project):
        _, commands, _, _ = _compress_folder(
            config_factory, tmp_project, "psx", {"a.iso": bytes(2048)}
        )
        assert "-c" not in commands[0]

    @pytest.mark.parametrize("system", ["dreamcast", "cdimono1", "cdtv"])
    def test_cue_folders(self, config_factory, tmp_project, system):
        cue = b'FILE "a.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
        step, commands, _, _ = _compress_folder(
            config_factory, tmp_project, system, {"a.cue": cue, "a.bin": _sector(1)}
        )
        assert _states(step) == {"compressed": 1}
        assert commands[0][:3] == ["createcd", "-i", "a.cue"]


class TestCueMadeOnWindows:
    """No Linux o chdman não acha "GAME.BIN" se o arquivo é game.bin, nem lê um .cue com BOM."""

    @pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"])
    @pytest.mark.parametrize("cited", [b"GAME.BIN", b"game.bin"])
    def test_a_fixed_copy_is_used(self, config_factory, tmp_project, bom, cited):
        rest = b" BINARY\r\n  TRACK 01 MODE2/2352\r\n    INDEX 01 00:00:00\r\n"
        cue = bom + b'FILE "' + cited + b'"' + rest
        step, commands, sheets, _ = _compress_folder(
            config_factory,
            tmp_project,
            "psx",
            {"game.cue": cue, "game.bin": _sector(2)},
            delete_original=True,
        )
        assert _states(step) == {"compressed": 1}
        assert sheets == [(b'FILE "game.bin"' + rest).decode()]
        same = not bom and cited == b"game.bin"
        assert (commands[0][2] == "game.cue") is same  # certo: o próprio arquivo
        folder = tmp_project / "source/roms/psx"
        kept = {p.name: p.read_bytes() for p in folder.rglob(".emupipeline-original/*/files/*")}
        assert kept == {"game.cue": cue, "game.bin": _sector(2)}  # o original, não a cópia

    def test_two_files_that_differ_only_in_case(self, config_factory, tmp_project):
        """Não dá para saber qual é: dito, e nada é feito."""
        cue = b'FILE "GAME.BIN" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n'
        files = {"x.cue": cue, "game.bin": _sector(2), "Game.bin": _sector(2)}
        _, commands, _, said = _compress_folder(config_factory, tmp_project, "psx", files)
        assert "x.cue: names GAME.BIN, which is not in the folder" in said
        assert all("x.cue" not in c for c in commands)


def test_kept_originals_are_explained(config_factory, tmp_project):
    """delete_original ligado depois: os originais antigos ficam, e o resumo diz por quê."""
    from emupipeline.steps.step_compress import RomCompressor

    assert "delete_original" in RomCompressor.default_skip_hints["skipped_exists"]


class TestSheetEdges:
    """Ramos do que um CUE ou GDI pode citar."""

    def _folder(self, tmp_path: Path, **files: bytes) -> Path:
        for name, data in files.items():
            (tmp_path / name.replace("_", ".")).write_bytes(data)
        return tmp_path

    @pytest.mark.parametrize("name", ["../outside.bin", "/etc/hostname"])
    def test_a_track_outside_the_folder_is_not_taken(self, tmp_path, name):
        from emupipeline.steps.step_compress import _find_track

        folder = tmp_path / "psx"
        folder.mkdir()
        (tmp_path / "outside.bin").write_bytes(b"x")
        assert _find_track(folder, name) is None
        assert _find_track(folder, "does-not-exist/a.bin") is None

    def test_an_empty_track_is_told(self, tmp_path):
        """O chdman trava num GDI com uma faixa vazia."""
        from emupipeline.steps.step_compress import _disc_problem

        folder = self._folder(tmp_path, a_gdi=b"1\n1 0 4 2352 v.bin 0\n", v_bin=b"")
        assert _disc_problem(folder / "a.gdi", "chd", dvd=False) == ("names v.bin, which is empty")

    def test_a_gdi_with_another_case_is_fixed(self, tmp_path):
        from emupipeline.steps.step_compress import _tool_input

        folder = self._folder(tmp_path, a_gdi=b"1\n1 0 4 2352 TRACK01.BIN 0\n", track01_bin=b"x")
        with _tool_input(folder / "a.gdi", "chd") as sheet:
            assert sheet.suffix == ".gdi"
            assert sheet.read_bytes() == b"1\n1 0 4 2352 track01.bin 0\n"
            assert (sheet.parent / "track01.bin").read_bytes() == b"x"
        assert not sheet.exists()

    def test_the_same_track_twice(self, tmp_path):
        from emupipeline.steps.step_compress import _tool_input

        cue = b'FILE "A.BIN" BINARY\nFILE "a.bin" BINARY\nFILE "gone.bin" BINARY\n'
        folder = self._folder(tmp_path, x_cue=cue, a_bin=b"x")
        with _tool_input(folder / "x.cue", "chd") as sheet:
            assert sheet.read_bytes().count(b'"a.bin"') == 2

    @pytest.mark.parametrize("magic", [b"WBFS", bytes.fromhex("01c00bb1")])
    def test_containers_named_iso_go_to_dolphin(self, tmp_path, magic):
        from emupipeline.steps.step_compress import _disc_problem

        (tmp_path / "a.iso").write_bytes(magic.ljust(64, b"\0"))
        assert _disc_problem(tmp_path / "a.iso", "rvz", dvd=False) == ""
        (tmp_path / "a.gcz").write_bytes(b"x")
        assert _disc_problem(tmp_path / "a.gcz", "rvz", dvd=False) == ""
