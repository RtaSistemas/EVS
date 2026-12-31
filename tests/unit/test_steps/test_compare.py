"""
Testes para FolderComparator (step_compare.py).

Foco em: comparação correta de diretórios, stats, e o step só lê (D34).
"""

from __future__ import annotations

import pytest

from emupipeline.core.execution_mode import ExecutionMode


class TestFolderComparatorBasic:
    def test_no_dirs_returns_early(self, config_factory, tmp_project):
        """Sem dir_a/dir_b e sem config, retorna sem crash."""
        config_factory({"compare": {"source_a": "", "source_b": ""}})
        from emupipeline.steps.step_compare import FolderComparator

        comparator = FolderComparator()
        comparator.run()  # não deve levantar exceção
        assert comparator.get_stats() == {}

    def test_no_dirs_says_where_to_configure(self, config_factory, tmp_project):
        """Só o config passa as pastas (painel e terminal): a mensagem não fala em parâmetros."""
        from unittest.mock import patch

        config_factory({"compare": {"source_a": "", "source_b": ""}})
        from emupipeline.steps.step_compare import FolderComparator

        comparator = FolderComparator()
        with patch.object(comparator.logger, "error") as error:
            comparator.run()
        msg = error.call_args.args[0]
        assert "dir_a" not in msg and "parâmetro" not in msg
        assert "compare.source_a" in msg and "compare.source_b" in msg
        assert "Configurações" in msg and "emupipeline config set compare.source_a=" in msg

    def test_nonexistent_dirs_returns_early(self, config_factory, tmp_project):
        """Diretórios inexistentes retornam sem crash."""
        config_factory()
        from emupipeline.steps.step_compare import FolderComparator

        comparator = FolderComparator()
        comparator.run(dir_a="/nonexistent/a", dir_b="/nonexistent/b")
        assert comparator.get_stats() == {}

    def test_identical_dirs_all_common(self, config_factory, tmp_project):
        """Dois diretórios com os mesmos arquivos → tudo em common."""
        config_factory()
        from emupipeline.steps.step_compare import FolderComparator

        dir_a = tmp_project / "dir_a"
        dir_b = tmp_project / "dir_b"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "sf2.png").write_bytes(b"data")
        (dir_b / "sf2.png").write_bytes(b"data")

        comparator = FolderComparator()
        comparator.run(dir_a=str(dir_a), dir_b=str(dir_b))

        stats = comparator.get_stats()
        assert stats["common"] == 1
        assert stats["only_a"] == 0
        assert stats["only_b"] == 0

    def test_exclusive_files_counted(self, config_factory, tmp_project):
        """Arquivos exclusivos de cada diretório são contados corretamente."""
        config_factory()
        from emupipeline.steps.step_compare import FolderComparator

        dir_a = tmp_project / "dir_a2"
        dir_b = tmp_project / "dir_b2"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "sf2.png").write_bytes(b"a")
        (dir_a / "kof97.png").write_bytes(b"a")
        (dir_b / "sf2.png").write_bytes(b"b")
        (dir_b / "tekken.png").write_bytes(b"b")

        comparator = FolderComparator()
        comparator.run(dir_a=str(dir_a), dir_b=str(dir_b))

        stats = comparator.get_stats()
        assert stats["common"] == 0
        assert stats["different"] == 1  # sf2.png: mesmo nome, conteúdo diferente
        assert stats["only_a"] == 1  # kof97.png
        assert stats["only_b"] == 1  # tekken.png

    def test_stats_reset_on_each_run(self, config_factory, tmp_project):
        """Cada chamada a run() produz stats independentes."""
        config_factory()
        from emupipeline.steps.step_compare import FolderComparator

        dir_a = tmp_project / "dir_reset_a"
        dir_b = tmp_project / "dir_reset_b"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "sf2.png").write_bytes(b"x")

        comparator = FolderComparator()
        comparator.run(dir_a=str(dir_a), dir_b=str(dir_b))

        assert comparator.get_stats()["only_a"] == 1
        assert comparator.get_stats()["common"] == 0


class TestOnlyReads:
    """D34: o step só compara. Não copia, não cria pasta e não apaga nada, em nenhum modo."""

    @pytest.mark.parametrize("mode", list(ExecutionMode))
    def test_nothing_is_written_but_the_report_and_the_log(self, config_factory, tmp_project, mode):
        from emupipeline.core.execution_mode import AuditReport
        from emupipeline.steps.step_compare import FolderComparator

        cfg = config_factory()
        a, b = tmp_project / "a", tmp_project / "b"
        (a / "sub").mkdir(parents=True)
        b.mkdir()
        (a / "sub" / "deep.bin").write_bytes(b"deep")
        (b / "deep.bin").write_bytes(b"deep")
        ours = {cfg.schema.paths.output_reports, cfg.schema.paths.output_logs}

        def seen():
            files = {p: p.read_bytes() if p.is_file() else None for p in tmp_project.rglob("*")}
            return {p: d for p, d in files.items() if not ours & {p, *p.parents}}

        before = seen()
        step = FolderComparator(mode=mode, audit=AuditReport())
        step.run(dir_a=str(a), dir_b=str(b))
        assert step.get_stats()["common"] == 1
        now = seen()
        assert {p for p in {*now, *before} if now.get(p, 0) != before.get(p, 0)} == set()
        assert step.meta.destructive is False

    def test_second_run_does_not_accumulate_stats(self, config_factory, tmp_project):
        config_factory()
        from emupipeline.steps.step_compare import FolderComparator

        a, b = tmp_project / "a", tmp_project / "b"
        for folder in (a, b):
            folder.mkdir()
            (folder / "x.bin").write_bytes(b"1")
        comparator = FolderComparator()
        comparator.run(dir_a=str(a), dir_b=str(b))
        comparator.run(dir_a=str(a), dir_b=str(b))
        assert comparator.get_stats()["common"] == 1


