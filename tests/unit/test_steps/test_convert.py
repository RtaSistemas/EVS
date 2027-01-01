"""
Testes do WebPConverter (step convert_webp).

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


def _inherit_from(path: Path, parent: bytes) -> None:
    """O que um step seguinte (upscale, preset) faz: o conteúdo novo herda os registros."""
    from emupipeline.core import done
    from emupipeline.core.config import get_config
    from emupipeline.core.hashing import file_sha256

    before = path.with_name(".before")
    before.write_bytes(parent)
    done.inherit(Path(get_config().base_dir), file_sha256(before), path)
    before.unlink()


class TestInPlace:
    def test_png_becomes_webp_and_the_png_is_kept(self, config_factory, imgs, fake_magick):
        config_factory()
        img = imgs / "test.png"
        img.write_bytes(_VALID_PNG)
        assert WebPConverter(mode=ExecutionMode.NORMAL).process_file(img) == "converted"
        assert _visible(imgs) == ["test.webp"]
        assert (imgs / "test.webp").read_bytes() == _VALID_WEBP
        assert _kept(imgs) == ["test.png"]

    def test_png_that_made_the_webp_is_kept_without_converting(
        self, config_factory, imgs, fake_magick, programs
    ):
        """O mesmo PNG que gerou o WebP voltou: guarda o PNG, sem converter de novo."""
        config_factory()
        (imgs / "sf2.png").write_bytes(_VALID_PNG)
        WebPConverter(mode=ExecutionMode.NORMAL).process_file(imgs / "sf2.png")
        (imgs / "sf2.png").write_bytes(_VALID_PNG)
        programs.calls.clear()
        result = WebPConverter(mode=ExecutionMode.NORMAL).process_file(imgs / "sf2.png")
        assert result == "already_converted"
        assert _visible(imgs) == ["sf2.webp"] and _kept(imgs) == ["sf2.png", "sf2.png"]
        assert not [c for c in programs.called("magick") if c[-1].startswith("webp:")]

    def test_different_png_replaces_the_webp(self, config_factory, imgs, fake_magick):
        """Antes: WebP que decodifica = 'já convertido', e a arte nova ia para a lixeira."""
        config_factory()
        (imgs / "sf2.png").write_bytes(_VALID_PNG + b"velha")
        WebPConverter(mode=ExecutionMode.NORMAL).process_file(imgs / "sf2.png")
        (imgs / "sf2.webp").write_bytes(_VALID_WEBP + b"do step convert_webp")
        _inherit_from(imgs / "sf2.webp", _VALID_WEBP)
        (imgs / "sf2.png").write_bytes(_VALID_PNG + b"new")
        assert WebPConverter(mode=ExecutionMode.NORMAL).process_file(imgs / "sf2.png") == (
            "converted"
        )
        assert (imgs / "sf2.webp").read_bytes() == _VALID_WEBP
        assert _kept(imgs) == ["sf2.png", "sf2.png", "sf2.webp"]

    def test_webp_without_any_record_is_kept(self, config_factory, imgs, fake_magick, programs):
        """
        WebP de uma versão anterior (já ampliado, com preset): o PNG voltou, mas o WebP fica.

        Antes: sem registro, o WebP pronto ia para a pasta de originais e o PNG era
        convertido de novo (o trabalho dos steps seguintes se perdia).
        """
        config_factory()
        (imgs / "sf2.png").write_bytes(_VALID_PNG)
        (imgs / "sf2.webp").write_bytes(_VALID_WEBP + b"ampliado")
        programs.calls.clear()
        result = WebPConverter(mode=ExecutionMode.NORMAL).process_file(imgs / "sf2.png")
        assert result == "already_converted"
        assert (imgs / "sf2.webp").read_bytes() == _VALID_WEBP + b"ampliado"
        assert _visible(imgs) == ["sf2.webp"] and _kept(imgs) == ["sf2.png"]
        assert not [c for c in programs.called("magick") if c[-1].startswith("webp:")]

    def test_quality_change_converts_again(self, config_factory, imgs, fake_magick):
        config_factory()
        (imgs / "sf2.png").write_bytes(_VALID_PNG)
        WebPConverter(mode=ExecutionMode.NORMAL).process_file(imgs / "sf2.png")
        (imgs / "sf2.png").write_bytes(_VALID_PNG)
        config_factory({"webp": {"quality": 60}})
        assert WebPConverter(mode=ExecutionMode.NORMAL).process_file(imgs / "sf2.png") == (
            "converted"
        )

    def test_two_images_that_become_the_same_webp(self, config_factory, imgs, fake_magick):
        """sf2.png e sf2.jpg viram sf2.webp: só um é convertido; o outro fica e avisa."""
        config_factory()
        (imgs / "sf2.png").write_bytes(_VALID_PNG + b"png")
        (imgs / "sf2.jpg").write_bytes(_VALID_PNG + b"jpg")
        conv = WebPConverter(mode=ExecutionMode.NORMAL)
        with patch.object(conv.logger, "warning") as warning:
            conv.run()
        stats = conv.get_stats()
        assert stats["converted"] == 1 and stats["skipped_collision"] == 1
        assert _visible(imgs) == ["sf2.png", "sf2.webp"] and _kept(imgs) == ["sf2.jpg"]
        assert "sf2.png" in str(warning.call_args_list) and "sf2.webp" in str(warning.call_args)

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
        img.write_bytes(_VALID_PNG)
        WebPConverter(mode=ExecutionMode.NORMAL).process_file(img)
        convert = next(c for c in programs.called("magick") if c[-1].startswith("webp:"))
        assert convert[convert.index("-quality") + 1] == "77"
        assert "-alpha" not in convert  # a transparência vai para o WebP
        assert all(env.get("MAGICK_THREAD_LIMIT") == "1" for env in programs.envs)


class TestSizesOfLinks:
    """Step organize_images em modo symlink: trocar o link pelo WebP não libera os bytes da caixa de entrada."""

    def test_a_link_counts_zero_bytes_before(
        self, config_factory, imgs, tmp_project, fake_magick
    ) -> None:
        config_factory()
        inbox = tmp_project / "source" / "images"
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / "sf2.png").write_bytes(_VALID_PNG + b"x" * 50_000)
        (imgs / "sf2.png").symlink_to(inbox / "sf2.png")
        conv = WebPConverter(mode=ExecutionMode.NORMAL)
        conv.run_parallel([imgs / "sf2.png"], threads=1)
        stats = conv.get_stats()
        assert stats["converted"] == 1
        assert stats["bytes_before"] == 0  # nada saiu do disco: o PNG da caixa continua lá
        assert stats["bytes_after"] == len(_VALID_WEBP)
        (record,) = conv._records
        assert record.before == 0 and "link" in record.detail

    def test_a_real_file_counts_its_size(self, config_factory, imgs, fake_magick) -> None:
        config_factory()
        (imgs / "sf2.png").write_bytes(_VALID_PNG)
        conv = WebPConverter(mode=ExecutionMode.NORMAL)
        conv.run_parallel([imgs / "sf2.png"], threads=1)
        assert conv.get_stats()["bytes_before"] == len(_VALID_PNG)
        assert "link" not in conv._records[0].detail


class TestNotConverted:
    """Cada um com o motivo; antes, um erro técnico do magick ou uma afirmação falsa."""

    def _run(self, imgs, mode=ExecutionMode.NORMAL):
        step = WebPConverter(mode=mode)
        with patch.object(step.logger, "warning") as warning:
            step.run()
        return step.get_stats(), " ".join(str(c.args[0]) for c in warning.call_args_list)

    def test_another_picture_with_the_same_name_keeps_both(self, config_factory, imgs, fake_magick):
        """O PNG ia para os originais como "já foi feito desta imagem"."""
        config_factory()
        (imgs / "sf2.png").write_bytes(_VALID_PNG)
        (imgs / "sf2.webp").write_bytes(_VALID_WEBP + b"other")
        fake_magick.difference = 0.5
        stats, said = self._run(imgs)
        assert stats == {"skipped_other_picture": 1}
        assert _visible(imgs) == ["sf2.png", "sf2.webp"] and not _kept(imgs)
        assert "sf2.webp is a different picture" in said

    def test_the_pair_left_out_stays_out_in_the_next_run(self, config_factory, imgs, fake_magick):
        """Na segunda execução, o PNG pulado na primeira trocava o WebP feito do JPG."""
        config_factory()
        (imgs / "sf2.jpg").write_bytes(_VALID_PNG + b"jpg")
        (imgs / "sf2.png").write_bytes(_VALID_PNG + b"png")
        for _ in range(2):
            stats, said = self._run(imgs)
            assert stats["skipped_collision"] == 1 and "change the name of one of the two" in said
            assert _visible(imgs) == ["sf2.png", "sf2.webp"] and _kept(imgs) == ["sf2.jpg"]
        (imgs / "sf2.png").rename(imgs / "other.png")
        assert self._run(imgs)[0]["converted"] == 1

    @pytest.mark.parametrize("mode", [ExecutionMode.NORMAL, ExecutionMode.DRY_RUN])
    def test_bad_files(self, config_factory, imgs, fake_magick, mode):
        """A simulação contava como "converteria"."""
        config_factory()
        (imgs / "blank.png").write_bytes(b"")
        (imgs / "page.png").write_bytes(b"<html>404</html>")
        stats, said = self._run(imgs, mode)
        assert stats == {"skipped_bad_picture": 2}
        assert "blank.png: empty" in said and "page.png: not a picture" in said
        assert _visible(imgs) == ["blank.png", "page.png"]

    def test_larger_than_webp_allows(self, config_factory, imgs, fake_magick, programs):
        config_factory()
        (imgs / "wide.png").write_bytes(_VALID_PNG)

        def refuse(cmd):
            if cmd[-1].startswith("webp:"):
                return (1, "", "@ error/webp.c/WriteWEBPImage/1161")
            if cmd[1] == "identify" and "%m" in cmd[4]:
                return (0, "PNG 200 16384\n", "")
            return fake_magick(cmd)

        programs.on("magick", refuse)
        stats, said = self._run(imgs)
        assert stats == {"skipped_too_large": 1} and _visible(imgs) == ["wide.png"]
        assert "wide.png: 200x16384; the maximum side of a WebP is 16383" in said


class TestFailures:
    def test_missing_magick_returns_error(self, config_factory, imgs):
        config_factory({"tools": {"imagemagick": {"path": "/does/not/exist/magick"}}})
        img = imgs / "test.png"
        img.write_bytes(_VALID_PNG)
        converter = WebPConverter(mode=ExecutionMode.NORMAL)
        with patch.object(converter.logger, "error") as error:
            result = converter.process_file(img)
        assert result == "error"
        assert "tools install imagemagick" in error.call_args.args[0]
        assert _visible(imgs) == ["test.png"]

    def test_conversion_failure_changes_nothing(self, config_factory, imgs, fake_magick, programs):
        config_factory()
        img = imgs / "test.png"
        img.write_bytes(_VALID_PNG)
        programs.on("magick", lambda cmd: (1, "", "improper image header"))
        assert WebPConverter(mode=ExecutionMode.NORMAL).process_file(img) == "error"
        assert sorted(p.name for p in imgs.iterdir()) == ["test.png"]

    def test_output_that_does_not_decode_changes_nothing(
        self, config_factory, imgs, fake_magick, programs
    ):
        """O WebP é decodificado antes de existir (D2): saída quebrada não fica."""
        config_factory()
        img = imgs / "test.png"
        img.write_bytes(_VALID_PNG)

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
        assert "cannot decode" in error.call_args.args[0]
        assert sorted(p.name for p in imgs.iterdir()) == ["test.png"]


class TestModes:
    def test_dry_run_changes_nothing(self, config_factory, imgs):
        config_factory()
        img = imgs / "test.png"
        img.write_bytes(_VALID_PNG)
        assert WebPConverter(mode=ExecutionMode.DRY_RUN).process_file(img) == "dry_run"
        assert sorted(p.name for p in imgs.iterdir()) == ["test.png"]

    def test_audit_records_and_changes_nothing(self, config_factory, imgs):
        config_factory()
        img = imgs / "test.png"
        img.write_bytes(_VALID_PNG)
        audit = AuditReport()
        result = WebPConverter(mode=ExecutionMode.AUDIT, audit=audit).process_file(img)
        assert result == "audit_recorded"
        (entry,) = audit.entries()
        assert entry.action == "convert_to_webp" and "test.png" in entry.source
        assert sorted(p.name for p in imgs.iterdir()) == ["test.png"]

    def test_audit_without_report_returns_error(self, config_factory, imgs):
        config_factory()
        img = imgs / "test.png"
        img.write_bytes(_VALID_PNG)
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


class TestNoSpace:
    """Relatório de falhas, item 3: sem espaço (com a reserva), o step para e nada muda."""

    @pytest.fixture
    def many(self, imgs: Path) -> list[Path]:
        files = []
        for i in range(6):
            p = imgs / f"g{i}.png"
            p.write_bytes(_VALID_PNG + str(i).encode())
            files.append(p)
        return files

    def test_blocks_before_writing_and_changes_nothing(
        self, config_factory, many, fake_magick, programs, monkeypatch
    ):
        from emupipeline.core import space

        config_factory()
        monkeypatch.setattr(space, "free_bytes", lambda path: 0)
        conv = WebPConverter(mode=ExecutionMode.NORMAL)
        with patch.object(conv.logger, "error") as error:
            conv.run()
        assert _visible(many[0].parent) == sorted(
            p.name for p in many
        )  # nenhum WebP, nenhum PNG tirado
        assert not [c for c in programs.called("magick") if c[-1].startswith("webp:")]
        assert not list(many[0].parent.glob(".emupipeline-original/*/files/*"))
        messages = " | ".join(str(c.args[0]) for c in error.call_args_list)
        assert "no disk space" in messages and "Stopped because the disk is full" in messages
        assert conv.aborted_no_space is not None
        assert conv.aborted_by_breaker is None  # não é o disjuntor

    def test_stops_the_batch_after_the_first_refusal(
        self, config_factory, many, fake_magick, monkeypatch
    ):
        """Depois da primeira recusa, o resto do lote nem tenta: poucos erros, sem ruído."""
        from emupipeline.core import space

        config_factory()  # threads: 2
        monkeypatch.setattr(space, "free_bytes", lambda path: 0)
        conv = WebPConverter(mode=ExecutionMode.NORMAL)
        conv.run()
        stats = conv.get_stats()
        # Os que ainda não tinham começado são cancelados (não entram nas contagens).
        assert 1 <= stats["error"] <= 2  # no máximo um por thread já em andamento
        assert stats["error"] + stats.get("skipped_no_space", 0) <= len(many)
        assert conv.aborted_no_space is not None

    def test_the_space_is_held_while_the_file_is_written(
        self, config_factory, imgs, fake_magick, programs, monkeypatch
    ):
        """Gravações em paralelo: cada uma reserva o que vai gravar (core.space.reserve)."""
        from emupipeline.core import space

        config_factory()
        monkeypatch.setattr(space, "free_bytes", lambda path: 100 * 1024**3)
        png = imgs / "a.png"
        png.write_bytes(_VALID_PNG + b"a")
        held: list[int] = []

        def watch(cmd: list[str]) -> object:
            if cmd[-1].startswith("webp:"):
                held.append(space.reserved_bytes(imgs))
            return fake_magick(cmd)

        programs.on("magick", watch)
        WebPConverter(mode=ExecutionMode.NORMAL).run()
        assert held and held[0] >= len(_VALID_PNG)  # o tamanho do PNG (× fator)
        # A reserva aponta para o temporário: o que ele já gravou não conta duas vezes.
        assert len(space._pending) == 0
        assert space.reserved_bytes(imgs) == 0

    def test_converts_when_there_is_room(self, config_factory, many, fake_magick, monkeypatch):
        from emupipeline.core import space

        config_factory()
        monkeypatch.setattr(space, "free_bytes", lambda path: 100 * 1024**3)
        conv = WebPConverter(mode=ExecutionMode.NORMAL)
        conv.run()
        assert conv.get_stats()["converted"] == len(many) and conv.aborted_no_space is None

    def test_the_need_follows_the_file_size(self, config_factory, imgs, fake_magick, monkeypatch):
        """Livre = reserva + (tamanho do arquivo − 1): falta 1 byte, bloqueia."""
        from emupipeline.core import space

        config_factory()
        img = imgs / "one.png"
        img.write_bytes(_VALID_PNG)
        size = img.stat().st_size
        monkeypatch.setattr(space, "free_bytes", lambda path: space.RESERVE + size - 1)
        assert WebPConverter(mode=ExecutionMode.NORMAL).process_file(img) == "error"
        monkeypatch.setattr(space, "free_bytes", lambda path: space.RESERVE + size)
        assert WebPConverter(mode=ExecutionMode.NORMAL).process_file(img) == "converted"

    def test_dry_run_announces_the_estimate(self, config_factory, many, fake_magick, monkeypatch):
        from emupipeline.core import space

        config_factory()
        monkeypatch.setattr(space, "free_bytes", lambda path: 100 * 1024**3)
        conv = WebPConverter(mode=ExecutionMode.DRY_RUN)
        with (
            patch.object(conv.logger, "info") as info,
            patch.object(conv.logger, "warning") as warn,
        ):
            conv.run()
        lines = [str(c.args[0]) for c in info.call_args_list]
        assert any(line.startswith("Disk space: the real run writes up to") for line in lines)
        assert not [c for c in warn.call_args_list if "the disk is full" in str(c.args[0])]

    def test_dry_run_warns_when_it_would_not_fit(
        self, config_factory, many, fake_magick, monkeypatch
    ):
        from emupipeline.core import space

        config_factory()
        monkeypatch.setattr(space, "free_bytes", lambda path: 10)
        conv = WebPConverter(mode=ExecutionMode.DRY_RUN)
        with patch.object(conv.logger, "warning") as warn:
            conv.run()
        assert any("the disk is full" in str(c.args[0]) for c in warn.call_args_list)
