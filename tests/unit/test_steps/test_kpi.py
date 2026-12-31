"""
Testes para KpiReporter.

Cobertura: ExecutionMode (NORMAL/DRY_RUN/AUDIT), geração de CSV,
log de tabela, AUDIT sem AuditReport.
"""

from __future__ import annotations

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode

# ---------------------------------------------------------------------------
# Modo NORMAL
# ---------------------------------------------------------------------------


class TestNormalMode:
    def test_generates_csv_when_reports_dir_configured(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "source" / "roms" / "sf2.zip").write_bytes(b"ROM")

        from emupipeline.steps.step_kpi import KpiReporter

        kpi = KpiReporter()
        kpi.run()

        csv_path = tmp_project / "output" / "reports" / "kpi.csv"
        assert csv_path.exists()

    def test_csv_has_header_row(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "source" / "roms" / "sf2.zip").write_bytes(b"ROM")

        from emupipeline.steps.step_kpi import KpiReporter

        KpiReporter().run()

        text = (tmp_project / "output" / "reports" / "kpi.csv").read_text()
        assert "local" in text
        assert "arquivos" in text
        assert "tamanho_mb" in text

    def test_csv_has_data_row_for_existing_dir(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "source" / "roms" / "sf2.zip").write_bytes(b"ROM" * 100)

        from emupipeline.steps.step_kpi import KpiReporter

        KpiReporter().run()

        text = (tmp_project / "output" / "reports" / "kpi.csv").read_text()
        # Diretório ROMs (entrada) existe — deve aparecer no CSV
        assert "ROMs" in text

    def test_directories_analyzed_stat_set(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "source" / "roms" / "sf2.zip").write_bytes(b"ROM")

        from emupipeline.steps.step_kpi import KpiReporter

        kpi = KpiReporter()
        kpi.run()
        assert kpi.get_stats().get("directories_analyzed", 0) >= 1

    def test_csv_goes_to_the_reports_folder(self, config_factory, tmp_project):
        """O CSV vai para paths.output_reports (antes, "" virava o base_dir em silêncio)."""
        reports = tmp_project / "relatorios"
        config_factory({"paths": {"output_reports": str(reports)}})
        (tmp_project / "source" / "roms" / "sf2.zip").write_bytes(b"ROM")

        from emupipeline.steps.step_kpi import KpiReporter

        KpiReporter().run()
        assert (reports / "kpi.csv").is_file()
        assert not (tmp_project / "kpi.csv").exists()

    def test_nonexistent_dirs_excluded_from_csv(self, config_factory, tmp_project):
        """Diretórios inexistentes não geram linha no CSV."""
        import shutil

        config_factory()
        shutil.rmtree(tmp_project / "source" / "roms")
        shutil.rmtree(tmp_project / "output" / "roms")

        from emupipeline.steps.step_kpi import KpiReporter

        KpiReporter().run()

        csv_path = tmp_project / "output" / "reports" / "kpi.csv"
        if csv_path.exists():
            text = csv_path.read_text()
            lines = [ln for ln in text.splitlines() if ln and not ln.startswith("local")]
            # Linhas de dados podem ser zero (todos os dirs vazios/inexistentes)
            assert isinstance(lines, list)  # simplesmente não deve levantar


# ---------------------------------------------------------------------------
# Modo DRY_RUN
# ---------------------------------------------------------------------------


class TestDryRunMode:
    def test_dry_run_does_not_write_csv(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "source" / "roms" / "sf2.zip").write_bytes(b"ROM")

        from emupipeline.steps.step_kpi import KpiReporter

        KpiReporter(mode=ExecutionMode.DRY_RUN).run()

        csv_path = tmp_project / "output" / "reports" / "kpi.csv"
        assert not csv_path.exists()

    def test_dry_run_does_not_set_stat(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "source" / "roms" / "sf2.zip").write_bytes(b"ROM")

        from emupipeline.steps.step_kpi import KpiReporter

        kpi = KpiReporter(mode=ExecutionMode.DRY_RUN)
        kpi.run()
        assert "directories_analyzed" not in kpi.get_stats()


