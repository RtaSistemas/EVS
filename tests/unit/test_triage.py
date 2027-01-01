"""Triage of pictures (EVS-WO-003 T8): measures, classifies, and reports. It never changes a
picture."""

from __future__ import annotations

import base64
import csv
import itertools
import random
from pathlib import Path
from typing import Any

import pytest

from emupipeline.core import imaging, triage
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.hashing import file_sha256
from tests.conftest import LOOK, measured

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
PNG = (FIXTURES / "valid.png").read_bytes()
T = triage.Thresholds()


def _stats(  # noqa: PLR0913 — the measures of the case
    w: int = 800, h: int = 600, colors: int = 5000, sd: float = 0.2, sharp: float = 0.6,
    contrast: float = 0.9, hard: bool = False, look: bytes = LOOK,
) -> imaging.ImageStats:  # fmt: skip
    return imaging.ImageStats("PNG", w, h, colors, sd, contrast, sharp, hard, look)


class TestClassify:
    def test_normal_image_has_no_class(self) -> None:
        assert triage.classify(_stats(), T) == []

    @pytest.mark.parametrize(
        ("stats", "expected"),
        [
            (_stats(w=639, h=240), ["small"]),
            (_stats(w=240, h=640), []),
            (_stats(sd=0.019, contrast=0.19), ["blank"]),
            (_stats(sd=0.02, contrast=0.0), []),
            (_stats(sd=0.0, contrast=0.2), []),  # a small icon on a transparent background
            (_stats(sharp=0.449), ["blurry"]),
            (_stats(sharp=0.45), []),
            (_stats(w=320, h=224, colors=256, hard=True), ["pixel_art", "small"]),
            (_stats(colors=257, hard=True), []),
            (_stats(colors=40), []),  # gray photo or PNG of 256 colors: soft edge
        ],
    )
    def test_each_class(self, stats: Any, expected: list[str]) -> None:
        assert triage.classify(stats, T) == expected

    def test_blank_is_not_also_blurry(self) -> None:
        """An empty picture has no detail by definition; 'blurry' would be noise in the report."""
        assert triage.classify(_stats(sd=0.0, sharp=0.0, contrast=0.0), T) == ["blank"]


def _look(*changes: tuple[int, int]) -> bytes:
    """The gradient with some changed pixels: (position, value)."""
    out = bytearray(LOOK)
    for at, value in changes:
        out[at] = value
    return bytes(out)


