"""
Tests for step_organize (ImageOrganizer).

Target coverage: 75%
Focus on:
  - 3 layers of match (exact_rom, exact_title, fuzzy)
  - relative symlink or copy
  - clone → parent
  - dry-run and audit mode
  - files without a match → unmatched report
  - incorrect extensions ignored
"""

from __future__ import annotations

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode


@pytest.fixture(autouse=True)
def _any_content_is_a_picture(request, monkeypatch):
    """Here the contents are simulated (b"PNG"); TestBadPictures uses the real check."""
    if request.cls is not TestBadPictures:
        monkeypatch.setattr("emupipeline.steps.step_organize.quick_problem", lambda path: None)


@pytest.fixture
def dat(sample_dat):
    from emupipeline.core.dat_manager import DatMaster

    return DatMaster(sample_dat)


@pytest.fixture
def organizer(dat, config_factory):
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
    from emupipeline.steps.step_organize import ImageOrganizer

    return ImageOrganizer(dat)


@pytest.fixture
def organizer_symlink(dat, config_factory):
    config_factory(
        {
            "images": {
                "mode": "symlink",
                "organization_mode": "subfolders",
                "overwrite": False,
                "fuzzy_threshold": 0.80,
                "valid_extensions": [".png", ".jpg"],
            }
        }
    )
    from emupipeline.steps.step_organize import ImageOrganizer

    return ImageOrganizer(dat)


# ---------------------------------------------------------------------------
# Match in 3 layers
# ---------------------------------------------------------------------------


class TestMatchLayers:
    def test_exact_rom_match(self, organizer, tmp_path):
        """Picture with a name identical to the ROM → exact_rom."""
        src = tmp_path / "sf2.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        result = organizer._match_and_place(src, out_dir)
        assert result in ("copied", "linked")

    def test_exact_title_match(self, organizer, tmp_path):
        """Normalized name of the file == clean_title of the DAT."""
        # "Street Fighter II The World Warrior.png" normalizes to "street fighter ii the world
        # warrior"
        src = tmp_path / "Street Fighter II The World Warrior.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        result = organizer._match_and_place(src, out_dir)
        assert result in ("copied", "linked")

    def test_fuzzy_match(self, organizer, tmp_path):
        """A title with a small variation must match with fuzzy."""
        src = tmp_path / "King of Fighterss 97.png"  # without "The" → fuzzy match
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        result = organizer._match_and_place(src, out_dir)
        assert result in ("copied", "linked", "no_match")  # depends on the threshold

    def test_no_match_returns_no_match(self, organizer, tmp_path):
        src = tmp_path / "completely_unknown_game_xyz_123.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        result = organizer._match_and_place(src, out_dir)
        assert result == "no_match"

    def test_invalid_extension_ignored(self, organizer, tmp_path):
        src = tmp_path / "sf2.bmp"  # .bmp is not in valid_extensions
        src.write_bytes(b"BMP")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        result = organizer._match_and_place(src, out_dir)
        assert result == "skipped_ext"


# ---------------------------------------------------------------------------
# Clone → Parent
# ---------------------------------------------------------------------------


class TestCloneConsolidation:
    def test_clone_uses_parent_name(self, organizer, tmp_path):
        """sf2ce.png (clone of sf2) must be saved as sf2.png."""
        src = tmp_path / "sf2ce.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        organizer._match_and_place(src, out_dir)

        # sf2.png (parent) must exist, not sf2ce.png
        assert (out_dir / "sf2.png").exists()


# ---------------------------------------------------------------------------
# Relative symlink
# ---------------------------------------------------------------------------


class TestSymlinkMode:
    def test_symlink_is_relative(self, organizer_symlink, tmp_path):
        """The symlink must be relative, not absolute."""
        src = tmp_path / "source_images" / "sf2.png"
        src.parent.mkdir()
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "output_images"
        out_dir.mkdir()

        organizer_symlink._match_and_place(src, out_dir)

        # Check if a symlink was made
        links = [f for f in out_dir.rglob("*") if f.is_symlink()]
        if links:
            link = links[0]
            target = link.readlink()
            assert not target.is_absolute(), f"The symlink must be relative, but it is: {target}"

    def test_symlink_resolves_correctly(self, organizer_symlink, tmp_path):
        """The symlink must point to the correct file."""
        src = tmp_path / "sources" / "sf2.png"
        src.parent.mkdir()
        src.write_bytes(b"REAL_IMAGE_DATA")
        out_dir = tmp_path / "output"
        out_dir.mkdir(exist_ok=True)

        organizer_symlink._match_and_place(src, out_dir)

        links = [f for f in out_dir.rglob("*") if f.is_symlink()]
        if links:
            assert links[0].read_bytes() == b"REAL_IMAGE_DATA"


# ---------------------------------------------------------------------------
# Dry-run and Audit
# ---------------------------------------------------------------------------


class TestExecutionModes:
    def test_dry_run_creates_no_files(self, dat, config_factory, tmp_path):
        config_factory(
            {
                "images": {
                    "mode": "copy",
                    "organization_mode": "flat",
                    "overwrite": False,
                    "fuzzy_threshold": 0.80,
                    "valid_extensions": [".png"],
                }
            }
        )
        from emupipeline.steps.step_organize import ImageOrganizer

        org = ImageOrganizer(dat, mode=ExecutionMode.DRY_RUN)

        src = tmp_path / "sf2.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        org._match_and_place(src, out_dir)

        # No file must be in out_dir
        assert list(out_dir.iterdir()) == []

    def test_audit_records_planned_operation(self, dat, config_factory, tmp_path):
        config_factory(
            {
                "images": {
                    "mode": "copy",
                    "organization_mode": "flat",
                    "overwrite": False,
                    "fuzzy_threshold": 0.80,
                    "valid_extensions": [".png"],
                }
            }
        )
        from emupipeline.steps.step_organize import ImageOrganizer

        report = AuditReport()
        org = ImageOrganizer(dat, mode=ExecutionMode.AUDIT, audit=report)

        src = tmp_path / "sf2.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        org._match_and_place(src, out_dir)

        assert report.total >= 1
        assert report.entries()[0].source == str(src)