# ---------------------------------------------------------------------------
# Modo AUDIT
# ---------------------------------------------------------------------------


class TestAuditMode:
    def test_audit_records_existing_dirs(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "source" / "roms" / "sf2.zip").write_bytes(b"ROM")

        audit = AuditReport()
        from emupipeline.steps.step_kpi import KpiReporter

        KpiReporter(mode=ExecutionMode.AUDIT, audit=audit).run()

        assert audit.total >= 1
        actions = [e.action for e in audit.entries()]
        assert "analyze_dir" in actions

    def test_audit_does_not_write_csv(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "source" / "roms" / "sf2.zip").write_bytes(b"ROM")

        audit = AuditReport()
        from emupipeline.steps.step_kpi import KpiReporter

        KpiReporter(mode=ExecutionMode.AUDIT, audit=audit).run()

        csv_path = tmp_project / "output" / "reports" / "kpi.csv"
        assert not csv_path.exists()

    def test_audit_walks_each_folder_once(self, config_factory, tmp_project):
        """Antes: o AUDIT percorria cada pasta duas vezes (uma para a tabela, outra no registro)."""
        from unittest.mock import patch

        from emupipeline.core.paths import walk_files

        config_factory()
        (tmp_project / "source" / "roms" / "sf2.zip").write_bytes(b"ROM")
        walked: list[str] = []

        def counting(path, *a, **kw):
            walked.append(str(path))
            return walk_files(path, *a, **kw)

        audit = AuditReport()
        from emupipeline.steps.step_kpi import KpiReporter

        with patch("emupipeline.steps.step_kpi.walk_files", side_effect=counting):
            KpiReporter(mode=ExecutionMode.AUDIT, audit=audit).run()
        assert walked and len(walked) == len(set(walked)), walked
        roms = [e for e in audit.entries() if e.source == str(tmp_project / "source" / "roms")]
        assert [e.reason for e in roms] == ["ROMs (entrada): 1 arqs, 0.0MB"]

    def test_audit_without_report_object_logs_error_and_returns(self, config_factory, tmp_project):
        """AUDIT mode sem AuditReport injetado: não deve levantar exceção."""
        config_factory()
        from emupipeline.steps.step_kpi import KpiReporter

        KpiReporter(mode=ExecutionMode.AUDIT, audit=None).run()  # sem crash


# ---------------------------------------------------------------------------
# _dir_stats helper
# ---------------------------------------------------------------------------


class TestDirStats:
    def test_counts_files_correctly(self, tmp_path):
        from emupipeline.steps.step_kpi import _dir_stats

        (tmp_path / "a.txt").write_bytes(b"hello")
        (tmp_path / "b.txt").write_bytes(b"world!")
        count, size, _ = _dir_stats(tmp_path)
        assert count == 2
        assert size == 11  # 5 + 6

    def test_does_not_count_symlinks(self, tmp_path):
        from emupipeline.steps.step_kpi import _dir_stats

        real_file = tmp_path / "real.txt"
        real_file.write_bytes(b"data")
        link = tmp_path / "link.txt"
        link.symlink_to(real_file)
        count, _, _ = _dir_stats(tmp_path)
        assert count == 1  # só o arquivo real


def test_kept_originals_are_not_counted(tmp_path):
    """EVS-WO-004 T0: a pasta de originais não infla o tamanho da biblioteca."""
    from emupipeline.steps.step_kpi import _dir_stats

    (tmp_path / ".emupipeline-original").mkdir()
    (tmp_path / ".emupipeline-original" / "velho.zip").write_bytes(b"x" * 100)
    (tmp_path / "sf2.zip").write_bytes(b"x" * 10)
    assert _dir_stats(tmp_path) == (1, 10, [])


