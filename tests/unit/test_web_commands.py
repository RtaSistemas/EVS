"""Benchmark de upscale e catálogo no painel (EVS-WO-007 T2/T4): web/command_jobs.py."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("fastapi", reason="extra [web] não instalado")
pytest.importorskip("httpx", reason="httpx não instalado")

from fastapi.testclient import TestClient  # noqa: E402 — importorskip antes do import

from emupipeline.web import command_jobs as cj  # noqa: E402 — importorskip antes do import
from emupipeline.web.runner import EventLog, JobManager  # noqa: E402 — importorskip antes do import
from emupipeline.web.server import create_app  # noqa: E402 — importorskip antes do import


def _proc(lines: list[str], code: int = 0) -> MagicMock:
    proc = MagicMock()
    proc.stdout = io.StringIO("".join(line + "\n" for line in lines))
    proc.wait.return_value = code
    proc.returncode = code
    return proc


@pytest.fixture
def client(config_factory: Any) -> Any:
    config_factory()
    manager = JobManager()
    with TestClient(create_app(manager)) as c:
        c.manager = manager  # type: ignore[attr-defined]  # — atributo extra no TestClient do teste
        c.command_jobs = c.app.state.command_jobs  # type: ignore[attr-defined]  # — idem
        yield c
    c.command_jobs.wait(5)


class TestBuildCommand:
    def test_bench(self) -> None:
        cmd = cj.CommandJobs(EventLog()).build_command(
            "upscale-bench",
            {"models": ["realesrgan-x4plus"], "tiles": [0, 128], "images": 3, "scale": 2},
        )
        assert cmd == [
            sys.executable, "-m", "emupipeline", "upscale-bench",
            "--models", "realesrgan-x4plus", "--tiles", "0,128", "--images", "3", "--scale", "2",
        ]  # fmt: skip

    def test_bench_defaults_add_nothing(self) -> None:
        cmd = cj.CommandJobs(EventLog()).build_command("upscale-bench", {})
        assert cmd == [sys.executable, "-m", "emupipeline", "upscale-bench"]

    @pytest.mark.parametrize(
        "params",
        [
            {"models": ["../x"]},
            {"models": ["a;rm"]},
            {"models": ["-x"]},
            {"tiles": [16]},
            {"tiles": ["x"]},
            {"images": 0},
            {"images": 99},
            {"scale": 5},
        ],
    )
    def test_bench_refuses(self, params: dict[str, Any]) -> None:
        with pytest.raises(cj.CommandError):
            cj.CommandJobs(EventLog()).build_command("upscale-bench", params)

    def test_scan(self, tmp_path: Path) -> None:
        cmd = cj.CommandJobs(EventLog()).build_command(
            "catalog-scan",
            {"path": str(tmp_path), "device": "steamdeck", "system": "psx", "full": True,
             "rescan": True, "threads": 4, "dry_run": True},
        )  # fmt: skip
        assert cmd[:5] == [sys.executable, "-m", "emupipeline", "catalog", "scan"]
        assert cmd[5:] == [str(tmp_path), "--device", "steamdeck", "--system", "psx", "--full",
                           "--rescan", "--threads", "4", "--dry-run"]  # fmt: skip

    @pytest.mark.parametrize(
        "params",
        [
            {"path": "relativa", "device": "pc"},
            {"path": "/nao/existe/mesmo", "device": "pc"},
            {"path": "/usr", "device": ""},
            {"path": "/usr", "device": "pc; rm -rf"},
            {"path": "/usr", "device": "pc", "system": "../x"},
            {"path": "/usr", "device": "pc", "threads": 99},
            {"device": "pc"},
        ],
    )
    def test_scan_refuses(self, params: dict[str, Any]) -> None:
        with pytest.raises(cj.CommandError):
            cj.CommandJobs(EventLog()).build_command("catalog-scan", params)

    def test_import_dat(self, tmp_path: Path) -> None:
        dat = tmp_path / "a.dat"
        dat.write_text("<datafile/>", encoding="utf-8")
        cmd = cj.CommandJobs(EventLog()).build_command("catalog-import-dat", {"files": [str(dat)]})
        assert cmd[-2:] == ["import-dat", str(dat)]
        with pytest.raises(cj.CommandError):
            cj.CommandJobs(EventLog()).build_command(
                "catalog-import-dat", {"files": [str(tmp_path / "falta.dat")]}
            )
        with pytest.raises(cj.CommandError):
            cj.CommandJobs(EventLog()).build_command("catalog-import-dat", {"files": []})

    def test_unknown_kind(self) -> None:
        with pytest.raises(cj.CommandError, match="desconhecido"):
            cj.CommandJobs(EventLog()).build_command("rm", {})


class TestRun:
    def test_lines_become_events_and_job_ends(self) -> None:
        events = EventLog()
        jobs = cj.CommandJobs(events)
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc(["a", "b"])):
            job = jobs.start("upscale-bench", {})
            jobs.wait(5)
        shown = events.since(0)
        assert [e["line"] for e in shown if e["type"] == "cmd"] == ["a", "b"]
        assert [e["job"]["status"] for e in shown if e["type"] == "cmdjob"] == ["running", "done"]
        assert job["kind"] == "upscale-bench" and jobs.last is not None
        assert jobs.last["returncode"] == 0

    def test_failure_exit_code(self) -> None:
        jobs = cj.CommandJobs(EventLog())
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc([], code=1)):
            jobs.start("upscale-bench", {})
            jobs.wait(5)
        assert jobs.last is not None and jobs.last["status"] == "failed"

    def test_launch_failure(self) -> None:
        events = EventLog()
        jobs = cj.CommandJobs(events)
        with patch("emupipeline.core.exec.subprocess.Popen", side_effect=OSError("sem python")):
            jobs.start("upscale-bench", {})
            jobs.wait(5)
        assert any("sem python" in str(e.get("line")) for e in events.since(0))
        assert jobs.last is not None and jobs.last["status"] == "failed"

    def test_one_at_a_time(self) -> None:
        jobs = cj.CommandJobs(EventLog())
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc([])):
            jobs.start("upscale-bench", {})
            with patch.object(type(jobs), "running", True), pytest.raises(RuntimeError):
                jobs.start("upscale-bench", {})
            jobs.wait(5)


class TestRoutes:
    def test_bench_starts(self, client: Any) -> None:
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc(["ok"])):
            r = client.post("/api/bench", json={"models": ["realesrgan-x4plus"], "images": 2})
            client.command_jobs.wait(5)
        assert r.status_code == 202 and r.json()["job"]["kind"] == "upscale-bench"
        assert client.get("/api/commands").json()["last"]["status"] == "done"

    def test_bad_request(self, client: Any) -> None:
        assert client.post("/api/bench", json={"scale": 9}).status_code == 400

    def test_refused_while_steps_run(self, client: Any) -> None:
        with patch.object(type(client.manager), "running", True):
            assert client.post("/api/bench", json={}).status_code == 409

    def test_steps_refused_while_a_command_runs(self, client: Any) -> None:
        with patch.object(type(client.command_jobs), "running", True):
            r = client.post("/api/run", json={"steps": ["kpi_report"], "mode": "dry-run"})
        assert r.status_code == 409

    def test_scan_starts(self, client: Any, tmp_path: Path) -> None:
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc([])):
            r = client.post("/api/catalog/scan", json={"path": str(tmp_path), "device": "pc"})
            client.command_jobs.wait(5)
        assert r.status_code == 202 and r.json()["job"]["kind"] == "catalog-scan"

    def test_other_origin_is_refused(self, client: Any) -> None:
        r = client.post("/api/bench", json={}, headers={"Origin": "https://evil.example"})
        assert r.status_code == 403


class TestCatalogView:
    def test_not_created_yet(self, client: Any) -> None:
        data = client.get("/api/catalog").json()
        assert data["exists"] is False and data["volumes"] == [] and data["systems"] == []
        assert data["db"].endswith("catalog.db")

    def test_summary_after_a_scan(self, client: Any, tmp_project: Path) -> None:
        db_path = Path(client.get("/api/catalog").json()["db"])
        from emupipeline.catalog.db import connect

        conn = connect(db_path, create=True)
        conn.execute("INSERT INTO device(name, created_at) VALUES ('pc', 0)")
        conn.commit()
        conn.close()
        data = client.get("/api/catalog").json()
        assert data["exists"] is True and data["dats"] == []


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CSV_HEADER = "arquivo,classes,grupo_duplicado,largura,altura,cores,desvio,nitidez,dhash\n"


class TestTriageView:
    """EVS-WO-007 T3: a triagem com miniaturas, servidas pelo painel (a CSP bloqueia file://)."""

    @pytest.fixture
    def report(self, client: Any, tmp_project: Path) -> dict[str, Any]:
        images = tmp_project / "output" / "images"
        reports = tmp_project / "output" / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        png = (FIXTURES / "valid.png").read_bytes()
        rows = []
        for name, classes, group in (
            ("snes/a.png", "blank", ""),
            ("snes/b.png", "small blurry", ""),
            ("snes/c.png", "", "1"),
            ("snes/d.png", "", "1"),
        ):
            (images / name).parent.mkdir(parents=True, exist_ok=True)
            (images / name).write_bytes(png + name.encode())
            rows.append(f"{images / name},{classes},{group},100,80,5,0.01,0.01,00ff\n")
        outside = tmp_project / "fora.png"
        outside.write_bytes(png)
        rows.append(f"{outside},blank,,10,10,1,0,0,00\n")  # fora de paths.images: não aparece
        (reports / "triagem-20200101-000000.csv").write_text(
            CSV_HEADER + "".join(rows), encoding="utf-8"
        )
        (reports / "triagem-20200102-000000.csv").write_text(
            CSV_HEADER + "".join(rows), encoding="utf-8"
        )
        return client.get("/api/triage").json()

    def test_no_report_yet(self, client: Any) -> None:
        assert client.get("/api/triage").json()["report"] is None

    def test_summary_uses_the_newest_report(self, report: dict[str, Any]) -> None:
        assert report["report"] == "triagem-20200102-000000.csv"
        assert report["counts"] == {"blank": 1, "blurry": 1, "small": 1, "duplicate": 2}
        assert report["groups"] == [["snes/c.png", "snes/d.png"]]
        assert sorted(i["path"] for i in report["items"]["blank"]) == ["snes/a.png"]
        assert report["items"]["small"][0]["size"] == "100x80"

    def test_image_outside_the_library_is_not_listed(self, report: dict[str, Any]) -> None:
        listed = {i["path"] for items in report["items"].values() for i in items}
        assert all(not p.startswith("/") and ".." not in p for p in listed)

    def test_thumbnail(self, client: Any, report: dict[str, Any], fake_magick: Any) -> None:
        r = client.get("/api/triage/thumb", params={"path": "snes/a.png"})
        assert r.status_code == 200 and len(r.content) > 0
        again = client.get("/api/triage/thumb", params={"path": "snes/a.png"})
        assert again.content == r.content  # do cache

    @pytest.mark.parametrize("bad", ["../fora.png", "/etc/passwd", "snes/nao.png", "snes", ""])
    def test_thumbnail_refuses(self, client: Any, report: dict[str, Any], bad: str) -> None:
        assert client.get("/api/triage/thumb", params={"path": bad}).status_code in (400, 404)

    def test_thumbnail_failure(
        self, client: Any, report: dict[str, Any], fake_magick: Any, programs: Any
    ) -> None:
        programs.on("magick", lambda cmd: (1, "", "falhou"))
        assert client.get("/api/triage/thumb", params={"path": "snes/b.png"}).status_code == 500
