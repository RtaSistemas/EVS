"""
Testes para FolderComparator (step_compare.py).

Foco em: comparação correta de diretórios, stats, cópia de comuns.
"""

from __future__ import annotations

import pytest

from emupipeline.core.execution_mode import ExecutionMode


class TestFolderComparatorBasic:
    def test_no_dirs_returns_early(self, config_factory, tmp_project):
        """Sem dir_a/dir_b e sem config, retorna sem crash."""
        config_factory()
        from emupipeline.steps.step_compare import FolderComparator

        comparator = FolderComparator()
        comparator.run()  # não deve levantar exceção
        assert comparator.get_stats() == {}

    def test_no_dirs_says_where_to_configure(self, config_factory, tmp_project):
        """Só o config passa as pastas (painel e terminal): a mensagem não fala em parâmetros."""
        from unittest.mock import patch

        config_factory()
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
        config_factory({"compare": {"copy_common": False, "output_dir": "output/common"}})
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
        config_factory({"compare": {"copy_common": False, "output_dir": "output/common"}})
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

    def test_copy_common_creates_output_files(self, config_factory, tmp_project):
        """Com copy_common=True, arquivos comuns são copiados para output_dir."""
        out_dir = tmp_project / "output" / "common_files"
        config_factory({"compare": {"copy_common": True, "output_dir": "output/common_files"}})
        from emupipeline.steps.step_compare import FolderComparator

        dir_a = tmp_project / "dir_copy_a"
        dir_b = tmp_project / "dir_copy_b"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "sf2.png").write_bytes(b"common_content")
        (dir_b / "sf2.png").write_bytes(b"common_content")
        (dir_a / "kof97.png").write_bytes(b"only_in_a")

        comparator = FolderComparator(mode=ExecutionMode.NORMAL)
        comparator.run(dir_a=str(dir_a), dir_b=str(dir_b))

        assert out_dir.exists()
        assert (out_dir / "sf2.png").exists()
        assert (out_dir / "sf2.png").read_bytes() == b"common_content"
        assert not (out_dir / "kof97.png").exists()

    def test_copy_common_dry_run_does_not_copy(self, config_factory, tmp_project):
        """Em DRY_RUN, nenhum arquivo é copiado mesmo com copy_common=True."""
        config_factory({"compare": {"copy_common": True, "output_dir": "output/common_dry"}})
        from emupipeline.steps.step_compare import FolderComparator

        dir_a = tmp_project / "dir_dry_a"
        dir_b = tmp_project / "dir_dry_b"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "sf2.png").write_bytes(b"data")
        (dir_b / "sf2.png").write_bytes(b"data")

        comparator = FolderComparator(mode=ExecutionMode.DRY_RUN)
        comparator.run(dir_a=str(dir_a), dir_b=str(dir_b))

        out = tmp_project / "output" / "common_dry"
        assert not out.exists()

    def test_copy_common_removes_existing_output_dir(self, config_factory, tmp_project):
        """Se output_dir já existe, deve ser removido antes de recriar."""
        config_factory({"compare": {"copy_common": True, "output_dir": "output/common_existing"}})
        from emupipeline.steps.step_compare import FolderComparator

        dir_a = tmp_project / "dir_exist_a"
        dir_b = tmp_project / "dir_exist_b"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "sf2.png").write_bytes(b"fresh")
        (dir_b / "sf2.png").write_bytes(b"fresh")

        # Uma execução anterior criou o output_dir; depois apareceu um arquivo antigo nele
        out_dir = tmp_project / "output" / "common_existing"
        FolderComparator(mode=ExecutionMode.NORMAL).run(dir_a=str(dir_a), dir_b=str(dir_b))
        (out_dir / "old_file.txt").write_bytes(b"old")

        comparator = FolderComparator(mode=ExecutionMode.NORMAL)
        comparator.run(dir_a=str(dir_a), dir_b=str(dir_b))

        # Arquivo antigo deve ter sido removido, novo copiado
        assert not (out_dir / "old_file.txt").exists()
        assert (out_dir / "sf2.png").exists()

    def test_stats_reset_on_each_run(self, config_factory, tmp_project):
        """Cada chamada a run() produz stats independentes."""
        config_factory({"compare": {"copy_common": False, "output_dir": "output/common"}})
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