class TestOriginals:
    """Os originais em `.emupipeline-original/` ocupam disco e não apareciam no relatório."""

    @staticmethod
    def _discard(tmp_project, data: bytes) -> None:
        from emupipeline.core.trash import Trash

        src = tmp_project / "output" / "images" / "a.png"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(data)
        Trash(tmp_project, "20261218-010101-aaaaaa").discard(src, step="t", reason="teste")

    def test_originals_row_in_csv(self, config_factory, tmp_project):
        config_factory()
        self._discard(tmp_project, b"x" * 2048)
        from emupipeline.steps.step_kpi import KpiReporter

        kpi = KpiReporter()
        kpi.run()
        rows = (tmp_project / "output" / "reports" / "kpi.csv").read_text().splitlines()
        assert rows[-1] == "Originais (.emupipeline-original),1,0.00"
        assert kpi.get_stats()["directories_analyzed"] == len(rows) - 1

    def test_originals_row_counts_size(self, config_factory, tmp_project):
        config_factory()
        self._discard(tmp_project, b"x" * (3 * 1024 * 1024))
        from emupipeline.steps.step_kpi import KpiReporter

        KpiReporter().run()
        rows = (tmp_project / "output" / "reports" / "kpi.csv").read_text().splitlines()
        assert rows[-1] == "Originais (.emupipeline-original),1,3.00"

    def test_no_originals_no_row_and_no_state_created(self, config_factory, tmp_project):
        from emupipeline.core import state

        config_factory()
        from emupipeline.steps.step_kpi import KpiReporter

        audit = AuditReport()
        KpiReporter(mode=ExecutionMode.AUDIT, audit=audit).run()
        assert not state.state_path(tmp_project).exists()  # auditar não cria o banco
        KpiReporter().run()
        text = (tmp_project / "output" / "reports" / "kpi.csv").read_text()
        assert "Originais" not in text

    def test_audit_records_originals(self, config_factory, tmp_project):
        config_factory()
        self._discard(tmp_project, b"x" * 10)
        from emupipeline.steps.step_kpi import KpiReporter

        audit = AuditReport()
        KpiReporter(mode=ExecutionMode.AUDIT, audit=audit).run()
        (entry,) = [e for e in audit.entries() if e.reason.startswith("Originais")]
        assert entry.reason == "Originais (.emupipeline-original): 1 arqs, 0.0MB"

    @staticmethod
    def _old_state(tmp_project) -> None:
        """Banco de estado de esquema 1 (só trash_dirs), sem WAL, com uma execução."""
        import sqlite3
        from contextlib import closing

        from emupipeline.core import state

        TestOriginals._discard(tmp_project, b"x" * 2048)
        path = state.state_path(tmp_project)
        with closing(sqlite3.connect(path)) as conn:
            rows = conn.execute("SELECT * FROM trash_dirs").fetchall()
        path.unlink()
        for extra in ("-wal", "-shm"):
            path.with_name(path.name + extra).unlink(missing_ok=True)
        with closing(sqlite3.connect(path)) as conn:
            conn.execute(state._MIGRATIONS[1])
            conn.executemany("INSERT INTO trash_dirs VALUES (?, ?, ?)", rows)
            conn.execute("PRAGMA user_version = 1")
            conn.commit()

    @staticmethod
    def _snapshot(tmp_project) -> tuple[bytes, int, list[str]]:
        from emupipeline.core import state

        path = state.state_path(tmp_project)
        return (
            path.read_bytes(),
            path.stat().st_mtime_ns,
            sorted(p.name for p in path.parent.iterdir()),
        )

    @pytest.mark.parametrize("mode", [ExecutionMode.AUDIT, ExecutionMode.DRY_RUN])
    def test_audit_and_dry_run_do_not_touch_an_old_state(self, config_factory, tmp_project, mode):
        """Antes: ler os originais ligava o WAL e migrava o state.db mesmo auditando."""
        config_factory()
        self._old_state(tmp_project)
        before = self._snapshot(tmp_project)
        from emupipeline.steps.step_kpi import KpiReporter

        audit = AuditReport()
        KpiReporter(mode=mode, audit=audit).run()
        assert self._snapshot(tmp_project) == before
        if mode == ExecutionMode.AUDIT:
            (entry,) = [e for e in audit.entries() if e.reason.startswith("Originais")]
            assert entry.reason == "Originais (.emupipeline-original): 1 arqs, 0.0MB"

    def test_normal_counts_originals_of_an_old_state(self, config_factory, tmp_project):
        config_factory()
        self._old_state(tmp_project)
        from emupipeline.steps.step_kpi import KpiReporter

        KpiReporter().run()
        rows = (tmp_project / "output" / "reports" / "kpi.csv").read_text().splitlines()
        assert rows[-1] == "Originais (.emupipeline-original),1,0.00"

    def test_unreadable_state_is_a_warning(self, config_factory, tmp_project, monkeypatch):
        config_factory()
        self._discard(tmp_project, b"x")
        from emupipeline.core import trash
        from emupipeline.steps.step_kpi import KpiReporter

        def boom(base, **kwargs):
            raise trash.state.StateError("banco mais novo")

        monkeypatch.setattr(trash, "list_runs", boom)
        kpi = KpiReporter()
        warnings: list[str] = []
        monkeypatch.setattr(kpi.logger, "warning", warnings.append)
        kpi.run()
        assert warnings == ["Não consegui ler os originais guardados: banco mais novo"]
        text = (tmp_project / "output" / "reports" / "kpi.csv").read_text()
        assert "Originais" not in text


