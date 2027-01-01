"""
Testes para BaseProcessor — thread-safety, stats, scan, ExecutionMode.

Prioridade P1.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Any

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor, ExecutorType

if TYPE_CHECKING:
    from pathlib import Path


class ConcreteProcessor(BaseProcessor):
    """Implementação mínima para testar a engine."""

    def process_file(self, file_path: Path) -> str:
        return "processed"


class QuickProcessor(BaseProcessor):
    """Simula processamento com delay."""

    def process_file(self, file_path: Path) -> str:
        time.sleep(0.005)
        return "processed"


class ErrorProcessor(BaseProcessor):
    """Sempre lança exceção."""

    def process_file(self, file_path: Path) -> str:
        raise ValueError("Erro proposital para teste")


class DryRunAwareProcessor(BaseProcessor):
    """Respeita dry_run no process_file."""

    def process_file(self, file_path: Path) -> str:
        if self.dry_run:
            return "dry_run"
        return "processed"


class AuditAwareProcessor(BaseProcessor):
    def process_file(self, file_path: Path) -> str:
        if self.audit_mode:
            assert self._audit is not None
            self._audit.record(
                step=self.name,
                action="process",
                source=str(file_path),
            )
            return "audit_recorded"
        return "processed"


class TestBaseProcessorStats:
    def test_stats_accumulate_correctly(self, config_factory, tmp_project):
        config_factory()
        files = []
        for i in range(10):
            f = tmp_project / f"file_{i}.png"
            f.write_text("x")
            files.append(f)

        proc = ConcreteProcessor("test", mode=ExecutionMode.NORMAL)
        proc.run_parallel(files, threads=2)
        assert proc.get_stats()["processed"] == 10

    def test_stats_are_thread_safe(self, config_factory, tmp_project):
        """100 arquivos com 8 threads — stats deve somar exatamente 100."""
        config_factory()
        files = []
        for i in range(100):
            f = tmp_project / f"f_{i}.png"
            f.write_text("x")
            files.append(f)

        proc = QuickProcessor("test", mode=ExecutionMode.NORMAL)
        proc.run_parallel(files, threads=8)
        assert proc.get_stats()["processed"] == 100

    def test_errors_do_not_crash_executor(self, config_factory, tmp_project):
        """Exceções em process_file são capturadas e contadas como 'error'."""
        # Disjuntor desligado: aqui o assunto é a contagem, não parar o lote (T8).
        config_factory({"safety": {"breaker": {"enabled": False}}})
        files = [tmp_project / f"f_{i}.png" for i in range(5)]
        for f in files:
            f.write_text("x")

        proc = ErrorProcessor("test", mode=ExecutionMode.NORMAL)
        proc.run_parallel(files, threads=2)
        assert proc.get_stats().get("error", 0) == 5

    def test_update_stat_is_atomic(self, config_factory):
        config_factory()
        import threading

        proc = ConcreteProcessor("test")
        results = []

        def bump():
            for _ in range(1000):
                proc.update_stat("counter")
            results.append(True)

        threads = [threading.Thread(target=bump) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert proc.get_stats()["counter"] == 4000


class TestBaseProcessorScan:
    def test_scan_finds_files_by_extension(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "a.png").write_text("x")
        (tmp_project / "b.jpg").write_text("x")
        (tmp_project / "c.txt").write_text("x")

        proc = ConcreteProcessor("test")
        files = proc.scan(tmp_project, extensions={".png", ".jpg"}, recursive=False)
        assert len(files) == 2
        suffixes = {f.suffix for f in files}
        assert ".txt" not in suffixes

    def test_scan_ignores_hidden_files(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / ".hidden_file").write_text("x")
        (tmp_project / "visible.png").write_text("x")

        proc = ConcreteProcessor("test")
        files = proc.scan(tmp_project, recursive=False)
        assert all(not f.name.startswith(".") for f in files)

    def test_scan_nonexistent_directory(self, config_factory, tmp_project):
        config_factory()
        proc = ConcreteProcessor("test")
        files = proc.scan(tmp_project / "nonexistent")
        assert files == []

    def test_scan_recursive(self, config_factory, tmp_project):
        config_factory()
        subdir = tmp_project / "subdir"
        subdir.mkdir()
        (subdir / "deep.png").write_text("x")
        (tmp_project / "top.png").write_text("x")

        proc = ConcreteProcessor("test")
        files = proc.scan(tmp_project, extensions={".png"}, recursive=True)
        assert len(files) == 2


class TestExecutionMode:
    def test_dry_run_property_reads_mode(self, config_factory):
        config_factory()
        proc = ConcreteProcessor("test", mode=ExecutionMode.DRY_RUN)
        assert proc.dry_run is True
        assert proc.audit_mode is False

    def test_audit_mode_property(self, config_factory):
        config_factory()
        audit = AuditReport()
        proc = AuditAwareProcessor("test", mode=ExecutionMode.AUDIT, audit=audit)
        assert proc.audit_mode is True

    def test_dry_run_setter_changes_mode(self, config_factory):
        config_factory()
        proc = ConcreteProcessor("test")
        assert proc.dry_run is False
        proc.dry_run = True
        assert proc.dry_run is True
        assert proc._mode == ExecutionMode.DRY_RUN

    def test_mode_not_shared_between_instances(self, config_factory):
        """O modo de uma instância não afeta outra — sem monkey-patch de classe."""
        config_factory()
        p1 = ConcreteProcessor("p1", mode=ExecutionMode.DRY_RUN)
        p2 = ConcreteProcessor("p2", mode=ExecutionMode.NORMAL)
        assert p1.dry_run is True
        assert p2.dry_run is False

    def test_audit_records_via_report(self, config_factory, tmp_project):
        config_factory()
        audit = AuditReport()
        files = [tmp_project / f"f_{i}.png" for i in range(3)]
        for f in files:
            f.write_text("x")

        proc = AuditAwareProcessor("test", mode=ExecutionMode.AUDIT, audit=audit)
        proc.run_parallel(files, threads=2)
        assert audit.total == 3


class TestExecutorType:
    def test_default_is_thread(self, config_factory):
        config_factory()
        proc = ConcreteProcessor("test")
        assert proc._executor_type == ExecutorType.THREAD

    def test_process_executor_created(self, config_factory):
        from concurrent.futures import ProcessPoolExecutor

        config_factory()

        class ProcessProc(BaseProcessor):
            _executor_type = ExecutorType.PROCESS

            def process_file(self, f: Path) -> str:
                return "processed"

        proc = ProcessProc("test")
        executor = proc._make_executor(2)
        assert isinstance(executor, ProcessPoolExecutor)
        executor.shutdown(wait=False)


class SizedProcessor(BaseProcessor):
    """Informa tamanhos via note(); 'bad' falha com detalhe."""

    def process_file(self, file_path: Path) -> str:
        if file_path.stem.startswith("bad"):
            raise ValueError("arquivo quebrado")
        if file_path.stem.startswith("skip"):
            self.note(detail="já feito")
            return "skipped_exists"
        self.note(before=1000, after=250, detail="ok")
        return "converted"


def _files(tmp_project: Path, names: list[str]) -> list[Path]:
    out = []
    for n in names:
        f = tmp_project / n
        f.write_text("x")
        out.append(f)
    return out


class TestProgressAndFileReport:
    def test_sizes_are_summed_and_logged(self, config_factory, tmp_project):
        config_factory()
        proc = SizedProcessor("Sized")
        proc.run_parallel(_files(tmp_project, ["a.png", "b.png", "skip.png"]), threads=2)
        stats = proc.get_stats()
        assert stats["converted"] == 2
        assert stats["skipped_exists"] == 1
        assert (stats["bytes_before"], stats["bytes_after"]) == (2000, 500)
        assert proc.last_metrics is not None
        assert proc.last_metrics.files_processed == 2
        assert proc.last_metrics.files_skipped == 1
        assert proc.last_metrics.bytes_out == 500

    def test_csv_written_in_normal_mode(self, config_factory, tmp_project):
        import csv

        config_factory()
        proc = SizedProcessor("Sized")
        proc.run_parallel(_files(tmp_project, ["a.png", "bad.png"]), threads=1)
        report = proc.last_file_report
        assert report is not None
        assert report.parent == tmp_project / "output" / "reports"
        assert report.name.startswith("sized-")
        rows = {
            r["arquivo"]: r for r in csv.DictReader(report.read_text(encoding="utf-8").splitlines())
        }
        bad = rows[str(tmp_project / "bad.png")]
        assert bad["resultado"] == "error"
        assert "arquivo quebrado" in bad["detalhe"]
        assert rows[str(tmp_project / "a.png")]["tamanho_depois"] == "250"

    def test_no_csv_in_dry_run_or_audit(self, config_factory, tmp_project):
        config_factory()
        for mode, audit in ((ExecutionMode.DRY_RUN, None), (ExecutionMode.AUDIT, AuditReport())):
            proc = SizedProcessor("Sized", mode=mode, audit=audit)
            proc.run_parallel(_files(tmp_project, ["a.png"]), threads=1)
            assert proc.last_file_report is None
        assert not list((tmp_project / "output" / "reports").glob("*.csv"))

    def test_progress_reaches_sink(self, config_factory, tmp_project):
        from emupipeline.core.progress import progress_sink

        config_factory()
        snaps: list[dict] = []
        proc = SizedProcessor("Sized")
        with progress_sink(snaps.append):
            proc.run_parallel(_files(tmp_project, ["a.png", "b.png", "c.png"]), threads=2)
        assert snaps[-1]["done"] == 3
        assert snaps[-1]["counts"] == {"converted": 3}
        assert snaps[-1]["labels"] == {"converted": "convertidos"}

    def test_record_file_for_custom_loops(self, config_factory, tmp_project):
        config_factory()
        proc = SizedProcessor("Sized")
        proc.begin_files(2)
        proc.record_file(tmp_project / "x.iso", "compressed", before=10, after=4)
        proc.record_file(tmp_project / "y.iso", "skipped_exists")
        proc.end_files()
        assert proc.get_stats() == {
            "compressed": 1,
            "skipped_exists": 1,
            "bytes_before": 10,
            "bytes_after": 4,
        }
        assert proc.last_file_report is not None

    def test_stat_label_uses_step_overrides(self, config_factory):
        config_factory()

        class Labeled(SizedProcessor):
            default_stat_labels = {"converted": "viraram WebP"}  # noqa: RUF012 — atributo de classe do teste, só leitura

        assert Labeled("L").stat_label("converted") == "viraram WebP"
        assert Labeled("L").stat_label("error") == "erros"


class FlakyProcessor(BaseProcessor):
    """Falha nos arquivos cujo nome começa com 'bad'; pula os 'skip'."""

    def process_file(self, file_path: Path) -> str:
        if file_path.stem.startswith("skip"):
            return "skipped_exists"
        if file_path.stem.startswith("bad"):
            time.sleep(0.02)  # um arquivo de verdade leva tempo; os outros ficam na fila
            return "error"
        return "processed"


class TestBreaker:
    """Disjuntor do lote (WO-001 T8)."""

    def _tracker(self, **limits):
        from emupipeline.core.progress import BreakerLimits, ProgressTracker

        snaps: list[dict] = []
        t = ProgressTracker("S", 1000, sink=snaps.append, breaker=BreakerLimits(**limits))
        return t, snaps

    def test_ten_consecutive_errors_stop(self):
        t, _ = self._tracker(max_error_ratio=1.0, min_errors=1000)
        for i in range(9):
            t.finish(f"e{i}", "error")
        assert t.tripped is None
        t.finish("e9", "error")
        assert t.tripped is not None and "10 erros seguidos" in t.tripped

    def test_two_errors_in_five_do_not_stop(self):
        t, _ = self._tracker()
        for status in ("processed", "error", "processed", "error", "processed"):
            t.finish("f", status)
        assert t.tripped is None

    def test_three_errors_in_ten_stop(self):
        t, _ = self._tracker()
        statuses = ["processed"] * 7 + ["error"] * 3
        for i, status in enumerate(statuses):
            t.finish(f"f{i}", status)
        assert t.tripped is not None and "3 erros em 10" in t.tripped

    def test_skips_do_not_dilute_but_do_not_count(self):
        """3 erros entre 100 pulados + 20 tentados = 15 %: segue."""
        t, _ = self._tracker()
        for i in range(100):
            t.finish(f"s{i}", "skipped_codec")
        for i in range(17):
            t.finish(f"ok{i}", "processed")
        for i in range(3):
            t.finish(f"bad{i}", "error")
        assert t.tripped is None

    def test_triggering_file_reaches_the_panel(self):
        t, snaps = self._tracker(max_consecutive_errors=3, min_errors=1000)
        for name in ("a.mkv", "b.mkv", "c.mkv"):
            t.finish(name, "error")
        last = snaps[-1]
        assert last["tripped"] is not None and "c.mkv" in last["tripped"]
        assert last["done"] == 3

    def test_disabled(self):
        t, _ = self._tracker(enabled=False)
        for i in range(50):
            t.finish(f"e{i}", "error")
        assert t.tripped is None

    def test_run_parallel_stops_and_logs(self, config_factory, tmp_project):
        config_factory({"safety": {"breaker": {"max_consecutive_errors": 5}}})
        files = []
        for i in range(40):
            f = tmp_project / f"bad_{i:02}.png"
            f.write_text("x")
            files.append(f)
        proc = FlakyProcessor("Flaky")
        proc.run_parallel(files, threads=1)
        assert proc.get_stats()["error"] < 40
        assert proc.aborted_by_breaker is not None
        assert proc.last_metrics is not None
        assert proc.last_metrics.extra["aborted_by_breaker"] is True

    def test_per_step_override(self, config_factory):
        config_factory(
            {"safety": {"breaker": {"steps": {"optimize_videos": {"max_consecutive_errors": 2}}}}}
        )
        from emupipeline.steps.step_optimize import VideoOptimizer

        assert VideoOptimizer()._breaker_limits().max_consecutive_errors == 2
        assert FlakyProcessor("X")._breaker_limits().max_consecutive_errors == 10

    def test_pipeline_marks_step_as_error(self, config_factory, tmp_project):
        from unittest.mock import patch

        from emupipeline.core.pipeline import Pipeline
        from emupipeline.core.registry import get_step

        config_factory()

        def fake_run(self, **kw):
            self.begin_files(20)
            for i in range(20):
                if self.breaker_tripped:
                    break
                self.record_file(tmp_project / f"v{i}.mkv", "error")
            self.end_files()

        with patch.object(get_step("optimize_videos"), "run", fake_run):
            result = Pipeline([get_step("optimize_videos")], ExecutionMode.NORMAL).run()
        step = result.steps[0]
        assert step.state == "error"
        assert step.error is not None and step.error.startswith("aborted_by_breaker:")
        assert step.stats["error"] == 3  # 3 de 3 tentados


class TestBreakerMessage:
    """A mensagem do disjuntor usa as contagens do fim, não as do momento do disparo."""

    def _run(self, config_factory, tmp_project, finished_after_trip: list[str], total: int):
        from unittest.mock import patch

        config_factory()
        proc = ConcreteProcessor("X")
        proc.begin_files(total)
        for i in range(3):
            proc.record_file(tmp_project / f"e{i}.png", "error")
        assert proc.breaker_tripped  # 3 de 3 tentados
        # Os que já estavam em andamento terminam depois do disparo (run_parallel).
        for i, status in enumerate(finished_after_trip):
            proc.record_file(tmp_project / f"late{i}.png", status)
        with patch.object(proc.logger, "error") as error:
            proc.end_files()
        return str(error.call_args.args[0])

    def test_in_flight_error_after_the_trip_is_counted(self, config_factory, tmp_project):
        """Antes: "3 erros em 3 arquivos tentados … 0 não processados" e o resumo com 4 erros."""
        msg = self._run(config_factory, tmp_project, ["error"], total=4)
        assert msg.startswith("aborted_by_breaker: parou depois de 3 erros em 3 arquivos")
        assert "No fim: 4 erro(s) em 4 arquivo(s) tentados" in msg
        assert "nenhum arquivo ficou sem começar" in msg

    def test_files_that_never_started_are_counted(self, config_factory, tmp_project):
        msg = self._run(config_factory, tmp_project, ["processed"], total=10)
        assert "No fim: 3 erro(s) em 4 arquivo(s) tentados" in msg
        assert "6 arquivo(s) não começaram" in msg


def test_scan_works_inside_a_hidden_parent(config_factory, tmp_path):
    """EVS-WO-004 T0: ~/.var/app/… (Flatpak) era varrido como vazio."""
    from emupipeline.core.processor import BaseProcessor

    class _S(BaseProcessor):
        def process_file(self, file_path):
            return "ok"

    config_factory()
    root = tmp_path / ".var" / "roms"
    root.mkdir(parents=True)
    (root / "sf2.zip").write_bytes(b"x")
    (root / ".emupipeline-original").mkdir()
    (root / ".emupipeline-original" / "velho.zip").write_bytes(b"x")
    assert [p.name for p in _S("S").scan(root)] == ["sf2.zip"]


import pytest  # noqa: E402 — só os testes do WO-005 usam


@pytest.mark.parametrize(
    ("scan", "count"), [({}, 3), ({"max_depth": 1}, 2), ({"recursive": False}, 1)]
)
def test_scan_follows_the_scan_setting(config_factory, tmp_path, scan, count):
    """EVS-WO-005 T0: scan.recursive e scan.max_depth valem para todo step."""
    from emupipeline.core.processor import BaseProcessor

    class _S(BaseProcessor):
        def process_file(self, file_path):
            return "ok"

    config_factory({"scan": scan})
    lib = tmp_path / "lib"
    for rel in ("a.zip", "psx/b.zip", "psx/x/c.zip"):
        (lib / rel).parent.mkdir(parents=True, exist_ok=True)
        (lib / rel).write_bytes(b"x")
    step = _S("S")
    assert len(step.scan(lib)) == count
    assert len(list(step.walk(lib))) == count


class TestInPlace:
    """EVS-WO-005 T3: gravar no lugar; o anterior vai para a pasta de originais."""

    def _step(self, config_factory, tmp_path):
        from emupipeline.core.processor import BaseProcessor

        class _S(BaseProcessor):
            def process_file(self, file_path):
                return "ok"

        config_factory()
        return _S("S")

    def test_same_name_keeps_the_old_one(self, config_factory, tmp_path, tmp_project):
        step = self._step(config_factory, tmp_path)
        src = tmp_project / "output" / "images" / "sf2.png"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b"velho")
        step.replace_in_place(src, src, lambda tmp: tmp.write_bytes(b"novo"), reason="teste")
        assert src.read_bytes() == b"novo"
        kept = list((src.parent / ".emupipeline-original").rglob("sf2.png"))
        assert [k.read_bytes() for k in kept] == [b"velho"]

    def test_new_extension_keeps_the_source(self, config_factory, tmp_path, tmp_project):
        step = self._step(config_factory, tmp_path)
        src = tmp_project / "output" / "images" / "sf2.png"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b"png")
        dest = src.with_suffix(".webp")
        step.replace_in_place(src, dest, lambda tmp: tmp.write_bytes(b"webp"), reason="teste")
        assert not src.exists() and dest.read_bytes() == b"webp"
        assert list((src.parent / ".emupipeline-original").rglob("sf2.png"))

    def test_new_name_is_recorded_as_the_replacement(self, config_factory, tmp_path, tmp_project):
        """Restaurar precisa saber que sf2.webp tomou o lugar de sf2.png."""
        import json

        step = self._step(config_factory, tmp_path)
        src = tmp_project / "output" / "images" / "sf2.png"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b"png")
        dest = src.with_suffix(".webp")
        step.replace_in_place(src, dest, lambda tmp: tmp.write_bytes(b"webp"), reason="teste")
        (manifest,) = (src.parent / ".emupipeline-original").rglob("manifest.jsonl")
        (entry,) = [json.loads(x) for x in manifest.read_text(encoding="utf-8").splitlines()]
        assert entry["replaced_by"]["path"] == str(dest.absolute())
        assert entry["replaced_by"]["size"] == 4

    def test_same_name_records_the_new_output(self, config_factory, tmp_path, tmp_project):
        """Gravação no lugar: o manifesto guarda tamanho e data da saída nova."""
        import json

        step = self._step(config_factory, tmp_path)
        src = tmp_project / "output" / "images" / "sf2.png"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b"velho")
        step.replace_in_place(src, src, lambda tmp: tmp.write_bytes(b"novo!"), reason="teste")
        (manifest,) = (src.parent / ".emupipeline-original").rglob("manifest.jsonl")
        (entry,) = [json.loads(x) for x in manifest.read_text(encoding="utf-8").splitlines()]
        st = src.stat()
        assert entry["replaced_by"] == {
            "path": str(src.absolute()),
            "size": 5,
            "mtime_ns": st.st_mtime_ns,
        }

    def test_same_name_restore_brings_the_original_back(
        self, config_factory, tmp_path, tmp_project
    ):
        """Antes: "Já existe, não sobrescrevi" para a saída intocada da própria execução."""
        from emupipeline.core.trash import restore

        step = self._step(config_factory, tmp_path)
        src = tmp_project / "output" / "videos" / "mslug.mp4"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b"original")
        step.replace_in_place(src, src, lambda tmp: tmp.write_bytes(b"recodificado"), reason="t")
        res = restore(tmp_project, step.context.run_id)
        assert res.conflicts == [] and res.restored == [str(src.absolute())]
        assert src.read_bytes() == b"original"

    def test_failure_changes_nothing(self, config_factory, tmp_path, tmp_project):
        step = self._step(config_factory, tmp_path)
        src = tmp_project / "output" / "images" / "sf2.png"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b"velho")

        def boom(tmp):
            raise OSError("falhou")

        with pytest.raises(OSError):
            step.replace_in_place(src, src.with_suffix(".webp"), boom, reason="teste")
        assert src.read_bytes() == b"velho"
        assert sorted(p.name for p in src.parent.iterdir()) == ["sf2.png"]

    def test_done_registry_uses_the_step_id(self, config_factory, tmp_path, tmp_project):
        step = self._step(config_factory, tmp_path)
        f = tmp_project / "output" / "images" / "a.webp"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")
        assert not step.already_done(f, "k")
        step.mark_done(f, "k")
        assert step.already_done(f, "k")
        assert not step.already_done(f, "outra")


class TestUniqueOutputs:
    """Dois arquivos com o mesmo destino: só um entra no lote."""

    def test_the_file_that_is_already_the_destination_stays(self, tmp_path: Path) -> None:
        proc = ConcreteProcessor("p")
        png, webp, other = tmp_path / "sf2.png", tmp_path / "sf2.webp", tmp_path / "kof.png"
        files = [png, webp, other]
        kept = proc.unique_outputs(files, lambda p: p.with_suffix(".webp"))
        assert kept == [webp, other]
        assert proc.get_stats()["skipped_collision"] == 1

    def test_otherwise_the_first_one_stays_in_order(self, tmp_path: Path) -> None:
        proc = ConcreteProcessor("p")
        a, b = tmp_path / "sf2.jpg", tmp_path / "sf2.png"
        assert proc.unique_outputs([a, b], lambda p: p.with_suffix(".webp")) == [a]

    def test_no_collision_keeps_everything(self, tmp_path: Path) -> None:
        proc = ConcreteProcessor("p")
        files = [tmp_path / "a.png", tmp_path / "b.png"]
        assert proc.unique_outputs(files, lambda p: p.with_suffix(".webp")) == files
        assert "skipped_collision" not in proc.get_stats()


class TestHashOncePerFile:
    def test_process_file_reads_each_content_once(self, tmp_path: Path, monkeypatch) -> None:
        """já feito? → triagem → originais: o mesmo SHA-256, uma leitura (core.hashing.remember)."""
        from emupipeline.core import hashing

        reads: list[str] = []
        real = hashing.file_digest

        def counting(path, algo="sha256"):
            reads.append(path.name)
            return real(path, algo)

        monkeypatch.setattr(hashing, "file_digest", counting)

        class Hashes(BaseProcessor):
            def process_file(self, file_path: Path) -> str:
                for _ in range(3):
                    hashing.file_sha256(file_path)
                return "processed"

        files = []
        for name in ("a.png", "b.png"):
            (tmp_path / name).write_bytes(name.encode())
            files.append(tmp_path / name)
        Hashes("h").run_parallel(files)
        assert sorted(reads) == ["a.png", "b.png"]


class TestDoneSurvivesInPlace:
    """O registro de core.done acompanha o arquivo quando outro step o grava no lugar."""

    def _step(self, config_factory: Any, step_id: str = "outro") -> BaseProcessor:
        from emupipeline.core.step_interface import StepMeta

        class _S(BaseProcessor):
            meta = StepMeta(id=step_id, menu_number=99, label="s", group="g", description="d")

            def process_file(self, file_path: Path) -> str:
                return "ok"

        config_factory()
        return _S("S")

    def _image(self, tmp_project: Path, data: bytes = b"ampliada") -> Path:
        f = tmp_project / "output" / "images" / "sf2.png"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        return f

    def test_nothing_recorded_reads_neither_source_nor_output(
        self, config_factory, tmp_project, monkeypatch
    ) -> None:
        """Step sem done_key (optimize) e banco sem registro: core.done não hasheia nada."""
        from emupipeline.core import done, state

        step = self._step(config_factory)
        with state.connect(tmp_project):
            pass  # o banco existe (a lixeira o cria no primeiro descarte)
        reads: list[str] = []
        real = done.file_sha256
        monkeypatch.setattr(done, "file_sha256", lambda p: reads.append(p.name) or real(p))
        src = self._image(tmp_project, b"video")
        step.replace_in_place(
            src, src.with_suffix(".mp4"), lambda t: t.write_bytes(b"n"), reason="t"
        )
        assert reads == []

    def test_records_are_carried_to_the_new_content(self, config_factory, tmp_project) -> None:
        """upscale → preset: o conteúdo novo continua 'ampliado' (não amplia de novo)."""
        from emupipeline.core import done

        step = self._step(config_factory)
        src = self._image(tmp_project)
        done.mark_done(tmp_project, "upscale_images", src, "k1")
        dest = src.with_suffix(".webp")
        step.replace_in_place(src, dest, lambda tmp: tmp.write_bytes(b"preset"), reason="t")
        assert done.is_done(tmp_project, "upscale_images", dest, "k1")
        assert not done.is_done(tmp_project, "outro", dest, None)

    def test_a_file_without_records_gives_nothing(self, config_factory, tmp_project) -> None:
        from emupipeline.core import done

        step = self._step(config_factory)
        other = self._image(tmp_project, b"outra")
        done.mark_done(tmp_project, "upscale_images", other, "k1")
        src = other.with_name("kof.png")
        src.write_bytes(b"sem registro")
        step.replace_in_place(src, src, lambda tmp: tmp.write_bytes(b"novo"), reason="t")
        assert not done.is_done(tmp_project, "upscale_images", src, None)

    def _output_reads(self, monkeypatch: Any) -> list[str]:
        """Nomes dos arquivos parciais (a saída) que alguém leu para hashear."""
        from emupipeline.core import hashing
        from emupipeline.core.transaction import PARTIAL_PREFIX

        reads: list[str] = []
        real = hashing.file_digest

        def counting(path: Path, algo: str = "sha256") -> str:
            if path.name.startswith(PARTIAL_PREFIX):
                reads.append(path.name)
            return real(path, algo)

        monkeypatch.setattr(hashing, "file_digest", counting)
        return reads

    def test_without_records_or_key_the_output_is_not_read(
        self, config_factory, tmp_project, monkeypatch
    ) -> None:
        """
        Antes: toda gravação no lugar hasheava a saída (um vídeo de GBs lido de novo).

        Sem done_key e sem registro do conteúdo anterior, não há linhagem a levar.
        """
        from emupipeline.core import done

        step = self._step(config_factory)
        other = self._image(tmp_project, b"outra")
        done.mark_done(tmp_project, "upscale_images", other, "k1")  # o banco existe
        src = other.with_name("kof.png")
        src.write_bytes(b"sem registro")
        reads = self._output_reads(monkeypatch)
        step.replace_in_place(src, src, lambda tmp: tmp.write_bytes(b"novo"), reason="t")
        assert reads == []
        assert src.read_bytes() == b"novo"

    def test_records_of_the_old_content_are_still_carried(
        self, config_factory, tmp_project, monkeypatch
    ) -> None:
        from emupipeline.core import done

        step = self._step(config_factory)
        src = self._image(tmp_project)
        done.mark_done(tmp_project, "upscale_images", src, "k1")
        reads = self._output_reads(monkeypatch)
        step.replace_in_place(src, src, lambda tmp: tmp.write_bytes(b"preset"), reason="t")
        assert len(reads) == 1
        assert done.is_done(tmp_project, "upscale_images", src, "k1")

    def test_with_done_key_and_no_records_only_the_key_is_recorded(
        self, config_factory, tmp_project, monkeypatch
    ) -> None:
        from emupipeline.core import done

        step = self._step(config_factory)
        src = self._image(tmp_project)
        reads = self._output_reads(monkeypatch)
        step.replace_in_place(
            src, src, lambda tmp: tmp.write_bytes(b"novo"), reason="t", done_key="k"
        )
        assert len(reads) == 1
        assert done.is_done(tmp_project, "outro", src, "k")

    def test_done_key_is_recorded_before_the_output_appears(
        self, config_factory, tmp_project
    ) -> None:
        """Gravar e só depois registrar: um kill no meio fazia ampliar de novo (2× → 4×)."""
        from emupipeline.core import done

        step = self._step(config_factory)
        src = self._image(tmp_project)

        def write(tmp: Path) -> None:
            tmp.write_bytes(b"novo")

        step.replace_in_place(src, src, write, reason="t", done_key="k")
        assert step.already_done(src, "k")
        assert done.is_done(tmp_project, "outro", src, "k")
        assert not step.already_done(src, "outra")

    def test_without_done_key_the_step_records_nothing(self, config_factory, tmp_project) -> None:
        step = self._step(config_factory)
        src = self._image(tmp_project)
        step.replace_in_place(src, src, lambda tmp: tmp.write_bytes(b"novo"), reason="t")
        assert not step.already_done(src)

    def test_registry_failure_leaves_the_original(self, config_factory, tmp_project) -> None:
        from unittest.mock import patch

        step = self._step(config_factory)
        src = self._image(tmp_project)
        with (
            patch("emupipeline.core.done.mark_done", side_effect=RuntimeError("travado")),
            pytest.raises(RuntimeError),
        ):
            step.replace_in_place(
                src, src.with_suffix(".webp"), lambda t: t.write_bytes(b"n"), reason="t",
                done_key="k",
            )  # fmt: skip
        assert sorted(p.name for p in src.parent.iterdir()) == ["sf2.png"]
        assert src.read_bytes() == b"ampliada"

    def test_already_done_without_key_means_any_settings(self, config_factory, tmp_project) -> None:
        step = self._step(config_factory)
        src = self._image(tmp_project)
        assert not step.already_done(src)
        step.mark_done(src, "k1")
        assert step.already_done(src)
        assert step.already_done(src, "k1")
        assert not step.already_done(src, "k2")


class TestFilesProcessedCountsFiles:
    """metrics.json: processados ≤ arquivos; contagens extras e 'nada a fazer' não somam."""

    def test_extra_tallies_are_not_files(self, config_factory, tmp_project) -> None:
        class Tally(BaseProcessor):
            def process_file(self, file_path: Path) -> str:
                self.update_stat("small")
                self.update_stat("blurry")
                return "measured"

        config_factory()
        proc = Tally("t")
        proc.run_parallel(_files(tmp_project, ["a.png", "b.png"]), threads=1)
        assert proc.last_metrics is not None
        assert proc.last_metrics.files_processed == 2
        assert proc.last_metrics.files_skipped == 0
        assert proc.get_stats()["small"] == 2  # o painel continua vendo as contagens

    @pytest.mark.parametrize(
        "status", ["already_done", "up_to_date", "no_profile", "already_converted"]
    )
    def test_nothing_done_counts_as_skipped(self, config_factory, tmp_project, status) -> None:
        class Noop(BaseProcessor):
            def process_file(self, file_path: Path) -> str:
                return status if file_path.stem == "a" else "converted"

        config_factory()
        proc = Noop("n")
        proc.run_parallel(_files(tmp_project, ["a.png", "b.png"]), threads=1)
        assert proc.last_metrics is not None
        assert proc.last_metrics.files_processed == 1
        assert proc.last_metrics.files_skipped == 1

    def test_collisions_still_count_as_skipped(self, config_factory, tmp_project) -> None:
        config_factory()
        proc = SizedProcessor("s")
        files = _files(tmp_project, ["a.png", "a.jpg"])
        kept = proc.unique_outputs(files, lambda p: p.with_suffix(".webp"))
        proc.run_parallel(kept, threads=1)
        assert proc.last_metrics is not None
        assert (proc.last_metrics.files_processed, proc.last_metrics.files_skipped) == (1, 1)


class _ProcDiscard(BaseProcessor):
    """Step em processos filhos que descarta cada arquivo (pasta de originais)."""

    _executor_type = ExecutorType.PROCESS

    def process_file(self, file_path: Path) -> str:
        self.discard(file_path, reason="teste")
        return "processed"


class TestProcessExecutor:
    """ExecutorType.PROCESS: o filho usa a mesma execução (run_id, config)."""

    def test_child_keeps_the_run_id_and_config(self, config_factory) -> None:
        import pickle

        from emupipeline.core.run_context import RunContext

        cfg = config_factory()
        ctx = RunContext.from_current_config(run_id="20261216-000000-abcdef", app=cfg)
        step = _ProcDiscard("p")
        step.bind_context(ctx)
        sent = pickle.dumps(step)
        config_factory({"global": {"threads": 7}})  # outro config gravado no meio da execução
        child = pickle.loads(sent)  # noqa: S301 — dado gerado aqui mesmo
        assert child.context.run_id == "20261216-000000-abcdef"
        assert child.context.trash.run_id == "20261216-000000-abcdef"
        assert child.context.base_dir == ctx.base_dir
        assert child.context.app.revision == cfg.revision
        assert child.context.config == cfg.schema
        assert child.config.revision == cfg.revision

    def test_without_a_context_the_child_makes_its_own(self, config_factory) -> None:
        import pickle

        config_factory()
        child = pickle.loads(pickle.dumps(_ProcDiscard("p")))  # noqa: S301 — dado gerado aqui
        assert child._context is None

    def test_originals_of_every_file_go_to_the_run_folder(
        self, config_factory, tmp_project
    ) -> None:
        """Cada arquivo ia para um run_id novo: `trash restore <run_id>` não achava nada."""
        cfg = config_factory()
        lib = tmp_project / "output" / "images"
        files = []
        for name in ("a.png", "b.png", "c.png"):
            (lib / name).write_bytes(name.encode())
            files.append(lib / name)
        from emupipeline.core import state
        from emupipeline.core.run_context import RunContext

        # Banco já criado: dois processos criando o state.db ao mesmo tempo é outro assunto.
        with state.connect(cfg.base_dir):
            pass
        ctx = RunContext.from_current_config(run_id="20261216-000000-abcdef", app=cfg)
        step = _ProcDiscard("p")
        step.bind_context(ctx)
        step.run_parallel(files, threads=2)
        assert step.get_stats() == {"processed": 3}
        runs = [p.name for p in (lib / ".emupipeline-original").iterdir() if p.is_dir()]
        assert runs == ["20261216-000000-abcdef"]


class _SeesRunConfig(BaseProcessor):
    """Anota o config que cada thread de trabalho enxerga."""

    seen: list[object]

    def process_file(self, file_path: Path) -> str:
        from emupipeline.core.run_context import run_config

        self.seen.append(run_config())
        return "processed"


class TestWorkersSeeTheRun:
    """As threads de run_parallel leem o config da execução, não o do processo."""

    def test_a_save_during_the_run_does_not_reach_the_workers(
        self, config_factory: Any, tmp_path: Path
    ) -> None:
        from emupipeline.core.run_context import RunContext, activate

        config_factory({"global": {"threads": 2}})
        files = []
        for i in range(4):
            f = tmp_path / f"f{i}.bin"
            f.write_bytes(b"x")
            files.append(f)
        run = RunContext.from_current_config()
        with activate(run):
            config_factory({"global": {"threads": 3}})  # salvo no meio da execução
            step = _SeesRunConfig("Ve")
            step.seen = []
            step.run_parallel(files, threads=2)
        assert len(step.seen) == 4
        assert all(app is run.app for app in step.seen)


class TestRequiredTools:
    """
    D13: step que precisa de uma ferramenta confere no início do run(), em todo modo.

    Faltou: uma linha ERROR com a instrução de instalação e nenhum arquivo tocado
    (antes: simulação e auditoria diziam sucesso; a execução real tentava cada
    arquivo e parava no disjuntor).
    """

    IMAGE_STEPS = (
        "convert_webp", "upscale_images", "image_presets", "image_triage", "image_normalize",
    )  # fmt: skip

    @pytest.fixture
    def setup(self, tmp_project: Path, config_factory: Any, programs: Any) -> Any:
        exe = tmp_project / "bin" / "upscayl-bin"
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text("#!/bin/sh\n", encoding="utf-8")
        exe.chmod(0o755)
        for folder in ("output/images/snes/covers", "source/images"):
            (tmp_project / folder).mkdir(parents=True, exist_ok=True)
            (tmp_project / folder / "mario.png").write_bytes(b"\x89PNG" + folder.encode())

        def make(step_id: str, mode: ExecutionMode, **tools: str) -> Any:
            config_factory(
                {
                    "tools": {
                        "imagemagick": {"path": tools.get("magick", "/nao/existe/magick")},
                        "upscayl": {"path": tools.get("upscayl", str(exe))},
                    }
                }
            )
            from emupipeline.core.registry import autodiscover, get_step

            autodiscover()
            return get_step(step_id)(mode=mode, audit=AuditReport())

        return make

    @pytest.mark.parametrize("mode", list(ExecutionMode))
    @pytest.mark.parametrize("step_id", IMAGE_STEPS)
    def test_missing_imagemagick_stops_before_any_file(
        self, setup: Any, programs: Any, step_id: str, mode: ExecutionMode
    ) -> None:
        from unittest.mock import patch

        step = setup(step_id, mode)
        with (
            patch.object(step.logger, "error") as error,
            patch.object(type(step), "scan", side_effect=AssertionError("varreu")),
            patch.object(type(step), "run_parallel", side_effect=AssertionError("rodou")),
        ):
            step.run()
        messages = [c.args[0] for c in error.call_args_list]
        assert len(messages) == 1, messages
        assert "magick" in messages[0]
        assert "emupipeline tools install imagemagick" in messages[0]
        assert programs.calls == []

    @pytest.mark.parametrize("mode", list(ExecutionMode))
    def test_missing_upscayl_stops_the_upscale(
        self, setup: Any, programs: Any, tmp_project: Path, mode: ExecutionMode
    ) -> None:
        from unittest.mock import patch

        magick = tmp_project / "bin" / "magick"
        magick.write_text("#!/bin/sh\n", encoding="utf-8")
        magick.chmod(0o755)
        step = setup("upscale_images", mode, magick=str(magick), upscayl="/nao/existe/up")
        with (
            patch.object(step.logger, "error") as error,
            patch.object(type(step), "scan", side_effect=AssertionError("varreu")),
        ):
            step.run()
        messages = [c.args[0] for c in error.call_args_list]
        assert len(messages) == 1, messages
        assert "emupipeline tools install upscayl" in messages[0]

    def test_step_with_its_tools_goes_on(self, setup: Any, tmp_project: Path) -> None:
        from unittest.mock import patch

        magick = tmp_project / "bin" / "magick"
        magick.write_text("#!/bin/sh\n", encoding="utf-8")
        magick.chmod(0o755)
        step = setup("image_presets", ExecutionMode.DRY_RUN, magick=str(magick))
        assert step.require_tools() is True
        with patch.object(type(step), "run_parallel") as batch:
            step.run()
        batch.assert_called_once()

    def test_step_that_needs_nothing_never_fails_the_check(self, config_factory: Any) -> None:
        config_factory()
        assert ConcreteProcessor("x").require_tools() is True


class CancelOnFirst(BaseProcessor):
    """Pede o cancelamento (como o botão do painel) durante o primeiro arquivo."""

    def process_file(self, file_path: Path) -> str:
        self.context.cancel.set()
        time.sleep(0.05)
        return "processed"


class CancelTwoInFlight(BaseProcessor):
    """Dois arquivos em andamento quando o cancelamento chega; o segundo termina depois."""

    both_started = threading.Barrier(2)

    def process_file(self, file_path: Path) -> str:
        self.both_started.wait(timeout=5)
        self.context.cancel.set()
        time.sleep(0.2 if file_path.name == "f1.png" else 0.05)
        return "processed"


class TestLargeBatch:
    """O laço paralelo não revisita a fila inteira a cada arquivo (era quadrático)."""

    def test_only_a_few_files_wait_in_the_executor(
        self, config_factory: Any, tmp_project: Path
    ) -> None:
        from concurrent.futures import Future, ThreadPoolExecutor

        config_factory()
        lock = threading.Lock()
        open_now = [0, 0]  # agora, máximo

        class Counting(ThreadPoolExecutor):
            def submit(self, *args: Any, **kwargs: Any) -> Future[Any]:
                with lock:
                    open_now[0] += 1
                    open_now[1] = max(open_now)
                future = super().submit(*args, **kwargs)
                future.add_done_callback(self._closed)
                return future

            def _closed(self, _: Any) -> None:
                with lock:
                    open_now[0] -= 1

        p = InstantProcessor("Lote")
        files = [tmp_project / f"f{i:03}.png" for i in range(200)]
        p._make_executor = lambda n: Counting(max_workers=n)  # type: ignore[method-assign]  # — conta os envios
        p.run_parallel(files, threads=2)
        assert p.get_stats() == {"processed": 200}
        assert open_now[1] <= 8


class InstantProcessor(BaseProcessor):
    """Responde na hora."""

    def process_file(self, file_path: Path) -> str:
        return "processed"


class TestCtrlC:
    def test_the_queued_files_do_not_start(self, config_factory, tmp_project, monkeypatch):
        """Antes: o Ctrl+C esperava tudo o que já estava na fila do executor."""
        from emupipeline.core import processor

        config_factory()
        started: list[str] = []
        go = threading.Event()

        class Slow(BaseProcessor):
            def process_file(self, file_path: Path) -> str:
                started.append(file_path.name)
                go.wait(5)
                return "processed"

        def interrupted(*_args: Any, **_kw: Any) -> Any:
            while not started:
                time.sleep(0.001)
            threading.Timer(0.05, go.set).start()
            raise KeyboardInterrupt

        monkeypatch.setattr(processor, "wait", interrupted)
        with pytest.raises(KeyboardInterrupt):
            Slow("S").run_parallel([tmp_project / f"{n}.png" for n in range(9)], threads=1)
        assert started == ["0.png"]


class TestCancel:
    """Cancelar no painel para o step em andamento: os que não começaram ficam de fora."""

    def test_run_parallel_stops_submitting_and_in_flight_files_finish(
        self, config_factory: Any, tmp_project: Path
    ) -> None:
        from unittest.mock import patch

        config_factory()
        files = _files(tmp_project, [f"f{i}.png" for i in range(8)])
        p = CancelOnFirst("Cancel")
        with (
            patch.object(p.logger, "warning") as warning,
            patch.object(p.logger, "error") as error,
        ):
            p.run_parallel(files, threads=1)
        assert p.get_stats() == {"processed": 1}
        assert p.stopped_by_cancel is True
        error.assert_not_called()  # cancelar não é erro
        lines = [str(c.args[0]) for c in warning.call_args_list]
        assert any("Cancelado" in line and "7 arquivo(s) não começaram" in line for line in lines)

    def test_the_panel_gets_the_final_counts(self, config_factory: Any, tmp_project: Path) -> None:
        """O arquivo que termina depois do Cancelar entra no último andamento do painel."""
        from emupipeline.core.progress import progress_sink

        config_factory()
        files = _files(tmp_project, [f"f{i}.png" for i in range(6)])
        snaps: list[dict[str, Any]] = []
        p = CancelTwoInFlight("Cancel")
        with progress_sink(snaps.append):
            p.run_parallel(files, threads=2)
        assert p.get_stats() == {"processed": 2}
        assert snaps[-1]["counts"] == {"processed": 2} and snaps[-1]["done"] == 2

    def test_without_cancel_every_file_runs(self, config_factory: Any, tmp_project: Path) -> None:
        config_factory()
        files = _files(tmp_project, [f"f{i}.png" for i in range(4)])
        p = ConcreteProcessor("x")
        p.run_parallel(files, threads=2)
        assert p.get_stats() == {"processed": 4}
        assert p.stopped_by_cancel is False

    def test_cancelled_property_follows_the_run_event(self, config_factory: Any) -> None:
        config_factory()
        p = ConcreteProcessor("x")
        assert p.cancelled is False
        p.context.cancel.set()
        assert p.cancelled is True


class _Skipper(BaseProcessor):
    """Devolve o próprio nome do arquivo (sem extensão) como resultado."""

    default_skip_hints = {"skipped_codec": "para refazer: videos.smart_skip=false"}

    def process_file(self, file_path: Path) -> str:
        return file_path.stem.split("-")[0]


class TestSkipsAreExplained:
    """Nada é pulado em silêncio: o log diz quantos, por quê e o que muda isso."""

    def _log(self, names: list[str], tmp_project: Path, caplog: Any, run: Any = None) -> list[Any]:
        from emupipeline.core.logger import add_global_handler, remove_global_handler

        proc = _Skipper("Skipper")
        add_global_handler(caplog.handler)
        try:
            (run or (lambda p: p.run_parallel(_files(tmp_project, names), threads=1)))(proc)
        finally:
            remove_global_handler(caplog.handler)
        return [(r.levelname, r.getMessage()) for r in caplog.records]

    def test_the_reason_and_the_option(
        self, config_factory: Any, tmp_project: Path, caplog: Any
    ) -> None:
        config_factory()
        lines = self._log(["skipped_codec-1.png", "converted-1.png"], tmp_project, caplog)
        assert any("1 pulados" in m and "videos.smart_skip=false" in m for _, m in lines)
        assert not any(level == "WARNING" for level, _ in lines)

    def test_everything_skipped_is_a_warning(
        self, config_factory: Any, tmp_project: Path, caplog: Any
    ) -> None:
        config_factory()
        lines = self._log(["skipped_blank-1.png", "skipped_blank-2.png"], tmp_project, caplog)
        assert [m for level, m in lines if level == "WARNING"] == [
            "Nada foi feito: os 2 arquivo(s) foram pulados (motivos acima)."
        ]

    def test_everything_ready_is_not_a_warning(
        self, config_factory: Any, tmp_project: Path, caplog: Any
    ) -> None:
        config_factory()
        lines = self._log(["already_done-1.png", "skipped_codec-2.png"], tmp_project, caplog)
        assert not any(level == "WARNING" for level, _ in lines)
        assert any("Nada a fazer: os 2 arquivo(s) já estavam prontos." in m for _, m in lines)

    def test_ignored_files_and_folders(
        self, config_factory: Any, tmp_project: Path, caplog: Any
    ) -> None:
        config_factory({"scan": {"max_depth": 1}})
        root = tmp_project / "fotos"
        for rel in ("a.png", "b.gif", "c.GIF", "d.avif", "sem_extensao"):
            root.mkdir(exist_ok=True)
            (root / rel).write_bytes(b"x")
        for folder in (".emupipeline-original", ".antiga", "x/y"):
            (root / folder).mkdir(parents=True)
        (root / "atalho").symlink_to(tmp_project, target_is_directory=True)

        def run(proc: Any) -> None:
            proc.run_parallel(proc.scan(root, extensions={".png"}), threads=1)

        (root / "a.png").rename(root / "converted-1.png")
        text = "\n".join(m for _, m in self._log([], tmp_project, caplog, run))
        assert "Não lidos por este step: 1 .avif, 2 .gif, 1 sem extensão" in text
        assert (
            "Pastas não lidas: .antiga (oculta), atalho (link), x/y (abaixo de scan.max_depth)"
            in text
        )
        assert "emupipeline-original (" not in text

    def test_only_ignored_files_warns_at_once(
        self, config_factory: Any, tmp_project: Path, caplog: Any
    ) -> None:
        """Pasta só com .gif: o step terminava sem dizer que viu os arquivos."""
        config_factory()
        root = tmp_project / "gifs"
        root.mkdir()
        (root / "a.gif").write_bytes(b"x")
        lines = self._log([], tmp_project, caplog, lambda p: p.scan(root, extensions={".png"}))
        assert ("WARNING", "Não lidos por este step: 1 .gif") in lines