class TestSafeOutputDir:
    """compare.output_dir é apagada e recriada: só dentro do base_dir (WO-001 T1)."""

    def _dirs(self, tmp_project):
        a = tmp_project / "a"
        b = tmp_project / "b"
        (a / "sub").mkdir(parents=True)
        b.mkdir()
        (a / "sub" / "deep.bin").write_bytes(b"deep")
        (b / "deep.bin").write_bytes(b"deep")
        return a, b

    def test_file_in_subfolder_is_copied(self, config_factory, tmp_project):
        config_factory({"compare": {"copy_common": True, "output_dir": "output/common"}})
        from emupipeline.steps.step_compare import FolderComparator

        a, b = self._dirs(tmp_project)
        FolderComparator().run(dir_a=str(a), dir_b=str(b))
        assert (tmp_project / "output" / "common" / "deep.bin").read_bytes() == b"deep"

    def test_failed_copy_keeps_old_output(self, config_factory, tmp_project):
        from unittest.mock import patch

        config_factory({"compare": {"copy_common": True, "output_dir": "output/common"}})
        from emupipeline.steps.step_compare import FolderComparator

        a, b = self._dirs(tmp_project)
        out = tmp_project / "output" / "common"
        FolderComparator().run(dir_a=str(a), dir_b=str(b))
        (out / "old.txt").write_text("antigo", encoding="utf-8")
        with (
            patch("emupipeline.steps.step_compare.shutil.copy2", side_effect=OSError("disco")),
            pytest.raises(OSError),
        ):
            FolderComparator().run(dir_a=str(a), dir_b=str(b))
        assert (out / "old.txt").read_text(encoding="utf-8") == "antigo"
        assert not [p for p in out.parent.iterdir() if p.name.startswith((".txn_", ".old_"))]

    def test_folder_it_did_not_create_is_kept(self, config_factory, tmp_project):
        """Uma pasta que já tinha arquivos do usuário não é apagada: o step para com erro."""
        from emupipeline.core.transaction import ForeignDirectoryError

        config_factory({"compare": {"copy_common": True, "output_dir": "output/minhas"}})
        from emupipeline.steps.step_compare import FolderComparator

        a, b = self._dirs(tmp_project)
        out = tmp_project / "output" / "minhas"
        out.mkdir(parents=True)
        (out / "foto.png").write_bytes(b"do usuario")
        with pytest.raises(ForeignDirectoryError):
            FolderComparator().run(dir_a=str(a), dir_b=str(b))
        assert sorted(p.name for p in out.iterdir()) == ["foto.png"]

    def test_folder_of_the_previous_version_is_taken_over(self, config_factory, tmp_project):
        """Antes: a pasta feita pela versão anterior (sem a marca) era recusada para sempre."""
        from emupipeline.core.transaction import DIR_MARKER

        config_factory({"compare": {"copy_common": True, "output_dir": "output/common"}})
        from emupipeline.steps.step_compare import FolderComparator

        a, b = self._dirs(tmp_project)
        out = tmp_project / "output" / "common"
        out.mkdir(parents=True)
        (out / "deep.bin").write_bytes(b"velho")
        FolderComparator().run(dir_a=str(a), dir_b=str(b))
        assert sorted(p.name for p in out.iterdir()) == sorted([DIR_MARKER, "deep.bin"])
        assert (out / "deep.bin").read_bytes() == b"deep"

    @pytest.mark.parametrize("refused", [True, False])
    def test_dry_run_says_the_folder_would_be_refused(self, config_factory, tmp_project, refused):
        from unittest.mock import patch

        config_factory({"compare": {"copy_common": True, "output_dir": "output/minhas"}})
        from emupipeline.steps.step_compare import FolderComparator

        a, b = self._dirs(tmp_project)
        out = tmp_project / "output" / "minhas"
        out.mkdir(parents=True)
        (out / ("foto.png" if refused else "deep.bin")).write_bytes(b"do usuario")
        step = FolderComparator(mode=ExecutionMode.DRY_RUN)
        with patch.object(step.logger, "warning") as warning:
            step.run(dir_a=str(a), dir_b=str(b))
        said = " ".join(str(c) for c in warning.call_args_list)
        assert ("seria recusada" in said) is refused
        assert sorted(p.name for p in out.iterdir()) == ["foto.png" if refused else "deep.bin"]

    @pytest.mark.parametrize("refused", [True, False])
    def test_audit_says_the_folder_would_be_refused(self, config_factory, tmp_project, refused):
        from emupipeline.core.execution_mode import AuditReport

        config_factory({"compare": {"copy_common": True, "output_dir": "output/minhas"}})
        from emupipeline.steps.step_compare import FolderComparator

        a, b = self._dirs(tmp_project)
        out = tmp_project / "output" / "minhas"
        out.mkdir(parents=True)
        (out / ("foto.png" if refused else "deep.bin")).write_bytes(b"do usuario")
        report = AuditReport()
        FolderComparator(mode=ExecutionMode.AUDIT, audit=report).run(dir_a=str(a), dir_b=str(b))
        (entry,) = report.entries()
        assert entry.action == ("refuse_dir" if refused else "replace_dir")
        assert ("seria recusada" in entry.reason) is refused
        assert entry.would_delete is not refused

    def test_second_run_does_not_accumulate_stats(self, config_factory, tmp_project):
        config_factory({"compare": {"copy_common": False}})
        from emupipeline.steps.step_compare import FolderComparator

        a, b = self._dirs(tmp_project)
        comparator = FolderComparator()
        comparator.run(dir_a=str(a), dir_b=str(b))
        comparator.run(dir_a=str(a), dir_b=str(b))
        assert comparator.get_stats()["common"] == 1