class TestDuplicates:
    def test_dhash(self) -> None:
        """Lighter than the second one to the right → 1; at the end of the line, than the one next
        to it."""
        rising = bytes(range(16)) * 16
        assert triage.dhash(rising * 3) == 0
        assert triage.dhash(rising[::-1] * 3) == (1 << 64) - 1
        one = bytearray(768)
        one[512] = 9  # only the blue of the first point
        assert triage.dhash(bytes(one)) == 1 << 63
        last = bytearray(768)
        last[14 * 16 + 14] = 9  # line 14 (the eighth one read), last bit
        assert triage.dhash(bytes(last)) == 1

    def _groups(self, distance: int = 6, **stats: imaging.ImageStats) -> list[list[str]]:
        return triage.duplicate_groups(stats, distance)

    def test_a_copy_in_another_size(self) -> None:
        small = _stats(w=400, h=300, look=_look((5, 9)))
        assert self._groups(b=_stats(), a=small) == [["a", "b"]]

    def test_another_shape_is_another_picture(self) -> None:
        assert self._groups(a=_stats(w=105, h=100), b=_stats(w=100, h=100)) == [["a", "b"]]
        assert self._groups(a=_stats(w=106, h=100), b=_stats(w=100, h=100)) == []
        assert self._groups(a=_stats(w=100, h=100), b=_stats(w=106, h=100)) == []

    def test_the_same_hash_is_not_enough(self) -> None:
        """64 different transparent templates of box3d were one group only."""
        a, b = bytearray([128] * 768), bytearray([128] * 768)
        for c in (0, 256, 512):  # odd lines: outside the hash, which is equal
            a[c + 16 : c + 20] = b"\xff" * 4
            b[c + 216 : c + 220] = b"\xff" * 4
        assert triage.dhash(bytes(a)) == triage.dhash(bytes(b))
        assert self._groups(a=_stats(look=bytes(a)), b=_stats(look=bytes(b))) == []

    def test_the_limit_is_a_tenth_of_the_variation(self) -> None:
        plain = bytes([100] * 128 + [200] * 128) * 3  # each point at 50 from the average
        for step, groups in ((5, [["a", "b"]]), (6, [])):
            moved = bytes(v + step if n % 2 else v - step for n, v in enumerate(plain))
            assert self._groups(64, a=_stats(look=plain), b=_stats(look=moved)) == groups

    def test_same_drawing_with_less_contrast(self) -> None:
        plain = bytes([100] * 128 + [200] * 128) * 3
        pale = bytes([120] * 128 + [180] * 128) * 3
        assert self._groups(a=_stats(look=plain), b=_stats(look=pale)) == []

    def test_each_channel_has_its_own_average(self) -> None:
        """A flat color does not vary: nothing is similar to it, but for itself."""
        red = bytes([200] * 256 + [0] * 512)
        almost = bytes([200] * 255 + [201] + [0] * 512)
        assert self._groups(a=_stats(look=red), b=_stats(look=almost)) == []
        assert self._groups(a=_stats(look=red), b=_stats(look=red)) == [["a", "b"]]

    def test_groups_are_sorted_and_transitive(self) -> None:
        plain = bytes([100] * 128 + [200] * 128) * 3

        def moved(step: int) -> imaging.ImageStats:
            return _stats(look=bytes(v + step for v in plain))

        other = _stats(look=plain[::-1])
        groups = self._groups(c=moved(0), a=moved(4), b=moved(8), y=other, x=other, z=_stats())
        assert groups == [["a", "b", "c"], ["x", "y"]]  # b and c, at 8, only through a

    @pytest.mark.parametrize("distance", [0, 1, 6, 64])
    def test_candidates_are_every_close_pair(self, distance: int) -> None:
        rng = random.Random(5)  # noqa: S311 — repeatable test data
        hashes = [rng.getrandbits(64) for _ in range(12)]
        for base in hashes[:12]:
            for bits in (1, 6, 7):
                flipped = base
                for bit in rng.sample(range(64), bits):
                    flipped ^= 1 << bit
                hashes.append(flipped)
        expected = {
            (i, j)
            for i, j in itertools.combinations(range(len(hashes)), 2)
            if (hashes[i] ^ hashes[j]).bit_count() <= distance
        }
        assert set(triage._candidates(hashes, distance)) == expected


@pytest.fixture
def triage_env(tmp_project: Path, config_factory: Any, programs: Any, fake_magick: Any) -> Any:
    imgs = tmp_project / "output" / "images"  # paths.images
    imgs.mkdir(parents=True, exist_ok=True)
    png = (FIXTURES / "valid.png").read_bytes()
    for name in ("sf2.png", "sf2_copy.png", "blank.png"):
        (imgs / name).write_bytes(png + name.encode())  # different contents
    config_factory()

    def answer(cmd: list[str]) -> Any:
        if cmd[1] == "-version":
            return (0, "Version: ImageMagick 7.1.2-35 Q16-HDRI x86_64", "")
        name = Path(next(a for a in cmd[1:] if a.startswith("/")).split("[")[0]).name
        sd = 0.0 if name == "blank.png" else 0.2
        return measured(cmd, size=(800, 600), spread=sd, contrast=sd) or fake_magick(cmd)

    programs.on("magick", answer)
    return imgs


def _run(mode: ExecutionMode = ExecutionMode.NORMAL, audit: AuditReport | None = None) -> Any:
    from emupipeline.steps.step_triage import ImageTriage

    step = ImageTriage(mode=mode, audit=audit)
    step.run()
    return step


def _measures(programs: Any) -> list[list[str]]:
    """Calls of magick that measure (the thumbnails of the report are left out)."""
    return [c for c in programs.called("magick") if not c[-1].startswith("webp:")]


def _thumbs(programs: Any) -> list[list[str]]:
    return [c for c in programs.called("magick") if c[-1].startswith("webp:")]


