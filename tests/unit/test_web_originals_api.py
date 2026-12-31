"""web/originals_api.py: o que o painel mostra e responde sobre os originais (mutação, WO-007)."""

from __future__ import annotations

import json
import shutil
from typing import TYPE_CHECKING, Any

from emupipeline.core import runlock, state, trash
from emupipeline.core.trash import Trash
from emupipeline.web import originals_api

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

RUN = "20200101-000000-abcdef"


def _keep(base: Path, name: str = "a.png", data: bytes = b"x" * 100, run: str = RUN, **kw: Any):
    src = base / "media" / name
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(data)
    Trash(base, run, **kw).discard(src, step="s", reason="r")
    return src


class TestListing:
    def test_exact_body(self, tmp_path: Path) -> None:
        _keep(tmp_path)
        (run,) = trash.list_runs(tmp_path)
        assert originals_api.listing(tmp_path) == {
            "runs": [
                {
                    "run_id": RUN,
                    "created": run.created,
                    "files": 1,
                    "bytes": 100,
                    "permanent": 0,
                    "folders": [str(tmp_path / "media" / ".emupipeline-original" / RUN)],
                    "missing": [],
                    "damaged_lines": 0,
                }
            ],
            "total_files": 1,
            "total_bytes": 100,
        }

    def test_created_is_the_registered_time(self, tmp_path: Path) -> None:
        _keep(tmp_path)
        with state.connect(tmp_path) as conn:
            conn.execute("UPDATE trash_dirs SET created = '2020-05-06T07:08:09'")
        assert originals_api.listing(tmp_path)["runs"][0]["created"] == "2020-05-06T07:08:09"

    def test_totals_add_up_over_runs(self, tmp_path: Path) -> None:
        _keep(tmp_path, "a.png", b"x" * 100, run="20200101-000000-aaaaaa")
        _keep(tmp_path, "b.png", b"y" * 250, run="20200102-000000-bbbbbb")
        body = originals_api.listing(tmp_path)
        assert [r["run_id"] for r in body["runs"]] == [
            "20200102-000000-bbbbbb",
            "20200101-000000-aaaaaa",
        ]
        assert (body["total_files"], body["total_bytes"]) == (2, 350)

    def test_run_with_only_permanent_entries_is_listed(self, tmp_path: Path) -> None:
        """Uma versão antiga podia apagar de vez: a execução ainda aparece."""
        _keep(tmp_path)
        run_dir = tmp_path / "media" / ".emupipeline-original" / RUN
        (held,) = (run_dir / "files").iterdir()
        held.unlink()
        manifest = run_dir / "manifest.jsonl"
        text = manifest.read_text(encoding="utf-8")
        manifest.write_text(text.replace(json.dumps(str(held)), "null"), encoding="utf-8")
        (run,) = originals_api.listing(tmp_path)["runs"]
        assert (run["files"], run["permanent"]) == (0, 1)

    def test_run_with_a_disconnected_disk_is_listed(self, tmp_path: Path) -> None:
        _keep(tmp_path)
        folder = tmp_path / "media" / ".emupipeline-original"
        shutil.rmtree(folder)  # o disco "sumiu"
        (run,) = originals_api.listing(tmp_path)["runs"]
        assert run["files"] == 0 and run["folders"] == []
        assert run["missing"] == [str(folder / RUN)]

    def test_run_with_nothing_left_is_hidden(self, tmp_path: Path) -> None:
        src = _keep(tmp_path)
        trash.restore(tmp_path, RUN)
        assert src.exists()
        assert originals_api.listing(tmp_path)["runs"] == []

    def test_empty(self, tmp_path: Path) -> None:
        assert originals_api.listing(tmp_path) == {"runs": [], "total_files": 0, "total_bytes": 0}


