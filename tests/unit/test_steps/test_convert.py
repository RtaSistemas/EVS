"""
Testes do WebPConverter (step 6).

No lugar (EVS-WO-005): o WebP fica na mesma pasta e o PNG/JPG vai para
`.emupipeline-original/` só depois de o WebP decodificar inteiro (D2). Não
existe mais step separado para limpar originais.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.steps.step_convert import WebPConverter

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
_VALID_PNG = (_FIXTURES / "valid.png").read_bytes()
_VALID_WEBP = (_FIXTURES / "valid.webp").read_bytes()
_TRUNCATED = (_FIXTURES / "truncated.webp").read_bytes()


@pytest.fixture
def imgs(tmp_project: Path) -> Path:
    folder = tmp_project / "output" / "images"  # paths.images
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _visible(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.is_file())


def _kept(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.glob(".emupipeline-original/*/files/*"))


class TestInPlace:
    def test_png_becomes_webp_and_the_png_is_kept(self, config_factory, imgs, fake_magick):
        config_factory()
        img = imgs / "test.png"
        img.write_bytes(_VALID_PNG)
        assert WebPConverter(mode=ExecutionMode.NORMAL).process_file(img) == "converted"
        assert _visible(imgs) == ["test.webp"]
        assert (imgs / "test.webp").read_bytes() == _VALID_WEBP
        assert _kept(imgs) == ["test.png"]

    def test_existing_good_webp_keeps_the_png_without_converting(
        self, config_factory, imgs, fake_magick, programs
    ):
        """Antes era o step 14 que fazia isto; agora o próprio converter."""
        config_factory()
        (imgs / "sf2.png").write_bytes(_VALID_PNG)
        (imgs / "sf2.webp").write_bytes(_VALID_WEBP)
        result = WebPConverter(mode=ExecutionMode.NORMAL).process_file(imgs / "sf2.png")
        assert result == "already_converted"
        assert _visible(imgs) == ["sf2.webp"] and _kept(imgs) == ["sf2.png"]
        assert not [c for c in programs.called("magick") if c[-1].startswith("webp:")]

    def test_existing_broken_webp_is_redone(self, config_factory, imgs, fake_magick):
        config_factory()
        (imgs / "sf2.png").write_bytes(_VALID_PNG)
        (imgs / "sf2.webp").write_bytes(_TRUNCATED)
        conv = WebPConverter(mode=ExecutionMode.NORMAL)
        assert conv.process_file(imgs / "sf2.png") == "converted"
        assert (imgs / "sf2.webp").read_bytes() == _VALID_WEBP
        assert _kept(imgs) == ["sf2.png", "sf2.webp"]  # o quebrado também fica guardado

    def test_command_keeps_quality_and_transparency(
        self, config_factory, imgs, fake_magick, programs
    ):
        config_factory({"webp": {"quality": 77}})
        img = imgs / "test.png"
        img.write_bytes(b"png")
        WebPConverter(mode=ExecutionMode.NORMAL).process_file(img)
        convert = next(c for c in programs.called("magick") if c[-1].startswith("webp:"))
        assert convert[convert.index("-quality") + 1] == "77"
        assert "-alpha" not in convert  # a transparência vai para o WebP
        assert all(env.get("MAGICK_THREAD_LIMIT") == "1" for env in programs.envs)


class TestFailures:
    def test_missing_magick_returns_error(self, config_factory, imgs):
        config_factory({"tools": {"imagemagick": {"path": "/nao/existe/magick"}}})
        img = imgs / "test.png"
        img.write_bytes(b"fake_png")
        converter = WebPConverter(mode=ExecutionMode.NORMAL)
        with patch.object(converter.logger, "error") as error:
            result = converter.process_file(img)
        assert result == "error"
        assert "tools install imagemagick" in error.call_args.args[0]
        assert _visible(imgs) == ["test.png"]

    def test_conversion_failure_changes_nothing(self, config_factory, imgs, fake_magick, programs):
        config_factory()
        img = imgs / "test.png"
        img.write_bytes(b"not_a_valid_png")
        programs.on("magick", lambda cmd: (1, "", "improper image header"))
        assert WebPConverter(mode=ExecutionMode.NORMAL).process_file(img) == "error"
        assert sorted(p.name for p in imgs.iterdir()) == ["test.png"]

    def test_output_that_does_not_decode_changes_nothing(
        self, config_factory, imgs, fake_magick, programs
    ):
        """O WebP é decodificado antes de existir (D2): saída quebrada não fica."""
        config_factory()
        img = imgs / "test.png"
        img.write_bytes(b"png")

        def corrupt_output(cmd):
            if cmd[-1].startswith("webp:"):
                Path(cmd[-1].split(":", 1)[1]).write_bytes(_TRUNCATED)
                return None
            return fake_magick(cmd)

        programs.on("magick", corrupt_output)
        converter = WebPConverter(mode=ExecutionMode.NORMAL)
        with patch.object(converter.logger, "error") as error:
            result = converter.process_file(img)
        assert result == "error"
        assert "não decodifica" in error.call_args.args[0]
        assert sorted(p.name for p in imgs.iterdir()) == ["test.png"]


class TestModes:
    def test_dry_run_changes_nothing(self, config_factory, imgs):
        config_factory()
        img = imgs / "test.png"
        img.write_bytes(b"fake_png")
        assert WebPConverter(mode=ExecutionMode.DRY_RUN).process_file(img) == "dry_run"
        assert sorted(p.name for p in imgs.iterdir()) == ["test.png"]

    def test_audit_records_and_changes_nothing(self, config_factory, imgs):
        config_factory()
        img = imgs / "test.png"
        img.write_bytes(b"fake_png")
        audit = AuditReport()
        result = WebPConverter(mode=ExecutionMode.AUDIT, audit=audit).process_file(img)
        assert result == "audit_recorded"
        (entry,) = audit.entries()
        assert entry.action == "convert_to_webp" and "test.png" in entry.source
        assert sorted(p.name for p in imgs.iterdir()) == ["test.png"]

    def test_audit_without_report_returns_error(self, config_factory, imgs):
        config_factory()
        img = imgs / "test.png"
        img.write_bytes(b"fake_png")
        assert WebPConverter(mode=ExecutionMode.AUDIT, audit=None).process_file(img) == "error"


class TestExecutor:
    """O trabalho é do `magick` (um processo por imagem): threads, uma por magick."""

    def test_uses_threads_and_single_threaded_magick(
        self, config_factory, imgs, fake_magick, programs
    ):
        from emupipeline.core.processor import ExecutorType

        config_factory()
        for i in range(3):
            (imgs / f"g{i}.png").write_bytes(_VALID_PNG)
        conv = WebPConverter(mode=ExecutionMode.NORMAL)
        assert conv._executor_type == ExecutorType.THREAD
        conv.run()
        assert conv.get_stats().get("converted") == 3
        assert programs.envs and all(e["MAGICK_THREAD_LIMIT"] == "1" for e in programs.envs)

    def test_step_survives_pickling(self, config_factory):
        import pickle  # noqa: S403 — o teste prova que o step atravessa processos

        config_factory()
        conv = WebPConverter(mode=ExecutionMode.NORMAL)
        clone = pickle.loads(pickle.dumps(conv))  # noqa: S301 — dado criado pelo próprio teste
        clone.update_stat("converted")
        assert clone.get_stats() == {"converted": 1}