class TestHtmlThumbnails:
    """The HTML of the triage contains all: small thumbnails in data:, never file://."""

    def test_images_are_embedded_as_small_data_uris(
        self, triage_env: Path, tmp_project: Path, programs: Any
    ) -> None:
        _run()
        (page,) = (tmp_project / "output" / "reports").glob("triage-*.html")
        html = page.read_text(encoding="utf-8")
        assert "file:" not in html
        expected = base64.b64encode((FIXTURES / "valid.webp").read_bytes()).decode()
        assert html.count(f'src="data:image/webp;base64,{expected}"') == 3  # 2 duplicates + empty
        calls = _thumbs(programs)
        assert len(calls) == 3  # one thumbnail for each picture
        for cmd in calls:
            assert (
                cmd[cmd.index("-resize") + 1] == "160x160>"
            )  # only reduces, the longer side is 160
            assert "!icc,*" in cmd  # without the metadata
            assert Path(cmd[-1].split(":", 1)[1]).parent != triage_env  # nothing in the library

    def test_number_of_embedded_images_is_capped(
        self, triage_env: Path, tmp_project: Path, programs: Any, monkeypatch: Any
    ) -> None:
        monkeypatch.setattr("emupipeline.steps.step_triage.MAX_THUMBS", 2)
        _run()
        (page,) = (tmp_project / "output" / "reports").glob("triage-*.html")
        html = page.read_text(encoding="utf-8")
        assert html.count('src="data:') == 2 and len(_thumbs(programs)) == 2
        assert "blank.png" in html  # the third one is shown by its name
        assert "no thumbnail" in html

    def test_failed_thumbnail_is_listed_by_name(
        self, triage_env: Path, tmp_project: Path, programs: Any
    ) -> None:
        previous = programs.handlers["magick"]

        def answer(cmd: list[str]) -> Any:
            if cmd[-1].startswith("webp:"):
                return (1, "", "magick: failed")
            return previous(cmd)

        programs.on("magick", answer)
        _run()
        (page,) = (tmp_project / "output" / "reports").glob("triage-*.html")
        html = page.read_text(encoding="utf-8")
        assert 'src="data:' not in html
        assert html.count("no thumbnail") == 3 and "sf2_copy.png" in html


class TestStep:
    def test_report_has_classes_and_duplicate_groups(
        self, triage_env: Path, tmp_project: Path
    ) -> None:
        step = _run()
        (report,) = (tmp_project / "output" / "reports").glob("triage-*.csv")
        rows = {Path(r["file"]).name: r for r in csv.DictReader(report.open(encoding="utf-8"))}
        assert rows["blank.png"]["classes"] == "blank"
        assert rows["sf2.png"]["duplicate_group"] == rows["sf2_copy.png"]["duplicate_group"] != ""
        assert rows["blank.png"]["duplicate_group"] == ""
        assert step.get_stats()["blank"] == 1
        assert step.get_stats()["duplicate"] == 2
        html = report.with_suffix(".html").read_text(encoding="utf-8")
        assert "sf2_copy.png" in html and "<script" not in html

    def test_metrics_count_files_not_classes(self, triage_env: Path) -> None:
        """metrics.json added the classes (blank, small…) to the processed files."""
        step = _run()
        files = len([p for p in triage_env.iterdir() if p.is_file()])
        assert step.last_metrics.files_total == files
        assert step.last_metrics.files_processed == files
        assert step.get_stats()["blank"] == 1  # the count for each class is still in the panel

    def test_second_run_uses_the_cache(self, triage_env: Path, programs: Any) -> None:
        _run()
        before = len(_measures(programs))
        _run()
        assert len(_measures(programs)) == before  # nothing measured again

    def test_changed_file_is_measured_again(self, triage_env: Path, programs: Any) -> None:
        _run()
        before = len(_measures(programs))
        (triage_env / "sf2.png").write_bytes(PNG + b"other picture")
        _run()
        assert len(_measures(programs)) == before + 1  # one read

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
        assert not list((tmp_project / "output").rglob("triage-*"))
        assert not (tmp_project / ".emupipeline" / "state.db").exists()
        assert step.get_stats()  # it counted the files


