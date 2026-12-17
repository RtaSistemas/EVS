"""Testes dos endpoints de ferramentas do painel e de web/tools_jobs.py."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("fastapi", reason="extra [web] não instalado")
pytest.importorskip("httpx", reason="httpx não instalado")

from fastapi.testclient import TestClient  # noqa: E402 — importorskip antes do import

from emupipeline.tools.prefix import Prefix  # noqa: E402 — importorskip antes do import
from emupipeline.web import tools_jobs as tj  # noqa: E402 — importorskip antes do import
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
        c.tool_jobs = c.app.state.tool_jobs  # type: ignore[attr-defined]  # — atributo extra no TestClient do teste
        yield c
    c.tool_jobs.wait(5)


class TestToolJobs:
    def test_command_for_user_prefix(self, tmp_path: Any) -> None:
        jobs = tj.ToolJobs(EventLog())
        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with patch.object(tj, "resolve_prefix", return_value=free):
            cmd, elevate = jobs.build_command("install", ["chdman"], "user", force=True)
        assert elevate is False
        assert cmd[1:6] == ["-m", "emupipeline", "tools", "install", "chdman"]
        assert {"--json", "--yes", "--force"} <= set(cmd)

    def test_system_prefix_uses_pkexec(self, tmp_path: Any) -> None:
        jobs = tj.ToolJobs(EventLog())
        locked = Prefix("system", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=locked),
            patch.object(Prefix, "needs_root", new=True),
            patch.object(tj.os, "geteuid", return_value=1000),
            patch.object(tj, "privilege_helper", return_value="/usr/bin/pkexec"),
            patch.object(tj, "user_writable_code", return_value=[]),
        ):
            cmd, elevate = jobs.build_command("install", ["ffmpeg"], "system")
        assert elevate and cmd[0] == "/usr/bin/pkexec"

    def test_system_prefix_without_pkexec_is_refused(self, tmp_path: Any) -> None:
        jobs = tj.ToolJobs(EventLog())
        locked = Prefix("system", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=locked),
            patch.object(Prefix, "needs_root", new=True),
            patch.object(tj.os, "geteuid", return_value=1000),
            patch.object(tj, "privilege_helper", return_value=None),
            pytest.raises(tj.ToolJobError, match="sudo"),
        ):
            jobs.build_command("install", ["ffmpeg"], "system")

    def test_frozen_binary_runs_itself_without_dash_m(self, tmp_path: Any) -> None:
        """No binário do PyInstaller, `<binário> -m emupipeline tools …` falhava."""
        jobs = tj.ToolJobs(EventLog())
        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch("sys.frozen", True, create=True),
        ):
            cmd, _ = jobs.build_command("install", ["chdman"], "user")
        assert cmd[:4] == [sys.executable, "tools", "install", "chdman"]

    def test_system_install_refused_when_the_user_can_change_the_code(self, tmp_path: Any) -> None:
        """O pkexec rodaria como root um Python/pacote que este usuário pode alterar."""
        jobs = tj.ToolJobs(EventLog())
        locked = Prefix("system", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=locked),
            patch.object(Prefix, "needs_root", new=True),
            patch.object(tj.os, "geteuid", return_value=1000),
            patch.object(tj, "privilege_helper", return_value="/usr/bin/pkexec"),
            patch.object(tj, "user_writable_code", return_value=[tmp_path / "venv"]),
            pytest.raises(tj.ToolJobError) as refused,
        ):
            jobs.build_command("install", ["ffmpeg"], "system")
        msg = str(refused.value)
        assert str(tmp_path / "venv") in msg and '"Este usuário"' in msg
        assert "sudo emupipeline tools install ffmpeg --prefix system" in msg

    def test_user_install_does_not_look_at_the_code(self, tmp_path: Any) -> None:
        jobs = tj.ToolJobs(EventLog())
        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch.object(tj, "user_writable_code", return_value=[tmp_path]),
        ):
            assert jobs.build_command("install", ["chdman"], "user")[1] is False

    def test_writable_code_of_the_installed_package(self, tmp_path: Any) -> None:
        import emupipeline

        python = tmp_path / "bin" / "python3"
        python.parent.mkdir()
        python.write_text("", encoding="utf-8")
        package = Path(emupipeline.__file__).resolve().parent
        candidates = [python, python.parent, package, package.parent]
        for writable in candidates:
            with (
                patch.object(tj.sys, "executable", str(python)),
                patch.object(tj.os, "access", side_effect=lambda p, mode, w=writable: Path(p) == w),
            ):
                assert tj.user_writable_code() == [writable]
        with (
            patch.object(tj.sys, "executable", str(python)),
            patch.object(tj.os, "access", return_value=False) as access,
        ):
            assert tj.user_writable_code() == []
        assert {c.args[1] for c in access.call_args_list} == {tj.os.W_OK}

    def test_writable_code_of_the_frozen_binary(self, tmp_path: Any) -> None:
        binary = tmp_path / "dist" / "emupipeline"
        binary.parent.mkdir()
        binary.write_text("", encoding="utf-8")
        for writable in (binary, binary.parent):
            with (
                patch.object(tj.sys, "executable", str(binary)),
                patch("sys.frozen", True, create=True),
                patch.object(tj.os, "access", side_effect=lambda p, mode, w=writable: Path(p) == w),
            ):
                assert tj.user_writable_code() == [writable]
        with (
            patch.object(tj.sys, "executable", str(binary)),
            patch("sys.frozen", True, create=True),
            patch.object(tj.os, "access", return_value=True),
        ):
            assert tj.user_writable_code() == [binary, binary.parent]  # sem o pacote

    def test_invalid_requests(self) -> None:
        jobs = tj.ToolJobs(EventLog())
        with pytest.raises(tj.ToolJobError):
            jobs.build_command("explode", ["ffmpeg"], "user")
        with pytest.raises(tj.ToolJobError):
            jobs.build_command("install", [], "user")
        with pytest.raises(tj.ToolJobError):
            jobs.build_command("install", ["nope"], "user")

    def test_events_are_relayed(self, tmp_path: Any) -> None:
        events = EventLog()
        jobs = tj.ToolJobs(events)
        lines = [
            json.dumps({"type": "start", "tool": "chdman", "version": "1"}),
            "linha solta",
            json.dumps({"type": "done", "tool": "chdman", "version": "1"}),
        ]
        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc(lines)),
        ):
            jobs.start("install", ["chdman"], "user")
            jobs.wait(5)
        tool_events = [e["event"] for e in events.since(0) if e["type"] == "tool"]
        assert [e["type"] for e in tool_events] == ["start", "log", "done"]
        assert tool_events[1]["msg"] == "linha solta"
        assert jobs.last["status"] == "done"

    def test_pkexec_cancel_and_launch_failure(self, tmp_path: Any) -> None:
        events = EventLog()
        jobs = tj.ToolJobs(events)
        locked = Prefix("system", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=locked),
            patch.object(Prefix, "needs_root", new=True),
            patch.object(tj.os, "geteuid", return_value=1000),
            patch.object(tj, "privilege_helper", return_value="/usr/bin/pkexec"),
            patch.object(tj, "user_writable_code", return_value=[]),
            patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc([], code=126)),
        ):
            jobs.start("install", ["ffmpeg"], "system")
            jobs.wait(5)
        msgs = [e["event"].get("msg", "") for e in events.since(0) if e["type"] == "tool"]
        assert any("Senha cancelada" in m for m in msgs)
        assert jobs.last["status"] == "failed"

        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch("emupipeline.core.exec.subprocess.Popen", side_effect=OSError("sem python")),
        ):
            jobs.start("install", ["chdman"], "user")
            jobs.wait(5)
        assert jobs.last["status"] == "failed"

    def test_a_forgotten_password_window_is_closed(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from emupipeline.web import idle
        from tests.unit.test_web_commands import _BlockingProc

        monkeypatch.setattr(idle, "TOOLS_IDLE_S", 0.05)
        events = EventLog()
        jobs = tj.ToolJobs(events)
        proc = _BlockingProc()
        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch("emupipeline.core.exec.subprocess.Popen", return_value=proc),
        ):
            jobs.start("install", ["chdman"], "user")
            jobs.wait(5)
        assert proc.terminated and jobs.last["status"] == "failed"
        msgs = [e["event"].get("msg", "") for e in events.since(0) if e["type"] == "tool"]
        assert any(m.startswith("Parado:") for m in msgs)

    def test_cancel_a_stuck_install(self, tmp_path: Any) -> None:
        """Janela de senha esquecida aberta não prende o painel: Cancelar encerra."""
        from tests.unit.test_web_commands import _BlockingProc

        events = EventLog()
        jobs = tj.ToolJobs(events)
        proc = _BlockingProc()
        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch("emupipeline.core.exec.subprocess.Popen", return_value=proc),
        ):
            jobs.start("install", ["chdman"], "user")
            for _ in range(200):
                if any(e["type"] == "tool" for e in events.since(0)):
                    break
                proc.stopped.wait(0.01)
            assert jobs.cancel() is True
            jobs.wait(5)
        assert proc.terminated and jobs.last["status"] == "cancelled"
        assert jobs.cancel() is False


class TestJobLifecycle:
    def test_running_is_published_before_the_job_can_end(self, tmp_path: Any) -> None:
        """Uma falha rápida chegava antes do "running" e o painel ficava ocupado."""
        events = EventLog()
        jobs = tj.ToolJobs(events)
        publish = events.publish

        def main_thread_is_slow(kind: str, **data: Any) -> Any:
            if kind == "toolsjob" and data["job"]["status"] == "running":
                jobs.wait(5)  # o agendador deixa a thread terminar primeiro
            return publish(kind, **data)

        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch.object(events, "publish", side_effect=main_thread_is_slow),
            patch("emupipeline.core.exec.subprocess.Popen", side_effect=OSError("sem python")),
        ):
            job = jobs.start("install", ["chdman"], "user")
            jobs.wait(5)
        order = [e["job"]["status"] for e in events.since(0) if e["type"] == "toolsjob"]
        assert order == ["running", "failed"]
        assert job["status"] == "running"  # a cópia publicada, não o job que a thread muda

    def test_cancel_before_the_process_exists_stops_it_once_it_starts(self, tmp_path: Any) -> None:
        """Cancelar logo depois de iniciar (antes do Popen) não fazia nada."""
        import signal

        from tests.unit.test_web_commands import SlowLaunch

        jobs = tj.ToolJobs(EventLog())
        launch = SlowLaunch()
        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch("emupipeline.core.exec.subprocess.Popen", side_effect=launch),
        ):
            jobs.start("install", ["chdman"], "user")
            launch.called.wait(5)
            assert jobs.cancel() is True
            launch.go.set()
            jobs.wait(5)
        assert launch.proc.signals == [signal.SIGINT]
        assert jobs.last is not None and jobs.last["status"] == "cancelled"
        assert jobs.cancel() is False

    def test_an_early_cancel_that_cannot_signal_reports_the_real_end(self, tmp_path: Any) -> None:
        from tests.unit.test_web_commands import SlowLaunch

        jobs = tj.ToolJobs(EventLog())
        launch = SlowLaunch()

        def refuse(sig: int) -> None:
            launch.proc.stopped.set()
            raise PermissionError("processo de root")

        launch.proc.send_signal = refuse  # type: ignore[method-assign]  # — processo de root
        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch("emupipeline.core.exec.subprocess.Popen", side_effect=launch),
        ):
            jobs.start("install", ["chdman"], "user")
            launch.called.wait(5)
            assert jobs.cancel() is True
            launch.go.set()
            jobs.wait(5)
        assert jobs.last is not None and jobs.last["status"] == "done"

    def test_a_launch_failure_leaves_nothing_to_cancel(self, tmp_path: Any) -> None:
        jobs = tj.ToolJobs(EventLog())
        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch("emupipeline.core.exec.subprocess.Popen", side_effect=OSError("sem python")),
        ):
            jobs.start("install", ["chdman"], "user")
            jobs.wait(5)
        assert jobs.cancel() is False


class TestEndpoints:
    def test_tools_list(self, client: Any) -> None:
        data = client.get("/api/tools").json()
        ids = {t["id"] for t in data["tools"]}
        assert {"ffmpeg", "chdman", "wine"} <= ids
        assert set(data["prefix"]["options"]) == {"user", "system"}
        assert data["prefix"]["default"] in ("user", "system")

    def test_plan(self, client: Any) -> None:
        from emupipeline.tools.sources import Release

        rel = Release("chdman", "0.289.0", "https://r/c.tgz", "c.tgz", "npm")
        with patch("emupipeline.tools.installer.latest_release", return_value=rel):
            data = client.post(
                "/api/tools/plan", json={"tools": ["chdman", "wine", "nope"], "prefix": "user"}
            ).json()
        assert data["plans"][0]["version"] == "0.289.0"
        assert {e["tool"] for e in data["errors"]} == {"wine", "nope"}

    def test_run_and_busy(self, client: Any) -> None:
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc([])):
            r = client.post("/api/tools/run", json={"tools": ["chdman"], "prefix": "user"})
            assert r.status_code == 202
            client.tool_jobs.wait(5)
        with patch.object(tj.ToolJobs, "running", new=True):
            r = client.post("/api/run", json={"steps": ["kpi_report"], "mode": "dry-run"})
            assert r.status_code == 409
            r = client.post("/api/tools/run", json={"tools": ["chdman"], "prefix": "user"})
            assert r.status_code == 409

    def test_run_refused_while_pipeline_runs(self, client: Any) -> None:
        with patch.object(JobManager, "running", new=True):
            r = client.post("/api/tools/run", json={"tools": ["chdman"], "prefix": "user"})
        assert r.status_code == 409

    def test_run_bad_request(self, client: Any) -> None:
        r = client.post("/api/tools/run", json={"tools": ["nope"], "prefix": "user"})
        assert r.status_code == 400

    def test_doctor(self, client: Any) -> None:
        items = client.get("/api/tools/doctor").json()["items"]
        assert any(i["item"] == "Sistema" for i in items)

    def test_steps_report_missing_tools(self, client: Any) -> None:
        with (
            patch("shutil.which", return_value=None),
            patch("emupipeline.tools.locate._config_value", return_value=None),
        ):
            steps = {s["id"]: s for s in client.get("/api/steps").json()["steps"]}
        assert [t["id"] for t in steps["optimize_videos"]["missing_tools"]] == ["ffmpeg"]
        assert steps["rom_manager"]["missing_tools"] == []  # enable_igir = false no teste
        assert steps["kpi_report"]["missing_tools"] == []
        # D13: ImageMagick e upscayl são obrigatórios para os steps de imagem.
        assert [t["id"] for t in steps["convert_webp"]["missing_tools"]] == ["imagemagick"]
        assert [t["id"] for t in steps["upscale_images"]["missing_tools"]] == [
            "imagemagick",
            "upscayl",
        ]
        assert steps["organize_images"]["missing_tools"] == []
        assert steps["generate_metadata"]["missing_tools"] == []