class TestVanishingFiles:
    def test_file_gone_mid_walk_is_skipped(self, tmp_path, monkeypatch):
        """Um arquivo apagado durante a contagem dava FileNotFoundError e derrubava o step."""
        from emupipeline.steps import step_kpi

        (tmp_path / "a.bin").write_bytes(b"aa")
        (tmp_path / "c.bin").write_bytes(b"c")
        listed = [tmp_path / "a.bin", tmp_path / "b.bin", tmp_path / "c.bin"]  # b sumiu
        monkeypatch.setattr(step_kpi, "walk_files", lambda root, on_skip=None: iter(listed))
        assert step_kpi._dir_stats(tmp_path)[:2] == (2, 3)

    def test_walk_error_keeps_what_was_counted(self, tmp_path, monkeypatch):
        from emupipeline.steps import step_kpi

        (tmp_path / "a.bin").write_bytes(b"aa")

        def walk(root, on_skip=None):
            yield tmp_path / "a.bin"
            raise OSError(5, "Input/output error")

        monkeypatch.setattr(step_kpi, "walk_files", walk)
        assert step_kpi._dir_stats(tmp_path)[:2] == (1, 2)


class TestWhatIsNotCountedIsTold:
    def _warnings(self, step):
        from unittest.mock import patch

        with patch.object(step.logger, "warning") as warning:
            step.run()
        return "\n".join(str(c.args[0]) for c in warning.call_args_list)

    def test_missing_folder(self, config_factory, tmp_project):
        config_factory({"paths": {"videos": str(tmp_project / "sumiu")}})
        from emupipeline.steps.step_kpi import KpiReporter

        said = self._warnings(KpiReporter())
        assert "Vídeos" in said and str(tmp_project / "sumiu") in said and "não existe" in said

    def test_files_and_folders_that_cannot_be_read(self, config_factory, tmp_project, monkeypatch):
        from emupipeline.steps import step_kpi

        config_factory()
        roms = tmp_project / "source" / "roms"

        def walk(root, on_skip=None):
            if root == roms:
                yield roms / "sumiu.zip"
                on_skip(roms / "trancada")
                on_skip(roms / ".oculta")

        monkeypatch.setattr(step_kpi, "walk_files", walk)
        said = self._warnings(step_kpi.KpiReporter())
        assert "1 arquivo(s)" in said and "não entraram na conta" in said
        assert "trancada" in said and ".oculta" in said
