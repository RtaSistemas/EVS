"""
Testes para OriginalCleaner.

Cobertura: DRY_RUN, AUDIT (com/sem AuditReport), NORMAL (candidatos com/sem
WebP válido, confirmação cancelada, stdin não-tty, OSError no unlink),
process_file() individual, _find_candidates().
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"

# WebP de verdade (o Clean decodifica antes de descartar o original — WO-001 T3).
_VALID_WEBP = (_FIXTURES / "valid.webp").read_bytes()


@pytest.fixture(autouse=True)
def _magick(fake_magick):
    """O Clean decodifica cada WebP pelo ImageMagick (simulado aqui; real em integration)."""
    return fake_magick


def _make_png(path: Path, size: int = 40) -> None:
    path.write_bytes(b"PNG" * size)


def _make_webp(path: Path, size: int = 40) -> None:
    """WebP de verdade: o Clean decodifica antes de descartar o original (WO-001 T3)."""
    path.write_bytes(_VALID_WEBP)


# ---------------------------------------------------------------------------
# Modo DRY_RUN
# ---------------------------------------------------------------------------


class TestDryRunMode:
    def test_dry_run_does_not_delete(self, config_factory, tmp_project):
        config_factory()
        out = tmp_project / "output" / "images"
        out.mkdir(parents=True, exist_ok=True)
        png = out / "sf2.png"
        _make_png(png)
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        OriginalCleaner(mode=ExecutionMode.DRY_RUN).run()
        assert png.exists()

    def test_dry_run_leaves_stats_empty(self, config_factory, tmp_project):
        config_factory()
        out = tmp_project / "output" / "images"
        out.mkdir(parents=True, exist_ok=True)
        _make_png(out / "sf2.png")
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        cleaner = OriginalCleaner(mode=ExecutionMode.DRY_RUN)
        cleaner.run()
        assert "deleted" not in cleaner.get_stats()

    def test_dry_run_with_no_candidates_returns_early(self, config_factory, tmp_project):
        config_factory()
        out = tmp_project / "output" / "images"
        out.mkdir(parents=True, exist_ok=True)
        _make_png(out / "sf2.png")  # sem WebP correspondente

        from emupipeline.steps.step_clean import OriginalCleaner

        OriginalCleaner(mode=ExecutionMode.DRY_RUN).run()  # não deve levantar exceção


# ---------------------------------------------------------------------------
# Modo AUDIT
# ---------------------------------------------------------------------------


class TestAuditMode:
    def test_audit_records_delete_action(self, config_factory, tmp_project):
        config_factory()
        out = tmp_project / "output" / "images"
        out.mkdir(parents=True, exist_ok=True)
        _make_png(out / "sf2.png")
        _make_webp(out / "sf2.webp")

        audit = AuditReport()
        from emupipeline.steps.step_clean import OriginalCleaner

        OriginalCleaner(mode=ExecutionMode.AUDIT, audit=audit).run()

        assert audit.total >= 1
        assert audit.entries()[0].action == "delete_original"

    def test_audit_does_not_delete_file(self, config_factory, tmp_project):
        config_factory()
        out = tmp_project / "output" / "images"
        out.mkdir(parents=True, exist_ok=True)
        png = out / "kof97.png"
        _make_png(png)
        _make_webp(out / "kof97.webp")

        audit = AuditReport()
        from emupipeline.steps.step_clean import OriginalCleaner

        OriginalCleaner(mode=ExecutionMode.AUDIT, audit=audit).run()
        assert png.exists()

    def test_audit_without_report_object_returns_early(self, config_factory, tmp_project):
        config_factory()
        out = tmp_project / "output" / "images"
        out.mkdir(parents=True, exist_ok=True)
        _make_png(out / "sf2.png")
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        OriginalCleaner(mode=ExecutionMode.AUDIT, audit=None).run()  # não deve levantar


# ---------------------------------------------------------------------------
# Modo NORMAL
# ---------------------------------------------------------------------------


class TestNormalMode:
    def _setup(self, tmp_project):
        out = tmp_project / "output" / "images"
        out.mkdir(parents=True, exist_ok=True)
        return out

    def test_deletes_png_when_valid_webp_exists(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        png = out / "sf2.png"
        _make_png(png)
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        with (
            patch("builtins.input", return_value="DELETAR"),
            patch("sys.stdin.isatty", return_value=True),
        ):
            OriginalCleaner().run()

        assert not png.exists()

    def test_preserves_png_without_webp(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        png = out / "game.png"
        _make_png(png)  # sem .webp correspondente

        from emupipeline.steps.step_clean import OriginalCleaner

        with (
            patch("builtins.input", return_value="DELETAR"),
            patch("sys.stdin.isatty", return_value=True),
        ):
            OriginalCleaner().run()

        assert png.exists()

    def test_preserves_png_when_webp_too_small(self, config_factory, tmp_project):
        """WebP com menos de 50 bytes não é considerado válido."""
        config_factory()
        out = self._setup(tmp_project)
        png = out / "small.png"
        _make_png(png)
        (out / "small.webp").write_bytes(b"tiny")  # < 50 bytes

        from emupipeline.steps.step_clean import OriginalCleaner

        with (
            patch("builtins.input", return_value="DELETAR"),
            patch("sys.stdin.isatty", return_value=True),
        ):
            OriginalCleaner().run()

        assert png.exists()

    def test_cancel_confirmation_preserves_files(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        png = out / "sf2.png"
        _make_png(png)
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        with (
            patch("builtins.input", return_value="nao"),
            patch("sys.stdin.isatty", return_value=True),
        ):
            OriginalCleaner().run()

        assert png.exists()

    def test_non_tty_stdin_aborts(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        png = out / "sf2.png"
        _make_png(png)
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        with patch("sys.stdin.isatty", return_value=False):
            OriginalCleaner().run()

        assert png.exists()

    def test_deleted_stat_incremented(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        _make_png(out / "sf2.png")
        _make_webp(out / "sf2.webp")
        _make_png(out / "kof97.jpg")
        _make_webp(out / "kof97.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        cleaner = OriginalCleaner()
        with (
            patch("builtins.input", return_value="DELETAR"),
            patch("sys.stdin.isatty", return_value=True),
        ):
            cleaner.run()

        assert cleaner.get_stats().get("deleted", 0) == 2

    def test_oserror_on_unlink_increments_error_stat(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        _make_png(out / "sf2.png")
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        cleaner = OriginalCleaner()

        with (
            patch("builtins.input", return_value="DELETAR"),
            patch("sys.stdin.isatty", return_value=True),
            # O descarte agora passa pela lixeira (WO-001 T2): o erro vem do os.replace.
            patch("emupipeline.core.trash.os.replace", side_effect=OSError("permissão negada")),
        ):
            cleaner.run()

        assert cleaner.get_stats().get("error", 0) >= 1
        assert (out / "sf2.png").exists()

    def test_no_candidates_returns_early_without_prompt(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        _make_png(out / "lonely.png")  # sem webp

        from emupipeline.steps.step_clean import OriginalCleaner

        with patch("builtins.input", side_effect=AssertionError("input chamado inesperadamente")):
            OriginalCleaner().run()  # input NÃO deve ser chamado


# ---------------------------------------------------------------------------
# process_file() individual
# ---------------------------------------------------------------------------


class TestProcessFile:
    def _setup(self, tmp_project):
        out = tmp_project / "output" / "images"
        out.mkdir(parents=True, exist_ok=True)
        return out

    def test_skipped_ext_for_non_image(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        txt = out / "readme.txt"
        txt.write_text("text")

        from emupipeline.steps.step_clean import OriginalCleaner

        result = OriginalCleaner().process_file(txt)
        assert result == "skipped_ext"

    def test_no_webp_returns_no_webp(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        png = out / "sf2.png"
        _make_png(png)

        from emupipeline.steps.step_clean import OriginalCleaner

        result = OriginalCleaner().process_file(png)
        assert result == "no_webp"

    def test_dry_run_returns_dry_run(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        png = out / "sf2.png"
        _make_png(png)
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        result = OriginalCleaner(mode=ExecutionMode.DRY_RUN).process_file(png)
        assert result == "dry_run"

    def test_normal_deletes_and_returns_deleted(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        png = out / "sf2.png"
        _make_png(png)
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        # Apagar exige confirmação também em process_file (WO-001 T5).
        result = OriginalCleaner(confirmed=True).process_file(png)
        assert result == "deleted"
        assert not png.exists()

    def test_normal_without_confirmation_keeps_file(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        png = out / "sf2.png"
        _make_png(png)
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        result = OriginalCleaner(mode=ExecutionMode.NORMAL, confirmed=False).process_file(png)
        assert result == "not_confirmed"
        assert png.exists()

    def test_run_parallel_without_confirmation_keeps_files(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        pngs = []
        for name in ("sf2", "kof97"):
            png = out / f"{name}.png"
            _make_png(png)
            _make_webp(out / f"{name}.webp")
            pngs.append(png)

        from emupipeline.steps.step_clean import OriginalCleaner

        cleaner = OriginalCleaner(mode=ExecutionMode.NORMAL, confirmed=False)
        cleaner.run_parallel(pngs, threads=2)
        assert cleaner.get_stats() == {"not_confirmed": 2}
        assert all(p.exists() for p in pngs)

    def test_audit_returns_audit_recorded(self, config_factory, tmp_project):
        config_factory()
        out = self._setup(tmp_project)
        png = out / "sf2.png"
        _make_png(png)
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        audit = AuditReport()
        result = OriginalCleaner(mode=ExecutionMode.AUDIT, audit=audit).process_file(png)
        assert result == "audit_recorded"


# ---------------------------------------------------------------------------
# Confirmação vinda do chamador (painel web)
# ---------------------------------------------------------------------------


class TestConfirmedByCaller:
    def test_confirmed_deletes_without_terminal(self, config_factory, tmp_project):
        config_factory()
        out = tmp_project / "output" / "images"
        out.mkdir(parents=True, exist_ok=True)
        png = out / "sf2.png"
        _make_png(png)
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        with (
            patch("sys.stdin.isatty", return_value=False),
            patch("builtins.input", side_effect=AssertionError("input não deve ser chamado")),
        ):
            OriginalCleaner(confirmed=True).run()

        assert not png.exists()

    def test_confirmed_is_ignored_in_dry_run(self, config_factory, tmp_project):
        config_factory()
        out = tmp_project / "output" / "images"
        out.mkdir(parents=True, exist_ok=True)
        png = out / "sf2.png"
        _make_png(png)
        _make_webp(out / "sf2.webp")

        from emupipeline.steps.step_clean import OriginalCleaner

        OriginalCleaner(mode=ExecutionMode.DRY_RUN, confirmed=True).run()
        assert png.exists()


class TestVerifyBeforeDiscard:
    """O original só sai se o WebP decodifica (WO-001 T3a)."""

    def test_truncated_webp_keeps_png(self, config_factory, tmp_project):
        config_factory()
        out = tmp_project / "output" / "images"
        out.mkdir(parents=True, exist_ok=True)
        png = out / "sf2.png"
        png.write_bytes((_FIXTURES / "valid.png").read_bytes())
        (out / "sf2.webp").write_bytes((_FIXTURES / "truncated.webp").read_bytes())
        from emupipeline.steps.step_clean import OriginalCleaner

        cleaner = OriginalCleaner(confirmed=True)
        cleaner.run()
        assert png.exists()
        assert cleaner.get_stats() == {"invalid_webp": 1}
        assert OriginalCleaner(confirmed=True).process_file(png) == "invalid_webp"
        assert png.exists()

    def test_without_magick_nothing_is_discarded(self, config_factory, tmp_project):
        """Sem ImageMagick não há como conferir; nenhum original sai (D13: sem atalho)."""
        config_factory({"tools": {"imagemagick": {"path": "/nao/existe/magick"}}})
        out = tmp_project / "output" / "images"
        out.mkdir(parents=True, exist_ok=True)
        png = out / "sf2.png"
        _make_png(png)
        _make_webp(out / "sf2.webp")
        from emupipeline.steps.step_clean import OriginalCleaner

        cleaner = OriginalCleaner(confirmed=True)
        with patch(
            "emupipeline.core.imaging._binary",
            side_effect=__import__(
                "emupipeline.core.imaging", fromlist=["ImagingError"]
            ).ImagingError(
                "ImageMagick (magick) não encontrado. Instale com: emupipeline tools install imagemagick"
            ),
        ):
            cleaner.run()
        assert png.exists()
        assert cleaner.get_stats() == {"invalid_webp": 1}


def test_kept_originals_are_not_candidates(config_factory, tmp_project, fake_magick):
    """EVS-WO-004 T0: um par PNG+WebP dentro de .emupipeline-original não é tocado."""
    from emupipeline.steps.step_clean import OriginalCleaner

    config_factory()
    kept = tmp_project / "output" / "images" / ".emupipeline-original" / "r1" / "files"
    kept.mkdir(parents=True)
    (kept / "sf2.png").write_bytes(b"PNG" * 30)
    (kept / "sf2.webp").write_bytes(b"WEBP" * 30)
    assert OriginalCleaner()._find_candidates(tmp_project / "output" / "images") == []
