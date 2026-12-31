"""Triagem de imagens (EVS-WO-003 T8): mede, classifica e relata. Nunca altera imagens."""

from __future__ import annotations

import base64
import csv
from pathlib import Path
from typing import Any

import pytest

from emupipeline.core import imaging, triage
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.hashing import file_sha256

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
T = triage.Thresholds()


def _stats(w: int = 800, h: int = 600, colors: int = 5000, sd: float = 0.2, sharp: float = 0.03):
    return imaging.ImageStats("PNG", w, h, colors, 0.5, sd, sharp)


class TestClassify:
    def test_normal_image_has_no_class(self) -> None:
        assert triage.classify(_stats(), T) == []

    @pytest.mark.parametrize(
        ("stats", "expected"),
        [
            (_stats(w=320, h=240), ["small"]),
            (_stats(sd=0.0), ["blank"]),
            (_stats(sharp=0.001), ["blurry"]),
            (_stats(w=320, h=224, colors=40, sharp=0.12), ["pixel_art", "small"]),
        ],
    )
    def test_each_class(self, stats: Any, expected: list[str]) -> None:
        assert triage.classify(stats, T) == expected

    def test_blank_is_not_also_blurry(self) -> None:
        """Imagem vazia não tem detalhe por definição; 'borrada' seria ruído no relatório."""
        assert triage.classify(_stats(sd=0.0, sharp=0.0), T) == ["blank"]

    def test_few_colors_but_soft_is_not_pixel_art(self) -> None:
        assert "pixel_art" not in triage.classify(_stats(colors=40, sharp=0.01), T)


class TestDuplicates:
    def test_hamming(self) -> None:
        assert triage.hamming(0b1011, 0b0010) == 2

    def test_groups_are_transitive_and_sorted(self) -> None:
        hashes = {"c.png": 0b1111, "a.png": 0b1110, "b.png": 0b1100, "z.png": 1 << 40}
        assert triage.duplicate_groups(hashes, max_distance=1) == [["a.png", "b.png", "c.png"]]

    def test_middle_image_links_two_that_differ(self) -> None:
        """a~c e b~c, mas a e b distantes: os três são um grupo só."""
        hashes = {"a": 0b01, "b": 0b10, "c": 0b11}
        assert triage.duplicate_groups(hashes, max_distance=1) == [["a", "b", "c"]]

    def test_nothing_close(self) -> None:
        assert triage.duplicate_groups({"a": 0, "b": (1 << 64) - 1}, max_distance=6) == []


class TestMeasure:
    def test_measure_parses_two_calls(
        self, fake_magick: Any, programs: Any, tmp_path: Path
    ) -> None:
        def answer(cmd: list[str]) -> Any:
            if "%k" in cmd:  # cores na amostra: poucas, então conta a imagem inteira
                return (0, "900", "")
            if cmd[1] == "identify":
                return (0, "PNG 800 600 1234 0.5 0.21\n", "")
            if "-compare" in cmd:
                return (0, "0.0333", "")
            return fake_magick(cmd)

        programs.on("magick", answer)
        stats = imaging.measure(tmp_path / "a.png")
        assert stats == imaging.ImageStats("PNG", 800, 600, 1234, 0.5, 0.21, 0.0333)

    def test_dhash_from_raw_gray_pixels(
        self, fake_magick: Any, programs: Any, tmp_path: Path
    ) -> None:
        # 8 linhas de 9 pixels crescentes: nenhum pixel é maior que o vizinho → hash 0.
        rising = bytes(range(9)) * 8
        programs.on("magick", lambda cmd: (0, rising, b""))
        assert imaging.dhash(tmp_path / "a.png") == 0
        cmd = programs.called("magick")[-1]
        assert cmd[-1] == "gray:-" and "9x8!" in cmd
        falling = bytes(range(9, 0, -1)) * 8
        programs.on("magick", lambda cmd: (0, falling, b""))
        assert imaging.dhash(tmp_path / "a.png") == (1 << 64) - 1


