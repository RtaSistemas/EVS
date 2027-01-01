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


class _BlockingProc:
    """Processo que só termina quando recebe terminate() (cancelar)."""

    def __init__(self) -> None:
        import threading

        self.stopped = threading.Event()
        self.returncode: int | None = None
        self.terminated = False
        self.signals: list[int] = []

    @property
    def stdout(self) -> Any:
        def _lines() -> Any:
            yield "começou\n"
            self.stopped.wait(5)

        return _Stream(_lines())

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15
        self.stopped.set()

    def send_signal(self, sig: int) -> None:
        """SIGINT: o comando Python sai pelo KeyboardInterrupt."""
        self.signals.append(sig)
        self.terminate()

    def kill(self) -> None:
        self.terminate()

    def wait(self, timeout: float | None = None) -> int:
        self.stopped.wait(timeout)
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


class SlowLaunch:
    """Popen que demora a voltar: o Cancelar chega antes de existir o processo."""

    def __init__(self) -> None:
        import threading

        self.called = threading.Event()
        self.go = threading.Event()
        self.proc = _BlockingProc()

    def __call__(self, *args: Any, **kwargs: Any) -> _BlockingProc:
        self.called.set()
        self.go.wait(5)
        return self.proc


class _Stream:
    def __init__(self, it: Any) -> None:
        self._it = it

    def __iter__(self) -> Any:
        return self._it

    def close(self) -> None:
        """Nada a fechar."""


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

    def test_frozen_binary_runs_itself_without_dash_m(self) -> None:
        """No binário do PyInstaller, `<binário> -m emupipeline …` falhava."""
        with patch.object(cj.sys, "frozen", True, create=True):
            cmd = cj.CommandJobs(EventLog()).build_command("upscale-bench", {})
            assert cj.self_command("tools", "check") == [sys.executable, "tools", "check"]
        assert cmd == [sys.executable, "upscale-bench"]

    def test_installed_package_runs_with_dash_m(self) -> None:
        assert not hasattr(sys, "frozen")  # pacote instalado: o atributo nem existe
        assert cj.self_command("x") == [sys.executable, "-m", "emupipeline", "x"]
        with patch.object(cj.sys, "frozen", False, create=True):
            assert cj.self_command("x") == [sys.executable, "-m", "emupipeline", "x"]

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

    def test_cancel_terminates_the_process(self) -> None:
        """Comando travado (pkexec esperando senha, download parado) pode ser cancelado."""
        events = EventLog()
        jobs = cj.CommandJobs(events)
        proc = _BlockingProc()
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=proc):
            jobs.start("upscale-bench", {})
            for _ in range(100):
                if any(e["type"] == "cmd" for e in events.since(0)):
                    break
                import time

                time.sleep(0.01)
            assert jobs.cancel() is True
            jobs.wait(5)
        assert proc.terminated
        assert jobs.last is not None and jobs.last["status"] == "cancelled"
        assert not jobs.running

    def test_a_silent_command_is_stopped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Travado sem escrever nada (download parado): o painel não fica preso para sempre."""
        from emupipeline.web import idle

        monkeypatch.setattr(idle, "COMMAND_IDLE_S", 0.05)
        events = EventLog()
        jobs = cj.CommandJobs(events)
        proc = _BlockingProc()
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=proc):
            job = jobs.start("catalog-scan", {"path": "/", "device": "pc"})
            jobs.wait(5)
        assert proc.terminated and jobs.last is not None and jobs.last["status"] == "failed"
        last = [e for e in events.since(0) if e["type"] == "cmd"][-1]
        assert last["line"].startswith("Parado: 0 min sem nenhuma saída")
        assert last["job"] == job["id"]  # o painel mostra a linha no comando certo

    def test_cancel_asks_with_sigint_first(self) -> None:
        """SIGINT: o comando Python roda os `finally` (temporários do benchmark somem)."""
        import signal

        jobs = cj.CommandJobs(EventLog())
        proc = _BlockingProc()
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=proc):
            jobs.start("upscale-bench", {})
            while not jobs.cancel():
                jobs.wait(0.01)
            jobs.wait(5)
        assert proc.signals[0] == signal.SIGINT

    def test_a_process_that_cannot_be_signalled_is_not_reported_cancelled(self) -> None:
        """Processo de root (pkexec): o Cancelar diz que não conseguiu; o fim é o real."""
        events = EventLog()
        jobs = cj.CommandJobs(events)
        proc = _BlockingProc()

        def refuse(sig: int) -> None:
            raise PermissionError("processo de root")

        proc.send_signal = refuse  # type: ignore[method-assign]  # — simula processo de outro usuário
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=proc):
            jobs.start("upscale-bench", {})
            for _ in range(200):
                if any(e["type"] == "cmd" for e in events.since(0)):
                    break
                jobs.wait(0.01)
            assert jobs.cancel() is False
            proc.stopped.set()  # o processo termina sozinho, com sucesso
            jobs.wait(5)
        assert jobs.last is not None and jobs.last["status"] == "done"

    def test_commands_run_without_output_buffering(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Num pipe o print do Python só sai no fim: o guarda acharia o benchmark travado."""
        monkeypatch.delenv("PYTHONUNBUFFERED", raising=False)  # vem do comando, não do ambiente
        jobs = cj.CommandJobs(EventLog())
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc([])) as popen:
            jobs.start("upscale-bench", {})
            jobs.wait(5)
        assert popen.call_args.kwargs["env"]["PYTHONUNBUFFERED"] == "1"

    def test_cancel_with_nothing_running(self) -> None:
        assert cj.CommandJobs(EventLog()).cancel() is False

    def test_cancel_before_the_process_exists_stops_it_once_it_starts(self) -> None:
        """Cancelar logo depois de iniciar (antes do Popen) não fazia nada."""
        import signal

        jobs = cj.CommandJobs(EventLog())
        launch = SlowLaunch()
        with patch("emupipeline.core.exec.subprocess.Popen", side_effect=launch):
            jobs.start("upscale-bench", {})
            launch.called.wait(5)
            assert jobs.cancel() is True
            launch.go.set()
            jobs.wait(5)
        assert launch.proc.signals == [signal.SIGINT]
        assert jobs.last is not None and jobs.last["status"] == "cancelled"
        assert jobs.cancel() is False

    def test_an_early_cancel_that_cannot_signal_reports_the_real_end(self) -> None:
        jobs = cj.CommandJobs(EventLog())
        launch = SlowLaunch()

        def refuse(sig: int) -> None:
            launch.proc.stopped.set()  # termina sozinho, com sucesso
            raise PermissionError("processo de root")

        launch.proc.send_signal = refuse  # type: ignore[method-assign]  # — processo de root
        with patch("emupipeline.core.exec.subprocess.Popen", side_effect=launch):
            jobs.start("upscale-bench", {})
            launch.called.wait(5)
            assert jobs.cancel() is True
            launch.go.set()
            jobs.wait(5)
        assert jobs.last is not None and jobs.last["status"] == "done"

    def test_a_launch_failure_leaves_nothing_to_cancel(self) -> None:
        jobs = cj.CommandJobs(EventLog())
        with patch("emupipeline.core.exec.subprocess.Popen", side_effect=OSError("sem python")):
            jobs.start("upscale-bench", {})
            jobs.wait(5)
        assert jobs.cancel() is False
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc([])):
            jobs.start("upscale-bench", {})
            jobs.wait(5)
        assert jobs.last is not None and jobs.last["status"] == "done"

    def test_after_a_cancel_the_next_command_runs_normally(self) -> None:
        jobs = cj.CommandJobs(EventLog())
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_BlockingProc()):
            jobs.start("upscale-bench", {})
            while not jobs.cancel():
                jobs.wait(0.01)
            jobs.wait(5)
        assert jobs.last is not None and jobs.last["status"] == "cancelled"
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc([])):
            jobs.start("upscale-bench", {})
            jobs.wait(5)
        assert jobs.last["status"] == "done"
        assert jobs.cancel() is False  # terminou: não há o que cancelar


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
            r = client.post("/api/run", json={"steps": ["compare_folders"], "mode": "dry-run"})
        assert r.status_code == 409

    def test_tools_refused_while_a_command_runs(self, client: Any) -> None:
        """Remover o upscayl no meio do benchmark quebraria o comando."""
        with patch.object(type(client.command_jobs), "running", True):
            r = client.post("/api/tools/run", json={"action": "install", "tools": ["igir"]})
        assert r.status_code == 409

    def test_originals_refused_while_a_command_runs(self, client: Any) -> None:
        with patch.object(type(client.command_jobs), "running", True):
            r = client.post("/api/originals/purge", json={"older_than_days": 1})
        assert r.status_code == 409

    def test_cancel_route_stops_a_command(self, client: Any) -> None:
        proc = _BlockingProc()
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=proc):
            client.post("/api/bench", json={})
            r = client.post("/api/cancel")
            client.command_jobs.wait(5)
        assert r.json()["cancelled"] is True and proc.terminated
        assert client.get("/api/commands").json()["last"]["status"] == "cancelled"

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
CSV_HEADER = "arquivo,classes,grupo_duplicado,largura,altura,cores,desvio,nitidez,motivo\n"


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
            rows.append(f"{images / name},{classes},{group},100,80,5,0.01,0.01,\n")
        outside = tmp_project / "fora.png"
        outside.write_bytes(png)
        rows.append(f"{outside},blank,,10,10,1,0,0,\n")  # fora de paths.images: não aparece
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
        assert [[i["path"] for i in g] for g in report["groups"]] == [["snes/c.png", "snes/d.png"]]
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

    def test_thumbnail_nul_byte(self, client: Any, report: dict[str, Any]) -> None:
        r = client.get("/api/triage/thumb", params={"path": "a\x00.png"})
        assert (r.status_code, r.json()) == (400, {"detail": "Caminho inválido."})

    def test_thumbnail_half_written_is_not_cached(
        self, client: Any, report: dict[str, Any], fake_magick: Any, programs: Any
    ) -> None:
        def half_written(cmd: list[str]) -> Any:
            Path(cmd[-1].split(":", 1)[1]).write_bytes(b"metade")
            return (1, "", "magick morreu")

        programs.on("magick", half_written)
        rel = "snes/a.png"
        assert client.get("/api/triage/thumb", params={"path": rel}).status_code == 500
        programs.on("magick", fake_magick)
        r = client.get("/api/triage/thumb", params={"path": rel})
        assert r.status_code == 200 and r.content != b"metade"

    def test_thumbnail_failure(
        self, client: Any, report: dict[str, Any], fake_magick: Any, programs: Any
    ) -> None:
        programs.on("magick", lambda cmd: (1, "", "falhou"))
        assert client.get("/api/triage/thumb", params={"path": "snes/b.png"}).status_code == 500