class TestRestore:
    def test_ok_body(self, tmp_path: Path) -> None:
        src = _keep(tmp_path)
        status, body = originals_api.restore(tmp_path, RUN, dry_run=True, replace_existing=False)
        assert status == 200 and body["dry_run"] is True and body["restored"] == [str(src)]
        assert set(body) == {
            "restored", "conflicts", "replaced", "already", "permanent", "corrupt",
            "superseded", "removed_outputs", "changed_outputs", "missing_dirs", "failed",
            "damaged_lines", "dry_run",
        }  # fmt: skip
        status, body = originals_api.restore(tmp_path, RUN, dry_run=False, replace_existing=False)
        assert status == 200 and body["dry_run"] is False and src.exists()

    def test_unknown_run_is_404_with_the_message(self, tmp_path: Path) -> None:
        status, body = originals_api.restore(
            tmp_path, "nao-existe", dry_run=False, replace_existing=False
        )
        assert status == 404
        assert body == {
            "detail": "Execução nao-existe não encontrada nos originais guardados desta máquina."
        }

    def test_other_trash_error_is_400(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(*a: Any, **k: Any) -> None:
            raise trash.TrashError("outro problema")

        monkeypatch.setattr(originals_api.trash, "restore", boom)
        assert originals_api.restore(tmp_path, RUN, dry_run=False, replace_existing=False) == (
            400,
            {"detail": "outro problema"},
        )

    def test_state_error_is_500(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def boom(*a: Any, **k: Any) -> None:
            raise state.StateError("banco de estado ruim")

        monkeypatch.setattr(originals_api.trash, "restore", boom)
        assert originals_api.restore(tmp_path, RUN, dry_run=False, replace_existing=False) == (
            500,
            {"detail": "banco de estado ruim"},
        )

    def test_os_error_is_500_with_the_message(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(*a: Any, **k: Any) -> None:
            raise PermissionError(13, "Permissão negada", "/x/state.db")

        monkeypatch.setattr(originals_api.trash, "restore", boom)
        assert originals_api.restore(tmp_path, RUN, dry_run=False, replace_existing=False) == (
            500,
            {"detail": "Erro de disco ao restaurar: [Errno 13] Permissão negada: '/x/state.db'"},
        )

    def test_a_file_that_fails_is_in_the_body_and_the_rest_comes_back(self, tmp_path: Path) -> None:
        bad = _keep(tmp_path, "a.png", b"a" * 10)
        good = _keep(tmp_path, "b.png", b"b" * 10)
        bad.mkdir()  # uma pasta no lugar: não dá para guardá-la e trocar
        status, body = originals_api.restore(tmp_path, RUN, dry_run=False, replace_existing=True)
        assert status == 200
        assert body["restored"] == [str(good)]
        assert body["failed"] == [{"source": str(bad), "reason": f"Não é um arquivo: {bad}"}]

    def test_damaged_lines_are_counted_in_the_listing(self, tmp_path: Path) -> None:
        _keep(tmp_path)
        manifest = tmp_path / "media" / ".emupipeline-original" / RUN / "manifest.jsonl"
        with manifest.open("a", encoding="utf-8") as fh:
            fh.write("{quebrada\n")
        (run,) = originals_api.listing(tmp_path)["runs"]
        assert (run["files"], run["damaged_lines"]) == (1, 1)

    def test_lock_is_409(self, tmp_path: Path) -> None:
        _keep(tmp_path)
        with runlock.hold(tmp_path, "execução no terminal"):
            status, body = originals_api.restore(
                tmp_path, RUN, dry_run=False, replace_existing=False
            )
        assert status == 409
        assert body["detail"].startswith("outra execução está mudando os arquivos desta biblioteca")
        assert "execução no terminal" in body["detail"]


class TestPurge:
    def test_zero_days_needs_the_confirmation(self, tmp_path: Path) -> None:
        _keep(tmp_path)
        assert originals_api.purge(tmp_path, 0, dry_run=False, everything=False) == (
            422,
            {"detail": "Para apagar tudo, confirme (everything)."},
        )
        assert originals_api.purge(tmp_path, -1, dry_run=False, everything=False)[0] == 422
        assert originals_api.listing(tmp_path)["runs"]  # nada apagado

    def test_positive_days_do_not_need_it(self, tmp_path: Path) -> None:
        status, body = originals_api.purge(tmp_path, 0.5, dry_run=True, everything=False)
        assert (status, body) == (200, {"dry_run": True, "runs": [], "freed_bytes": 0})

    def test_ok_body(self, tmp_path: Path) -> None:
        _keep(tmp_path)
        status, body = originals_api.purge(tmp_path, 0, dry_run=True, everything=True)
        assert status == 200 and body["dry_run"] is True and body["freed_bytes"] == 100
        assert [r["run_id"] for r in body["runs"]] == [RUN]
        status, body = originals_api.purge(tmp_path, 0, dry_run=False, everything=True)
        assert body["dry_run"] is False and originals_api.listing(tmp_path)["runs"] == []

    def test_trash_error_is_400(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def boom(*a: Any, **k: Any) -> None:
            raise trash.TrashError("Recusei apagar x")

        monkeypatch.setattr(originals_api.trash, "purge", boom)
        assert originals_api.purge(tmp_path, 1, dry_run=False, everything=False) == (
            400,
            {"detail": "Recusei apagar x"},
        )

    def test_state_error_is_500(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def boom(*a: Any, **k: Any) -> None:
            raise state.StateError("banco de estado ruim")

        monkeypatch.setattr(originals_api.trash, "purge", boom)
        assert originals_api.purge(tmp_path, 1, dry_run=False, everything=False) == (
            500,
            {"detail": "banco de estado ruim"},
        )

    def test_lock_is_409(self, tmp_path: Path) -> None:
        _keep(tmp_path)
        with runlock.hold(tmp_path, "execução no terminal"):
            status, body = originals_api.purge(tmp_path, 0, dry_run=False, everything=True)
        assert status == 409 and "execução no terminal" in body["detail"]
