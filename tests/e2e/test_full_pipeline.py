"""
End-to-end (E2E) tests — use the full pipeline with synthetic data.

No external tools are necessary (ffmpeg, igir, upscayl). They validate the contract of each step:
inputs, outputs, side effects. They cover three execution modes: NORMAL, DRY_RUN, AUDIT.

Structure of the synthetic project
──────────────────────────────────
source/
  roms/       → ZIPs of ROMs (cps1, neogeo)
  images/     → PNGs with the names of games of the DAT
  videos/     → stub videos (bytes)
output/
  roms/       → destination of igir (not used here — it needs igir)
  images/     → destination of the organized pictures
  upscaled/   → destination of the upscale (not used here)
reports/      → validation_report.txt
dats/         → DATs divided by driver
ports/        → generated .sh/.desktop scripts
test.dat      → synthetic master DAT (FBNeo/ClrMamePro format)
config.yaml   → configuration that points to the synthetic folders
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode

# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

_DAT_XML = """\
<?xml version="1.0"?>
<datafile>
  <header>
    <name>FBNeo Test DAT</name>
    <version>20250101</version>
  </header>
  <game name="sf2" sourcefile="cps1.cpp">
    <description>Street Fighter II</description>
    <rom name="sf2.zip" size="1024" crc="aabbccdd"/>
  </game>
  <game name="mslug" sourcefile="neogeo.cpp">
    <description>Metal Slug</description>
    <rom name="mslug.zip" size="2048" crc="11223344"/>
  </game>
  <game name="sf2ce" sourcefile="cps1.cpp" cloneof="sf2">
    <description>Street Fighter II Champion Edition</description>
    <rom name="sf2ce.zip" size="512" crc="55667788"/>
  </game>
  <game name="neobios" sourcefile="neogeo.cpp" isbios="yes">
    <description>Neo-Geo BIOS</description>
    <rom name="neogeo.zip" size="128" crc="99aabbcc"/>
  </game>
</datafile>
"""


@pytest.fixture
def e2e_env(tmp_path, monkeypatch):
    """
    Make the folder structure, synthetic files, and config.yaml.
    Return a dict with the paths and the path of the config.
    """
    dirs: dict[str, Path] = {
        "input_roms": tmp_path / "source" / "roms",
        "output_roms": tmp_path / "output" / "roms",
        "input_imgs": tmp_path / "source" / "images",
        "output_imgs": tmp_path / "output" / "images",
        "upscale_input": tmp_path / "source" / "upscale",
        "upscale_output": tmp_path / "output" / "upscaled",
        "videos_dir": tmp_path / "source" / "videos",
        "output_reports": tmp_path / "reports",
        "output_dats": tmp_path / "dats",
        "ports_dir": tmp_path / "ports",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    # Master DAT
    dat_path = tmp_path / "test.dat"
    dat_path.write_text(_DAT_XML, encoding="utf-8")

    # ROMs: zips for sf2 and mslug (sf2ce left out as a clone)
    for name in ("sf2", "mslug"):
        zp = dirs["input_roms"] / f"{name}.zip"
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr(f"{name}.bin", b"ROM" * 64)

    # Pictures: PNGs with the names of the games (real PNGs, from the folder of fixtures)
    png = (Path(__file__).resolve().parents[1] / "fixtures" / "valid.png").read_bytes()
    for name in ("sf2", "mslug", "unknown_game"):
        (dirs["input_imgs"] / f"{name}.png").write_bytes(png)

    # Stub videos
    (dirs["videos_dir"] / "sf2_gameplay.mp4").write_bytes(b"\x00" * 256)

    # Ports: subfolder with an executable script (PortsAutomator goes through the subfolders)
    ports_src = tmp_path / "source" / "ports"
    ports_src.mkdir(parents=True, exist_ok=True)
    mygame_dir = ports_src / "mygame"
    mygame_dir.mkdir()
    (mygame_dir / "mygame.sh").write_text("#!/bin/bash\n./mygame\n", encoding="utf-8")

    config_yaml = f"""\