class TestExactRules:
    """Limites e mensagens exatas (mutação, WO-007 T2/T4)."""

    def _build(self, kind: str, params: dict[str, Any]) -> list[str]:
        return cj.CommandJobs(EventLog()).build_command(kind, params)

    def _refused(self, kind: str, params: dict[str, Any]) -> str:
        with pytest.raises(cj.CommandError) as info:
            self._build(kind, params)
        return str(info.value)

    @pytest.mark.parametrize(("key", "low", "high"), [("images", 1, 50), ("scale", 2, 4)])
    def test_bench_integer_limits(self, key: str, low: int, high: int) -> None:
        for ok in (low, high):
            assert self._build("upscale-bench", {key: ok})[-2:] == [f"--{key}", str(ok)]
        for bad in (low - 1, high + 1, True, "3", 2.5):
            assert self._refused("upscale-bench", {key: bad}) == (
                f"{key} deve ser um número inteiro entre {low} e {high}."
            )

    def test_tile_limits(self) -> None:
        assert self._build("upscale-bench", {"tiles": [0, 32, 4096]})[-2:] == [
            "--tiles",
            "0,32,4096",
        ]
        assert (
            self._refused("upscale-bench", {"tiles": [1]})
            == "tiles: 0 (automático) ou pelo menos 32."
        )
        assert (
            self._refused("upscale-bench", {"tiles": [31]})
            == "tiles: 0 (automático) ou pelo menos 32."
        )
        assert self._refused("upscale-bench", {"tiles": [4097]}) == (
            "tiles deve ser um número inteiro entre 0 e 4096."
        )
        assert self._refused("upscale-bench", {"tiles": ["x"]}).startswith("tiles deve ser")

    def test_models(self) -> None:
        assert self._build("upscale-bench", {"models": ["a", "b-1.x"]})[-2:] == [
            "--models",
            "a,b-1.x",
        ]
        for bad in (["../x"], "a", [1], ["ok", "-x"]):
            assert (
                self._refused("upscale-bench", {"models": bad})
                == "models: nomes de modelo inválidos."
            )

    def test_scan_exact_messages(self, tmp_path: Path) -> None:
        assert self._refused("catalog-scan", {"device": "pc"}) == "path: use um caminho absoluto."
        assert self._refused("catalog-scan", {"path": "rel", "device": "pc"}) == (
            "path: use um caminho absoluto."
        )
        missing = tmp_path / "falta"
        assert self._refused("catalog-scan", {"path": str(missing), "device": "pc"}) == (
            f"path: pasta não encontrada: {missing}"
        )
        a_file = tmp_path / "f.txt"
        a_file.write_text("x", encoding="utf-8")
        assert self._refused("catalog-scan", {"path": str(a_file), "device": "pc"}) == (
            f"path: pasta não encontrada: {a_file}"  # arquivo não vale como pasta
        )
        msg = "device: use letras, números, ponto, traço ou sublinhado (até 40)."
        for bad in ("", "-x", "a b", "x" * 41, None):
            assert self._refused("catalog-scan", {"path": str(tmp_path), "device": bad}) == msg
        assert (
            self._refused("catalog-scan", {"path": str(tmp_path), "device": "pc", "system": "../x"})
            == "system: nome inválido."
        )

    def test_scan_limits_and_flags(self, tmp_path: Path) -> None:
        base = {"path": str(tmp_path), "device": "x" * 40}
        assert self._build("catalog-scan", base)[5:] == [str(tmp_path), "--device", "x" * 40]
        for ok in (1, 16):
            assert self._build("catalog-scan", {**base, "threads": ok})[-2:] == [
                "--threads",
                str(ok),
            ]
        for bad in (0, 17):
            assert self._refused("catalog-scan", {**base, "threads": bad}) == (
                "threads deve ser um número inteiro entre 1 e 16."
            )
        only = self._build("catalog-scan", {**base, "full": True})
        assert only[-1] == "--full" and "--rescan" not in only and "--dry-run" not in only
        only = self._build("catalog-scan", {**base, "rescan": True})
        assert only[-1] == "--rescan" and "--full" not in only
        only = self._build("catalog-scan", {**base, "dry_run": True})
        assert only[-1] == "--dry-run" and "--full" not in only

    def test_dat_files(self, tmp_path: Path) -> None:
        files = []
        for n in range(11):
            f = tmp_path / f"{n}.dat"
            f.write_text("x", encoding="utf-8")
            files.append(str(f))
        one = self._build("catalog-import-dat", {"files": files[:1]})
        assert one == [sys.executable, "-m", "emupipeline", "catalog", "import-dat", files[0]]
        assert self._build("catalog-import-dat", {"files": files[:10]})[-10:] == files[:10]
        msg = "files: de 1 a 10 arquivos DAT."
        for bad in ([], files, "a.dat", None):
            assert self._refused("catalog-import-dat", {"files": bad}) == msg
        assert self._refused("catalog-import-dat", {"files": [str(tmp_path)]}) == (
            f"files: arquivo não encontrado: {tmp_path}"  # pasta não vale como arquivo
        )
        assert self._refused("catalog-import-dat", {"files": ["rel.dat"]}) == (
            "files: use um caminho absoluto."
        )