@pytest.fixture
def triage_env(tmp_project: Path, config_factory: Any, programs: Any, fake_magick: Any) -> Any:
    imgs = tmp_project / "output" / "images"  # paths.images
    imgs.mkdir(parents=True, exist_ok=True)
    png = (FIXTURES / "valid.png").read_bytes()
    for name in ("sf2.png", "sf2_copia.png", "vazia.png"):
        (imgs / name).write_bytes(png + name.encode())  # conteúdos diferentes
    config_factory()

    def answer(cmd: list[str]) -> Any:
        if cmd[1] == "-version":
            return (0, "Version: ImageMagick 7.1.2-35 Q16-HDRI x86_64", "")
        name = Path(next(a for a in cmd[1:] if a.startswith("/")).split("[")[0]).name
        if "%k" in cmd:
            return (0, "5000", "")
        if cmd[1] == "identify":
            sd = "0.0" if name == "vazia.png" else "0.2"
            return (0, f"PNG 800 600 5000 0.5 {sd}\n", "")
        if "-compare" in cmd:
            return (0, "0.03", "")
        if cmd[-1] == "gray:-":
            return (
                0,
                bytes(range(9)) * 8 if name.startswith("sf2") else bytes(range(9, 0, -1)) * 8,
                b"",
            )
        return fake_magick(cmd)

    programs.on("magick", answer)
    return imgs


def _run(mode: ExecutionMode = ExecutionMode.NORMAL, audit: AuditReport | None = None) -> Any:
    from emupipeline.steps.step_triage import ImageTriage

    step = ImageTriage(mode=mode, audit=audit)
    step.run()
    return step


def _measures(programs: Any) -> list[list[str]]:
    """Chamadas do magick que medem (as miniaturas do relatório ficam de fora)."""
    return [c for c in programs.called("magick") if not c[-1].startswith("webp:")]


def _thumbs(programs: Any) -> list[list[str]]:
    return [c for c in programs.called("magick") if c[-1].startswith("webp:")]


class TestHtmlThumbnails:
    """O HTML da triagem é autocontido: miniaturas pequenas em data:, nunca file://."""

    def test_images_are_embedded_as_small_data_uris(
        self, triage_env: Path, tmp_project: Path, programs: Any
    ) -> None:
        _run()
        (page,) = (tmp_project / "output" / "reports").glob("triagem-*.html")
        html = page.read_text(encoding="utf-8")
        assert "file:" not in html
        expected = base64.b64encode((FIXTURES / "valid.webp").read_bytes()).decode()
        assert html.count(f'src="data:image/webp;base64,{expected}"') == 3  # 2 duplicadas + vazia
        calls = _thumbs(programs)
        assert len(calls) == 3  # uma miniatura por imagem
        for cmd in calls:
            assert cmd[cmd.index("-resize") + 1] == "160x160>"  # só reduz, lado maior 160
            assert "!icc,*" in cmd  # sem os metadados
            assert Path(cmd[-1].split(":", 1)[1]).parent != triage_env  # nada na biblioteca

    def test_number_of_embedded_images_is_capped(
        self, triage_env: Path, tmp_project: Path, programs: Any, monkeypatch: Any
    ) -> None:
        monkeypatch.setattr("emupipeline.steps.step_triage.MAX_THUMBS", 2)
        _run()
        (page,) = (tmp_project / "output" / "reports").glob("triagem-*.html")
        html = page.read_text(encoding="utf-8")
        assert html.count('src="data:') == 2 and len(_thumbs(programs)) == 2
        assert "vazia.png" in html  # a terceira aparece pelo nome
        assert "sem miniatura" in html

    def test_failed_thumbnail_is_listed_by_name(
        self, triage_env: Path, tmp_project: Path, programs: Any
    ) -> None:
        previous = programs.handlers["magick"]

        def answer(cmd: list[str]) -> Any:
            if cmd[-1].startswith("webp:"):
                return (1, "", "magick: falhou")
            return previous(cmd)

        programs.on("magick", answer)
        _run()
        (page,) = (tmp_project / "output" / "reports").glob("triagem-*.html")
        html = page.read_text(encoding="utf-8")
        assert 'src="data:' not in html
        assert html.count("sem miniatura") == 3 and "sf2_copia.png" in html