global:
  base_dir: {tmp_path}
  threads: 2
  logging_level: WARNING

paths:
  dat_file:        {dat_path}
  input_roms:      {dirs["input_roms"]}
  output_roms:     {dirs["output_roms"]}
  input_imgs:      {dirs["input_imgs"]}
  output_imgs:     {dirs["output_imgs"]}
  upscale_input:   {dirs["upscale_input"]}
  upscale_output:  {dirs["upscale_output"]}
  videos_dir:      {dirs["videos_dir"]}
  output_reports:  {dirs["output_reports"]}
  output_dats:     {dirs["output_dats"]}
  output_xml:      {tmp_path / "output" / "gamelist.xml"}
  output_logs:     {tmp_path / "logs"}

roms:
  blacklist:          []
  exclude_clones:     true
  split_by_driver:    true
  generate_bios_file: false
  combined_filename:  FBNeo_Optimized.dat
  bios_filename:      00_BIOS_Global.dat
  merge_mode:         nonmerged
  filter_regions:     WORLD,USA
  enable_igir:        false

images:
  mode:              copy
  organization_mode: subfolders
  overwrite:         false
  fuzzy_threshold:   0.80

upscale:
  model:         realesrgan-x4plus
  scale:         2
  output_format: webp
  post_process:  false

videos:
  codec:          libx265
  crf:            28
  preset:         fast
  smart_skip:     true
  delete_original: false
  extensions:     [".mp4", ".avi"]

ports:
  source_dir:      {ports_src}
  output_dir:      {dirs["ports_dir"]}
  enable_gamemode: false
  enable_mangohud: false
  windows_runner:  wine