class TestJobDetails:
    def test_job_dict_and_events(self) -> None:
        import re
        import time

        events = EventLog()
        jobs = cj.CommandJobs(events)
        assert jobs.last is None and jobs.running is False
        before = time.time()
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc(["linha 1"])):
            job = jobs.start("upscale-bench", {})
            jobs.wait(5)
        assert re.fullmatch(r"cmd-\d{13}", job["id"])
        assert abs(int(job["id"][4:]) / 1000 - before) < 5
        assert (job["kind"], job["status"], job["finished"], job["returncode"]) == (
            "upscale-bench", "running", None, None,
        )  # fmt: skip
        assert before <= job["started"] <= time.time()
        assert jobs.last is not None
        assert (jobs.last["status"], jobs.last["returncode"]) == ("done", 0)
        assert jobs.last["finished"] >= jobs.last["started"]
        (line,) = [e for e in events.since(0) if e["type"] == "cmd"]
        assert (line["job"], line["line"]) == (job["id"], "linha 1")

    def test_blank_lines_are_not_events_and_the_right_edge_is_trimmed(self) -> None:
        events = EventLog()
        jobs = cj.CommandJobs(events)
        with patch(
            "emupipeline.core.exec.subprocess.Popen", return_value=_proc(["a  ", "", "  ", "b"])
        ):
            jobs.start("upscale-bench", {})
            jobs.wait(5)
        assert [e["line"] for e in events.since(0) if e["type"] == "cmd"] == ["a", "b"]

    def test_thread_is_named_and_daemon(self) -> None:
        jobs = cj.CommandJobs(EventLog())
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc([])):
            jobs.start("upscale-bench", {})
            thread = jobs._thread
            jobs.wait(5)
        assert thread is not None and thread.name == "emupipeline-command" and thread.daemon is True

    def test_second_start_message(self) -> None:
        jobs = cj.CommandJobs(EventLog())
        with patch.object(type(jobs), "running", True), pytest.raises(RuntimeError) as info:
            jobs.start("upscale-bench", {})
        assert str(info.value) == "Já existe um comando em andamento."

    def test_launch_failure_event_and_code(self) -> None:
        events = EventLog()
        jobs = cj.CommandJobs(events)
        with patch("emupipeline.core.exec.subprocess.Popen", side_effect=OSError("sem python")):
            job = jobs.start("upscale-bench", {})
            jobs.wait(5)
        (line,) = [e for e in events.since(0) if e["type"] == "cmd"]
        assert (line["job"], line["line"]) == (job["id"], "Não foi possível iniciar: sem python")
        assert jobs.last is not None
        assert (jobs.last["status"], jobs.last["returncode"]) == ("failed", -1)
        assert jobs.last["finished"] is not None

    def test_unknown_kind_message(self) -> None:
        with pytest.raises(cj.CommandError) as info:
            cj.CommandJobs(EventLog()).build_command("rm", {})
        assert str(info.value) == "Comando desconhecido: rm"
