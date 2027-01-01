"""Step image_normalize (EVS-WO-003 T12; in place by EVS-WO-005): a profile for each media folder."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
FILES = ("snes/covers/mario.png", "snes/marquees/mario.jpg", "snes/screenshots/a.png",
         "snes/fanart/x.png")  # fmt: skip


@pytest.fixture
def norm_env(tmp_project: Path, config_factory: Any, fake_magick: Any, programs: Any) -> Any:
    src = tmp_project / "output" / "images"  # paths.images
    png = (FIXTURES / "valid.png").read_bytes()
    for rel in FILES:
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_bytes(png + rel.encode())  # different contents (core.done)

    def make(**normalize: Any) -> Any:
        config_factory({"imaging": {"normalize": normalize}})
        from emupipeline.steps.step_normalize import ImageNormalize

        return ImageNormalize

    class Env:
        pass

    e = Env()
    e.make, e.src, e.programs, e.magick = make, src, programs, fake_magick  # type: ignore[attr-defined]  # — attributes of the test object
    return e


def _cmd_for(env: Any, name: str) -> list[str]:
    return next(c for c in env.programs.called("magick") if any(name in a for a in c[1:2]))


def _visible(env: Any) -> dict[str, bytes]:
    return {
        p.relative_to(env.src).as_posix(): p.read_bytes()
        for p in env.src.rglob("*")
        if p.is_file() and ".emupipeline-original" not in p.parts
    }


def _kept(env: Any) -> list[str]:
    return sorted(p.name for p in env.src.rglob(".emupipeline-original/*/files/*"))


class TestProfiles:
    def test_each_media_folder_in_place_and_others_untouched(self, norm_env: Any) -> None:
        before = _visible(norm_env)
        step = norm_env.make()()
        step.run()
        after = _visible(norm_env)
        # A logo becomes PNG (transparency): the JPEG goes to the kept files.
        assert sorted(after) == ["snes/covers/mario.png", "snes/fanart/x.png",
                                 "snes/marquees/mario.png", "snes/screenshots/a.png"]  # fmt: skip
        assert after["snes/fanart/x.png"] == before["snes/fanart/x.png"]  # no profile
        assert _kept(norm_env) == ["a.png", "mario.jpg", "mario.png"]
        assert step.get_stats()["normalized"] == 3
        assert step.get_stats()["no_profile"] == 1

    def test_logo_is_trimmed_and_gets_transparency(self, norm_env: Any) -> None:
        norm_env.make()().run()
        cmd = _cmd_for(norm_env, "marquees")
        assert "-trim" in cmd and "-floodfill" in cmd
        assert cmd[cmd.index("-write") + 1].startswith("png:")

    @pytest.mark.parametrize(
        ("folder", "box"),
        [("covers", "1024x1024>"), ("marquees", "800x320>"), ("screenshots", "1280x960>")],
    )
    def test_the_size_is_for_a_1080p_screen(self, norm_env: Any, folder: str, box: str) -> None:
        norm_env.make()().run()
        cmd = _cmd_for(norm_env, folder)
        assert cmd[cmd.index("-resize") + 1] == box

    def test_every_es_de_image_folder_has_a_default_profile(self, config_factory: Any) -> None:
        """Picture folders of ES-DE (D16), without miximages (ES-DE makes them) and fanart/custom."""
        cfg = config_factory()
        profiles = cfg.get("imaging").normalize.profiles
        assert set(profiles) == {"3dboxes", "backcovers", "covers", "marquees", "physicalmedia",
                                 "screenshots", "titlescreens"}  # fmt: skip

    def test_user_profile_overrides_the_folder_map(self, norm_env: Any) -> None:
        step = norm_env.make(profiles={"fanart": "sharpen_light"})()
        step.run()
        assert step.get_stats()["normalized"] == 1
        assert _kept(norm_env) == ["x.png"]

    def test_unknown_preset_in_profiles_is_refused_at_load(self, norm_env: Any) -> None:
        with pytest.raises(SystemExit, match="ghost"):
            norm_env.make(profiles={"covers": "ghost"})


class TestSameDestination:
    def test_jpg_and_png_of_the_same_logo_do_not_overwrite_each_other(self, norm_env: Any) -> None:
        """A logo with a transparent background becomes PNG: mario.jpg → mario.png, which exists
        already."""
        from unittest.mock import patch

        (norm_env.src / "snes" / "marquees" / "mario.png").write_bytes(b"other logo")
        step = norm_env.make()()
        with patch.object(type(step), "run_parallel") as batch:
            step.run()
        files = [p.name for p in batch.call_args.args[0] if "marquees" in str(p)]
        assert files == ["mario.png"]
        assert step.get_stats()["skipped_collision"] == 1


class TestNotTwice:
    """EVS-WO-005 T2: what was normalized is not normalized again."""

    def test_second_run_does_nothing(self, norm_env: Any) -> None:
        norm_env.make()().run()
        calls = len(norm_env.programs.called("magick"))
        step = norm_env.make()()
        step.run()
        assert step.get_stats()["up_to_date"] == 3
        assert len(norm_env.programs.called("magick")) == calls

    def test_convert_to_webp_does_not_make_the_logo_new(self, norm_env: Any) -> None:
        """normalize writes PNG (transparency), convert makes WebP: the next normalize skips it.

        Before, the WebP was a "new" file and became PNG again in each run (a loss without end).
        """
        from emupipeline.steps.step_convert import WebPConverter

        marquees = norm_env.src / "snes" / "marquees"
        norm_env.make()().run()
        WebPConverter(mode=ExecutionMode.NORMAL).run()
        assert (marquees / "mario.webp").is_file()
        kept = _kept(norm_env)
        step = norm_env.make()()
        step.run()
        assert step.get_stats()["up_to_date"] == 3
        assert "normalized" not in step.get_stats()
        assert sorted(p.name for p in marquees.iterdir() if p.is_file()) == ["mario.webp"]
        assert _kept(norm_env) == kept

    def test_other_preset_runs_again(self, norm_env: Any) -> None:
        norm_env.make()().run()
        step = norm_env.make(profiles={"covers": "sharpen_light"})()
        step.run()
        assert step.get_stats()["normalized"] == 1


class TestAlreadyRight:
    """A picture that already fits is not written again: it would only lose quality."""

    @pytest.mark.parametrize("mode", list(ExecutionMode))
    def test_every_mode_says_so(self, norm_env: Any, mode: ExecutionMode) -> None:
        norm_env.magick.seen = "1280 320 TopLeft sRGB"
        before = _visible(norm_env)
        report = AuditReport()
        step = norm_env.make(profiles={"covers": "normalize_screen"})(mode=mode, audit=report)
        step.run()
        assert step.get_stats()["already_right"] == 1
        assert _visible(norm_env) == before and _kept(norm_env) == [] and not report.entries()
        again = norm_env.make(profiles={"covers": "normalize_screen"})()
        again.run()
        # Only the real run remembers; simulate writes nothing.
        known = "up_to_date" if mode == ExecutionMode.NORMAL else "already_right"
        assert again.get_stats()[known] == 1


class TestFailure:
    def test_output_that_does_not_decode_changes_nothing(self, norm_env: Any) -> None:
        truncated = (FIXTURES / "truncated.webp").read_bytes()

        def broken(cmd: list[str]) -> Any:
            outs = [a for a in cmd if a.startswith("png:/")]
            if outs:
                Path(outs[0].split(":", 1)[1]).write_bytes(truncated)
                return None
            return norm_env.magick(cmd)

        before = _visible(norm_env)
        norm_env.programs.on("magick", broken)
        step = norm_env.make()()
        step.run()
        assert step.get_stats().get("error") == 3
        assert _visible(norm_env) == before and _kept(norm_env) == []


class TestModes:
    @pytest.mark.parametrize("mode", [ExecutionMode.DRY_RUN, ExecutionMode.AUDIT])
    def test_safe_modes_change_nothing(self, norm_env: Any, mode: ExecutionMode) -> None:
        before = _visible(norm_env)
        report = AuditReport()
        norm_env.make()(mode=mode, audit=report).run()
        assert all(c[1] == "identify" for c in norm_env.programs.called("magick"))  # only reads
        assert _visible(norm_env) == before and _kept(norm_env) == []
        if mode == ExecutionMode.AUDIT:
            assert len(report.entries()) == 3

    def test_normal_mode_writes(self, norm_env: Any) -> None:
        norm_env.make()(mode=ExecutionMode.NORMAL).run()
        assert _kept(norm_env)


class TestSymlinkedPictures:
    """The step organize_images (images.mode=symlink) leaves links in paths.images: the path is not
    followed."""

    @pytest.fixture
    def linked(self, norm_env: Any, tmp_project: Path) -> Any:
        store = tmp_project / "store"
        for rel in FILES:
            real = store / rel.replace("/", "_")
            real.parent.mkdir(parents=True, exist_ok=True)
            link = norm_env.src / rel
            real.write_bytes(link.read_bytes())
            link.unlink()
            link.symlink_to(real)
        norm_env.store = store
        return norm_env

    @pytest.mark.parametrize("mode", list(ExecutionMode))
    def test_every_mode_sees_the_media_folder_of_the_link(
        self, linked: Any, mode: ExecutionMode
    ) -> None:
        store = {p.name: p.read_bytes() for p in linked.store.iterdir()}
        report = AuditReport()
        step = linked.make()(mode=mode, audit=report)
        step.run()
        stats = step.get_stats()
        assert "error" not in stats
        assert stats["no_profile"] == 1
        if mode == ExecutionMode.NORMAL:
            assert stats["normalized"] == 3
        elif mode == ExecutionMode.AUDIT:
            assert len(report.entries()) == 3
        else:
            assert stats["dry_run"] == 3
        # The target of the link (outside paths.images) never changes.
        assert {p.name: p.read_bytes() for p in linked.store.iterdir()} == store
