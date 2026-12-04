"""
Testes para step_upscale (Upscaler).

Foco em:
  - Binário não encontrado → retorna early com log de erro
  - Sem imagens → retorna early sem chamar subprocess
  - Dry-run → não chama subprocess
  - Sucesso: subprocess chamado com args corretos, stats["processed"] setado
  - CalledProcessError → stats["error"] = 1
  - Pós-processamento Pillow: UnsharpMask chamado por imagem, erros individuais logados
  - Pillow ausente → post-processing ignorado com warning
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from emupipeline.core.execution_mode import ExecutionMode

# Caminho real que existe no Linux mas não é waifu2x (binary check passa)
_REAL_BIN = "/usr/bin/false"
# Caminho que definitivamente não existe
_FAKE_BIN = "/nonexistent/waifu2x_never_exists"


# ---------------------------------------------------------------------------
# Binário não encontrado
# ---------------------------------------------------------------------------


class TestBinaryNotFound:
    def test_missing_binary_does_not_call_subprocess(self, config_factory, tmp_project):
        config_factory(
            {
                "upscale": {
                    "engine": "waifu2x",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": False,
                },
                "tools": {"waifu2x": {"path": _FAKE_BIN}},
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()

        with patch("emupipeline.core.exec.subprocess.run") as mock_run:
            upscaler.run()
            mock_run.assert_not_called()

    def test_missing_binary_error_stat_not_set(self, config_factory, tmp_project):
        config_factory(
            {
                "upscale": {
                    "engine": "realesrgan",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": False,
                },
                "tools": {"realesrgan": {"path": _FAKE_BIN}},
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()
        upscaler.run()
        # binary não encontrado → retorna antes de marcar error
        assert upscaler.get_stats() == {}


# ---------------------------------------------------------------------------
# Sem imagens no diretório
# ---------------------------------------------------------------------------


class TestNoImages:
    def test_empty_directory_returns_early(self, config_factory, tmp_project):
        # source/images existe mas está vazio
        config_factory(
            {
                "upscale": {
                    "engine": "waifu2x",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": False,
                },
                "tools": {"waifu2x": {"path": _REAL_BIN}},
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()

        with patch("emupipeline.core.exec.subprocess.run") as mock_run:
            upscaler.run()
            mock_run.assert_not_called()

    def test_empty_directory_leaves_stats_empty(self, config_factory, tmp_project):
        config_factory(
            {
                "upscale": {
                    "engine": "waifu2x",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": False,
                },
                "tools": {"waifu2x": {"path": _REAL_BIN}},
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()
        upscaler.run()
        assert upscaler.get_stats() == {}


# ---------------------------------------------------------------------------
# Dry-run
# ---------------------------------------------------------------------------


class TestDryRun:
    def test_dry_run_does_not_call_subprocess(self, config_factory, tmp_project):
        img = tmp_project / "source" / "images" / "sf2.png"
        img.write_bytes(b"PNG")

        config_factory(
            {
                "upscale": {
                    "engine": "waifu2x",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": False,
                },
                "tools": {"waifu2x": {"path": _REAL_BIN}},
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler(mode=ExecutionMode.DRY_RUN)

        with patch("emupipeline.core.exec.subprocess.run") as mock_run:
            upscaler.run()
            mock_run.assert_not_called()

    def test_dry_run_leaves_stats_empty(self, config_factory, tmp_project):
        img = tmp_project / "source" / "images" / "sf2.png"
        img.write_bytes(b"PNG")

        config_factory(
            {
                "upscale": {
                    "engine": "waifu2x",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": False,
                },
                "tools": {"waifu2x": {"path": _REAL_BIN}},
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler(mode=ExecutionMode.DRY_RUN)
        upscaler.run()
        stats = upscaler.get_stats()
        assert "processed" not in stats
        assert "error" not in stats


# ---------------------------------------------------------------------------
# Sucesso — subprocess chamado corretamente
# ---------------------------------------------------------------------------


class TestSuccessfulUpscale:
    def test_calls_subprocess_with_scale_arg(self, config_factory, tmp_project):
        img = tmp_project / "source" / "images" / "sf2.png"
        img.write_bytes(b"PNG")

        config_factory(
            {
                "upscale": {
                    "engine": "waifu2x",
                    "scale": 4,
                    "output_format": "webp",
                    "workers": 2,
                    "post_process": False,
                },
                "tools": {"waifu2x": {"path": _REAL_BIN}},
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()

        with patch("emupipeline.core.exec.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            upscaler.run()

        assert mock_run.called
        cmd = mock_run.call_args[0][0]
        assert "-s" in cmd
        assert "4" in cmd

    def test_calls_subprocess_with_format_arg(self, config_factory, tmp_project):
        img = tmp_project / "source" / "images" / "sf2.png"
        img.write_bytes(b"PNG")

        config_factory(
            {
                "upscale": {
                    "engine": "waifu2x",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": False,
                },
                "tools": {"waifu2x": {"path": _REAL_BIN}},
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()

        with patch("emupipeline.core.exec.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            upscaler.run()

        cmd = mock_run.call_args[0][0]
        assert "-f" in cmd
        assert "webp" in cmd

    def test_processed_stat_set_on_success(self, config_factory, tmp_project):
        img = tmp_project / "source" / "images" / "sf2.png"
        img.write_bytes(b"PNG")

        config_factory(
            {
                "upscale": {
                    "engine": "waifu2x",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": False,
                },
                "tools": {"waifu2x": {"path": _REAL_BIN}},
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()

        with patch("emupipeline.core.exec.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            upscaler.run()

        assert upscaler.get_stats().get("processed", 0) >= 1

    def test_uses_realesrgan_bin_when_engine_is_realesrgan(self, config_factory, tmp_project):
        img = tmp_project / "source" / "images" / "sf2.png"
        img.write_bytes(b"PNG")

        config_factory(
            {
                "upscale": {
                    "engine": "realesrgan",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": False,
                },
                "tools": {"realesrgan": {"path": _REAL_BIN}},
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()

        with patch("emupipeline.core.exec.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            upscaler.run()

        assert mock_run.called
        cmd_str = str(mock_run.call_args[0][0])
        # O config resolve links simbólicos: em runners novos /usr/bin/false é um
        # link para o coreutils em Rust. Compara com o caminho resolvido.
        assert str(Path(_REAL_BIN).resolve()) in cmd_str


# ---------------------------------------------------------------------------
# CalledProcessError
# ---------------------------------------------------------------------------


class TestUpscalerError:
    def test_failure_returncode_sets_error_stat(self, config_factory, tmp_project):
        img = tmp_project / "source" / "images" / "sf2.png"
        img.write_bytes(b"PNG")

        config_factory(
            {
                "upscale": {
                    "engine": "waifu2x",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": False,
                },
                "tools": {"waifu2x": {"path": _REAL_BIN}},
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()

        with patch(
            "emupipeline.core.exec.subprocess.run",
            return_value=MagicMock(returncode=1, stderr=""),
        ):
            upscaler.run()

        assert upscaler.get_stats().get("error") == 1

    def test_failure_does_not_propagate(self, config_factory, tmp_project):
        img = tmp_project / "source" / "images" / "sf2.png"
        img.write_bytes(b"PNG")

        config_factory(
            {
                "upscale": {
                    "engine": "waifu2x",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": False,
                },
                "tools": {"waifu2x": {"path": _REAL_BIN}},
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()

        # Não deve levantar exceção com returncode != 0
        with patch(
            "emupipeline.core.exec.subprocess.run",
            return_value=MagicMock(returncode=1, stderr=""),
        ):
            upscaler.run()


# ---------------------------------------------------------------------------
# Pós-processamento Pillow (UnsharpMask)
# ---------------------------------------------------------------------------


class TestSharpen:
    def _setup(self, config_factory, tmp_project, post_process: bool):
        img = tmp_project / "source" / "images" / "sf2.png"
        img.write_bytes(b"PNG")
        out_dir = tmp_project / "output" / "upscaled"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "sf2.webp").write_bytes(b"webp_data_here")
        config_factory(
            {
                "upscale": {
                    "engine": "waifu2x",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": post_process,
                },
                "tools": {"waifu2x": {"path": _REAL_BIN}},
            }
        )

    def test_unsharp_called_when_post_process_true(self, config_factory, tmp_project):
        self._setup(config_factory, tmp_project, post_process=True)
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()

        with (
            patch.object(Upscaler, "_apply_unsharp") as mock_apply,
            patch("emupipeline.core.exec.subprocess.run", return_value=MagicMock(returncode=0)),
        ):
            upscaler.run()

        mock_apply.assert_called_once()

    def test_unsharp_not_called_when_post_process_false(self, config_factory, tmp_project):
        self._setup(config_factory, tmp_project, post_process=False)
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()

        with (
            patch.object(Upscaler, "_apply_unsharp") as mock_apply,
            patch("emupipeline.core.exec.subprocess.run", return_value=MagicMock(returncode=0)),
        ):
            upscaler.run()

        mock_apply.assert_not_called()

    def test_exact_imagemagick_spec_is_used(
        self, config_factory, tmp_project, fake_magick, programs
    ):
        """O -unsharp do config vai igual ao ImageMagick (antes: aproximação no Pillow)."""
        self._setup(config_factory, tmp_project, post_process=True)
        out_dir = tmp_project / "output" / "upscaled"
        from emupipeline.steps.step_upscale import Upscaler

        Upscaler()._apply_unsharp(out_dir, "webp", "0x1.5+0.7+0.01")
        (cmd,) = [c for c in programs.called("magick") if "-unsharp" in c]
        assert cmd[cmd.index("-unsharp") + 1] == "0x1.5+0.7+0.01"
        assert cmd[-1].startswith("webp:")

    def test_one_failure_does_not_abort_the_rest(
        self, config_factory, tmp_project, fake_magick, programs
    ):
        self._setup(config_factory, tmp_project, post_process=True)
        out_dir = tmp_project / "output" / "upscaled"
        (out_dir / "kof97.webp").write_bytes(b"outra")
        before = (out_dir / "sf2.webp").read_bytes()

        def fail_on_sf2(cmd):
            if "sf2.webp" in cmd[1]:
                return (1, "", "corrupt image")
            return fake_magick(cmd)

        programs.on("magick", fail_on_sf2)
        from emupipeline.steps.step_upscale import Upscaler

        up = Upscaler()
        up.update_stat("processed", 2)
        with patch.object(up.logger, "warning") as warning:
            up._apply_unsharp(out_dir, "webp", "0x1")
        assert up.get_stats()["post_processed"] == 1
        assert "sf2.webp" in warning.call_args.args[0]
        assert (out_dir / "sf2.webp").read_bytes() == before  # a que falhou fica como estava
        assert sorted(p.name for p in out_dir.iterdir()) == ["kof97.webp", "sf2.webp"]

    def test_invalid_spec_is_refused_at_config_load(self, config_factory):
        with pytest.raises(SystemExit, match="unsharp"):
            config_factory({"upscale": {"unsharp": "0x1; rm -rf /"}})


# ---------------------------------------------------------------------------
# get_stats
# ---------------------------------------------------------------------------


class TestGetStats:
    def test_initial_stats_empty(self, config_factory):
        config_factory()
        from emupipeline.steps.step_upscale import Upscaler

        assert Upscaler().get_stats() == {}

    def test_stats_returns_copy(self, config_factory):
        config_factory()
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler()
        stats = upscaler.get_stats()
        stats["injected"] = 999
        assert "injected" not in upscaler.get_stats()


# ---------------------------------------------------------------------------
# Modo AUDIT
# ---------------------------------------------------------------------------


class TestAuditMode:
    def _setup_with_image(self, config_factory, tmp_project):
        img = tmp_project / "source" / "images" / "sf2.png"
        img.write_bytes(b"PNG")
        config_factory(
            {
                "upscale": {
                    "engine": "waifu2x",
                    "scale": 2,
                    "output_format": "webp",
                    "workers": 1,
                    "post_process": False,
                },
                "tools": {"waifu2x": {"path": _REAL_BIN}},
            }
        )

    def test_audit_records_per_image(self, config_factory, tmp_project):
        from emupipeline.core.execution_mode import AuditReport, ExecutionMode

        self._setup_with_image(config_factory, tmp_project)
        audit = AuditReport()
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler(mode=ExecutionMode.AUDIT, audit=audit)
        upscaler.run()

        assert audit.total >= 1
        assert "upscale_waifu2x" in [e.action for e in audit.entries()]

    def test_audit_does_not_call_subprocess(self, config_factory, tmp_project):
        from emupipeline.core.execution_mode import AuditReport, ExecutionMode

        self._setup_with_image(config_factory, tmp_project)
        audit = AuditReport()
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler(mode=ExecutionMode.AUDIT, audit=audit)

        with patch("emupipeline.core.exec.subprocess.run") as mock_run:
            upscaler.run()
            mock_run.assert_not_called()

    def test_audit_does_not_create_output_dir(self, config_factory, tmp_project):
        from emupipeline.core.execution_mode import AuditReport, ExecutionMode

        self._setup_with_image(config_factory, tmp_project)
        out_dir = tmp_project / "output" / "upscaled"
        assert not out_dir.exists()

        audit = AuditReport()
        from emupipeline.steps.step_upscale import Upscaler

        Upscaler(mode=ExecutionMode.AUDIT, audit=audit).run()

        assert not out_dir.exists()

    def test_audit_without_report_object_returns_early(self, config_factory, tmp_project):
        from emupipeline.core.execution_mode import ExecutionMode

        self._setup_with_image(config_factory, tmp_project)
        from emupipeline.steps.step_upscale import Upscaler

        upscaler = Upscaler(mode=ExecutionMode.AUDIT, audit=None)

        with patch("emupipeline.core.exec.subprocess.run") as mock_run:
            upscaler.run()  # não deve levantar exceção
            mock_run.assert_not_called()