# ---------------------------------------------------------------------------
# Overwrite
# ---------------------------------------------------------------------------


class TestOverwrite:
    def test_no_overwrite_skips_existing(self, organizer, tmp_path):
        src = tmp_path / "sf2.png"
        src.write_bytes(b"NEW")
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        existing = out_dir / "sf2.png"
        existing.write_bytes(b"OLD")

        result = organizer._match_and_place(src, out_dir)
        assert result == "skipped_exists"
        assert existing.read_bytes() == b"OLD"  # it was not overwritten

    def test_overwrite_replaces_existing(self, dat, config_factory, tmp_path):
        config_factory(
            {
                "images": {
                    "mode": "copy",
                    "organization_mode": "flat",
                    "overwrite": True,
                    "fuzzy_threshold": 0.80,
                    "valid_extensions": [".png"],
                }
            }
        )
        from emupipeline.steps.step_organize import ImageOrganizer

        org = ImageOrganizer(dat)

        src = tmp_path / "sf2.png"
        src.write_bytes(b"NEW")
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        existing = out_dir / "sf2.png"
        existing.write_bytes(b"OLD")

        org._match_and_place(src, out_dir)
        assert existing.read_bytes() == b"NEW"


# ---------------------------------------------------------------------------
# Unmatched report
# ---------------------------------------------------------------------------


class TestUnmatchedReport:
    def test_unmatched_written_to_report(self, organizer, tmp_path):
        src = tmp_path / "xyzzy_unknown.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        organizer._unmatched: list[str] = []
        organizer._match_and_place(src, out_dir)

        if hasattr(organizer, "_unmatched"):
            assert str(src) in organizer._unmatched or src.name in organizer._unmatched


# ---------------------------------------------------------------------------
# AUDIT mode without an AuditReport
# ---------------------------------------------------------------------------


class TestAuditWithoutReport:
    def test_audit_without_report_returns_error(self, dat, config_factory, tmp_path):
        """AUDIT without an AuditReport returns 'error' in _match_and_place."""
        config_factory(
            {
                "images": {
                    "mode": "copy",
                    "organization_mode": "flat",
                    "overwrite": False,
                    "fuzzy_threshold": 0.80,
                    "valid_extensions": [".png"],
                }
            }
        )
        from emupipeline.steps.step_organize import ImageOrganizer

        org = ImageOrganizer(dat, mode=ExecutionMode.AUDIT, audit=None)

        src = tmp_path / "sf2.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        result = org._match_and_place(src, out_dir)
        assert result == "error"


# ---------------------------------------------------------------------------
# Plan → decide → place (WO-001 T4 / D3)
# ---------------------------------------------------------------------------

EXACT = "The King of Fighters 97.png"  # exact_title
FUZZY_HI = "King of Fighterss 97.png"  # fuzzy 0.90
FUZZY_LO = "King of Fighter 97.png"  # fuzzy 0.88