def test_kept_originals_are_not_compared(config_factory, tmp_project):
    """EVS-WO-004 T0: arquivos em .emupipeline-original não entram na comparação."""
    config_factory()
    a, b = tmp_project / "a", tmp_project / "b"
    for root in (a, b):
        (root / ".emupipeline-original" / "r1").mkdir(parents=True)
        (root / ".emupipeline-original" / "r1" / "velho.zip").write_bytes(b"x")
    (a / "sf2.zip").write_bytes(b"x")
    (b / "sf2.zip").write_bytes(b"x")
    from emupipeline.steps.step_compare import FolderComparator

    step = FolderComparator()
    step.run(dir_a=str(a), dir_b=str(b))
    assert step.get_stats()["common"] == 1


class TestContent:
    """O nome igual não basta: o conteúdo decide."""

    def _tree(self, root, files):
        for name, data in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)
        return str(root)

    def _run(self, config_factory, tmp_project, a, b, mode=ExecutionMode.NORMAL):
        config_factory()
        from unittest.mock import patch

        from emupipeline.steps.step_compare import FolderComparator

        step = FolderComparator(mode=mode)
        dirs = self._tree(tmp_project / "a", a), self._tree(tmp_project / "b", b)
        with (
            patch.object(step.logger, "warning") as warning,
            patch.object(step.logger, "info") as info,
        ):
            step.run(*dirs)
        said = [str(c.args[0]) for c in (*warning.call_args_list, *info.call_args_list)]
        return step, "\n".join(said)

    @pytest.mark.parametrize("other", [b"AB", b"outro tamanho"])
    def test_same_name_other_content_is_not_common(self, config_factory, tmp_project, other):
        step, said = self._run(config_factory, tmp_project, {"j.rom": b"AA"}, {"j.rom": other})
        stats = step.get_stats()
        assert (stats["common"], stats["different"]) == (0, 1)
        assert "conteúdo diferente" in said and "j.rom" in said

    def test_repeated_names_are_all_compared(self, config_factory, tmp_project):
        """Antes: só o primeiro j.rom de A contava."""
        step, _ = self._run(
            config_factory,
            tmp_project,
            {"1/j.rom": b"velho", "2/j.rom": b"igual", "3/j.rom": b"mais1"},
            {"j.rom": b"igual", "x/j.rom": b"mais1", "y/j.rom": b"nada!"},
        )
        stats = step.get_stats()
        assert (stats["common"], stats["different"]) == (2, 1)

    def test_the_same_file_twice_counts_twice(self, config_factory, tmp_project):
        step, _ = self._run(
            config_factory, tmp_project, {"1/j.rom": b"x", "2/j.rom": b"x"}, {"j.rom": b"x"}
        )
        assert step.get_stats()["common"] == 2

    def test_only_the_other_side_differs(self, config_factory, tmp_project):
        step, _ = self._run(
            config_factory, tmp_project, {"j.rom": b"x"}, {"j.rom": b"x", "2/j.rom": b"y"}
        )
        stats = step.get_stats()
        assert (stats["common"], stats["different"]) == (1, 1)

    def test_exclusive_files_are_named(self, config_factory, tmp_project):
        a = {f"a{n:02}.rom": b"1" for n in range(17)}
        step, said = self._run(config_factory, tmp_project, a, {"b.rom": b"2"})
        assert "a00.rom" in said and "a14.rom" in said and "e mais 2" in said and "b.rom" in said
        assert "a15.rom" not in said
        text = step.last_file_report.read_text(encoding="utf-8-sig")
        assert "a16.rom" in text and "b.rom" in text  # todos no relatório

    def test_unreadable_file_is_an_error_not_a_difference(
        self, config_factory, tmp_project, monkeypatch
    ):
        from emupipeline.steps import step_compare

        def fail(path):
            raise OSError("disco")

        monkeypatch.setattr(step_compare, "file_sha256", fail)
        step, _ = self._run(config_factory, tmp_project, {"j.rom": b"x"}, {"j.rom": b"y"})
        stats = step.get_stats()
        assert stats["error"] == 1 and stats["different"] == 0