class TestWhatCannotBeRead:
    """A damaged picture stopped the step and was not in the report."""

    def _rows(self, tmp_project: Path) -> tuple[dict[str, dict[str, str]], str]:
        (report,) = (tmp_project / "output" / "reports").glob("triage-*.csv")
        with report.open(encoding="utf-8", errors="surrogateescape") as fh:
            rows = {Path(r["file"]).name: r for r in csv.DictReader(fh)}
        return rows, report.with_suffix(".html").read_text(encoding="utf-8")

    def test_it_is_in_the_report_with_the_reason(self, triage_env: Path, tmp_project: Path) -> None:
        (triage_env / "cut.png").write_bytes(PNG[: len(PNG) // 2])
        (triage_env / "page.png").write_bytes(b"<html>404</html>")
        step = _run()
        assert step.get_stats()["skipped_bad_picture"] == 2 and "error" not in step.get_stats()
        rows, page = self._rows(tmp_project)
        assert rows["cut.png"]["classes"] == "broken"
        assert rows["cut.png"]["reason"] == "cut"
        assert rows["page.png"]["reason"] == "not a picture"
        assert "Damaged (2)" in page and "not a picture" in page

    def test_magick_cannot_read_it(
        self, triage_env: Path, tmp_project: Path, programs: Any
    ) -> None:
        previous = programs.handlers["magick"]
        programs.on("magick", lambda cmd: (1, b"", b"bad data")
                    if "-separate" in cmd and "copy" in cmd[1] else previous(cmd))  # fmt: skip
        step = _run()
        assert step.get_stats()["error"] == 1
        rows, _ = self._rows(tmp_project)
        assert rows["sf2_copy.png"]["classes"] == "broken"
        assert rows["sf2_copy.png"]["reason"] == "bad data"

    def test_only_broken_files(self, triage_env: Path, tmp_project: Path) -> None:
        for path in triage_env.glob("*.png"):
            path.write_bytes(b"")
        _run()
        assert {r["reason"] for r in self._rows(tmp_project)[0].values()} == {"empty"}

    def test_a_latin1_name(self, triage_env: Path, tmp_project: Path) -> None:
        """A name from an old disk stopped the full report."""
        import os

        name = os.fsdecode(b"lat\xe7.png")
        (triage_env / name).write_bytes(PNG + b"latin")
        _run()
        rows, page = self._rows(tmp_project)
        assert rows[name]["duplicate_group"] != "" and "lat?.png" in page


class TestReportPage:
    def test_folder_and_size_of_each_picture(self, triage_env: Path, tmp_project: Path) -> None:
        """covers/sf2.png and titlescreens/sf2.png were shown with the same name, without a size."""
        for folder in ("covers", "titlescreens"):
            (triage_env / folder).mkdir()
            (triage_env / folder / "x.png").write_bytes(PNG + folder.encode())
        _run()
        (page,) = (tmp_project / "output" / "reports").glob("triage-*.html")
        html = page.read_text(encoding="utf-8")
        assert "covers/x.png<br>800x600" in html and "titlescreens/x.png" in html
        assert "Duplicates (1 groups)" in html and "Blank (1)" in html
        assert "Blurry" not in html and "Nothing to report" not in html

    def test_nothing_to_report(self, triage_env: Path, tmp_project: Path) -> None:
        for name in ("sf2_copy.png", "blank.png"):
            (triage_env / name).unlink()
        _run()
        (page,) = (tmp_project / "output" / "reports").glob("triage-*.html")
        assert "Nothing to report." in page.read_text(encoding="utf-8")

    def test_blank_pictures_are_not_duplicates(self, triage_env: Path) -> None:
        (triage_env / "sub").mkdir()
        (triage_env / "sub" / "blank.png").write_bytes(PNG + b"other empty")
        step = _run()
        assert step.get_stats()["blank"] == 2 and step.get_stats()["duplicate"] == 2


class TestFactsWithoutStoring:
    """facts(store=False): simulate and audit read the cache if it exists, and write nothing."""

    def test_uses_the_cache_of_a_real_run(self, triage_env: Path, programs: Any) -> None:
        base = triage_env.parents[1]
        real, cached = triage.facts(triage_env / "sf2.png", base)
        assert cached is False
        before = len(_measures(programs))
        assert triage.facts(triage_env / "sf2.png", base, store=False) == (real, True)
        assert len(_measures(programs)) == before

    def test_a_picture_that_is_not_in_the_cache_is_measured(self, triage_env: Path) -> None:
        base = triage_env.parents[1]
        triage.facts(triage_env / "sf2.png", base)
        for _ in range(2):  # the second time also: the first one did not write
            assert triage.facts(triage_env / "blank.png", base, store=False)[1] is False

    def test_a_database_without_the_table(self, triage_env: Path) -> None:
        """Database of an old version: it measures, without a migration."""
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
        assert triage.facts(triage_env / "sf2.png", base, store=False)[1] is False
        assert path.read_bytes() == data
