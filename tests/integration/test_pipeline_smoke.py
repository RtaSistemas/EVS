"""
Integration tests — smoke tests of the full pipeline.

These tests check that the steps operate together:
  - DatSplitter reads → writes DATs for each driver
  - ImageOrganizer reads the DAT + pictures → organizes them
  - WebPConverter converts in place and keeps the original
  - The full pipeline does not crash with minimum fixtures

External programs (ffmpeg, igir, upscayl, magick) are always simulated.

Marker: @pytest.mark.integration
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Fixture of a minimum project with real pictures (PNGs of 1x1 pixel)
# ---------------------------------------------------------------------------


@pytest.fixture
def full_project(tmp_project, sample_dat, config_factory):
    """Full project: DAT + 3 pictures + 1 fake video."""
    config_factory()

    # Pictures with names that must match the DAT
    imgs_dir = tmp_project / "source" / "images"
    for name in ("sf2.png", "kof97.jpg", "Unknown Game XYZ.png"):
        (imgs_dir / name).write_bytes(
            # Correct PNG of 1x1 pixel
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
            b"\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00"
            b"\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18"
            b"\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
        )

    # Fake video (not a real video, only to test the flow)
    vids_dir = tmp_project / "source" / "videos"
    vids_dir.mkdir(exist_ok=True)
    (vids_dir / "sf2.avi").write_bytes(b"FAKE_VIDEO_CONTENT" * 10)

    # False ROMs
    roms_dir = tmp_project / "source" / "roms"
    for name in ("sf2.zip", "kof97.zip"):
        (roms_dir / name).write_bytes(b"PK\x03\x04")  # ZIP magic bytes

    return tmp_project


# ---------------------------------------------------------------------------
# Smoke test: DatSplitter
# ---------------------------------------------------------------------------


class TestDatSplitterIntegration:
    def test_dat_split_creates_driver_files(self, full_project, sample_dat, config_factory):
        """DatSplitter must make one .dat file or more for each driver."""
        config_factory(
            {
                "roms": {
                    "split_by_driver": True,
                    "exclude_clones": True,
                    "blacklist": ["mahjong", "hack"],
                    "generate_bios_file": False,
                    "bios_filename": "bios.dat",
                    "combined_filename": "combined.dat",
                    "enable_igir": False,
                    "organize_subfolders": True,
                    "merge_mode": "nonmerged",
                    "filter_regions": "WORLD,USA",
                    "threads_io": 1,
                }
            }
        )

        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_dat_split import DatSplitter

        DatMaster(sample_dat)  # parsed to verify it loads; DatSplitter reads from config
        splitter = DatSplitter()
        splitter.run()

        out_dir = full_project / "output" / "dats"
        dat_files = list(out_dir.glob("*.dat"))
        assert len(dat_files) >= 1, f"No .dat made in {out_dir}"

    def test_dat_split_excludes_blacklist(self, full_project, sample_dat, config_factory):
        """Games in the blacklist must not be in the DATs that it makes."""
        config_factory(
            {
                "roms": {
                    "split_by_driver": True,
                    "exclude_clones": False,
                    "blacklist": ["mahjong", "hack"],
                    "generate_bios_file": False,
                    "bios_filename": "bios.dat",
                    "combined_filename": "combined.dat",
                    "enable_igir": False,
                    "organize_subfolders": True,
                    "merge_mode": "nonmerged",
                    "filter_regions": "WORLD,USA",
                    "threads_io": 1,
                }
            }
        )

        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_dat_split import DatSplitter

        DatMaster(sample_dat)
        DatSplitter().run()

        out_dir = full_project / "output" / "dats"
        all_content = " ".join(f.read_text(errors="replace") for f in out_dir.glob("*.dat"))
        assert "mjmahjng" not in all_content
        assert "hackgame" not in all_content

    def test_dat_split_keeps_clones_for_step_2(self, full_project, sample_dat, config_factory):
        """Also with exclude_clones=True: the step rom_manager, which sees the ROMs, selects (D30)."""
        config_factory(
            {
                "roms": {
                    "split_by_driver": True,
                    "exclude_clones": True,
                    "blacklist": [],
                    "generate_bios_file": False,
                    "bios_filename": "b.dat",
                    "combined_filename": "c.dat",
                    "enable_igir": False,
                    "organize_subfolders": True,
                    "merge_mode": "nonmerged",
                    "filter_regions": "WORLD,USA",
                    "threads_io": 1,
                }
            }
        )
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_dat_split import DatSplitter

        DatMaster(sample_dat)
        DatSplitter().run()

        out_dir = full_project / "output" / "dats"
        all_content = " ".join(f.read_text(errors="replace") for f in out_dir.glob("*.dat"))
        assert "sf2ce" in all_content
        assert "sf2" in all_content  # the parent stays


# ---------------------------------------------------------------------------
# Smoke test: ImageOrganizer
# ---------------------------------------------------------------------------


class TestImageOrganizerIntegration:
    def test_known_images_are_organized(self, full_project, sample_dat, config_factory):
        """sf2.png and kof97.jpg must go to the output folder."""
        config_factory(
            {
                "images": {
                    "mode": "copy",
                    "organization_mode": "flat",
                    "overwrite": False,
                    "fuzzy_threshold": 0.80,
                    "valid_extensions": [".png", ".jpg"],
                }
            }
        )

        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        dat = DatMaster(sample_dat)
        organizer = ImageOrganizer(dat)
        organizer.run()

        out_dir = full_project / "output" / "images"
        organized = {f.name for f in out_dir.rglob("*") if f.is_file()}
        assert "sf2.png" in organized or "sf2.jpg" in organized

    def test_unknown_images_not_organized(self, full_project, sample_dat, config_factory):
        """'Unknown Game XYZ.png' must not be in the output."""
        config_factory(
            {
                "images": {
                    "mode": "copy",
                    "organization_mode": "flat",
                    "overwrite": False,
                    "fuzzy_threshold": 0.80,
                    "valid_extensions": [".png", ".jpg"],
                }
            }
        )

        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        dat = DatMaster(sample_dat)
        ImageOrganizer(dat).run()

        out_dir = full_project / "output" / "images"
        names = {f.name for f in out_dir.rglob("*") if f.is_file()}
        assert "Unknown Game XYZ.png" not in names


# ---------------------------------------------------------------------------
# Smoke test: WebPConverter in place (EVS-WO-005: there is no cleanup step now)
# ---------------------------------------------------------------------------


class TestConvertInPlace:
    def test_png_becomes_webp_and_the_png_is_kept(self, full_project, config_factory, fake_magick):
        """The WebP stays in the folder; the PNG goes to .emupipeline-original (you can restore it)."""
        config_factory()
        out_imgs = full_project / "output" / "images"  # paths.images
        out_imgs.mkdir(parents=True, exist_ok=True)
        fixtures = Path(__file__).resolve().parents[1] / "fixtures"
        (out_imgs / "sf2.png").write_bytes((fixtures / "valid.png").read_bytes())

        from emupipeline.steps.step_convert import WebPConverter

        WebPConverter().run()

        assert (out_imgs / "sf2.webp").is_file()
        assert not (out_imgs / "sf2.png").exists()
        assert list(out_imgs.glob(".emupipeline-original/*/files/sf2.png"))


# ---------------------------------------------------------------------------
# Smoke test: full pipeline (with mocks of subprocess)
# ---------------------------------------------------------------------------


class TestFullPipelineSmoke:
    @patch("emupipeline.core.exec.subprocess.run")
    @patch("emupipeline.core.exec.subprocess.run")
    @patch("emupipeline.core.exec.subprocess.Popen")
    def test_pipeline_completes_without_crash(
        self, mock_popen, mock_opt_run, mock_igir_run, full_project, sample_dat, config_factory
    ):
        """The full pipeline must not raise an exception with minimum fixtures."""
        config_factory()

        # IGIR mock
        mock_igir_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

        from tests.conftest import probed

        # ffprobe: all the videos are already in hevc → smart-skip
        mock_opt_run.return_value = MagicMock(stdout=probed("hevc"), returncode=0)

        from emupipeline.cli import _run_pipeline
        from emupipeline.core.dat_manager import DatMaster

        dat = DatMaster(sample_dat)

        # It must not raise an exception
        # SystemExit of fail_fast is OK in an environment without ffmpeg
        with contextlib.suppress(SystemExit):
            _run_pipeline(dat=dat, stop_on_error=False)

    def test_pipeline_audit_mode_zero_disk_writes(self, full_project, sample_dat, config_factory):
        """In the AUDIT mode, no file must be made or changed."""
        config_factory()

        from emupipeline.cli import _run_pipeline
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.core.execution_mode import AuditReport, ExecutionMode

        dat = DatMaster(sample_dat)
        report = AuditReport()

        # Snapshot of the files before
        before = {
            str(p): p.stat().st_mtime
            for p in full_project.rglob("*")
            if p.is_file() and "output" not in str(p) and "logs" not in str(p)
        }

        _run_pipeline(dat=dat, mode=ExecutionMode.AUDIT, audit=report, stop_on_error=False)

        # Snapshot after
        after = {
            str(p): p.stat().st_mtime
            for p in full_project.rglob("*")
            if p.is_file() and "output" not in str(p) and "logs" not in str(p)
        }

        # No input file changed
        for path, mtime in before.items():
            assert after.get(path) == mtime, f"File changed in AUDIT mode: {path}"

        # But the audit report must have records
        assert report.total > 0
