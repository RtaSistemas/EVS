"""
Tests for FolderComparator (step_compare.py).

Focus on: correct comparison of folders, stats, and the step only reads (D34).
"""

from __future__ import annotations

import pytest

from emupipeline.core.execution_mode import ExecutionMode


class TestFolderComparatorBasic:
    def test_no_dirs_returns_early(self, config_factory, tmp_project):
        """Without dir_a/dir_b and without a config, it returns without a crash."""
        config_factory({"compare": {"source_a": "", "source_b": ""}})
        from emupipeline.steps.step_compare import FolderComparator

        comparator = FolderComparator()
        comparator.run()  # it must not raise an exception
        assert comparator.get_stats() == {}

    def test_no_dirs_says_where_to_configure(self, config_factory, tmp_project):
        """Only the config gives the folders (panel and terminal): the message does not name
        parameters."""
        from unittest.mock import patch

        config_factory({"compare": {"source_a": "", "source_b": ""}})
        from emupipeline.steps.step_compare import FolderComparator

        comparator = FolderComparator()
        with patch.object(comparator.logger, "error") as error:
            comparator.run()
        msg = error.call_args.args[0]
        assert "dir_a" not in msg and "parameter" not in msg
        assert "compare.source_a" in msg and "compare.source_b" in msg
        assert "Settings" in msg and "emupipeline config set compare.source_a=" in msg

    def test_nonexistent_dirs_returns_early(self, config_factory, tmp_project):
        """Folders that do not exist return without a crash."""
        config_factory()
        from emupipeline.steps.step_compare import FolderComparator

        comparator = FolderComparator()
        comparator.run(dir_a="/nonexistent/a", dir_b="/nonexistent/b")
        assert comparator.get_stats() == {}

    def test_identical_dirs_all_common(self, config_factory, tmp_project):
        """Two folders with the same files → all in common."""
        config_factory()
        from emupipeline.steps.step_compare import FolderComparator

        dir_a = tmp_project / "dir_a"
        dir_b = tmp_project / "dir_b"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "sf2.png").write_bytes(b"data")
        (dir_b / "sf2.png").write_bytes(b"data")

        comparator = FolderComparator()
        comparator.run(dir_a=str(dir_a), dir_b=str(dir_b))

        stats = comparator.get_stats()
        assert stats["common"] == 1
        assert stats["only_a"] == 0
        assert stats["only_b"] == 0

    def test_exclusive_files_counted(self, config_factory, tmp_project):
        """Files that are only in one folder are counted correctly."""
        config_factory()
        from emupipeline.steps.step_compare import FolderComparator

        dir_a = tmp_project / "dir_a2"
        dir_b = tmp_project / "dir_b2"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "sf2.png").write_bytes(b"a")
        (dir_a / "kof97.png").write_bytes(b"a")
        (dir_b / "sf2.png").write_bytes(b"b")
        (dir_b / "tekken.png").write_bytes(b"b")

        comparator = FolderComparator()
        comparator.run(dir_a=str(dir_a), dir_b=str(dir_b))

        stats = comparator.get_stats()
        assert stats["common"] == 0
        assert stats["different"] == 1  # sf2.png: same name, different contents
        assert stats["only_a"] == 1  # kof97.png
        assert stats["only_b"] == 1  # tekken.png

    def test_stats_reset_on_each_run(self, config_factory, tmp_project):
        """Each call to run() gives independent stats."""
        config_factory()
        from emupipeline.steps.step_compare import FolderComparator

        dir_a = tmp_project / "dir_reset_a"
        dir_b = tmp_project / "dir_reset_b"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "sf2.png").write_bytes(b"x")

        comparator = FolderComparator()
        comparator.run(dir_a=str(dir_a), dir_b=str(dir_b))

        assert comparator.get_stats()["only_a"] == 1
        assert comparator.get_stats()["common"] == 0


class TestOnlyReads:
    """D34: the step only compares. It copies, makes, and deletes nothing, in any mode."""

    @pytest.mark.parametrize("mode", list(ExecutionMode))
    def test_nothing_is_written_but_the_report_and_the_log(self, config_factory, tmp_project, mode):
        from emupipeline.core.execution_mode import AuditReport
        from emupipeline.steps.step_compare import FolderComparator

        cfg = config_factory()
        a, b = tmp_project / "a", tmp_project / "b"
        (a / "sub").mkdir(parents=True)
        b.mkdir()
        (a / "sub" / "deep.bin").write_bytes(b"deep")
        (b / "deep.bin").write_bytes(b"deep")
        ours = {cfg.schema.paths.output_reports, cfg.schema.paths.output_logs}

        def seen():
            files = {p: p.read_bytes() if p.is_file() else None for p in tmp_project.rglob("*")}
            return {p: d for p, d in files.items() if not ours & {p, *p.parents}}

        before = seen()
        step = FolderComparator(mode=mode, audit=AuditReport())
        step.run(dir_a=str(a), dir_b=str(b))
        assert step.get_stats()["common"] == 1
        now = seen()
        assert {p for p in {*now, *before} if now.get(p, 0) != before.get(p, 0)} == set()
        assert step.meta.destructive is False

    def test_second_run_does_not_accumulate_stats(self, config_factory, tmp_project):
        config_factory()
        from emupipeline.steps.step_compare import FolderComparator

        a, b = tmp_project / "a", tmp_project / "b"
        for folder in (a, b):
            folder.mkdir()
            (folder / "x.bin").write_bytes(b"1")
        comparator = FolderComparator()
        comparator.run(dir_a=str(a), dir_b=str(b))
        comparator.run(dir_a=str(a), dir_b=str(b))
        assert comparator.get_stats()["common"] == 1