"""
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(config_yaml, encoding="utf-8")

    monkeypatch.setenv("EMUPIPELINE_CONFIG", str(cfg_path))
    import emupipeline.core.config as cfg_mod

    cfg_mod.set_config(cfg_mod.load_config(cfg_path))

    return {"dirs": dirs, "dat_path": dat_path, "cfg_path": cfg_path, "tmp": tmp_path}


# ---------------------------------------------------------------------------
# Step dat_split — DatSplitter
# ---------------------------------------------------------------------------


class TestDatSplitterE2E:
    def test_splits_dat_by_driver(self, e2e_env):
        """DatSplitter makes one .dat for each driver with games that are not clones."""
        from emupipeline.steps.step_dat_split import DatSplitter

        step = DatSplitter()
        step.run()

        dats_dir = e2e_env["dirs"]["output_dats"]
        created = list(dats_dir.glob("*.dat"))
        assert len(created) >= 2, "Must make DATs for cps1 and neogeo"

        names = {d.stem for d in created}
        assert "cps1" in names
        assert "neogeo" in names

    def test_keeps_clones_for_step_2(self, e2e_env):
        """sf2ce (clone of sf2) stays: the step rom_manager, which sees the ROMs, selects (D30)."""
        from emupipeline.steps.step_dat_split import DatSplitter

        DatSplitter().run()

        dats_dir = e2e_env["dirs"]["output_dats"]
        assert "sf2ce" in "".join(f.read_text(encoding="utf-8") for f in dats_dir.glob("*.dat"))

    def test_keeps_bios(self, e2e_env):
        """neobios (isbios=yes) stays in the DAT of the driver when generate_bios_file=false."""
        from emupipeline.steps.step_dat_split import DatSplitter

        DatSplitter().run()

        dats_dir = e2e_env["dirs"]["output_dats"]
        assert "neobios" in "".join(f.read_text(encoding="utf-8") for f in dats_dir.glob("*.dat"))

    def test_dry_run_writes_nothing(self, e2e_env):
        """DRY_RUN makes no file in dats/."""
        from emupipeline.steps.step_dat_split import DatSplitter

        step = DatSplitter(mode=ExecutionMode.DRY_RUN)
        step.run()

        dats_dir = e2e_env["dirs"]["output_dats"]
        assert list(dats_dir.glob("*.dat")) == []

    def test_audit_records_operations_without_writing(self, e2e_env):
        """AUDIT records the new DATs but writes nothing to the disk."""
        from emupipeline.steps.step_dat_split import DatSplitter

        report = AuditReport()
        step = DatSplitter(mode=ExecutionMode.AUDIT, audit=report)
        step.run()

        dats_dir = e2e_env["dirs"]["output_dats"]
        assert list(dats_dir.glob("*.dat")) == [], "AUDIT must make no files"
        assert report.total >= 2, "Must record 2 or more operations (cps1, neogeo)"
        assert all(e.action == "create_dat" for e in report.entries())

    def test_stats_count_dats(self, e2e_env):
        """The stats must count the DATs that were made."""
        from emupipeline.steps.step_dat_split import DatSplitter

        step = DatSplitter()
        step.run()
        assert step.get_stats().get("dats_created", 0) >= 2


# ---------------------------------------------------------------------------
# Step validate_roms — RomValidator
# ---------------------------------------------------------------------------


class TestRomValidatorE2E:
    def test_names_alone_do_not_count(self, e2e_env):
        """The zips have the correct names and different contents: before, they counted as found."""
        from emupipeline.steps.step_validate import RomValidator

        step = RomValidator(mode=ExecutionMode.NORMAL)
        step.run()
        stats = step.get_stats()
        assert stats["rom_incomplete"] >= 2 and "rom_ok" not in stats
        report = e2e_env["dirs"]["output_reports"] / "validation_report.txt"
        assert "mslug\tMetal Slug\t\tincomplete" in report.read_text("utf-8")

    def test_dry_run_does_not_write_report(self, e2e_env):
        """DRY_RUN does not make validation_report.txt."""
        from emupipeline.steps.step_validate import RomValidator

        RomValidator(mode=ExecutionMode.DRY_RUN).run()
        assert not (e2e_env["dirs"]["output_reports"] / "validation_report.txt").exists()


# ---------------------------------------------------------------------------
# Step generate_metadata — MetadataGenerator (gamelist.xml)
# ---------------------------------------------------------------------------


class TestMetadataWriterE2E:
    def test_generates_gamelist_xml(self, e2e_env):
        """MetadataGenerator makes gamelist.xml for EmulationStation."""
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_metadata import MetadataGenerator

        dat = DatMaster(str(e2e_env["dat_path"]))

        # Fill output_roms, thus MetadataGenerator finds ROMs
        out_roms = e2e_env["dirs"]["output_roms"]
        for name in ("sf2", "mslug"):
            zp = out_roms / f"{name}.zip"
            with zipfile.ZipFile(zp, "w") as z:
                z.writestr(f"{name}.bin", b"ROM" * 64)

        step = MetadataGenerator()
        step.run(dat=dat)

        # output_xml = {tmp_path}/output/gamelist.xml
        gamelist = e2e_env["tmp"] / "output" / "gamelist.xml"
        assert gamelist.exists()

        tree = ET.parse(gamelist)  # noqa: S314 — local XML; expat does not resolve external entities (Python >= 3.7.1)
        games = tree.findall(".//game")
        assert len(games) >= 1

    def test_dry_run_skips_write(self, e2e_env):
        """DRY_RUN does not make gamelist.xml."""
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_metadata import MetadataGenerator

        dat = DatMaster(str(e2e_env["dat_path"]))
        MetadataGenerator(mode=ExecutionMode.DRY_RUN).run(dat=dat)

        gamelist = e2e_env["tmp"] / "output" / "gamelist.xml"
        assert not gamelist.exists()


# ---------------------------------------------------------------------------
# Step organize_images — ImageOrganizer (copy + close match)
# ---------------------------------------------------------------------------


class TestOrganizeImagesE2E:
    def test_copies_matching_images(self, e2e_env):
        """ImageOrganizer copies pictures with a name that agrees with the DAT."""
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        dat = DatMaster(str(e2e_env["dat_path"]))
        step = ImageOrganizer()
        step.run(dat=dat)

        out_imgs = e2e_env["dirs"]["output_imgs"]
        # The pictures are in subfolders (organization_mode=subfolders)
        copied = list(out_imgs.rglob("*.*"))
        names = {f.stem for f in copied}
        assert "sf2" in names or any("sf2" in n for n in names)

    def test_dry_run_copies_nothing(self, e2e_env):
        """DRY_RUN does not copy or link a file."""
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        dat = DatMaster(str(e2e_env["dat_path"]))
        ImageOrganizer(mode=ExecutionMode.DRY_RUN).run(dat=dat)

        out_imgs = e2e_env["dirs"]["output_imgs"]
        assert list(out_imgs.rglob("*.*")) == []

    def test_audit_records_without_writing(self, e2e_env):
        """AUDIT records copies and writes nothing to the disk."""
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        dat = DatMaster(str(e2e_env["dat_path"]))
        report = AuditReport()
        ImageOrganizer(mode=ExecutionMode.AUDIT, audit=report).run(dat=dat)

        out_imgs = e2e_env["dirs"]["output_imgs"]
        # No file AND no folder must be made
        assert list(out_imgs.rglob("*")) == [], "AUDIT must make no files and no folders"
        assert report.total >= 1


# ---------------------------------------------------------------------------
# Step convert_webp — WebPConverter (PNG → WebP)
# ---------------------------------------------------------------------------


class TestWebPConverterE2E:
    def test_converts_png_to_webp(self, e2e_env, fake_magick):
        """WebPConverter converts PNGs to WebP (simulated ImageMagick; the real one: integration)."""
        from emupipeline.steps.step_convert import WebPConverter

        out_imgs = e2e_env["dirs"]["output_imgs"]
        png = (Path(__file__).resolve().parents[1] / "fixtures" / "valid.png").read_bytes()
        for name in ("sf2", "mslug"):
            (out_imgs / f"{name}.png").write_bytes(png)

        WebPConverter().run()

        assert sorted(p.name for p in out_imgs.glob("*.webp")) == ["mslug.webp", "sf2.webp"]

    def test_dry_run_converts_nothing(self, e2e_env):
        """DRY_RUN makes no WebP."""
        from emupipeline.core.processor import ExecutorType
        from emupipeline.steps.step_convert import WebPConverter

        out_imgs = e2e_env["dirs"]["output_imgs"]
        (out_imgs / "sf2.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100)

        with patch.object(WebPConverter, "_executor_type", ExecutorType.THREAD):
            WebPConverter(mode=ExecutionMode.DRY_RUN).run()
        assert list(out_imgs.glob("*.webp")) == []


# ---------------------------------------------------------------------------
# Step ports_launchers — PortsAutomator (launchers .sh)
# ---------------------------------------------------------------------------


class TestPortsCreatorE2E:
    def test_creates_linux_launchers(self, e2e_env):
        """PortsAutomator makes a .sh script for each game in source_dir."""
        from emupipeline.steps.step_ports import PortsAutomator

        PortsAutomator().run()

        ports_dir = e2e_env["dirs"]["ports_dir"]
        scripts = list(ports_dir.rglob("*.sh"))
        assert len(scripts) >= 1

    def test_dry_run_creates_nothing(self, e2e_env):
        """DRY_RUN makes no script."""
        from emupipeline.steps.step_ports import PortsAutomator

        PortsAutomator(mode=ExecutionMode.DRY_RUN).run()
        ports_dir = e2e_env["dirs"]["ports_dir"]
        assert list(ports_dir.rglob("*")) == []


# ---------------------------------------------------------------------------
# Full pipeline — DRY_RUN end-to-end
# ---------------------------------------------------------------------------


class TestFullPipelineDryRun:
    """Run each step in sequence in the DRY_RUN mode, and check that no file is written to the
    output folders (but for the DAT, which must exist for the next steps — validated separately
    above)."""

    STEPS_NEED_DAT = {"compare_folders", "organize_images", "write_metadata"}

    def test_no_output_files_created(self, e2e_env):
        """No step in DRY_RUN must make output files."""
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.core.processor import ExecutorType
        from emupipeline.core.registry import autodiscover, get_pipeline_steps

        autodiscover()
        dat = DatMaster(str(e2e_env["dat_path"]))

        output_dirs = [
            e2e_env["dirs"]["output_imgs"],
            e2e_env["dirs"]["output_dats"],
            e2e_env["dirs"]["output_reports"],
            e2e_env["dirs"]["ports_dir"],
        ]

        def files_in(dirs: list[Path]) -> set[Path]:
            result = set()
            for d in dirs:
                result.update(f for f in d.rglob("*") if f.is_file())
            return result

        before = files_in(output_dirs)

        from emupipeline.steps import step_convert

        with patch.object(step_convert.WebPConverter, "_executor_type", ExecutorType.THREAD):
            for cls in get_pipeline_steps():
                try:
                    if cls.meta.requires_dat:
                        step = cls(mode=ExecutionMode.DRY_RUN)  # type: ignore[call-arg]  # — steps accept mode by convention
                        step.run(dat=dat)
                    else:
                        step = cls(mode=ExecutionMode.DRY_RUN)  # type: ignore[call-arg]  # — steps accept mode by convention
                        step.run()
                except Exception:  # noqa: BLE001, S110 — the test collects any error of the threads
                    pass  # a step can refuse a direct instance (example: no program)

        after = files_in(output_dirs)
        new_files = after - before
        assert new_files == set(), f"DRY_RUN made unexpected files: {new_files}"


# ---------------------------------------------------------------------------
# Full pipeline — AUDIT end-to-end
# ---------------------------------------------------------------------------


class TestFullPipelineAudit:
    """Run the steps in the AUDIT mode and check the integrity of the report."""

    def test_audit_captures_all_operations(self, e2e_env):
        """Each step with an audit must make one entry or more in the AuditReport."""
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_dat_split import DatSplitter
        from emupipeline.steps.step_organize import ImageOrganizer

        dat = DatMaster(str(e2e_env["dat_path"]))
        report = AuditReport()

        DatSplitter(mode=ExecutionMode.AUDIT, audit=report).run()
        ImageOrganizer(mode=ExecutionMode.AUDIT, audit=report).run(dat=dat)

        assert report.total >= 3  # ≥2 DATs + ≥1 organized picture
        actions = {e.action for e in report.entries()}
        assert "create_dat" in actions

    def test_audit_no_disk_writes(self, e2e_env):
        """AUDIT must not make a file in the outputs."""
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_dat_split import DatSplitter
        from emupipeline.steps.step_organize import ImageOrganizer
        from emupipeline.steps.step_validate import RomValidator

        dat = DatMaster(str(e2e_env["dat_path"]))
        report = AuditReport()

        DatSplitter(mode=ExecutionMode.AUDIT, audit=report).run()
        ImageOrganizer(mode=ExecutionMode.AUDIT, audit=report).run(dat=dat)
        RomValidator(mode=ExecutionMode.AUDIT).run(dat=dat)

        for d in [
            e2e_env["dirs"]["output_dats"],
            e2e_env["dirs"]["output_imgs"],
            e2e_env["dirs"]["output_reports"],
        ]:
            items = list(d.rglob("*"))
            assert items == [], f"AUDIT made an unexpected item in {d}: {items}"

    def test_audit_report_entries_schema(self, e2e_env):
        """Each entry of the AuditReport has step, action, and source."""
        from emupipeline.steps.step_dat_split import DatSplitter

        report = AuditReport()
        DatSplitter(mode=ExecutionMode.AUDIT, audit=report).run()

        for entry in report.entries():
            assert entry.step, "step cannot be empty"
            assert entry.action, "action cannot be empty"
            assert entry.source, "source cannot be empty"


# ---------------------------------------------------------------------------
# EnvironmentChecker E2E
# ---------------------------------------------------------------------------


class TestEnvironmentCheckerE2E:
    def test_check_all_returns_results(self, e2e_env):
        """check_all() returns a list of DepStatus with the essential tools or more."""
        from emupipeline.core.config import get_config

        cfg = get_config()
        from emupipeline.core.env_checker import EnvironmentChecker

        checker = EnvironmentChecker(cfg.schema)
        results = checker.check_all()

        names = {r.name for r in results}
        # ffprobe is a part of the tool "ffmpeg" in the manifest
        assert {"ffmpeg", "igir", "chdman", "7zip"} <= names

    def test_configured_binary_path_is_found(self, e2e_env, tmp_path, monkeypatch):
        """A program path in the config (tools.upscayl.path) is found first."""
        from emupipeline.core.config import get_config

        cfg = get_config()
        from emupipeline.core.env_checker import EnvironmentChecker

        binary = tmp_path / "upscayl-bin"
        binary.write_text("#!/bin/sh\n", encoding="utf-8")
        binary.chmod(0o755)
        from emupipeline.core.config_schema import ToolOverride

        monkeypatch.setitem(cfg.schema.tools, "upscayl", ToolOverride(path=str(binary)))
        results = {r.name: r for r in EnvironmentChecker(cfg.schema).check_all(["upscale_images"])}
        upscayl = results["upscayl"]
        assert upscayl.found is True
        assert upscayl.origin == "config"

    def test_missing_binary_is_reported(self, e2e_env, monkeypatch):
        """A missing program is shown as not found, with the installation instruction."""
        from emupipeline.core.config import get_config

        cfg = get_config()
        from emupipeline.core.env_checker import EnvironmentChecker

        monkeypatch.setattr("shutil.which", lambda name: None)
        results = {r.name: r for r in EnvironmentChecker(cfg.schema).check_all(["compress_roms"])}
        assert results["chdman"].found is False
        assert "emupipeline tools install chdman" in results["chdman"].hint

    def test_report_is_readable_string(self, e2e_env):
        """report() returns a readable string without exceptions."""
        from emupipeline.core.config import get_config

        cfg = get_config()
        from emupipeline.core.env_checker import EnvironmentChecker

        checker = EnvironmentChecker(cfg.schema)
        checker.check_all()
        report = checker.report()
        assert isinstance(report, str)
        assert len(report) > 0


# ---------------------------------------------------------------------------
# AuditReport alone
# ---------------------------------------------------------------------------


class TestAuditReportE2E:
    def test_total_matches_records(self):
        report = AuditReport()
        report.record(step="s", action="a", source="/f1")
        report.record(step="s", action="b", source="/f2", dest="/f3", would_delete=True)
        assert report.total == 2

    def test_destructive_count(self):
        report = AuditReport()
        report.record(step="s", action="a", source="/f", would_delete=True)
        report.record(step="s", action="b", source="/g", would_delete=False)
        assert report.destructive_count == 1

    def test_entries_immutable(self):
        report = AuditReport()
        report.record(step="s", action="a", source="/f")
        entries = report.entries()
        entries.clear()
        assert report.total == 1  # the original does not change

    def test_thread_safe_concurrent_records(self):
        """AuditReport must be thread-safe."""
        import threading

        report = AuditReport()
        errors: list[Exception] = []

        def add_records() -> None:
            try:
                for i in range(100):
                    report.record(step="t", action="x", source=f"/f{i}")
            except Exception as exc:  # noqa: BLE001 — the test collects any error of the threads
                errors.append(exc)

        threads = [threading.Thread(target=add_records) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        assert report.total == 500