class TestStep:
    def test_report_has_classes_and_duplicate_groups(
        self, triage_env: Path, tmp_project: Path
    ) -> None:
        step = _run()
        (report,) = (tmp_project / "output" / "reports").glob("triagem-*.csv")
        rows = {Path(r["arquivo"]).name: r for r in csv.DictReader(report.open(encoding="utf-8"))}
        assert rows["vazia.png"]["classes"] == "blank"
        assert rows["sf2.png"]["grupo_duplicado"] == rows["sf2_copia.png"]["grupo_duplicado"] != ""
        assert rows["vazia.png"]["grupo_duplicado"] == ""
        assert step.get_stats()["blank"] == 1
        assert step.get_stats()["duplicate"] == 2
        html = report.with_suffix(".html").read_text(encoding="utf-8")
        assert "sf2_copia.png" in html and "<script" not in html

    def test_metrics_count_files_not_classes(self, triage_env: Path) -> None:
        """metrics.json somava as classes (blank, small…) aos arquivos processados."""
        step = _run()
        files = len([p for p in triage_env.iterdir() if p.is_file()])
        assert step.last_metrics.files_total == files
        assert step.last_metrics.files_processed == files
        assert step.get_stats()["blank"] == 1  # a contagem por classe continua no painel

    def test_second_run_uses_the_cache(self, triage_env: Path, programs: Any) -> None:
        _run()
        before = len(_measures(programs))
        _run()
        assert len(_measures(programs)) == before  # nada medido de novo

    def test_changed_file_is_measured_again(self, triage_env: Path, programs: Any) -> None:
        _run()
        before = len(_measures(programs))
        (triage_env / "sf2.png").write_bytes(b"outra imagem")
        _run()
        assert len(_measures(programs)) == before + 5  # tamanho, cores, identify, compare, dhash

    def test_images_are_never_changed(self, triage_env: Path) -> None:
        sums = {p.name: file_sha256(p) for p in triage_env.iterdir()}
        _run()
        assert {p.name: file_sha256(p) for p in triage_env.iterdir()} == sums

    @pytest.mark.parametrize("mode", [ExecutionMode.DRY_RUN, ExecutionMode.AUDIT])
    def test_safe_modes_write_nothing(
        self, triage_env: Path, tmp_project: Path, programs: Any, mode: ExecutionMode
    ) -> None:
        step = _run(mode, AuditReport() if mode == ExecutionMode.AUDIT else None)
        assert programs.called("magick") == []
        assert not list((tmp_project / "output").rglob("triagem-*"))
        assert not (tmp_project / ".emupipeline" / "state.db").exists()
        assert step.get_stats()  # contou os arquivos


class TestMeasureErrors:
    @pytest.mark.parametrize("fails", ["identify", "-compare"])
    def test_measure_failure(
        self, fake_magick: Any, programs: Any, tmp_path: Path, fails: str
    ) -> None:
        def answer(cmd: list[str]) -> Any:
            if fails in cmd:
                return (1, "", f"falhou {fails}")
            if cmd[1] == "identify":
                return (0, "PNG 1 1 1 0 0\n", "")
            return (0, "0.1", "")

        programs.on("magick", answer)
        with pytest.raises(imaging.ImagingError, match=f"falhou {fails}"):
            imaging.measure(tmp_path / "a.png")

    def test_dhash_needs_72_pixels(self, fake_magick: Any, programs: Any, tmp_path: Path) -> None:
        programs.on("magick", lambda cmd: (0, b"\x00" * 10, b"curto"))
        with pytest.raises(imaging.ImagingError, match="curto"):
            imaging.dhash(tmp_path / "a.png")


class TestFactsWithoutStoring:
    """facts(store=False): simular e auditar leem o cache que existir e não gravam nada."""

    def test_uses_the_cache_of_a_real_run(self, triage_env: Path, programs: Any) -> None:
        base = triage_env.parents[1]
        real, dhash, cached = triage.facts(triage_env / "sf2.png", base)
        assert cached is False
        before = len(_measures(programs))
        assert triage.facts(triage_env / "sf2.png", base, store=False) == (real, dhash, True)
        assert len(_measures(programs)) == before

    def test_a_picture_that_is_not_in_the_cache_is_measured(self, triage_env: Path) -> None:
        base = triage_env.parents[1]
        triage.facts(triage_env / "sf2.png", base)
        for _ in range(2):  # a segunda vez também: a primeira não gravou
            assert triage.facts(triage_env / "vazia.png", base, store=False)[2] is False

    def test_a_database_without_the_table(self, triage_env: Path) -> None:
        """Banco de uma versão antiga: mede, sem migrar."""
        import sqlite3
        from contextlib import closing

        from emupipeline.core import state

        base = triage_env.parents[1]
        path = state.state_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("CREATE TABLE trash_dirs (path TEXT)")
            conn.execute("PRAGMA user_version = 1")
        data = path.read_bytes()
        assert triage.facts(triage_env / "sf2.png", base, store=False)[2] is False
        assert path.read_bytes() == data
