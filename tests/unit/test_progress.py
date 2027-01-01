"""Testes de core/progress.py: nomes legíveis, formatação, andamento e relatório."""

from __future__ import annotations

import csv
import logging
from typing import TYPE_CHECKING, Any

import pytest

from emupipeline.core import progress as pg
from emupipeline.core.progress import (
    FileRecord,
    ProgressTracker,
    human_duration,
    human_size,
    progress_sink,
    savings_line,
    size_change,
    stat_label,
    write_file_report,
)

if TYPE_CHECKING:
    from pathlib import Path


class TestLabels:
    def test_known_key(self) -> None:
        assert stat_label("skipped_codec") == "pulados — já estão no codec alvo"

    def test_override_wins(self) -> None:
        assert stat_label("skipped_codec", {"skipped_codec": "x"}) == "x"

    def test_unknown_skip_key(self) -> None:
        assert stat_label("skipped_too_big") == "pulados — too big"

    def test_unknown_key(self) -> None:
        assert stat_label("foo_bar") == "foo bar"


class TestFormatting:
    @pytest.mark.parametrize(
        ("n", "text"),
        [(0, "0 B"), (1536, "1.5 KB"), (5 * 1024**2, "5.0 MB"), (3 * 1024**3, "3.0 GB")],
    )
    def test_human_size(self, n: int, text: str) -> None:
        assert human_size(n) == text

    @pytest.mark.parametrize(
        ("s", "text"),
        [(5, "5 s"), (60, "1 min"), (75, "1 min 15 s"), (3600, "1 h"), (3700, "1 h 1 min")],
    )
    def test_human_duration(self, s: float, text: str) -> None:
        assert human_duration(s) == text

    def test_size_change_shrink_and_grow(self) -> None:
        assert size_change(1000, 400) == "1000 B → 400 B (−60%)"
        assert size_change(1000, 1100) == "1000 B → 1.1 KB (+10%)"

    def test_savings_line(self) -> None:
        assert savings_line({}) is None
        line = savings_line({"bytes_before": 2048, "bytes_after": 1024})
        assert line is not None
        assert line.startswith("Economia: 1.0 KB")
        grew = savings_line({"bytes_before": 1024, "bytes_after": 2048})
        assert grew is not None
        assert grew.startswith("Aumento: 1.0 KB")


class TestFreedSize:
    """O "antes" da economia: bytes que saem do disco quando o arquivo é trocado."""

    def test_real_file_is_its_size(self, tmp_path) -> None:
        from emupipeline.core.progress import freed_size

        (tmp_path / "a.png").write_bytes(b"x" * 300)
        assert freed_size(tmp_path / "a.png") == 300

    def test_symlink_frees_nothing(self, tmp_path) -> None:
        from emupipeline.core.progress import freed_size

        (tmp_path / "a.png").write_bytes(b"x" * 300)
        (tmp_path / "link.png").symlink_to(tmp_path / "a.png")
        assert freed_size(tmp_path / "link.png") == 0


