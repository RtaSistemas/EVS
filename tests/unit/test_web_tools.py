"""Tests of the tool endpoints of the panel and of web/tools_jobs.py."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("fastapi", reason="the extra [web] is not installed")
pytest.importorskip("httpx", reason="httpx is not installed")

from fastapi.testclient import TestClient  # noqa: E402 — importorskip before the import

from emupipeline.tools.prefix import Prefix  # noqa: E402 — importorskip before the import
from emupipeline.web import tools_jobs as tj  # noqa: E402 — importorskip before the import
from emupipeline.web.runner import (  # noqa: E402 — importorskip before the import
    EventLog,
    JobManager,
)
from emupipeline.web.server import create_app  # noqa: E402 — importorskip before the import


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
        c.manager = manager  # type: ignore[attr-defined]  # — extra attribute on the TestClient of the test
        c.tool_jobs = c.app.state.tool_jobs  # type: ignore[attr-defined]  # — extra attribute on the TestClient of the test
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
        assert "-I" not in cmd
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
        # The Python of root runs isolated: no PYTHON*, no current folder, no site of the user.
        assert cmd[1:5] == [sys.executable, "-I", "-m", "emupipeline"]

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
        """In the PyInstaller binary, `<binary> -m emupipeline tools …` failed."""
        jobs = tj.ToolJobs(EventLog())
        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch("sys.frozen", True, create=True),
        ):
            cmd, _ = jobs.build_command("install", ["chdman"], "user")
        assert cmd[:4] == [sys.executable, "tools", "install", "chdman"]

    def test_system_install_refused_when_the_user_can_change_the_code(self, tmp_path: Any) -> None:
        """pkexec would run as root a Python/package that this user can change."""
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
        assert str(tmp_path / "venv") in msg and '"This user"' in msg
        assert "sudo emupipeline tools install ffmpeg --prefix system" in msg

    def test_user_install_does_not_look_at_the_code(self, tmp_path: Any) -> None:
        jobs = tj.ToolJobs(EventLog())
        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch.object(tj, "user_writable_code", return_value=[tmp_path]),
        ):
            assert jobs.build_command("install", ["chdman"], "user")[1] is False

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
            "loose line",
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
        assert tool_events[1]["msg"] == "loose line"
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
        assert any("password was cancelled" in m for m in msgs)
        assert jobs.last["status"] == "failed"

        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch("emupipeline.core.exec.subprocess.Popen", side_effect=OSError("no python")),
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
        assert any(m.startswith("Stopped:") for m in msgs)

    def test_cancel_a_stuck_install(self, tmp_path: Any) -> None:
        """A password window that was left open does not block the panel: Cancel ends it."""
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
        """A quick failure arrived before the "running", and the panel stayed busy."""
        events = EventLog()
        jobs = tj.ToolJobs(events)
        publish = events.publish

        def main_thread_is_slow(kind: str, **data: Any) -> Any:
            if kind == "toolsjob" and data["job"]["status"] == "running":
                jobs.wait(5)  # the scheduler lets the thread end first
            return publish(kind, **data)

        free = Prefix("user", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=free),
            patch.object(events, "publish", side_effect=main_thread_is_slow),
            patch("emupipeline.core.exec.subprocess.Popen", side_effect=OSError("no python")),
        ):
            job = jobs.start("install", ["chdman"], "user")
            jobs.wait(5)
        order = [e["job"]["status"] for e in events.since(0) if e["type"] == "toolsjob"]
        assert order == ["running", "failed"]
        assert job["status"] == "running"  # the published copy, not the job that the thread changes

    def test_cancel_before_the_process_exists_stops_it_once_it_starts(self, tmp_path: Any) -> None:
        """A Cancel immediately after the start (before the Popen) did nothing."""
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
            raise PermissionError("process of root")

        launch.proc.send_signal = refuse  # type: ignore[method-assign]  # — process of root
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
            patch("emupipeline.core.exec.subprocess.Popen", side_effect=OSError("no python")),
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
            r = client.post("/api/run", json={"steps": ["compare_folders"], "mode": "dry-run"})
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
        assert any(i["item"] == "System" for i in items)

    def test_steps_report_missing_tools(self, client: Any) -> None:
        with (
            patch("shutil.which", return_value=None),
            patch("emupipeline.tools.locate._config_value", return_value=None),
        ):
            steps = {s["id"]: s for s in client.get("/api/steps").json()["steps"]}
        assert [t["id"] for t in steps["optimize_videos"]["missing_tools"]] == ["ffmpeg"]
        assert steps["rom_manager"]["missing_tools"] == []  # enable_igir = false in the test
        assert steps["compare_folders"]["missing_tools"] == []
        # D13: ImageMagick and upscayl are mandatory for the image steps.
        assert [t["id"] for t in steps["convert_webp"]["missing_tools"]] == ["imagemagick"]
        assert [t["id"] for t in steps["upscale_images"]["missing_tools"]] == [
            "imagemagick",
            "upscayl",
        ]
        assert steps["organize_images"]["missing_tools"] == []
        assert steps["generate_metadata"]["missing_tools"] == []


class FakeFS:
    """Simulated stat/access: owner and write permission for each path (the rest is of root)."""

    def __init__(
        self,
        owners: dict[str, int] | None = None,
        writable: set[str] | None = None,
        missing: set[str] | None = None,
    ) -> None:
        self.owners = {Path(k): v for k, v in (owners or {}).items()}
        self.writable = {Path(p) for p in writable or set()}
        self.missing = {Path(p) for p in missing or set()}

    def stat(self, path: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(path) in self.missing:
            raise FileNotFoundError(path)
        return MagicMock(st_uid=self.owners.get(Path(path), 0))

    def access(self, path: Any, mode: int) -> bool:
        assert mode == tj.os.W_OK
        return Path(path) in self.writable


@pytest.fixture
def secure_path(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Installs a FakeFS and a false Python/package; returns a function that configures it."""
    import emupipeline

    def setup(
        exe: str,
        package: str = "/usr/lib/python3/dist-packages/emupipeline",
        path: list[str] | None = None,
        user_site: str = "/nonexistent-user/.local/lib/site-packages",
        **fs: Any,
    ) -> FakeFS:
        fake = FakeFS(**fs)
        monkeypatch.setattr(tj.os, "stat", fake.stat)
        monkeypatch.setattr(tj.os, "access", fake.access)
        monkeypatch.setattr(tj.sys, "executable", exe)
        monkeypatch.setattr(emupipeline, "__file__", f"{package}/__init__.py")
        default = ["/usr/bin", "/usr/lib/python3.13", str(Path(package).parent)]
        monkeypatch.setattr(tj.sys, "path", default if path is None else path)
        monkeypatch.setattr("site.getusersitepackages", lambda: user_site)
        return fake

    return setup