class TestAuditMode:
    def test_audit_records_dir_replacement_and_writes_nothing(self, config_factory, tmp_project):
        from emupipeline.core.execution_mode import AuditReport
        from emupipeline.steps.step_compare import FolderComparator

        config_factory({"compare": {"copy_common": True, "output_dir": "output/common"}})
        a = tmp_project / "a"
        b = tmp_project / "b"
        a.mkdir()
        b.mkdir()
        (a / "x.bin").write_bytes(b"1")
        (b / "x.bin").write_bytes(b"1")
        report = AuditReport()
        FolderComparator(mode=ExecutionMode.AUDIT, audit=report).run(dir_a=str(a), dir_b=str(b))
        (entry,) = report.entries()
        assert entry.action == "replace_dir"
        assert not (tmp_project / "output" / "common").exists()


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


class TestWalksOnce:
    def test_folder_a_is_walked_once_when_copying(self, config_factory, tmp_project):
        """Antes: A era percorrida de novo para achar o caminho de cada nome em comum."""
        from unittest.mock import patch

        config_factory({"compare": {"copy_common": True, "output_dir": "output/common"}})
        from emupipeline.steps.step_compare import FolderComparator

        dir_a, dir_b = tmp_project / "wa", tmp_project / "wb"
        (dir_a / "sub").mkdir(parents=True)
        dir_b.mkdir()
        (dir_a / "sub" / "sf2.png").write_bytes(b"A")
        (dir_b / "sf2.png").write_bytes(b"A")
        comparator = FolderComparator()
        real = comparator.walk
        walked: list[str] = []

        def counting(path, *a, **kw):
            walked.append(str(path))
            return real(path, *a, **kw)

        with patch.object(comparator, "walk", side_effect=counting):
            comparator.run(dir_a=str(dir_a), dir_b=str(dir_b))
        assert sorted(walked) == sorted([str(dir_a), str(dir_b)])
        assert (tmp_project / "output" / "common" / "sf2.png").read_bytes() == b"A"


