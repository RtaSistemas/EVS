"""web/triage_view.py: report and thumbnails of the triage (mutation, WO-007 T3)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from emupipeline.web import triage_view
from emupipeline.web.preview import PreviewError

HEADER = "file,classes,duplicate_group,width,height,colors,deviation,sharpness,reason\n"
PNG = (Path(__file__).resolve().parents[1] / "fixtures" / "valid.png").read_bytes()


@pytest.fixture
def lib(config_factory: Any, tmp_project: Path) -> Any:
    cfg = config_factory()
    images = Path(str(cfg.get("paths", "images")))
    images.mkdir(parents=True, exist_ok=True)
    reports = Path(str(cfg.get("paths", "output_reports")))
    reports.mkdir(parents=True, exist_ok=True)

    class Lib:
        pass

    lib = Lib()
    lib.cfg, lib.images, lib.reports = cfg, images, reports  # type: ignore[attr-defined]  # — test object
    return lib


def _image(lib: Any, rel: str, extra: bytes = b"") -> Path:
    path = lib.images / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(PNG + extra + os.fsencode(rel))
    return path


def _report(
    lib: Any, rows: list[str], name: str = "triage-20200101-000000.csv", head: str = HEADER
) -> None:
    (lib.reports / name).write_text(head + "".join(r + "\n" for r in rows), encoding="utf-8")


def _row(path: Path, classes: str = "", group: str = "", w: int = 10, h: int = 20) -> str:
    return f"{path},{classes},{group},{w},{h},5,0.01,0.01,"


def test_a_latin1_name(lib: Any) -> None:
    """A name that is not UTF-8 in the CSV stopped the full card."""
    a = _image(lib, os.fsdecode(b"lat\xe7.png"))
    text = HEADER + _row(a, "blank") + "\n"
    (lib.reports / "triage-20200101-000000.csv").write_bytes(os.fsencode(text))
    assert triage_view.summary(lib.cfg)["items"]["blank"][0]["path"] == a.name


class TestReportsBeforeVersion52:
    """A report that an older version wrote in Portuguese still opens (D41)."""

    HEAD = "arquivo,classes,grupo_duplicado,largura,altura,cores,desvio,nitidez,motivo\n"

    def test_it_opens(self, lib: Any) -> None:
        a, b = _image(lib, "a.png"), _image(lib, "b.png")
        _report(
            lib,
            [f"{a},broken,1,10,20,5,0.01,0.01,cut", _row(b, "blank", "1")],
            name="triagem-20250101-000000.csv",
            head=self.HEAD,
        )
        body = triage_view.summary(lib.cfg)
        assert body["items"]["broken"] == [{"path": "a.png", "size": "cut"}]
        assert body["items"]["blank"] == [{"path": "b.png", "size": "10x20"}]
        assert body["groups_total"] == 1

    @pytest.mark.parametrize(
        ("newest", "other"),
        [
            ("triage-20260202-000000.csv", "triagem-20260101-000000.csv"),
            ("triagem-20260202-000000.csv", "triage-20260101-000000.csv"),
        ],
    )
    def test_the_newest_of_the_two_names(self, lib: Any, newest: str, other: str) -> None:
        for name in (newest, other):
            _report(lib, [], name=name)
        assert triage_view.summary(lib.cfg)["report"] == newest


class TestPaths:
    def test_thumb_dir(self, lib: Any) -> None:
        assert triage_view.thumb_dir(lib.cfg) == Path(lib.cfg.base_dir) / ".cache" / "thumbs"


class TestSummary:
    def test_no_report_exact_body(self, lib: Any) -> None:
        assert triage_view.summary(lib.cfg) == {
            "report": None, "counts": {}, "groups": [], "groups_total": 0, "outside": 0,
            "items": {"broken": [], "blank": [], "blurry": [], "small": [], "pixel_art": []},
        }  # fmt: skip

    def test_reports_folder_missing(self, lib: Any) -> None:
        lib.reports.rmdir()
        assert triage_view.summary(lib.cfg)["report"] is None

    def test_only_triage_csv_files_count_and_the_newest_wins(self, lib: Any) -> None:
        a = _image(lib, "a.png")
        _report(lib, [_row(a, "blank")], "triage-20200101-000000.csv")
        _report(lib, [_row(a, "small")], "triage-20200102-000000.csv")
        (lib.reports / "triage-20200109-000000.html").write_text("x", encoding="utf-8")
        (lib.reports / "zzz.csv").write_text("x", encoding="utf-8")
        body = triage_view.summary(lib.cfg)
        assert body["report"] == "triage-20200102-000000.csv"
        assert body["counts"] == {"small": 1}

    def test_missing_library_folder(self, lib: Any) -> None:
        a = _image(lib, "a.png")
        _report(lib, [_row(a, "blank")])
        import shutil

        shutil.rmtree(lib.images)
        body = triage_view.summary(lib.cfg)
        assert body["report"] is None  # without the folder, there is nothing to show

    def test_exact_items_counts_and_groups(self, lib: Any) -> None:
        a, b, c, d, e = (_image(lib, f"snes/{n}.png") for n in "abcde")
        f = _image(lib, "snes/f.png")
        _report(
            lib,
            [
                _row(a, "blank", w=1, h=2),
                _row(b, "small blurry", w=30, h=40),
                _row(c, "", "1"),
                _row(d, "", "1"),
                _row(e, "pixel_art", "2", w=8, h=8),
                f"{f},broken,,,,,,,cut",
                _row(lib.images.parent / "outside.png", "blank"),  # outside the library
            ],
        )
        body = triage_view.summary(lib.cfg)
        assert body["items"] == {
            "broken": [{"path": "snes/f.png", "size": "cut"}],
            "blank": [{"path": "snes/a.png", "size": "1x2"}],
            "blurry": [{"path": "snes/b.png", "size": "30x40"}],
            "small": [{"path": "snes/b.png", "size": "30x40"}],
            "pixel_art": [{"path": "snes/e.png", "size": "8x8"}],
        }
        assert body["counts"] == {
            "broken": 1,
            "blank": 1,
            "blurry": 1,
            "small": 1,
            "pixel_art": 1,
            "duplicate": 3,
        }
        assert body["groups"] == [
            [{"path": "snes/c.png", "size": "10x20"}, {"path": "snes/d.png", "size": "10x20"}],
            [{"path": "snes/e.png", "size": "8x8"}],
        ]

    def test_duplicate_groups_are_capped_but_counted(
        self, lib: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Thousands of duplicates: the screen gets the first ones; the count is the one of all."""
        monkeypatch.setattr(triage_view, "MAX_GROUPS", 2)
        rows = []
        for g in range(3):
            for n in range(2):
                rows.append(_row(_image(lib, f"d/{g}-{n}.png"), "", str(g)))
        _report(lib, rows)
        body = triage_view.summary(lib.cfg)
        paths = [[i["path"] for i in g] for g in body["groups"]]
        assert paths == [["d/0-0.png", "d/0-1.png"], ["d/1-0.png", "d/1-1.png"]]
        assert body["groups_total"] == 3 and body["counts"]["duplicate"] == 6

    def test_the_default_cap(self) -> None:
        assert triage_view.MAX_GROUPS == 100

    def test_an_outside_row_first_does_not_hide_the_rest(self, lib: Any) -> None:
        a = _image(lib, "a.png")
        _report(lib, [_row(lib.images.parent / "outside.png", "blank"), _row(a, "blank")])
        assert triage_view.summary(lib.cfg)["counts"] == {"blank": 1}

    def test_rows_of_another_folder_are_counted(self, lib: Any) -> None:
        """paths.images changed: the screen told "Nothing to report"."""
        a = _image(lib, "a.png")
        outside = [_row(lib.images.parent / f"{n}.png", "blank") for n in "xy"]
        _report(lib, [*outside, _row(a, "blank")])
        assert triage_view.summary(lib.cfg)["outside"] == 2

    def test_unknown_class_is_ignored(self, lib: Any) -> None:
        a = _image(lib, "a.png")
        _report(lib, [_row(a, "invented blank")])
        assert triage_view.summary(lib.cfg)["counts"] == {"blank": 1}

    def test_counts_are_totals_and_the_list_is_capped(
        self, lib: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(triage_view, "PER_CLASS", 2)
        files = [_image(lib, f"{n}.png") for n in range(3)]
        _report(lib, [_row(f, "blank") for f in files])
        body = triage_view.summary(lib.cfg)
        assert body["counts"] == {"blank": 3} and len(body["items"]["blank"]) == 2

    def test_a_report_without_the_file_column(self, lib: Any) -> None:
        _report(lib, ["5,6"], head="width,height\n")
        assert triage_view.summary(lib.cfg)["counts"] == {}

    def test_a_row_with_an_empty_file(self, lib: Any) -> None:
        a = _image(lib, "a.png")
        _report(lib, [",blank,,1,1,1,0,0,0", _row(a, "blank")])
        assert triage_view.summary(lib.cfg)["counts"] == {"blank": 1}

    def test_a_report_without_the_classes_column(self, lib: Any) -> None:
        a = _image(lib, "a.png")
        _report(lib, [f"{a},,5"], head="file,duplicate_group,width\n")
        body = triage_view.summary(lib.cfg)
        assert body["counts"] == {} and body["items"]["blank"] == []

    def test_symlink_out_of_the_library_is_not_listed(self, lib: Any, tmp_path: Path) -> None:
        outside = tmp_path / "outside" / "x.png"
        outside.parent.mkdir()
        outside.write_bytes(PNG)
        link = lib.images / "link.png"
        link.symlink_to(outside)
        _report(lib, [_row(link, "blank")])
        assert triage_view.summary(lib.cfg)["counts"] == {}


class TestThumbnail:
    def test_makes_and_reuses(self, lib: Any, fake_magick: Any, programs: Any) -> None:
        a = _image(lib, "snes/a.png")
        thumb = triage_view.thumbnail(lib.cfg, "snes/a.png")
        assert thumb.parent == triage_view.thumb_dir(lib.cfg) and thumb.suffix == ".webp"
        assert len(thumb.stem) == 16 and thumb.is_file()
        resize = [c for c in programs.called("magick") if c[-1].startswith("webp:")][-1]
        assert resize[resize.index("-resize") + 1].startswith("160x120")
        calls = len(programs.called("magick"))
        assert triage_view.thumbnail(lib.cfg, "snes/a.png") == thumb
        assert (
            len(programs.called("magick")) == calls
        )  # from the cache, without one more call of magick
        a.write_bytes(PNG + b"changed")  # other size: a different thumbnail
        assert triage_view.thumbnail(lib.cfg, "snes/a.png") != thumb

    def test_the_name_follows_the_modification_time(self, lib: Any, fake_magick: Any) -> None:
        a = _image(lib, "a.png")
        first = triage_view.thumbnail(lib.cfg, "a.png")
        stat = a.stat()
        os.utime(a, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        assert triage_view.thumbnail(lib.cfg, "a.png") != first

    @pytest.mark.parametrize("bad", ["snes", "no.png", "text.txt"])
    def test_not_found(self, lib: Any, fake_magick: Any, bad: str) -> None:
        _image(lib, "snes/a.png")
        (lib.images / "text.txt").write_text("x", encoding="utf-8")
        with pytest.raises(PreviewError) as info:
            triage_view.thumbnail(lib.cfg, bad)
        assert str(info.value) == "Cannot find the picture." and info.value.status == 404

    def test_the_library_folder_itself(self, lib: Any, fake_magick: Any) -> None:
        with pytest.raises(PreviewError) as info:
            triage_view.thumbnail(lib.cfg, "")
        assert "is the base folder" in str(info.value) and info.value.status == 400

    def test_outside_the_library(self, lib: Any, fake_magick: Any) -> None:
        (lib.images.parent / "outside.png").write_bytes(PNG)
        with pytest.raises(PreviewError) as info:
            triage_view.thumbnail(lib.cfg, "../outside.png")
        assert str(info.value).startswith("paths.images = ") and info.value.status == 400

    def test_magick_failure(self, lib: Any, fake_magick: Any, programs: Any) -> None:
        _image(lib, "a.png")
        programs.on("magick", lambda cmd: (1, "", "failed badly"))
        with pytest.raises(PreviewError) as info:
            triage_view.thumbnail(lib.cfg, "a.png")
        assert str(info.value).startswith("ImageMagick failed:") and info.value.status == 500

    def test_cache_keeps_only_the_newest(
        self, lib: Any, fake_magick: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The ones with the newest date stay, not the ones with the last name (the order is by the
        date)."""
        made = []
        for n in range(4):
            _image(lib, f"{n}.png")
            made.append(triage_view.thumbnail(lib.cfg, f"{n}.png"))
        by_name = sorted(made)
        for rank, thumb in enumerate(by_name):  # the first name is the newest
            os.utime(thumb, ns=(0, (len(by_name) - rank) * 10**9))
        monkeypatch.setattr(triage_view, "CACHE_FILES", 2)
        triage_view._prune(triage_view.thumb_dir(lib.cfg))
        left = sorted(triage_view.thumb_dir(lib.cfg).glob("*.webp"))
        assert left == by_name[:2]

    def test_generating_a_thumbnail_prunes_the_cache(
        self, lib: Any, fake_magick: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(triage_view, "CACHE_FILES", 1)
        for n in range(3):
            _image(lib, f"{n}.png")
            triage_view.thumbnail(lib.cfg, f"{n}.png")
        assert len(list(triage_view.thumb_dir(lib.cfg).glob("*.webp"))) == 1