class TestSecurePath:
    """What runs as root: each folder up to the root is of root, and this user cannot write to it."""

    def test_root_owned_system_install_is_accepted(self, secure_path: Any) -> None:
        secure_path("/usr/bin/python3", writable={"/home/u/after"})
        tj.sys.path.append("/home/u/after")  # after the package: never read before it
        assert tj.user_writable_code() == []

    def test_root_owned_venv_inside_a_writable_home_is_refused(self, secure_path: Any) -> None:
        """The folder above the venv is of the user: they can rename the venv and put a different
        one there."""
        secure_path(
            "/home/u/venv/bin/python",
            package="/home/u/venv/lib/site-packages/emupipeline",
            writable={"/home/u"},
        )
        assert tj.user_writable_code() == [Path("/home/u")]

    def test_parent_not_owned_by_root_is_refused(self, secure_path: Any) -> None:
        secure_path("/opt/emu/bin/python", owners={"/opt/emu": 1000})
        assert tj.user_writable_code() == [Path("/opt/emu")]

    def test_package_parent_writable_is_refused(self, secure_path: Any) -> None:
        secure_path("/usr/bin/python3", package="/srv/py/emupipeline", writable={"/srv"})
        assert tj.user_writable_code() == [Path("/srv")]

    def test_sticky_world_writable_tmp_counts_as_unsafe(self, secure_path: Any) -> None:
        """The temporary folder is of root, but all users can write to it: a package there is not
        safe."""
        tmp = "/tmp"  # noqa: S108 — only the name (FakeFS): nothing is made
        secure_path("/usr/bin/python3", package=f"{tmp}/x/emupipeline", writable={tmp})
        assert tj.user_writable_code() == [Path(tmp)]

    def test_search_path_ahead_of_the_package_is_checked(self, secure_path: Any) -> None:
        """A writable folder before the package in sys.path can replace any import of root."""
        secure_path(
            "/usr/bin/python3",
            path=["/script", "/srv/evil", "/usr/lib/python3/dist-packages"],
            writable={"/srv/evil"},
        )
        assert tj.user_writable_code() == [Path("/srv/evil")]

    def test_entries_the_root_python_never_reads_are_ignored(self, secure_path: Any) -> None:
        """sys.path[0] (the command runs with -I) and the site-packages of this user."""
        secure_path(
            "/usr/bin/python3",
            path=["/home/u", "/home/u/.local/site", "/usr/lib/python3/dist-packages"],
            user_site="/home/u/.local/site",
            writable={"/home/u", "/home/u/.local/site"},
        )
        assert tj.user_writable_code() == []

    def test_package_missing_from_search_path_checks_every_entry(self, secure_path: Any) -> None:
        secure_path("/usr/bin/python3", path=["/x", "/srv/a", "/srv/b"], writable={"/srv/b"})
        assert tj.user_writable_code() == [Path("/srv/b")]

    def test_missing_paths_are_left_to_their_parents(self, secure_path: Any) -> None:
        secure_path("/opt/py/bin/python", missing={"/opt/py/bin/python"}, owners={"/x": 5})
        assert tj.user_writable_code() == []

    def test_frozen_binary_checks_only_the_binary_and_its_parents(
        self, secure_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("sys.frozen", True, raising=False)
        secure_path(
            "/opt/emu/emupipeline",
            package="/srv/emupipeline",
            writable={"/opt/emu/emupipeline", "/srv"},
        )
        assert tj.user_writable_code() == [Path("/opt/emu/emupipeline")]

    def test_frozen_elevated_command_has_no_python_flag(self, tmp_path: Any) -> None:
        jobs = tj.ToolJobs(EventLog())
        locked = Prefix("system", tmp_path / "t", tmp_path / "b")
        with (
            patch.object(tj, "resolve_prefix", return_value=locked),
            patch.object(Prefix, "needs_root", new=True),
            patch.object(tj.os, "geteuid", return_value=1000),
            patch.object(tj, "privilege_helper", return_value="/usr/bin/pkexec"),
            patch.object(tj, "user_writable_code", return_value=[]),
            patch("sys.frozen", True, create=True),
        ):
            cmd, _ = jobs.build_command("install", ["ffmpeg"], "system")
        assert cmd[:3] == ["/usr/bin/pkexec", sys.executable, "tools"]
