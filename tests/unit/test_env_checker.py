"""
Tests for EnvironmentChecker.

Target coverage: 85%
Focus on:
  - detection of a tool that is present or missing
  - comparison of versions (ge, lt)
  - readable report
  - fail_fast stops with SystemExit
  - optional tools do not stop fail_fast
  - check of programs by their path
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from emupipeline.core.env_checker import DepStatus, EnvironmentChecker


@pytest.fixture
def checker(config_factory):
    config_factory()
    from emupipeline.core.config import get_config

    cfg = get_config()

    return EnvironmentChecker(cfg)


# ---------------------------------------------------------------------------
# Comparison of versions
# ---------------------------------------------------------------------------


class TestVersionComparison:
    def test_equal_versions_pass(self, checker):
        assert checker._version_ge("4.0", "4.0") is True

    def test_higher_version_passes(self, checker):
        assert checker._version_ge("5.1", "4.0") is True

    def test_lower_version_fails(self, checker):
        assert checker._version_ge("3.9", "4.0") is False

    def test_patch_version_matters(self, checker):
        assert checker._version_ge("4.0.1", "4.0.2") is False
        assert checker._version_ge("4.0.3", "4.0.2") is True

    def test_malformed_version_passes(self, checker):
        """A version that is not readable is assumed OK (it does not stop)."""
        assert checker._version_ge("unknown", "4.0") is True


# ---------------------------------------------------------------------------
# Detection of tools
# ---------------------------------------------------------------------------


class TestToolDetection:
    """The detection uses the locator of tools (config → managed → /opt → PATH)."""

    def _fake_locate(self, found: set[str]):
        from pathlib import Path

        from emupipeline.tools.locate import Located

        def fake(binary, tool):
            if binary.name in found:
                return Located(binary.name, Path(f"/usr/bin/{binary.name}"), "path")
            return Located(binary.name, None, None)

        return fake

    def test_found_tool_marks_found(self, checker):
        with (
            patch("emupipeline.tools.locate.locate", self._fake_locate({"ffmpeg", "ffprobe"})),
            patch("emupipeline.tools.locate.read_version", return_value="6.1"),
        ):
            results = {r.name: r for r in checker.check_all(["optimize_videos"])}
        assert set(results) == {"ffmpeg"}
        ff = results["ffmpeg"]
        assert ff.found and ff.version == "6.1" and ff.required and ff.origin == "path"

    def test_missing_tool_marks_not_found(self, checker):
        with patch("emupipeline.tools.locate.locate", self._fake_locate(set())):
            results = {r.name: r for r in checker.check_all(["optimize_videos"])}
        assert results["ffmpeg"].found is False
        assert "emupipeline tools install ffmpeg" in results["ffmpeg"].hint
        assert checker.has_critical_failures() is True

    def test_old_version_marks_version_not_ok(self, checker):
        with (
            patch("emupipeline.tools.locate.locate", self._fake_locate({"ffmpeg", "ffprobe"})),
            patch("emupipeline.tools.locate.read_version", return_value="3.4"),
        ):
            ff = checker.check_all(["optimize_videos"])[0]
        assert ff.version_ok is False

    def test_check_all_without_filter_lists_every_tool(self, checker):
        from emupipeline.tools.manifest import TOOLS

        with patch("emupipeline.tools.locate.locate", self._fake_locate(set())):
            results = checker.check_all()
        assert [r.name for r in results] == [t.id for t in TOOLS]
        required = {r.name for r in results if r.required}
        assert "ffmpeg" in required
        assert "igir" not in required  # roms.enable_igir = false in the config of the test
        assert "waifu2x" not in required  # upscale is a manual step
        assert "imagemagick" in required  # convert_webp is in the pipeline (D13)

    def test_igir_required_when_enabled(self, config_factory):
        config_factory({"roms": {"enable_igir": True}})
        from emupipeline.core.config import get_config

        cfg = get_config()

        checker = EnvironmentChecker(cfg.schema)
        with patch("emupipeline.tools.locate.locate", self._fake_locate(set())):
            results = {r.name: r for r in checker.check_all()}
        assert results["igir"].required is True


class TestNeededByComesFromTheManifest:
    """The same source as the panel (ToolSpec.needed_by): what does not run without the tool."""

    def _missing_everything(self, checker):
        from emupipeline.core.env_checker import EnvironmentChecker

        fake = TestToolDetection()._fake_locate(set())
        with patch("emupipeline.tools.locate.locate", fake):
            results = {r.name: r for r in checker.check_all()}
        assert isinstance(checker, EnvironmentChecker)
        return results

    def test_upscayl_is_needed_by_the_upscale(self, checker):
        from emupipeline.tools.manifest import TOOLS

        results = self._missing_everything(checker)
        spec = next(t for t in TOOLS if t.id == "upscayl")
        assert results["upscayl"].needed_by == spec.needed_by == ("upscale_images",)
        assert results["upscayl"].required is False  # the automatic pipeline does not need it

    def test_report_says_which_step_needs_it_not_optional(self, checker):
        self._missing_everything(checker)
        line = next(x for x in checker.report().splitlines() if "upscayl" in x)
        assert "necessary for: Enlarge pictures" in line and "optional" not in line

    def test_tool_no_step_needs_is_optional(self, checker):
        self._missing_everything(checker)
        line = next(x for x in checker.report().splitlines() if " wine " in x)
        assert "optional" in line and "necessary for" not in line

    def test_several_steps_are_all_named(self, checker):
        self._missing_everything(checker)
        line = next(x for x in checker.report().splitlines() if "imagemagick" in x)
        for label in ("Convert to WebP", "Image triage", "Normalize pictures"):
            assert label in line
        assert (
            "not in the automatic pipeline" not in line
        )  # the step convert_webp is in the pipeline: mandatory

    def test_unregistered_step_id_is_shown_as_is(self) -> None:
        from emupipeline.core.env_checker import _step_labels

        assert _step_labels(("upscale_images", "plugin_x")) == "Enlarge pictures, plugin_x"
        assert _step_labels(()) == ""

    def test_igir_disabled_is_needed_by_nobody(self, checker):
        results = self._missing_everything(checker)  # roms.enable_igir = false
        assert results["igir"].needed_by == ()

    def test_required_line_names_the_steps(self, checker):
        self._missing_everything(checker)
        line = next(x for x in checker.report().splitlines() if "ffmpeg" in x)
        assert "❌" in line and "Optimize videos" in line


# ---------------------------------------------------------------------------
# has_critical_failures
# ---------------------------------------------------------------------------


class TestCriticalFailures:
    def test_required_missing_is_critical(self, checker):
        checker._results = [DepStatus(name="ffmpeg", required=True, found=False, hint="install")]
        assert checker.has_critical_failures() is True

    def test_optional_missing_is_not_critical(self, checker):
        checker._results = [DepStatus(name="waifu2x", required=False, found=False, hint="optional")]
        assert checker.has_critical_failures() is False

    def test_required_found_but_old_version_is_critical(self, checker):
        checker._results = [
            DepStatus(
                name="ffmpeg",
                required=True,
                found=True,
                version="3.4",
                min_version="4.0",
                version_ok=False,
                hint="",
            )
        ]
        assert checker.has_critical_failures() is True

    def test_all_ok_is_not_critical(self, checker):
        checker._results = [
            DepStatus(name="ffmpeg", required=True, found=True, version_ok=True),
            DepStatus(name="ffprobe", required=True, found=True, version_ok=True),
        ]
        assert checker.has_critical_failures() is False


# ---------------------------------------------------------------------------
# Readable report
# ---------------------------------------------------------------------------


class TestReport:
    def test_report_contains_tool_names(self, checker):
        checker._results = [
            DepStatus(name="ffmpeg", required=True, found=True, version="6.1"),
            DepStatus(name="igir", required=False, found=False, hint="npm install -g igir"),
        ]
        report = checker.report()
        assert "ffmpeg" in report
        assert "igir" in report

    def test_report_marks_missing_with_icon(self, checker):
        checker._results = [DepStatus(name="ffmpeg", required=True, found=False, hint="install it")]
        report = checker.report()
        assert "❌" in report
        assert "NOT FOUND" in report

    def test_report_marks_found_with_check(self, checker):
        checker._results = [DepStatus(name="ffmpeg", required=True, found=True, version="6.1")]
        report = checker.report()
        assert "✅" in report


# ---------------------------------------------------------------------------
# fail_fast
# ---------------------------------------------------------------------------


class TestFailFast:
    def test_fail_fast_raises_on_critical(self, checker):
        with patch.object(checker, "check_all"):
            checker._results = [
                DepStatus(name="ffmpeg", required=True, found=False, hint="install")
            ]
            with pytest.raises(SystemExit):
                checker.fail_fast()

    def test_fail_fast_passes_when_all_ok(self, checker):
        with patch.object(checker, "check_all"):
            checker._results = [
                DepStatus(name="ffmpeg", required=True, found=True, version_ok=True)
            ]
            # It must not raise an exception
            checker.fail_fast()


# ---------------------------------------------------------------------------
# What needs each tool (manifest: needed_by)
# ---------------------------------------------------------------------------


class TestNeededBy:
    """D13: a step that does not operate without the tool declares it in needed_by."""

    IMAGE_STEPS = {
        "convert_webp", "upscale_images", "image_presets", "image_triage", "image_normalize",
    }  # fmt: skip

    def test_imagemagick_is_needed_by_every_step_that_uses_it(self):
        from emupipeline.tools.manifest import get_tool

        assert set(get_tool("imagemagick").needed_by) == self.IMAGE_STEPS

    def test_every_step_module_that_uses_imaging_needs_imagemagick(self):
        import inspect

        from emupipeline.core.registry import autodiscover, get_all_steps
        from emupipeline.tools.manifest import get_tool

        autodiscover()
        users = set()
        for step_id, cls in get_all_steps().items():
            source = inspect.getsource(inspect.getmodule(cls))
            if "imaging" in source.replace('config.get("imaging")', "") or "triage." in source:
                users.add(step_id)
        assert users == set(get_tool("imagemagick").needed_by)

    def test_upscayl_is_needed_by_upscale(self):
        from emupipeline.tools.manifest import get_tool

        assert get_tool("upscayl").needed_by == ("upscale_images",)

    def test_organize_and_metadata_need_no_image_tool(self):
        from emupipeline.tools.manifest import TOOLS

        for tool in TOOLS:
            assert "organize_images" not in tool.needed_by, tool.id
            assert "generate_metadata" not in tool.needed_by, tool.id

    def test_missing_imagemagick_is_required_for_an_image_step(self, checker):
        with patch("emupipeline.tools.locate.locate", TestToolDetection()._fake_locate(set())):
            results = {r.name: r for r in checker.check_all(["image_presets"])}
        assert results["imagemagick"].required is True
        assert checker.has_critical_failures() is True