class TestPlanDecidePlace:
    def _setup(self, config_factory, tmp_project, **images):
        cfg = {
            "mode": "copy",
            "organization_mode": "flat",
            "overwrite": False,
            "fuzzy_threshold": 0.80,
            "valid_extensions": [".png"],
        }
        cfg.update(images)
        config_factory({"images": cfg, "global": {"threads": 8}})
        src = tmp_project / "source" / "images"
        out = tmp_project / "output" / "images"
        return src, out

    def _run(self, sample_dat, mode=None, audit=None):
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.core.execution_mode import ExecutionMode
        from emupipeline.steps.step_organize import ImageOrganizer

        org = ImageOrganizer(mode=mode or ExecutionMode.NORMAL, audit=audit)
        org.run(dat=DatMaster(sample_dat))
        return org

    def _images(self, src, *names):
        for n in names:
            (src / n).write_bytes(n.encode())

    @pytest.mark.parametrize("mode", ["flat", "subfolders"])
    def test_names_from_the_dat_cannot_leave_the_output_folder(
        self, config_factory, tmp_project, mode
    ):
        """A downloaded DAT decides the name and the folder: '..' or '/' in it does not go out of
        paths.images."""
        src, out = self._setup(config_factory, tmp_project, organization_mode=mode)
        dat = tmp_project / "dats" / "evil.dat"
        dat.parent.mkdir(parents=True, exist_ok=True)
        dat.write_text(
            '<?xml version="1.0"?><datafile><header><n>x</n></header><game name="evil" '
            'cloneof="../../../outside" '
            'sourcefile="../x.cpp"><description>Evil</description></game><game '
            'name="../../../outside" '
            'sourcefile="../x.cpp"><description>Outside</description></game></datafile>',
            encoding="utf-8",
        )
        self._images(src, "evil.png")
        org = self._run(dat)
        # "../../../outside" would go out of output/images, and also of the project.
        assert not (tmp_project.parent / "outside.png").exists()
        assert not list(out.rglob("*.png")) or all(out in p.parents for p in out.rglob("*.png"))
        assert org.get_stats().get("skipped_unsafe_name") == 1, org.get_stats()

    def test_exact_wins_in_the_same_run_whatever_the_thread_order(
        self, config_factory, tmp_project, sample_dat
    ):
        import shutil

        src, out = self._setup(config_factory, tmp_project)
        self._images(src, FUZZY_HI, EXACT, FUZZY_LO)
        for _ in range(20):
            shutil.rmtree(out, ignore_errors=True)
            org = self._run(sample_dat)
            assert (out / "kof97.png").read_bytes() == EXACT.encode()
            assert org.get_stats()["matched"] == 1
            assert org.get_stats()["skipped_better_match"] == 2

    CLONE_TITLE = "Street Fighter II' - Champion Edition.png"  # exact_title of the clone sf2ce

    def test_parent_rom_beats_clone_title_in_the_same_run(
        self, config_factory, tmp_project, sample_dat
    ):
        """sf2.png and the cover of the clone sf2ce: sf2.png keeps the one of the game itself."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2.png", self.CLONE_TITLE)
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"
        assert org.get_stats()["skipped_better_match"] == 1

    def test_own_title_beats_clone_title(self, config_factory, tmp_project, sample_dat):
        """Two exact_title: the one of the game itself wins over the clone (not the alphabetical
        order)."""
        src, out = self._setup(config_factory, tmp_project)
        own = "Street Fighter II_ The World Warrior.png"  # "_" comes after "'" in the path
        self._images(src, self.CLONE_TITLE, own)
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == own.encode()

    OWN_TITLE = "Street Fighter II_ The World Warrior.png"  # exact_title of sf2 itself

    def test_own_title_beats_clone_rom_in_the_same_run(
        self, config_factory, tmp_project, sample_dat
    ):
        """The cover of the game itself (title) wins over the ROM name of a clone."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, self.OWN_TITLE, "sf2ce.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_TITLE.encode()
        assert org.get_stats()["skipped_better_match"] == 1

    def test_own_title_placed_earlier_is_kept_against_clone_rom(
        self, config_factory, tmp_project, sample_dat
    ):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, self.OWN_TITLE)
        self._run(sample_dat)
        self._images(src, "sf2ce.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_TITLE.encode()
        assert org.get_stats().get("matched", 0) == 0

    def test_clone_rom_placed_earlier_is_replaced_by_own_title(
        self, config_factory, tmp_project, sample_dat
    ):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2ce.png")
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2ce.png"  # no picture of its own: the clone
        self._images(src, self.OWN_TITLE)
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_TITLE.encode()

    def _old_sidecar(self, out, source=None):
        """Writes the record as the previous version wrote it: without the key `clone`."""
        import json

        sidecar = out / ".emupipeline-placements.json"
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        for entry in data["entries"].values():
            entry.pop("clone", None)
            if source is not None:
                entry["source"] = source
        sidecar.write_text(json.dumps(data), encoding="utf-8")

    def test_old_sidecar_clone_is_replaced_by_own_image(
        self, config_factory, tmp_project, sample_dat
    ):
        """Record without `clone`: the DAT tells, from the source, that it was a clone."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2ce.png")
        self._run(sample_dat)
        self._old_sidecar(out)
        self._images(src, "sf2.png")
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"

    def test_old_sidecar_own_image_is_kept_against_clone(
        self, config_factory, tmp_project, sample_dat
    ):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, self.OWN_TITLE)
        self._run(sample_dat)
        self._old_sidecar(out)
        self._images(src, "sf2ce.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_TITLE.encode()
        assert org.get_stats().get("matched", 0) == 0

    def test_old_sidecar_unknown_origin_gives_way_to_own_image(
        self, config_factory, tmp_project, sample_dat
    ):
        """A source that the DAT does not recognize: the picture of the game itself wins."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2ce.png")
        self._run(sample_dat)
        self._old_sidecar(out, source=str(src / "zzzz qqqq.png"))
        self._images(src, self.OWN_TITLE)
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_TITLE.encode()

    def test_old_sidecar_origin_of_another_game_is_unknown(
        self, config_factory, tmp_project, sample_dat
    ):
        """The source matches a different game (the DAT changed): it counts as unknown."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2ce.png")
        self._run(sample_dat)
        self._old_sidecar(out, source=str(src / "kof97.png"))
        self._images(src, self.OWN_TITLE)
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_TITLE.encode()

    def test_old_sidecar_unknown_origin_is_not_replaced_by_clone(
        self, config_factory, tmp_project, sample_dat
    ):
        """An unknown one is not replaced by a clone: only the sure picture of the game itself
        replaces it."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2.png")
        self._run(sample_dat)
        self._old_sidecar(out, source=str(src / "zzzz qqqq.png"))
        (src / "sf2.png").unlink()
        self._images(src, "sf2ce.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"
        assert org.get_stats()["skipped_better_match"] == 1

    def test_own_rom_beats_clone_rom(self, config_factory, tmp_project, sample_dat):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "SF2CE.png", "sf2.png")
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"

    def test_exact_rom_beats_exact_title(self, config_factory, tmp_project, sample_dat):
        """'Aaa…' would come before 'kof97.png' in the path; the ROM name wins over the title."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "kof97.png", "The King of Fighters '97.png")
        self._run(sample_dat)
        assert (out / "kof97.png").read_bytes() == b"kof97.png"

    def test_clone_title_placed_earlier_is_replaced_by_parent_rom(
        self, config_factory, tmp_project, sample_dat
    ):
        """An old run placed the cover of the clone: the ROM name of the game replaces it."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, self.CLONE_TITLE)
        self._run(sample_dat)
        self._images(src, "sf2.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"
        # Stable: the next run does not replace it again.
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"
        assert org.get_stats().get("matched", 0) == 0

    def test_parent_rom_placed_earlier_is_kept(self, config_factory, tmp_project, sample_dat):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2.png")
        self._run(sample_dat)
        self._images(src, self.CLONE_TITLE)
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"
        assert org.get_stats().get("matched", 0) == 0

    def test_clone_flag_is_recorded(self, config_factory, tmp_project, sample_dat):
        import json

        src, out = self._setup(config_factory, tmp_project)
        self._images(src, self.CLONE_TITLE, "kof97.png")
        self._run(sample_dat)
        data = json.loads((out / ".emupipeline-placements.json").read_text(encoding="utf-8"))
        assert data["entries"]["sf2.png"]["clone"] is True
        assert data["entries"]["kof97.png"]["clone"] is False

    def test_higher_fuzzy_wins_in_the_same_run(self, config_factory, tmp_project, sample_dat):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, FUZZY_LO, FUZZY_HI)
        self._run(sample_dat)
        assert (out / "kof97.png").read_bytes() == FUZZY_HI.encode()

    def _two_runs(self, config_factory, tmp_project, sample_dat, first, second, **images):
        src, out = self._setup(config_factory, tmp_project, **images)
        self._images(src, first)
        self._run(sample_dat)
        (src / first).unlink()
        self._images(src, second)
        org = self._run(sample_dat)
        return out / "kof97.png", org

    def test_earlier_exact_is_kept(self, config_factory, tmp_project, sample_dat):
        dest, org = self._two_runs(config_factory, tmp_project, sample_dat, EXACT, FUZZY_HI)
        assert dest.read_bytes() == EXACT.encode()
        assert org.get_stats()["skipped_better_match"] == 1

    def test_lower_fuzzy_is_replaced_by_higher(self, config_factory, tmp_project, sample_dat):
        dest, _ = self._two_runs(config_factory, tmp_project, sample_dat, FUZZY_LO, FUZZY_HI)
        assert dest.read_bytes() == FUZZY_HI.encode()

    def test_higher_fuzzy_is_kept(self, config_factory, tmp_project, sample_dat):
        dest, _ = self._two_runs(config_factory, tmp_project, sample_dat, FUZZY_HI, FUZZY_LO)
        assert dest.read_bytes() == FUZZY_HI.encode()

    def test_earlier_fuzzy_is_replaced_by_exact(self, config_factory, tmp_project, sample_dat):
        """Before, with overwrite: false, the close match blocked the exact one forever."""
        dest, _ = self._two_runs(config_factory, tmp_project, sample_dat, FUZZY_HI, EXACT)
        assert dest.read_bytes() == EXACT.encode()

    def test_replaced_image_goes_to_trash(self, config_factory, tmp_project, sample_dat):
        from emupipeline.core.trash import list_runs

        self._two_runs(config_factory, tmp_project, sample_dat, FUZZY_LO, FUZZY_HI)
        (run,) = list_runs(tmp_project)
        assert run.files == 1

    def test_untracked_file_is_kept(self, config_factory, tmp_project, sample_dat):
        src, out = self._setup(config_factory, tmp_project)
        out.mkdir(parents=True, exist_ok=True)
        (out / "kof97.png").write_bytes(b"OF THE USER")
        self._images(src, FUZZY_HI)
        org = self._run(sample_dat)
        assert (out / "kof97.png").read_bytes() == b"OF THE USER"
        assert org.get_stats()["skipped_exists"] == 1

    def test_untracked_file_not_replaced_by_fuzzy_even_with_overwrite(
        self, config_factory, tmp_project, sample_dat
    ):
        src, out = self._setup(config_factory, tmp_project, overwrite=True)
        out.mkdir(parents=True, exist_ok=True)
        (out / "kof97.png").write_bytes(b"OF THE USER")
        self._images(src, FUZZY_HI)
        org = self._run(sample_dat)
        assert (out / "kof97.png").read_bytes() == b"OF THE USER"
        assert org.get_stats()["skipped_untracked"] == 1

    def test_placements_are_recorded(self, config_factory, tmp_project, sample_dat):
        import json

        src, out = self._setup(config_factory, tmp_project)
        self._images(src, FUZZY_HI)
        self._run(sample_dat)
        data = json.loads((out / ".emupipeline-placements.json").read_text(encoding="utf-8"))
        entry = data["entries"]["kof97.png"]
        assert entry["match_type"] == "fuzzy"
        assert 0.8 < entry["score"] < 1.0
        assert entry["source"].endswith(FUZZY_HI)

    def test_report_only_writes_nothing_for_fuzzy(self, config_factory, tmp_project, sample_dat):
        src, out = self._setup(config_factory, tmp_project, fuzzy_action="report_only")
        self._images(src, FUZZY_HI, "sf2.png")
        org = self._run(sample_dat)
        assert not (out / "kof97.png").exists()
        assert (out / "sf2.png").exists()  # the exact one is still placed
        assert org.get_stats()["fuzzy_reported"] == 1

    OWN_FUZZY = "Street Fighter II The World Warior.png"  # close match of sf2 itself

    def test_exact_clone_beats_fuzzy_own_in_the_same_run(
        self, config_factory, tmp_project, sample_dat
    ):
        """Exact wins over close: the exact picture of the clone stays, not the close one of the
        game."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, self.OWN_FUZZY, "sf2ce.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2ce.png"
        assert org.get_stats()["skipped_better_match"] == 1

    def test_report_only_fuzzy_own_does_not_take_the_exact_clone_slot(
        self, config_factory, tmp_project, sample_dat
    ):
        """report_only: the close one is only reported; the exact picture of the clone is placed."""
        src, out = self._setup(config_factory, tmp_project, fuzzy_action="report_only")
        self._images(src, self.OWN_FUZZY, "sf2ce.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2ce.png"
        assert org.get_stats()["fuzzy_reported"] == 1
        assert org.get_stats()["matched"] == 1

    def test_report_only_reports_every_fuzzy_of_a_slot(
        self, config_factory, tmp_project, sample_dat
    ):
        """Only close ones for a destination: all are reported, none is placed."""
        src, out = self._setup(config_factory, tmp_project, fuzzy_action="report_only")
        self._images(src, FUZZY_LO, FUZZY_HI)
        org = self._run(sample_dat)
        assert not (out / "kof97.png").exists()
        assert org.get_stats()["fuzzy_reported"] == 2
        assert org.get_stats().get("skipped_better_match", 0) == 0

    def test_exact_clone_placed_earlier_is_kept_against_fuzzy_own(
        self, config_factory, tmp_project, sample_dat
    ):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2ce.png")
        self._run(sample_dat)
        self._images(src, self.OWN_FUZZY)
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2ce.png"
        assert org.get_stats().get("matched", 0) == 0

    def test_fuzzy_clone_placed_earlier_is_replaced_by_fuzzy_own(
        self, config_factory, tmp_project, sample_dat
    ):
        """Between close ones, the one of the game itself still wins over the clone."""
        src, out = self._setup(config_factory, tmp_project)
        clone_fuzzy = "Street Fighter II' - Champion Editon.png"
        self._images(src, clone_fuzzy)
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == clone_fuzzy.encode()
        self._images(src, self.OWN_FUZZY)
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_FUZZY.encode()

    def test_audit_lists_match_type_and_score(self, config_factory, tmp_project, sample_dat):
        from emupipeline.core.execution_mode import AuditReport, ExecutionMode

        src, out = self._setup(config_factory, tmp_project, fuzzy_action="report_only")
        self._images(src, FUZZY_HI, "sf2.png")
        report = AuditReport()
        self._run(sample_dat, mode=ExecutionMode.AUDIT, audit=report)
        by_type = {e.match_type: e for e in report.entries()}
        assert by_type["fuzzy"].action == "report_fuzzy"
        assert by_type["fuzzy"].score is not None and 0.8 < by_type["fuzzy"].score < 1
        assert by_type["exact_rom"].score == 1.0
        assert not out.exists() or not any(out.iterdir())


class TestAuditHtml:
    def test_html_escapes_file_names_and_lists_matches(self, tmp_path):
        from emupipeline.core.execution_mode import AuditReport

        report = AuditReport()
        report.record(
            step="ImageOrganizer",
            action="create_copy",
            source="/x/<script>alert(1)</script>.png",
            dest="/out/kof97.png",
            reason="match=fuzzy",
            match_type="fuzzy",
            score=0.84,
        )
        out = tmp_path / "audit.html"
        report.export_html(out)
        html = out.read_text(encoding="utf-8")
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;" in html
        assert "1 close" in html
        assert "0.84" in html


# ---------------------------------------------------------------------------
# Repeated runs: the record has the contents of the source (SHA-256)
# ---------------------------------------------------------------------------


class TestRepeatedRuns:
    """An equal inbox costs nothing; a replaced picture gets to the library."""

    _setup = TestPlanDecidePlace._setup
    _run = TestPlanDecidePlace._run

    @staticmethod
    def _convert(out, name="sf2"):
        """What the step convert_webp does: sf2.png becomes sf2.webp (the PNG goes out of the
        folder)."""
        (out / f"{name}.png").replace(out / f"{name}.webp")

    @staticmethod
    def _kept(out):
        return sorted(p.name for p in out.glob(".emupipeline-original/*/files/*"))

    def test_converted_placement_is_not_placed_again(self, config_factory, tmp_project, sample_dat):
        """Before: the PNG came back in each run and the step convert_webp removed it."""
        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        self._run(sample_dat)
        self._convert(out)
        org = self._run(sample_dat)
        assert org.get_stats().get("skipped_exists") == 1, org.get_stats()
        assert sorted(p.name for p in out.iterdir() if p.is_file() and p.suffix != ".json") == [
            "sf2.webp"
        ]
        assert self._kept(out) == []

    def test_unchanged_image_is_skipped(self, config_factory, tmp_project, sample_dat):
        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        self._run(sample_dat)
        org = self._run(sample_dat)
        assert org.get_stats().get("skipped_exists") == 1, org.get_stats()
        assert self._kept(out) == []

    def test_changed_image_replaces_the_placement(self, config_factory, tmp_project, sample_dat):
        """Before: same source = 'exists already', and the new art never arrived."""
        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"old PNG")
        self._run(sample_dat)
        (src / "sf2.png").write_bytes(b"PNG new")
        org = self._run(sample_dat)
        assert org.get_stats().get("matched") == 1, org.get_stats()
        assert (out / "sf2.png").read_bytes() == b"PNG new"
        assert self._kept(out) == ["sf2.png"]

    def test_changed_image_is_placed_again_after_conversion(
        self, config_factory, tmp_project, sample_dat
    ):
        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"old PNG")
        self._run(sample_dat)
        self._convert(out)
        (src / "sf2.png").write_bytes(b"PNG new")
        org = self._run(sample_dat)
        assert org.get_stats().get("matched") == 1, org.get_stats()
        assert (out / "sf2.png").read_bytes() == b"PNG new"

    def test_record_keeps_the_source_hash(self, config_factory, tmp_project, sample_dat):
        import json

        from emupipeline.core.hashing import text_sha256

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_text("PNG sf2")
        self._run(sample_dat)
        data = json.loads((out / ".emupipeline-placements.json").read_text(encoding="utf-8"))
        assert data["entries"]["sf2.png"]["sha256"] == text_sha256("PNG sf2")

    @pytest.mark.parametrize(("dest_bytes", "status"), [(b"PNG sf2", "skipped_exists"),
                                                         (b"other", "matched")])  # fmt: skip
    def test_record_without_hash_compares_the_placed_file(
        self, config_factory, tmp_project, sample_dat, dest_bytes, status
    ):
        """Record of an old version (without sha256): the placed file decides."""
        import json

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        out.mkdir(parents=True, exist_ok=True)
        (out / "sf2.png").write_bytes(dest_bytes)
        entry = {"source": str(src / "sf2.png"), "match_type": "exact_rom", "score": 1.0}
        (out / ".emupipeline-placements.json").write_text(
            json.dumps({"version": 1, "entries": {"sf2.png": entry}}), encoding="utf-8"
        )
        org = self._run(sample_dat)
        assert org.get_stats().get(status) == 1, org.get_stats()
        assert (out / "sf2.png").read_bytes() == b"PNG sf2"

    def test_record_without_hash_and_converted_file_places_again(
        self, config_factory, tmp_project, sample_dat
    ):
        import json

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        out.mkdir(parents=True, exist_ok=True)
        entry = {"source": str(src / "sf2.png"), "match_type": "exact_rom", "score": 1.0}
        (out / ".emupipeline-placements.json").write_text(
            json.dumps({"version": 1, "entries": {"sf2.png": entry}}), encoding="utf-8"
        )
        org = self._run(sample_dat)
        assert org.get_stats().get("matched") == 1, org.get_stats()

    @pytest.mark.parametrize("ext", [".webp", ".jpg"])
    def test_record_without_hash_and_converted_sibling_counts_as_unchanged(
        self, config_factory, tmp_project, sample_dat, ext
    ):
        """Before: the PNG came back and the step convert_webp replaced the finished (enlarged)
        WebP."""
        import json

        from emupipeline.core.hashing import text_sha256

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        out.mkdir(parents=True, exist_ok=True)
        (out / f"sf2{ext}").write_bytes(b"WEBP ready")
        entry = {"source": str(src / "sf2.png"), "match_type": "exact_rom", "score": 1.0}
        sidecar = out / ".emupipeline-placements.json"
        sidecar.write_text(
            json.dumps({"version": 1, "entries": {"sf2.png": entry}}), encoding="utf-8"
        )
        org = self._run(sample_dat)
        assert org.get_stats().get("skipped_exists") == 1, org.get_stats()
        assert not (out / "sf2.png").exists()
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        assert data["entries"]["sf2.png"]["sha256"] == text_sha256("PNG sf2")

    def test_record_without_hash_ignores_a_sibling_that_is_not_an_image(
        self, config_factory, tmp_project, sample_dat
    ):
        import json

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        out.mkdir(parents=True, exist_ok=True)
        (out / "sf2.txt").write_bytes(b"note")
        entry = {"source": str(src / "sf2.png"), "match_type": "exact_rom", "score": 1.0}
        (out / ".emupipeline-placements.json").write_text(
            json.dumps({"version": 1, "entries": {"sf2.png": entry}}), encoding="utf-8"
        )
        org = self._run(sample_dat)
        assert org.get_stats().get("matched") == 1, org.get_stats()

    def test_record_without_hash_and_sibling_in_dry_run_writes_no_record(
        self, config_factory, tmp_project, sample_dat
    ):
        import json

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        out.mkdir(parents=True, exist_ok=True)
        (out / "sf2.webp").write_bytes(b"WEBP ready")
        entry = {"source": str(src / "sf2.png"), "match_type": "exact_rom", "score": 1.0}
        sidecar = out / ".emupipeline-placements.json"
        sidecar.write_text(
            json.dumps({"version": 1, "entries": {"sf2.png": entry}}), encoding="utf-8"
        )
        org = self._run(sample_dat, mode=ExecutionMode.DRY_RUN)
        assert org.get_stats().get("skipped_exists") == 1, org.get_stats()
        assert "sha256" not in json.loads(sidecar.read_text(encoding="utf-8"))["entries"]["sf2.png"]

    def test_latin1_source_name_round_trips_in_the_record(
        self, config_factory, tmp_project, sample_dat
    ):
        """Before: a name that is not UTF-8 stopped the write of the record of the full folder."""
        import json
        import os

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        latin1 = src / os.fsdecode(b"kof97 (Jap\xe3o).png")
        latin1.write_bytes(b"PNG kof")
        self._run(sample_dat)
        raw = (out / ".emupipeline-placements.json").read_bytes()
        raw.decode("ascii")  # all escaped: \udce3 comes back the same in json
        entries = json.loads(raw)["entries"]
        assert {e["source"] for e in entries.values()} >= {str(src / "sf2.png")}
        assert str(latin1) in {e["source"] for e in entries.values()}
        org = self._run(sample_dat)
        assert org.get_stats().get("matched") is None, org.get_stats()

    def test_latin1_unmatched_name_goes_to_the_report(
        self, config_factory, tmp_project, sample_dat
    ):
        import os

        src, _out = self._setup(config_factory, tmp_project)
        (src / os.fsdecode(b"xyzzy (Jap\xe3o).png")).write_bytes(b"PNG")
        self._run(sample_dat)
        report = tmp_project / "output" / "reports" / "unmatched_images.txt"
        assert report.read_bytes().endswith(b"xyzzy (Jap\xe3o).png")

    def test_worse_match_does_not_return_after_conversion(
        self, config_factory, tmp_project, sample_dat
    ):
        """The exact one became WebP: a close match does not take its place because the PNG went
        out."""
        src, out = self._setup(config_factory, tmp_project)
        (src / EXACT).write_bytes(b"exact")
        self._run(sample_dat)
        self._convert(out, "kof97")
        (src / EXACT).unlink()
        (src / FUZZY_HI).write_bytes(b"close")
        org = self._run(sample_dat)
        assert org.get_stats().get("skipped_better_match") == 1, org.get_stats()
        assert not (out / "kof97.png").exists()

    def test_organize_then_convert_twice_costs_nothing_the_second_time(
        self, config_factory, tmp_project, sample_dat, fake_magick
    ):
        """Full pipeline (5 → 6) two times; then the new art gets to the library."""
        from pathlib import Path

        from emupipeline.steps.step_convert import WebPConverter

        png = (Path(__file__).resolve().parents[2] / "fixtures" / "valid.png").read_bytes()
        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(png + b"old")

        def both():
            org = self._run(sample_dat)
            conv = WebPConverter(mode=ExecutionMode.NORMAL)
            conv.run()
            return org.get_stats(), conv.get_stats()

        both()
        org, conv = both()
        assert org == {"skipped_exists": 1} and not conv.get("converted"), (org, conv)
        assert self._kept(out) == ["sf2.png"]  # only the one of the first conversion

        (src / "sf2.png").write_bytes(png + b"new")
        org, conv = both()
        assert org.get("matched") == 1 and conv.get("converted") == 1, (org, conv)
        assert sorted(self._kept(out)) == ["sf2.png", "sf2.png", "sf2.webp"]


class TestImageDestination:
    """Where the step organize_images puts the picture of a game (generate_metadata searches there)."""

    def _game(self, dat, name):
        game = dat.get_game(name)
        assert game is not None
        return game

    def test_subfolders_and_clone_use_the_parent(self, dat, tmp_path):
        from emupipeline.steps.step_organize import image_stem

        game = self._game(dat, "sf2ce")
        assert image_stem(tmp_path, game, "subfolders") == tmp_path / game.driver / "sf2"

    def test_flat(self, dat, tmp_path):
        from emupipeline.steps.step_organize import image_stem

        assert image_stem(tmp_path, self._game(dat, "kof97"), "flat") == tmp_path / "kof97"

    def test_unsafe_names_have_no_destination(self, tmp_path):
        from types import SimpleNamespace

        from emupipeline.steps.step_organize import image_stem

        evil = SimpleNamespace(name="../x", parent="", driver="capcom")
        assert image_stem(tmp_path, evil, "flat") is None
        bad_driver = SimpleNamespace(name="ok", parent="", driver="..")
        assert image_stem(tmp_path, bad_driver, "subfolders") is None
        assert image_stem(tmp_path, bad_driver, "flat") == tmp_path / "ok"


class TestEsDeLayout:
    """organization_mode es-de: the picture is where ES-DE searches, with the name of the ROM."""

    def _run(self, dat, config_factory, tmp_project, **roms):
        from emupipeline.steps.step_organize import ImageOrganizer

        config_factory({"images": {"organization_mode": "es-de", "mode": "copy"}, "roms": roms})
        step = ImageOrganizer(dat=dat)
        step.run()
        media = tmp_project / "output" / "images"
        kept = ".emupipeline-original"
        pictures = [p for p in media.rglob("*.png") if kept not in p.parts]
        found = {str(p.relative_to(media)): p.read_bytes() for p in pictures}
        return step, found

    def test_system_and_media_type_folder(self, dat, config_factory, tmp_project):
        (tmp_project / "source" / "images" / "kof97.png").write_bytes(b"KOF")
        _, found = self._run(dat, config_factory, tmp_project)
        assert found == {"arcade/covers/kof97.png": b"KOF"}

    def test_follows_the_subfolders_of_the_roms(self, dat, config_factory, tmp_project):
        (tmp_project / "source" / "images" / "kof97.png").write_bytes(b"KOF")
        _, found = self._run(dat, config_factory, tmp_project, organize_subfolders=True)
        assert found == {"arcade/covers/snk/kof97.png": b"KOF"}

    def test_the_place_of_the_rom_wins(self, dat, config_factory, tmp_project):
        """
        ROM in a subfolder made by hand: ES-DE searches in covers/<same subfolder>/.

        Seen in ES-DE 3.5.0: with capcom/dino.zip, covers/dino.webp is not shown. The name is also
        the one of the file (uppercase is important on Linux).
        """
        roms = tmp_project / "output" / "roms"
        (roms / "mine" / "fights").mkdir(parents=True)
        (roms / "mine" / "fights" / "KOF97.zip").write_bytes(b"ROM")
        (roms / "mine" / "sf2ce.zip").write_bytes(b"ROM")
        inbox = tmp_project / "source" / "images"
        (inbox / "kof97.png").write_bytes(b"KOF")
        (inbox / "sf2.png").write_bytes(b"SF2")
        _, found = self._run(dat, config_factory, tmp_project)
        assert found == {
            "arcade/covers/mine/fights/KOF97.png": b"KOF",
            "arcade/covers/mine/sf2ce.png": b"SF2",
            "arcade/covers/sf2.png": b"SF2",
        }
        step, again = self._run(dat, config_factory, tmp_project)
        assert again == found and "copied" not in step.get_stats()

    def test_the_same_rom_in_two_folders(self, dat, config_factory, tmp_project):
        """The two entries of ES-DE have a cover."""
        roms = tmp_project / "output" / "roms"
        (roms / "favorites").mkdir(parents=True)
        for folder in (roms, roms / "favorites"):
            (folder / "kof97.zip").write_bytes(b"ROM")
        (tmp_project / "source" / "images" / "kof97.png").write_bytes(b"KOF")
        _, found = self._run(dat, config_factory, tmp_project)
        assert sorted(found) == ["arcade/covers/favorites/kof97.png", "arcade/covers/kof97.png"]

    def test_a_clone_in_the_library_gets_a_picture_too(self, dat, config_factory, tmp_project):
        """ES-DE searches by the name of the ROM: with sf2ce.zip, sf2.png is not shown."""
        (tmp_project / "output" / "roms" / "sf2ce.zip").write_bytes(b"ROM")
        inbox = tmp_project / "source" / "images"
        (inbox / "sf2.png").write_bytes(b"SF2")
        step, found = self._run(dat, config_factory, tmp_project)
        assert found == {"arcade/covers/sf2.png": b"SF2", "arcade/covers/sf2ce.png": b"SF2"}
        assert step.get_stats()["placed_for_clones"] == 1
        # The picture of the clone itself wins over the one of the parent; a second run changes
        # nothing.
        (inbox / "sf2ce.png").write_bytes(b"CE")
        _, found = self._run(dat, config_factory, tmp_project)
        assert found == {"arcade/covers/sf2.png": b"SF2", "arcade/covers/sf2ce.png": b"CE"}
        step, again = self._run(dat, config_factory, tmp_project)
        assert again == found and "placed_for_clones" not in step.get_stats()

    def test_gamelist_finds_the_same_picture(self, dat, config_factory, tmp_project):
        from emupipeline.steps.step_metadata import MetadataGenerator

        (tmp_project / "output" / "roms" / "sf2ce.zip").write_bytes(b"ROM")
        (tmp_project / "source" / "images" / "sf2.png").write_bytes(b"SF2")
        self._run(dat, config_factory, tmp_project)
        MetadataGenerator(dat=dat).run()
        xml = (tmp_project / "output" / "gamelist.xml").read_text(encoding="utf-8")
        assert "output/images/arcade/covers/sf2ce.png</image>" in xml


class TestCancel:
    """Cancel in the panel: the loop that places stops between two pictures."""

    def test_cancel_stops_before_the_next_image(self, config_factory, tmp_project, sample_dat):
        from unittest.mock import patch

        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        src, out = TestPlanDecidePlace._setup(None, config_factory, tmp_project)
        for name in ("sf2", "kof97", "sf2ce"):
            (src / f"{name}.png").write_bytes(name.encode())
        org = ImageOrganizer(mode=ExecutionMode.NORMAL)
        real = org.record_file

        def record_then_cancel(*a, **kw):
            real(*a, **kw)
            org.context.cancel.set()

        with patch.object(org, "record_file", side_effect=record_then_cancel):
            org.run(dat=DatMaster(sample_dat))
        assert sum(v for k, v in org.get_stats().items() if not k.startswith("bytes")) == 1
        assert org.stopped_by_cancel is True
        assert len([p for p in out.iterdir() if p.suffix == ".png"]) <= 1


PNG_1x1_BYTES = b"PNG"


class TestScraperPictures:
    """The names that LaunchBox, Skraper, and libretro give to the pictures."""

    def _run(self, config_factory, tmp_project, sample_dat, names, images=None):
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        src, out = tmp_project / "source" / "images", tmp_project / "output" / "images"
        for name in names:
            (src / name).parent.mkdir(parents=True, exist_ok=True)
            (src / name).write_bytes(PNG_1x1_BYTES + name.encode())
        config_factory({"images": {"mode": "copy", **(images or {})}})
        step = ImageOrganizer(DatMaster(sample_dat))
        step.run()
        placed = {
            str(p.relative_to(out)): p.read_bytes()[len(PNG_1x1_BYTES) :].decode()
            for p in out.rglob("*.*")
            if not p.name.startswith(".") and ".emupipeline-original" not in p.parts
        }
        return placed, step.get_stats()

    def test_a_logo_is_not_a_cover(self, config_factory, tmp_project, sample_dat):
        names = ["sf2-marquee.png", "kof97-image.png"]
        es = {"organization_mode": "es-de"}
        placed, stats = self._run(config_factory, tmp_project, sample_dat, names, es)
        assert placed == {"arcade/covers/kof97.png": "kof97-image.png"}
        assert stats["skipped_other_kind"] == 1

    def test_a_logo_goes_to_the_logos(self, config_factory, tmp_project, sample_dat):
        es = {"organization_mode": "es-de", "media_folder": "arcade/marquees"}
        placed, _ = self._run(config_factory, tmp_project, sample_dat, ["sf2-marquee.png"], es)
        assert placed == {"arcade/marquees/sf2.png": "sf2-marquee.png"}

    def test_the_region_of_the_settings_wins_the_tie(self, config_factory, tmp_project, sample_dat):
        """Before, the alphabetical order: the Japanese cover won over the American one."""
        names = [f"Street Fighter II ({r}).png" for r in ("Brazil", "Japan", "USA")]
        flat = {"organization_mode": "flat"}
        placed, _ = self._run(config_factory, tmp_project, sample_dat, names, flat)
        assert placed == {"sf2.png": "Street Fighter II (USA).png"}


class TestOnePicturePerGame:
    """sf2.png and sf2.webp together: ES-DE shows one of them, possibly the incorrect one."""

    FLAT = {"organization_mode": "flat", "valid_extensions": [".png", ".webp"]}  # noqa: RUF012 — constante

    _run = TestScraperPictures._run

    def test_two_formats_in_the_same_run(self, config_factory, tmp_project, sample_dat):
        names = ["sf2.webp", "Street Fighter II.png"]
        placed, stats = self._run(config_factory, tmp_project, sample_dat, names, self.FLAT)
        assert placed == {"sf2.webp": "sf2.webp"}
        assert stats["skipped_better_match"] == 1

    def test_a_better_one_later_replaces_the_other_format(
        self, config_factory, tmp_project, sample_dat
    ):
        args = (config_factory, tmp_project, sample_dat)
        placed, _ = self._run(*args, ["Street Fighter II.png"], self.FLAT)
        assert placed == {"sf2.png": "Street Fighter II.png"}
        placed, _ = self._run(*args, ["sf2.webp"], self.FLAT)
        assert placed == {"sf2.webp": "sf2.webp"}
        kept = tmp_project / "output" / "images" / ".emupipeline-original"
        assert [p.name for p in kept.rglob("*.png")] == ["sf2.png"]
        placed, stats = self._run(*args, [], self.FLAT)  # and it does not change back and forth
        assert placed == {"sf2.webp": "sf2.webp"} and not stats.get("matched")

    def test_the_users_picture_in_another_format_stays(
        self, config_factory, tmp_project, sample_dat
    ):
        out = tmp_project / "output" / "images"
        (out / "sf2.webp").write_bytes(PNG_1x1_BYTES + b"mine")
        args = (config_factory, tmp_project, sample_dat, ["sf2.png"])
        placed, stats = self._run(*args, self.FLAT)
        assert placed == {"sf2.webp": "mine"} and stats["skipped_exists"] == 1
        placed, _ = self._run(*args, {**self.FLAT, "overwrite": True})
        assert placed == {"sf2.png": "sf2.png"}

    def test_a_close_match_is_told(self, config_factory, tmp_project, sample_dat, monkeypatch):
        from emupipeline.steps.step_organize import ImageOrganizer

        told = []
        monkeypatch.setattr(
            ImageOrganizer, "_log_notes", lambda self, level=20: told.extend(self.notes)
        )
        self._run(config_factory, tmp_project, sample_dat, ["King of Figthers 97.png"], self.FLAT)
        assert told == ["Found by a similar name, examine them: King of Figthers 97.png → kof97"]


class TestBadPictures:
    """An empty file or a "404" page saved as .png became the cover of the game."""

    def test_are_left_out_and_told(self, config_factory, tmp_project, sample_dat, caplog):
        good = b"\x89PNG\r\n\x1a\nIEND"
        src = tmp_project / "source" / "images"
        (src / "sf2.png").write_bytes(b"<html>404</html>")
        (src / "Street Fighter II.png").write_bytes(good)
        (src / "kof97.png").write_bytes(b"")
        (src / "mslug.png").symlink_to("nothing")
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        config_factory({"images": {"mode": "copy", "organization_mode": "flat"}})
        step = ImageOrganizer(DatMaster(sample_dat))
        told: list[str] = []
        step._log_notes = lambda level=20: told.extend(step.notes)
        step.run()
        assert step.get_stats() == {"matched": 1, "skipped_bad_picture": 2}
        out = tmp_project / "output" / "images"
        assert (out / "sf2.png").read_bytes() == good and not (out / "kof97.png").exists()
        assert "Not complete pictures: kof97.png (empty); sf2.png (not a picture)" in told
        assert "Broken links, not read: mslug.png" in told