def test_kept_originals_are_not_compared(config_factory, tmp_project):
    """EVS-WO-004 T0: files in .emupipeline-original do not go into the comparison."""
    config_factory()
    a, b = tmp_project / "a", tmp_project / "b"
    for root in (a, b):
        (root / ".emupipeline-original" / "r1").mkdir(parents=True)
        (root / ".emupipeline-original" / "r1" / "old.zip").write_bytes(b"x")
    (a / "sf2.zip").write_bytes(b"x")
    (b / "sf2.zip").write_bytes(b"x")
    from emupipeline.steps.step_compare import FolderComparator

    step = FolderComparator()
    step.run(dir_a=str(a), dir_b=str(b))
    assert step.get_stats()["common"] == 1


class TestContent:
    """An equal name is not sufficient: the contents decide."""

    def _tree(self, root, files):
        for name, data in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)
        return str(root)

    def _run(self, config_factory, tmp_project, a, b, mode=ExecutionMode.NORMAL):
        config_factory()
        from unittest.mock import patch

        from emupipeline.steps.step_compare import FolderComparator

        step = FolderComparator(mode=mode)
        dirs = self._tree(tmp_project / "a", a), self._tree(tmp_project / "b", b)
        with (
            patch.object(step.logger, "warning") as warning,
            patch.object(step.logger, "info") as info,
            patch.object(step.logger, "log") as log,
        ):
            step.run(*dirs)
        said = [str(c.args[0]) for c in (*warning.call_args_list, *info.call_args_list)]
        said += [str(c.args[1]) for c in log.call_args_list]
        return step, "\n".join(said)

    @pytest.mark.parametrize("other", [b"AB", b"other size"])
    def test_same_name_other_content_is_not_common(self, config_factory, tmp_project, other):
        step, said = self._run(config_factory, tmp_project, {"j.rom": b"AA"}, {"j.rom": other})
        stats = step.get_stats()
        assert (stats["common"], stats["different"]) == (0, 1)
        assert "different contents" in said and "j.rom" in said

    def test_repeated_names_are_all_compared(self, config_factory, tmp_project):
        """Before: only the first j.rom of A counted."""
        step, _ = self._run(
            config_factory,
            tmp_project,
            {"1/j.rom": b"old", "2/j.rom": b"same", "3/j.rom": b"more1"},
            {"j.rom": b"same", "x/j.rom": b"more1", "y/j.rom": b"none!"},
        )
        stats = step.get_stats()
        assert (stats["common"], stats["different"]) == (2, 1)

    def test_the_same_file_twice_counts_twice(self, config_factory, tmp_project):
        step, _ = self._run(
            config_factory, tmp_project, {"1/j.rom": b"x", "2/j.rom": b"x"}, {"j.rom": b"x"}
        )
        assert step.get_stats()["common"] == 2

    def test_only_the_other_side_differs(self, config_factory, tmp_project):
        step, _ = self._run(
            config_factory, tmp_project, {"j.rom": b"x"}, {"j.rom": b"x", "2/j.rom": b"y"}
        )
        stats = step.get_stats()
        assert (stats["common"], stats["different"]) == (1, 1)

    def test_exclusive_files_are_named(self, config_factory, tmp_project):
        a = {f"a{n:02}.rom": b"1" for n in range(17)}
        step, said = self._run(config_factory, tmp_project, a, {"b.rom": b"2"})
        assert "a00.rom" in said and "a14.rom" in said and "and 2 more" in said and "b.rom" in said
        assert "a15.rom" not in said
        text = step.last_file_report.read_text(encoding="utf-8-sig")
        assert "a16.rom" in text and "b.rom" in text  # all in the report

    def test_unreadable_file_is_an_error_not_a_difference(
        self, config_factory, tmp_project, monkeypatch
    ):
        from emupipeline.steps import step_compare

        def fail(path):
            raise OSError("disk")

        monkeypatch.setattr(step_compare, "file_sha256", fail)
        step, _ = self._run(config_factory, tmp_project, {"j.rom": b"x"}, {"j.rom": b"y"})
        stats = step.get_stats()
        assert stats["error"] == 1 and stats["different"] == 0

    def test_same_content_with_another_name(self, config_factory, tmp_project):
        """It was shown as "only in A" and "only in B": a user who deleted B thought that the game
        was lost."""
        nfc, nfd = "a\u00e7\u00e3o.zip", "ac\u0327a\u0303o.zip"  # the same text on the screen
        step, said = self._run(
            config_factory,
            tmp_project,
            {"one.zip": b"game", nfc: b"accent", "same.zip": b"same", "so.zip": b"aaaa"},
            {"two.zip": b"game", nfd: b"accent", "same.zip": b"same", "copy.zip": b"same"},
        )
        stats = step.get_stats()
        assert (stats["common"], stats["renamed"]) == (1, 3)
        assert (stats["only_a"], stats["only_b"]) == (1, 0)
        assert "Same contents, different name (3)" in said and "one.zip = two.zip" in said
        assert "copy.zip = same.zip" in said
        text = step.last_file_report.read_text(encoding="utf-8-sig")
        assert f"in B: {tmp_project / 'b' / 'two.zip'}" in text

    def test_the_different_one_says_where_the_other_is(self, config_factory, tmp_project):
        step, _ = self._run(
            config_factory,
            tmp_project,
            {"1/j.rom": b"old", "2/j.rom": b"same"},
            {"j.rom": b"same"},
        )
        text = step.last_file_report.read_text(encoding="utf-8-sig")
        assert f"in B, with different contents: {tmp_project / 'b' / 'j.rom'}" in text

    def test_verdict_when_nothing_differs(self, config_factory, tmp_project):
        _, said = self._run(config_factory, tmp_project, {"j.rom": b"x"}, {"2/j.rom": b"x"})
        assert "The two folders have the same files." in said

    def test_what_is_not_read_is_told(self, config_factory, tmp_project):
        (tmp_project / "a").mkdir()
        (tmp_project / "a" / "broken.zip").symlink_to("nothing")
        _, said = self._run(config_factory, tmp_project, {".hidden/x": b"1"}, {"j.rom": b"x"})
        assert "Folders that were not read: .hidden (hidden)" in said
        assert "Broken links, not compared: broken.zip" in said

    def test_unreadable_when_looking_for_another_name(
        self, config_factory, tmp_project, monkeypatch
    ):
        from emupipeline.steps import step_compare

        def fail(path):
            raise OSError("disk")

        monkeypatch.setattr(step_compare, "file_sha256", fail)
        step, _ = self._run(config_factory, tmp_project, {"a.rom": b"x"}, {"b.rom": b"y"})
        assert step.get_stats()["error"] == 2