class TestTracker:
    def test_close_publishes_the_last_counts_even_inside_the_interval(self) -> None:
        snaps: list[dict] = []
        t = ProgressTracker("S", 5, sink=snaps.append, sink_interval=3600)
        t.finish("/a/x.mp4", "ok")  # o primeiro sai na hora
        t.finish("/a/y.mp4", "ok")  # dentro do intervalo: não sai
        assert snaps[-1]["counts"] == {"ok": 1}
        t.close()
        assert snaps[-1]["counts"] == {"ok": 2} and len(snaps) == 2

    def test_snapshot_counts_and_current(self) -> None:
        t = ProgressTracker("S", 3, labels={"ok": "feitos"})
        t.start("/a/x.mp4")
        t.start("/a/y.mp4")
        t.finish("/a/x.mp4", "ok")
        snap = t.snapshot()
        assert snap["done"] == 1
        assert snap["total"] == 3
        assert snap["counts"] == {"ok": 1}
        assert snap["labels"] == {"ok": "feitos"}
        assert snap["current"] == ["y.mp4"]
        assert snap["eta_s"] is not None

    def test_sink_is_throttled_but_gets_last(self) -> None:
        got: list[dict[str, Any]] = []
        t = ProgressTracker("S", 50, sink=got.append, sink_interval=3600)
        for i in range(50):
            t.finish(f"f{i}", "ok")
        # o primeiro aviso passa (nenhum antes), os do meio são cortados, o último é forçado
        assert len(got) == 2
        assert got[-1]["done"] == 50
        assert got[-1]["eta_s"] is None

    def test_sink_from_context(self) -> None:
        got: list[dict[str, Any]] = []
        with progress_sink(got.append):
            t = ProgressTracker("S", 1)
        t.finish("a", "ok")
        assert got[-1]["done"] == 1

    def test_sink_error_does_not_propagate(self) -> None:
        def boom(_: dict[str, Any]) -> None:
            raise RuntimeError("x")

        ProgressTracker("S", 1, sink=boom).finish("a", "ok")

    def test_log_lines_every_decile(self, monkeypatch, caplog) -> None:
        monkeypatch.setattr(pg, "MIN_LOG_GAP_S", 0.0)
        log = logging.getLogger("test.progress")
        log.propagate = True
        with caplog.at_level(logging.INFO, logger="test.progress"):
            t = ProgressTracker("S", 10, logger=log, labels={"ok": "feitos"})
            t.start("/x/atual.mkv")
            for i in range(10):
                t.finish(f"f{i}", "ok")
        lines = [r.getMessage() for r in caplog.records]
        assert len(lines) == 9  # 10%..90%; o fim fica com o resumo do step
        assert lines[0].startswith("Andamento: 1/10 (10%) · 1 feitos")
        assert "agora: atual.mkv" in lines[0]

    def test_short_runs_do_not_log(self, caplog) -> None:
        log = logging.getLogger("test.progress.short")
        log.propagate = True
        with caplog.at_level(logging.INFO, logger="test.progress.short"):
            t = ProgressTracker("S", 10, logger=log)
            for i in range(10):
                t.finish(f"f{i}", "ok")
        assert caplog.records == []


class TestPrintable:
    @pytest.mark.parametrize(
        ("text", "shown"),
        [
            ("Pokémon ✓", "Pokémon ✓"),
            ("Pok\udce9mon", "Pok\\xe9mon"),
            ("x\ud800y", "x\\ud800y"),
            ("", ""),
        ],
    )
    def test_shown_in_a_strict_utf8_terminal(self, text: str, shown: str) -> None:
        assert pg.printable(text) == shown
        shown.encode("utf-8")  # não levanta


class TestFileReport:
    def test_non_utf8_name_keeps_its_bytes(self, tmp_path: Path) -> None:
        """Antes: nome latin-1 (surrogate) derrubava o relatório e o fim do step."""
        import os

        dest = tmp_path / "r.csv"
        name = os.fsdecode(b"/img/Jap\xe3o.png")
        write_file_report(dest, [FileRecord(name, "matched", detail="à")])
        raw = dest.read_bytes().splitlines()[1]
        assert raw.startswith(b"/img/Jap\xe3o.png,matched,") and raw.endswith("à".encode())

    def test_writes_rows(self, tmp_path: Path) -> None:
        dest = tmp_path / "r.csv"
        write_file_report(
            dest,
            [
                FileRecord("/v/a.mkv", "optimized", 1.5, 1000, 400, "h264 → H.265"),
                FileRecord("/v/b.mp4", "skipped_codec", detail="codec atual: hevc"),
            ],
            {"optimized": "reencodados"},
        )
        rows = list(csv.reader(dest.read_text(encoding="utf-8").splitlines()))
        assert rows[0] == pg.CSV_COLUMNS
        assert rows[1] == [
            "/v/a.mkv",
            "optimized",
            "reencodados",
            "1000",
            "400",
            "-60.0",
            "1.50",
            "h264 → H.265",
        ]
        assert rows[2][1:3] == ["skipped_codec", "pulados — já estão no codec alvo"]
        assert rows[2][3:6] == ["", "", ""]