class TestContent:
    """O nome igual não basta: o conteúdo decide."""

    def _tree(self, root, files):
        for name, data in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)
        return str(root)

    def _run(self, config_factory, tmp_project, a, b, mode=ExecutionMode.NORMAL, **cfg):
        config_factory({"compare": {"copy_common": True, "output_dir": "output/common"} | cfg})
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
        return step, "\n".join(said), tmp_project / "output" / "common"

    @pytest.mark.parametrize("other", [b"AB", b"outro tamanho"])
    def test_same_name_other_content_is_not_common(self, config_factory, tmp_project, other):
        step, said, out = self._run(config_factory, tmp_project, {"j.rom": b"AA"}, {"j.rom": other})
        stats = step.get_stats()
        assert (stats["common"], stats["different"]) == (0, 1)
        assert "conteúdo diferente" in said and "j.rom" in said
        assert not out.exists()

    def test_repeated_names_are_all_compared(self, config_factory, tmp_project):
        """Antes: só o primeiro j.rom de A contava, e era ele o copiado."""
        step, _, out = self._run(
            config_factory,
            tmp_project,
            {"1/j.rom": b"velho", "2/j.rom": b"igual", "3/j.rom": b"mais1"},
            {"j.rom": b"igual", "x/j.rom": b"mais1", "y/j.rom": b"nada!"},
        )
        stats = step.get_stats()
        assert (stats["common"], stats["different"]) == (2, 1)
        assert (out / "j.rom").read_bytes() == b"igual"
        assert (out / "3" / "j.rom").read_bytes() == b"mais1"

    def test_the_same_file_twice_is_copied_once(self, config_factory, tmp_project):
        step, _, out = self._run(
            config_factory, tmp_project, {"1/j.rom": b"x", "2/j.rom": b"x"}, {"j.rom": b"x"}
        )
        assert step.get_stats()["common"] == 2
        assert not (out / "2").exists()

    def test_only_the_other_side_differs(self, config_factory, tmp_project):
        step, _, _ = self._run(
            config_factory, tmp_project, {"j.rom": b"x"}, {"j.rom": b"x", "2/j.rom": b"y"}
        )
        stats = step.get_stats()
        assert (stats["common"], stats["different"]) == (1, 1)

    def test_exclusive_files_are_named(self, config_factory, tmp_project):
        a = {f"a{n:02}.rom": b"1" for n in range(17)}
        step, said, _ = self._run(config_factory, tmp_project, a, {"b.rom": b"2"})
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
        step, _, _ = self._run(config_factory, tmp_project, {"j.rom": b"x"}, {"j.rom": b"y"})
        stats = step.get_stats()
        assert stats["error"] == 1 and stats["different"] == 0

    def test_cancelled_run_copies_nothing(self, config_factory, tmp_project):
        config_factory({"compare": {"copy_common": True, "output_dir": "output/common"}})
        from emupipeline.steps.step_compare import FolderComparator

        step = FolderComparator()
        step.context.cancel.set()
        step.run(
            self._tree(tmp_project / "a", {"j.rom": b"x"}),
            self._tree(tmp_project / "b", {"j.rom": b"x"}),
        )
        assert step.stopped_by_cancel
        assert not (tmp_project / "output" / "common").exists()

    def test_no_output_folder_is_told(self, config_factory, tmp_project):
        _, said, _ = self._run(
            config_factory, tmp_project, {"j.rom": b"x"}, {"j.rom": b"x"}, output_dir=""
        )
        assert "compare.output_dir" in said and "nada foi copiado" in said