class TestWrongFolders:
    """They ended with ✓ and a count without a meaning."""

    def _error(self, config_factory, a, b):
        from unittest.mock import patch

        from emupipeline.steps.step_compare import FolderComparator

        config_factory()
        step = FolderComparator()
        with patch.object(step.logger, "error") as error:
            step.run(str(a), str(b))
        assert step.get_stats() == {}
        return error.call_args.args[0]

    def test_same_folder(self, config_factory, tmp_path):
        (tmp_path / "a").mkdir()
        (tmp_path / "link").symlink_to(tmp_path / "a")
        assert "the same folder" in self._error(config_factory, tmp_path / "a", tmp_path / "link")

    def test_one_inside_the_other(self, config_factory, tmp_path):
        (tmp_path / "a").mkdir()
        assert "is in the other" in self._error(config_factory, tmp_path, tmp_path / "a")
        assert "is in the other" in self._error(config_factory, tmp_path / "a", tmp_path)

    def test_says_which_is_not_a_folder(self, config_factory, tmp_path):
        (tmp_path / "f").write_text("x")
        told = self._error(config_factory, tmp_path / "f", tmp_path)
        assert str(tmp_path / "f") in told and "compare.source_a" in told
        told = self._error(config_factory, tmp_path, tmp_path / "nothing")
        assert str(tmp_path / "nothing") in told and "compare.source_b" in told

    def test_both_empty(self, config_factory, tmp_path, caplog):
        from unittest.mock import patch

        from emupipeline.steps.step_compare import FolderComparator

        config_factory()
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        step = FolderComparator()
        with patch.object(step.logger, "warning") as warning:
            step.run(str(tmp_path / "a"), str(tmp_path / "b"))
        assert "The two folders are empty." in warning.call_args.args[0]

    def test_cancelled_says_nothing_about_the_rest(self, config_factory, tmp_path, monkeypatch):
        from emupipeline.steps.step_compare import FolderComparator

        config_factory()
        for side in "ab":
            (tmp_path / side).mkdir()
            (tmp_path / side / f"{side}.rom").write_bytes(b"x")
        monkeypatch.setattr(FolderComparator, "cancelled", property(lambda self: True))
        step = FolderComparator()
        step.run(str(tmp_path / "a"), str(tmp_path / "b"))
        assert set(step.get_stats().values()) == {0}
