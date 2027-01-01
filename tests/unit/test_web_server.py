"""
Tests for emupipeline.web.server (API of the web panel).

They use the TestClient of FastAPI. Skipped if the extra [web] is not installed.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

pytest.importorskip("fastapi", reason="the extra [web] is not installed")
pytest.importorskip("httpx", reason="httpx is not installed")

from fastapi.testclient import TestClient  # noqa: E402 — importorskip before the import

from emupipeline.web.runner import (  # noqa: E402 — importorskip before the import
    JobManager,
)
from emupipeline.web.server import create_app  # noqa: E402 — importorskip before the import


@pytest.fixture
def client(config_factory) -> Any:
    config_factory()
    manager = JobManager()
    with TestClient(create_app(manager)) as c:
        c.manager = manager  # type: ignore[attr-defined]  # — extra attribute on the TestClient of the test
        yield c
    manager.wait(5)


# ---------------------------------------------------------------------------
# Information
# ---------------------------------------------------------------------------


class TestInfo:
    def test_info_reports_config_and_paths(self, client, tmp_project: Path) -> None:
        data = client.get("/api/info").json()
        assert data["config_error"] is None
        assert data["configured"] is True
        assert "settings.db (version " in data["config_origin"]
        assert data["threads"] == 2
        paths = {p["key"]: p for p in data["paths"]}
        assert paths["input_roms"]["status"] == "ok"
        assert paths["dat_file"]["status"] == "missing"
        assert paths["output_xml"]["status"] == "pending"

    def test_an_output_folder_is_not_reported_as_a_problem(self, client, tmp_project: Path) -> None:
        """The program makes the output folder: red there looked like a configuration error."""
        import shutil

        shutil.rmtree(tmp_project / "output")
        paths = {p["key"]: p["status"] for p in client.get("/api/info").json()["paths"]}
        outputs = {key: status for key, status in paths.items() if key.startswith("output_")}
        assert len(outputs) == 5 and set(outputs.values()) == {"pending"}
        assert paths["images"] == "missing"

    def test_info_without_config_reports_error(self, client) -> None:
        with patch("emupipeline.web.server._load_cfg", return_value=(None, "no config")):
            data = client.get("/api/info").json()
        assert data["config_error"] == "no config"
        assert data["paths"] == []

    def test_info_without_any_config_says_not_configured(
        self, client, tmp_path: Path, monkeypatch
    ) -> None:
        """Without a configuration the panel opens on the Settings screen (EVS-WO-006)."""
        from emupipeline.core.config import reset_config

        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        reset_config()
        data = client.get("/api/info").json()
        assert data["configured"] is False
        assert "Settings" in data["config_error"]

    def test_steps_lists_all_registered_steps(self, client) -> None:
        data = client.get("/api/steps").json()
        ids = {s["id"] for s in data["steps"]}
        assert {"dat_split", "compare_folders", "image_normalize"} <= ids
        assert "clean_originals" not in ids  # step 14 was removed (EVS-WO-005)

    def test_in_place_steps_say_where_the_old_file_goes(self, client) -> None:
        steps = {s["id"]: s for s in client.get("/api/steps").json()["steps"]}
        for step_id in ("convert_webp", "upscale_images", "image_presets", "image_normalize",
                        "optimize_videos"):  # fmt: skip
            assert any(".emupipeline-original" in w for w in steps[step_id]["warnings"]), step_id
        assert steps["compare_folders"]["warnings"] == []
        (dats,) = steps["dat_split"]["warnings"]  # it writes DATs, not "ROMs, pictures, and videos"
        assert "DATs" in dats and ".emupipeline-original" in dats
        (roms,) = steps["rom_manager"]["warnings"]
        assert "only read" in roms and ".emupipeline-original" in roms

    def test_a_step_says_which_input_it_lacks(self, client, tmp_project: Path) -> None:
        import shutil

        def lacks() -> dict[str, list[str]]:
            steps = client.get("/api/steps").json()["steps"]
            return {s["id"]: [m["key"] for m in s["missing_paths"]] for s in steps}

        assert lacks()["rom_manager"] == ["paths.dat_file"]
        shutil.rmtree(tmp_project / "source" / "roms")
        assert lacks()["rom_manager"] == ["paths.input_roms", "paths.dat_file"]
        assert lacks()["ports_launchers"] == ["ports.source_dir"]  # not configured
        labels = {s["id"]: s["missing_paths"] for s in client.get("/api/steps").json()["steps"]}
        assert labels["dat_split"] == [{"key": "paths.dat_file", "label": "Master DAT"}]

    def test_every_step_input_is_a_real_field(self) -> None:
        from emupipeline.core.config_labels import LABELS
        from emupipeline.core.registry import autodiscover, get_all_steps

        autodiscover()
        needs = {cls.meta.id: cls.meta.needs for cls in get_all_steps().values()}
        assert all(needs.values()), needs
        assert {key for keys in needs.values() for key in keys} <= set(LABELS)

    def test_env_lists_tools(self, client) -> None:
        with patch("shutil.which", return_value=None):
            data = client.get("/api/env").json()
        names = {t["name"] for t in data["tools"]}
        assert {"ffmpeg", "igir"} <= names
        assert data["critical"] is True  # ffmpeg is mandatory and was not found
        upscayl = next(t for t in data["tools"] if t["name"] == "upscayl")
        assert upscayl["needed_for"] == "Enlarge pictures"  # the name of the screen

    def test_reload_config(self, client) -> None:
        r = client.post("/api/config/reload")
        assert r.status_code == 200
        assert r.json()["reloaded"] is True


# ---------------------------------------------------------------------------
# Settings (EVS-WO-006)
# ---------------------------------------------------------------------------


class TestSettings:
    def test_read_has_values_defaults_and_schema(self, client) -> None:
        from emupipeline.core import settings

        data = client.get("/api/settings").json()
        assert data["revision"] == settings.current().id
        assert data["values"]["videos"]["crf"] == 28  # what is saved
        assert data["effective"]["scan"]["recursive"] is True  # what is valid (with defaults)
        crf = data["schema"]["$defs"]["VideosConfig"]["properties"]["crf"]
        assert (crf["minimum"], crf["maximum"]) == (0, 51)
        assert "global" in data["schema"]["properties"]

    def test_save_makes_a_new_version_and_reloads(self, client) -> None:
        from emupipeline.core import settings
        from emupipeline.core.config import get_config

        before = client.get("/api/settings").json()
        values = before["values"]
        values["videos"]["crf"] = 22
        r = client.post("/api/settings", json={"values": values, "expected": before["revision"]})
        assert r.status_code == 200
        assert r.json()["revision"] == before["revision"] + 1
        assert settings.current().source == "panel"
        assert get_config().get("videos", "crf") == 22  # next runs

    @pytest.mark.parametrize("route", ["save", "restore", "reload"])
    def test_new_config_is_applied_under_the_start_lock(self, client, route: str) -> None:
        """A task that started in the middle would have its log handlers closed."""
        from emupipeline.core import settings

        held: list[bool] = []
        lock = client.app.state.start_lock
        before = client.get("/api/settings").json()
        with patch(
            "emupipeline.core.logger.reset_loggers",
            side_effect=lambda: held.append(lock.locked()),
        ):
            if route == "save":
                payload = {"values": before["values"], "expected": before["revision"]}
                r = client.post("/api/settings", json=payload)
            elif route == "restore":
                revision = settings.current().id  # type: ignore[union-attr]  # — already saved
                r = client.post("/api/settings/restore", json={"revision": revision})
            else:
                r = client.post("/api/config/reload")
        assert r.status_code == 200 and held == [True]
        assert not lock.locked()

    def test_invalid_comes_back_field_by_field(self, client) -> None:
        before = client.get("/api/settings").json()
        values = before["values"]
        values["videos"]["crf"] = 99
        values["paths"]["images"] = "/"
        r = client.post("/api/settings", json={"values": values, "expected": before["revision"]})
        assert r.status_code == 422
        fields = {e["field"] for e in r.json()["errors"]}
        assert fields == {"videos.crf"}  # the schema refuses before the path guards
        assert client.get("/api/settings").json()["revision"] == before["revision"]

    def test_bad_breaker_override_is_refused_field_by_field(self, client) -> None:
        before = client.get("/api/settings").json()
        values = before["values"]
        values.setdefault("safety", {})["breaker"] = {
            "steps": {"optimize_videos": {"max_consecutive_errors": "x"}}
        }
        r = client.post("/api/settings", json={"values": values, "expected": before["revision"]})
        assert r.status_code == 422
        fields = {e["field"] for e in r.json()["errors"]}
        assert fields == {"safety.breaker.steps.optimize_videos.max_consecutive_errors"}

    def test_someone_else_saved_first(self, client) -> None:
        before = client.get("/api/settings").json()
        body = {"values": before["values"], "expected": before["revision"]}
        assert client.post("/api/settings", json=body).status_code == 200
        r = client.post(
            "/api/settings", json=body
        )  # same version that was read: a different save came first
        assert r.status_code == 409

    def test_first_save_on_an_empty_database(self, client, tmp_path: Path, monkeypatch) -> None:
        from emupipeline.core.config import reset_config

        values = client.get("/api/settings").json()["values"]
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        reset_config()
        empty = client.get("/api/settings").json()
        assert (empty["revision"], empty["values"], empty["effective"]) == (None, {}, None)
        r = client.post("/api/settings", json={"values": values, "expected": 0})
        assert r.status_code == 200 and r.json()["revision"] == 1
        assert client.get("/api/info").json()["configured"] is True

    def test_history_revision_and_restore(self, client) -> None:
        first = client.get("/api/settings").json()
        values = first["values"]
        values["videos"]["crf"] = 30
        client.post("/api/settings", json={"values": values, "expected": first["revision"]})
        history = client.get("/api/settings/history").json()["revisions"]
        assert [h["source"] for h in history[:2]] == ["panel", "test"]
        old = client.get(f"/api/settings/revision/{first['revision']}").json()
        assert old["values"]["videos"]["crf"] == 28
        r = client.post("/api/settings/restore", json={"revision": first["revision"]})
        assert r.status_code == 200
        assert client.get("/api/settings").json()["values"]["videos"]["crf"] == 28

    def test_unknown_revision(self, client) -> None:
        assert client.get("/api/settings/revision/999").status_code == 404
        assert client.post("/api/settings/restore", json={"revision": 999}).status_code == 404

    def test_save_from_other_origin_is_refused(self, client) -> None:
        r = client.post(
            "/api/settings", json={"values": {}}, headers={"Origin": "https://evil.example"}
        )
        assert r.status_code == 403


class TestFolderPicker:
    """Select a folder in the panel: it lists only subfolders, without the hidden ones."""

    def test_lists_subfolders(self, client, tmp_path: Path) -> None:
        root = tmp_path / "select"
        for sub in ("roms", "Bios", ".hidden"):
            (root / sub).mkdir(parents=True)
        (root / "file.txt").write_text("x", encoding="utf-8")
        data = client.get("/api/fs/dirs", params={"path": str(root)}).json()
        assert data["path"] == str(root)
        assert data["parent"] == str(tmp_path)
        assert data["dirs"] == ["Bios", "roms"]

    def test_files_and_hidden_are_opt_in(self, client, tmp_path: Path) -> None:
        root = tmp_path / "choice2"
        (root / "folder").mkdir(parents=True)
        (root / ".hidden").mkdir()
        (root / "a.dat").write_text("x", encoding="utf-8")
        plain = client.get("/api/fs/dirs", params={"path": str(root)}).json()
        assert "files" not in plain and plain["dirs"] == ["folder"]
        full = client.get(
            "/api/fs/dirs", params={"path": str(root), "files": "true", "hidden": "true"}
        ).json()
        assert full["dirs"] == [".hidden", "folder"] and full["files"] == ["a.dat"]

    def test_make_a_folder(self, client, tmp_path: Path) -> None:
        r = client.post("/api/fs/mkdir", json={"parent": str(tmp_path), "name": "New"})
        assert r.status_code == 200 and (tmp_path / "New").is_dir()
        assert (
            client.post("/api/fs/mkdir", json={"parent": str(tmp_path), "name": "New"}).status_code
            == 409
        )
        assert (
            client.post("/api/fs/mkdir", json={"parent": str(tmp_path), "name": "../x"}).status_code
            == 400
        )

    def test_make_a_folder_from_other_origin_is_refused(self, client, tmp_path: Path) -> None:
        r = client.post(
            "/api/fs/mkdir",
            json={"parent": str(tmp_path), "name": "x"},
            headers={"Origin": "https://evil.example"},
        )
        assert r.status_code == 403 and not (tmp_path / "x").exists()

    def test_shortcuts_start_with_the_home(self, client) -> None:
        first = client.get("/api/fs/shortcuts").json()["shortcuts"][0]
        assert first == {"label": "Home", "path": str(Path.home())}

    def test_default_is_home(self, client) -> None:
        assert client.get("/api/fs/dirs").json()["path"] == str(Path.home())

    def test_missing_folder(self, client, tmp_path: Path) -> None:
        r = client.get("/api/fs/dirs", params={"path": str(tmp_path / "no")})
        assert r.status_code == 404

    def test_relative_path_refused(self, client) -> None:
        assert client.get("/api/fs/dirs", params={"path": "roms"}).status_code == 400


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------


class TestRun:
    def test_run_starts_job_and_status_reports_it(self, client) -> None:
        r = client.post("/api/run", json={"steps": ["compare_folders"], "mode": "dry-run"})
        assert r.status_code == 202
        client.manager.wait(5)
        status = client.get("/api/status").json()
        assert status["job"]["status"] == "done"
        assert status["running"] is False

    def test_reverify_is_passed_to_the_job(self, client) -> None:
        r = client.post(
            "/api/run", json={"steps": ["compare_folders"], "mode": "dry-run", "reverify": True}
        )
        assert r.status_code == 202 and r.json()["job"]["reverify"] is True
        client.manager.wait(5)

    def test_unknown_step_is_bad_request(self, client) -> None:
        r = client.post("/api/run", json={"steps": ["nope"], "mode": "dry-run"})
        assert r.status_code == 400
        assert "Unknown" in r.json()["detail"]

    def test_invalid_mode_is_validation_error(self, client) -> None:
        r = client.post("/api/run", json={"steps": ["compare_folders"], "mode": "turbo"})
        assert r.status_code == 422

    def test_busy_returns_409(self, client) -> None:
        with patch.object(JobManager, "running", new=True):
            r = client.post("/api/run", json={"steps": ["compare_folders"], "mode": "dry-run"})
        assert r.status_code == 409

    def test_reload_refused_while_running(self, client) -> None:
        with patch.object(JobManager, "running", new=True):
            assert client.post("/api/config/reload").status_code == 409

    def test_run_without_config_is_bad_request(self, client) -> None:
        with patch("emupipeline.web.server._load_cfg", return_value=(None, "no config")):
            r = client.post("/api/run", json={"steps": ["compare_folders"], "mode": "dry-run"})
        assert r.status_code == 400

    def test_cancel_without_job(self, client) -> None:
        assert client.post("/api/cancel").json() == {"cancelled": False}

    def test_body_must_be_json(self, client) -> None:
        r = client.post(
            "/api/run",
            content='{"steps":["compare_folders"]}',
            headers={"Content-Type": "text/plain"},
        )
        assert r.status_code == 422


# ---------------------------------------------------------------------------
# Events (SSE)
# ---------------------------------------------------------------------------


class TestEvents:
    def test_events_stream_contains_job_events(self, client) -> None:
        client.post("/api/run", json={"steps": ["compare_folders"], "mode": "dry-run"})
        client.manager.wait(5)
        r = client.get("/api/events", params={"follow": "false"})
        assert r.headers["content-type"].startswith("text/event-stream")
        assert "event: job" in r.text
        assert "event: step" in r.text
        assert "event: log" in r.text

    def test_last_event_id_skips_old_events(self, client) -> None:
        client.post("/api/run", json={"steps": ["compare_folders"], "mode": "dry-run"})
        client.manager.wait(5)
        log = client.manager.events
        r = client.get(
            "/api/events",
            params={"follow": "false"},
            headers={"Last-Event-ID": f"{log.instance}:{log.last_seq}"},
        )
        assert "event: hello" in r.text
        assert "event: job" not in r.text

    def test_event_ids_carry_instance(self, client) -> None:
        client.post("/api/run", json={"steps": ["compare_folders"], "mode": "dry-run"})
        client.manager.wait(5)
        r = client.get("/api/events", params={"follow": "false"})
        assert f"id: {client.manager.events.instance}:1\n" in r.text

    def test_cursor_from_previous_server_replays_everything(self, client) -> None:
        """Tab opened before the server started again: it must not lose events."""
        client.post("/api/run", json={"steps": ["compare_folders"], "mode": "dry-run"})
        client.manager.wait(5)
        r = client.get(
            "/api/events", params={"follow": "false"}, headers={"Last-Event-ID": "old:999"}
        )
        assert '"from": 0' in r.text
        assert "event: job" in r.text

    def test_since_from_previous_instance_replays_everything(self, client) -> None:
        client.post("/api/run", json={"steps": ["compare_folders"], "mode": "dry-run"})
        client.manager.wait(5)
        r = client.get("/api/events", params={"follow": "false", "since": 3, "instance": "old"})
        assert "event: job" in r.text
        assert f"id: {client.manager.events.instance}:1\n" in r.text

    def test_status_reports_instance(self, client) -> None:
        assert client.get("/api/status").json()["instance"] == client.manager.events.instance


# ---------------------------------------------------------------------------
# Reports and folders
# ---------------------------------------------------------------------------


class TestReports:
    def test_lists_and_serves_report(self, client, tmp_project: Path) -> None:
        report = tmp_project / "output" / "reports" / "kpi.csv"
        report.write_text("a,b\n1,2\n", encoding="utf-8")
        files = client.get("/api/reports").json()["files"]
        assert [f["name"] for f in files] == ["kpi.csv"]
        r = client.get("/api/reports/kpi.csv")
        assert r.status_code == 200
        assert r.text == "a,b\n1,2\n"

    def test_hidden_and_missing_files_are_not_served(self, client, tmp_project: Path) -> None:
        (tmp_project / "output" / "reports" / ".secret").write_text("x", encoding="utf-8")
        assert client.get("/api/reports/.secret").status_code == 404
        assert client.get("/api/reports/nothing.txt").status_code == 404

    def test_path_traversal_is_rejected(self, client) -> None:
        assert client.get("/api/reports/..%2Fconfig.yaml").status_code == 404

    def test_open_folder_rejects_unknown_key(self, client) -> None:
        r = client.post("/api/open-folder", json={"key": "/etc"})
        assert r.status_code == 400

    def test_open_folder_opens_known_folder(self, client, tmp_project: Path) -> None:
        with patch("emupipeline.core.exec.subprocess.Popen") as popen:
            r = client.post("/api/open-folder", json={"key": "output_reports"})
        assert r.json()["opened"] is True
        (cmd,) = popen.call_args.args
        assert Path(cmd[0]).name == "xdg-open"
        assert cmd[1:] == [str(tmp_project / "output" / "reports")]
        assert popen.call_args.kwargs["start_new_session"] is True

    def test_open_folder_for_file_opens_its_parent(self, client, tmp_project: Path) -> None:
        with patch("emupipeline.core.exec.subprocess.Popen") as popen:
            r = client.post("/api/open-folder", json={"key": "output_xml"})
        assert r.json()["opened"] is True
        (cmd,) = popen.call_args.args
        assert Path(cmd[0]).name == "xdg-open"
        assert cmd[1:] == [str(tmp_project / "output")]
        assert popen.call_args.kwargs["start_new_session"] is True

    def test_missing_xdg_open_says_what_to_install(self, client, tmp_project: Path) -> None:
        """Before: a raw "[Errno 2] No such file or directory: 'xdg-open'" on the screen."""
        missing = FileNotFoundError(2, "No such file or directory", "xdg-open")
        with patch("emupipeline.core.exec.subprocess.Popen", side_effect=missing):
            r = client.post("/api/open-folder", json={"key": "output_reports"})
        body = r.json()
        assert body["opened"] is False
        assert "Errno" not in body["detail"]
        assert "xdg-open" in body["detail"] and "xdg-utils" in body["detail"]
        assert "sudo dnf install xdg-utils" in body["detail"]
        assert str(tmp_project / "output" / "reports") in body["detail"]

    def test_other_error_opening_the_folder_is_explained(self, client) -> None:
        with patch(
            "emupipeline.core.exec.subprocess.Popen", side_effect=PermissionError(13, "denied")
        ):
            r = client.post("/api/open-folder", json={"key": "output_reports"})
        body = r.json()
        assert body["opened"] is False
        assert body["detail"].startswith("Cannot open the folder")
        assert "denied" in body["detail"]


class TestReportIsolation:
    """A report runs no code in the origin of the panel (its own CSP, only known types)."""

    @pytest.mark.parametrize(
        ("name", "media"),
        [
            ("audit_report.html", "text/html"),
            ("kpi.csv", "text/csv"),
            ("metrics.json", "application/json"),
            ("validation_report.txt", "text/plain"),
            ("run.log", "text/plain"),
        ],
    )
    def test_known_reports_are_served_sandboxed(
        self, client, tmp_project: Path, name: str, media: str
    ) -> None:
        (tmp_project / "output" / "reports" / name).write_text("x", encoding="utf-8")
        r = client.get(f"/api/reports/{name}")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith(media)
        csp = r.headers["content-security-policy"]
        directives = [d.strip() for d in csp.split(";")]
        assert directives[0] == "sandbox"  # without allow-scripts and without allow-same-origin
        assert "allow-same-origin" not in csp and "allow-scripts" not in csp
        assert "default-src 'none'" in directives
        assert "script-src 'self'" not in csp and "connect-src 'self'" not in csp
        assert "style-src 'unsafe-inline'" in directives  # the <style> of the report is valid
        assert "img-src data:" in directives  # the embedded thumbnails of the triage
        assert r.headers["x-content-type-options"] == "nosniff"

    @pytest.mark.parametrize("name", ["evil.js", "page.htm", "x.svg", "no_extension"])
    def test_other_files_in_the_reports_folder_are_not_served(
        self, client, tmp_project: Path, name: str
    ) -> None:
        (tmp_project / "output" / "reports" / name).write_text("alert(1)", encoding="utf-8")
        assert client.get(f"/api/reports/{name}").status_code == 404

    def test_extension_check_ignores_case(self, client, tmp_project: Path) -> None:
        (tmp_project / "output" / "reports" / "KPI.CSV").write_text("a", encoding="utf-8")
        assert client.get("/api/reports/KPI.CSV").status_code == 200

    def test_list_shows_only_served_files(self, client, tmp_project: Path) -> None:
        folder = tmp_project / "output" / "reports"
        for name in ("kpi.csv", "evil.js", "x.svg"):
            (folder / name).write_text("a", encoding="utf-8")
        files = client.get("/api/reports").json()["files"]
        assert [f["name"] for f in files] == ["kpi.csv"]

    @pytest.mark.parametrize("path", ["/api/reports", "/api/info", "/"])
    def test_the_rest_of_the_panel_keeps_its_csp(self, client, path: str) -> None:
        csp = client.get(path).headers["content-security-policy"]
        assert csp.startswith("default-src 'self'") and "sandbox" not in csp


# ---------------------------------------------------------------------------
# Security and interface
# ---------------------------------------------------------------------------


class TestSecurityAndUi:
    def test_foreign_host_header_is_rejected(self, client) -> None:
        r = client.get("/api/info", headers={"Host": "evil.example"})
        assert r.status_code == 400

    def test_ui_index_is_served(self, client) -> None:
        r = client.get("/")
        assert r.status_code == 200
        assert "EmuPipeline Control Center" in r.text


class TestUiSyntax:
    def test_app_js_parses(self) -> None:
        """A syntax error in app.js leaves the panel empty, with no other warning."""
        import shutil
        import subprocess
        from pathlib import Path

        node = shutil.which("node")
        if node is None:
            pytest.skip("node is not installed")
        app_js = Path(__file__).parents[2] / "src" / "emupipeline" / "web" / "ui" / "app.js"
        r = subprocess.run([node, "--check", str(app_js)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


class TestOriginAndHeaders:
    """WO-001 T15: Origin (CSRF) and security headers."""

    def test_post_from_other_origin_is_refused(self, client) -> None:
        r = client.post("/api/cancel", headers={"Origin": "https://evil.example"})
        assert r.status_code == 403
        assert r.headers["content-security-policy"].startswith("default-src 'self'")

    def test_post_from_loopback_origin_is_allowed(self, client) -> None:
        r = client.post("/api/cancel", headers={"Origin": "http://testserver"})
        assert r.status_code == 200

    def test_post_without_origin_is_allowed(self, client) -> None:
        assert client.post("/api/cancel").status_code == 200

    @pytest.mark.parametrize(
        ("site", "path", "status"),
        [
            ("cross-site", "/api/triage/thumb", 403),  # <img> of a different site: free CPU
            ("cross-site", "/api/info", 403),
            ("same-site", "/api/tools", 403),  # a different port of localhost
            ("same-origin", "/api/info", 200),  # the panel itself
            ("none", "/api/info", 200),  # typed address
            ("cross-site", "/", 200),  # a link that opens the panel is still valid
        ],
    )
    def test_reads_from_other_sites_are_refused(
        self, client, site: str, path: str, status: int
    ) -> None:
        r = client.get(path, headers={"Sec-Fetch-Site": site})
        assert (r.status_code == 403) == (status == 403), r.text

    def test_origin_rules(self) -> None:
        from emupipeline.web.security import origin_allowed

        assert origin_allowed(None, "127.0.0.1:8765", 8765)
        assert origin_allowed("http://127.0.0.1:8765", "127.0.0.1:8765", 8765)
        assert origin_allowed("http://localhost:8765", "127.0.0.1:8765", 8765)
        assert origin_allowed("http://[::1]:8765", "127.0.0.1:8765", 8765)
        assert origin_allowed("http://192.168.0.9:8765", "192.168.0.9:8765", 8765)
        assert not origin_allowed("http://127.0.0.1:9999", "127.0.0.1:8765", 8765)
        assert not origin_allowed("https://evil.example", "127.0.0.1:8765", 8765)
        assert not origin_allowed("null", "127.0.0.1:8765", 8765)

    @pytest.mark.parametrize("path", ["/", "/api/info", "/does-not-exist"])
    def test_headers_on_every_response(self, client, path: str) -> None:
        r = client.get(path)
        csp = r.headers["content-security-policy"]
        assert "default-src 'self'" in csp
        assert "unsafe-inline" not in csp
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["referrer-policy"] == "no-referrer"

    def test_headers_on_500(self, client) -> None:
        async def boom(request) -> None:
            raise RuntimeError("internal error")

        from starlette.routing import Route

        # Before the StaticFiles mounted at "/", or else it answers 404.
        client.app.router.routes.insert(0, Route("/api/boom", boom))
        r = client.get("/api/boom")
        assert r.status_code == 500
        assert "default-src 'self'" in r.headers["content-security-policy"]
        assert "internal error" not in r.text  # no internal details

    def test_ui_has_no_external_or_inline_resources(self) -> None:
        ui = Path(__file__).resolve().parents[2] / "src" / "emupipeline" / "web" / "ui"
        html = (ui / "index.html").read_text(encoding="utf-8")
        js = (ui / "app.js").read_text(encoding="utf-8")
        assert "googleapis" not in html and "gstatic" not in html
        assert 'style="' not in html
        assert "<script>" not in html  # only <script src=…>
        assert 'setAttribute("style"' not in js

    def test_every_font_of_the_style_is_in_the_package_with_its_license(self) -> None:
        ui = Path(__file__).resolve().parents[2] / "src" / "emupipeline" / "web" / "ui"
        css = (ui / "style.css").read_text(encoding="utf-8")
        used = set(re.findall(r'url\("fonts/([^"]+)"\)', css))
        assert used == {
            p.name for p in (ui / "fonts").glob("*.woff2")
        }  # nothing missing and nothing left over
        families = set(re.findall(r'@font-face \{ font-family: "([^"]+)"', css))
        assert families == {"Inter", "Barlow Condensed", "Share Tech Mono"}
        licenses = {p.name for p in (ui / "fonts").glob("LICENSE-*.txt")}
        assert licenses == {f"LICENSE-{f.replace(' ', '')}.txt" for f in families}

    def test_the_icon_is_in_the_tab_and_in_the_header(self, client) -> None:
        html = client.get("/").text
        assert '<link rel="icon" href="icon.svg" type="image/svg+xml">' in html
        assert (
            '<h1 class="logo"><img src="icon.svg" alt=""' in html
        )  # the name already tells what it is
        r = client.get("/icon.svg")
        assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")

    def test_icons_are_drawn_not_emoji(self) -> None:
        """An emoji has its own color and changes from one system to another (D40)."""
        ui = Path(__file__).resolve().parents[2] / "src" / "emupipeline" / "web" / "ui"
        sources = [ui / "index.html", ui / "style.css", *ui.glob("*.js")]
        emoji = {
            f"{p.name}:{n}"
            for p in sources
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
            if any(ord(c) >= 0x1F000 or c in "⏳⌛⏰✅❌⭐❗" for c in line)
        }
        assert emoji == set()
        css = (ui / "style.css").read_text(encoding="utf-8")
        used = set(re.findall(r'url\("icons/([^"]+)"\)', css))
        assert used and used == {p.name for p in (ui / "icons").glob("*.svg")}

    def test_brand_color_only_in_the_brand_and_accent_not_in_titles(self) -> None:
        """Magenta is only the brand (D40); cyan is action, selection, focus, and link, not a title."""
        ui = Path(__file__).resolve().parents[2] / "src" / "emupipeline" / "web" / "ui"
        css = (ui / "style.css").read_text(encoding="utf-8")
        rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
        magenta = [s.strip() for s, body in rules if "var(--accent2)" in body]
        assert magenta == [".logo span"]
        assert all("accent2" not in p.read_text(encoding="utf-8") for p in ui.glob("*.js"))
        titles = (".step-group-title", ".tri-h", ".cfg-sub legend")
        for title in titles:
            body = next(body for s, body in rules if s.strip() == title)
            assert "var(--accent)" not in body, title


class TestNetworkMode:
    """--host of the network: fixed Host and one token for each run (DNS rebinding, other
    computers)."""

    TOKEN = "s3cret-token"
    LAN = "http://192.168.0.10:8765"
    COOKIE = "emupipeline_token_8765"  # one name for each port

    @pytest.fixture
    def lan(self, config_factory) -> Any:
        config_factory()
        hosts = ["127.0.0.1", "localhost", "[::1]", "192.168.0.10"]
        app = create_app(JobManager(), allowed_hosts=hosts, token=self.TOKEN)
        with TestClient(app, base_url=self.LAN) as c:
            yield c

    def test_rebinding_host_is_refused(self, lan) -> None:
        """With allowed_hosts=["*"], a site that changes its DNS passed the Origin check."""
        lan.cookies.set(self.COOKIE, self.TOKEN)
        r = lan.post(
            "/api/cancel",
            headers={"Host": "attacker.example:8765", "Origin": "http://attacker.example:8765"},
        )
        assert r.status_code == 400

    @pytest.mark.parametrize("path", ["/api/info", "/api/events", "/api/settings"])
    def test_api_needs_the_token(self, lan, path: str) -> None:
        r = lan.get(path)
        assert r.status_code == 401 and "token" in r.json()["detail"]
        assert lan.post("/api/cancel", headers={"Origin": self.LAN}).status_code == 401

    def test_the_page_itself_opens_without_the_token(self, lan) -> None:
        assert lan.get("/").status_code == 200  # the page tells it; only the API needs the token

    def test_token_in_the_url_becomes_a_strict_cookie(self, lan) -> None:
        r = lan.get(f"/?token={self.TOKEN}&x=1", follow_redirects=False)
        assert (
            r.status_code == 303 and r.headers["location"] == "/?x=1"
        )  # it goes away from the address bar
        cookie = r.headers["set-cookie"]
        assert cookie.startswith(f"{self.COOKIE}={self.TOKEN};")
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Path=/" in cookie
        assert r.headers["content-security-policy"].startswith("default-src 'self'")
        assert lan.get("/api/info").status_code == 200
        assert lan.post("/api/cancel", headers={"Origin": self.LAN}).status_code == 200

    def test_only_the_token_moves_to_the_cookie(self, lan) -> None:
        r = lan.get(f"/api/info?token={self.TOKEN}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/api/info"

    @pytest.mark.parametrize("wrong", ["", "s3cret", "s3cret-token-x", "S3CRET-TOKEN"])
    def test_a_wrong_token_gets_nothing(self, lan, wrong: str) -> None:
        r = lan.get(f"/?token={wrong}", follow_redirects=False)
        assert r.status_code == 200 and "set-cookie" not in r.headers
        lan.cookies.set(self.COOKIE, wrong)
        assert lan.get("/api/info").status_code == 401

    @pytest.mark.parametrize(
        ("cookie", "status"),
        [
            # A different panel (different port) of the same host wrote the same name: the old copy
            # comes first, and the good one was ignored.
            ("emupipeline_token_8765=old; emupipeline_token_8765={t}", 200),
            ("emupipeline_token_8765={t}; emupipeline_token_8765=old", 200),
            ("emupipeline_token_8765=old; emupipeline_token_8765=other", 401),
            ("emupipeline_token_9000={t}", 401),  # a cookie of a different port is not valid here
            ("emupipeline_token={t}", 401),  # the old name, from before the port was in the name
            ("x_emupipeline_token_8765={t}", 401),
        ],
    )
    def test_any_copy_of_this_ports_cookie_counts(self, lan, cookie: str, status: int) -> None:
        headers = {"Cookie": cookie.format(t=self.TOKEN)}
        assert lan.get("/api/info", headers=headers).status_code == status

    @staticmethod
    def _exchange(path: str, query: str, token: str) -> dict[str, str]:
        """Calls the middleware directly (httpx would treat //host as a different server)."""
        import asyncio

        from emupipeline.web.security import SecurityMiddleware

        sent: list[dict[str, Any]] = []

        async def app(scope: Any, receive: Any, send: Any) -> None:
            raise AssertionError("the change of the token answers alone")

        async def send(message: Any) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "method": "GET",
            "path": path,
            "query_string": query.encode(),
            "headers": [],
            "server": ("192.168.0.10", 8765),
        }
        asyncio.run(SecurityMiddleware(app, token=token)(scope, None, send))  # type: ignore[arg-type]  # — receive is not used
        assert sent[0]["status"] == 303
        return {k.decode(): v.decode() for k, v in sent[0]["headers"]}

    @pytest.mark.parametrize(
        ("path", "location"),
        [
            ("//evil.example/x", "/evil.example/x?y=1"),
            ("///evil.example", "/evil.example?y=1"),
            ("/\\evil.example/x", "/%5Cevil.example/x?y=1"),
            ("/folder/a b", "/folder/a%20b?y=1"),
        ],
    )
    def test_token_exchange_redirects_only_inside_the_panel(self, path: str, location: str) -> None:
        """`//evil.example/x?token=…` sent the browser to a different site (open redirect)."""
        headers = self._exchange(path, f"token={self.TOKEN}&y=1", self.TOKEN)
        assert headers["location"] == location
        assert headers["set-cookie"].startswith(f"{self.COOKIE}={self.TOKEN};")

    def test_cookie_name_without_a_port(self) -> None:
        from emupipeline.web.security import session_cookie

        assert session_cookie({"server": ("h", 8765)}) == "emupipeline_token_8765"
        assert session_cookie({"server": None}) == "emupipeline_token"
        assert session_cookie({}) == "emupipeline_token"

    def test_loopback_mode_needs_no_token(self, client) -> None:
        assert client.get("/api/info").status_code == 200
        r = client.get("/?token=x", follow_redirects=False)
        assert r.status_code == 200 and "set-cookie" not in r.headers

    def test_network_hosts_are_pinned(self) -> None:
        from emupipeline.web import server

        with (
            patch.object(server.socket, "gethostname", return_value="mypc"),
            patch.object(server, "machine_addresses", return_value=["192.168.0.10"]),
        ):
            wildcard = server.network_hosts("0.0.0.0")  # noqa: S104 — only the text; nothing is opened
            specific = server.network_hosts("10.0.0.5")
            v6 = server.network_hosts("FD00::5")
        assert "*" not in wildcard and "0.0.0.0" not in wildcard  # noqa: S104 — the same
        assert {"127.0.0.1", "localhost", "mypc", "mypc.local", "192.168.0.10"} <= set(wildcard)
        assert "10.0.0.5" in specific and "10.0.0.5" not in wildcard
        assert "[fd00::5]" in v6

    def test_host_names_are_lowercase_with_dot_local(self) -> None:
        """The browser sends the Host in lowercase, and Starlette compares the exact text."""
        from emupipeline.web import server

        with (
            patch.object(server.socket, "gethostname", return_value="Gaming-PC"),
            patch.object(server, "machine_addresses", return_value=[]),
        ):
            hosts = server.network_hosts("0.0.0.0")  # noqa: S104 — only the text; nothing is opened
            already = server.network_hosts("::")
        assert "gaming-pc" in hosts and "gaming-pc.local" in hosts
        assert hosts == [h.lower() for h in hosts]
        with patch.object(server.socket, "gethostname", return_value="pc.local"):
            assert "pc.local.local" not in server.network_hosts("::")
        assert already == hosts

    def test_lowercase_and_dot_local_hosts_reach_the_panel(self, config_factory) -> None:
        from emupipeline.web import server

        config_factory()
        with (
            patch.object(server.socket, "gethostname", return_value="Gaming-PC"),
            patch.object(server, "machine_addresses", return_value=[]),
        ):
            hosts = server.network_hosts("0.0.0.0")  # noqa: S104 — only the text; nothing is opened
        app = create_app(JobManager(), allowed_hosts=hosts, token=self.TOKEN)
        with TestClient(app, base_url=self.LAN) as c:
            c.cookies.set(self.COOKIE, self.TOKEN)
            for host in ("gaming-pc:8765", "gaming-pc.local:8765"):
                assert c.get("/api/info", headers={"Host": host}).status_code == 200, host
            assert c.get("/api/info", headers={"Host": "other:8765"}).status_code == 400

    def test_machine_addresses(self) -> None:
        from emupipeline.web import server

        infos = [(2, 1, 6, "", ("192.168.0.10", 0)), (10, 1, 6, "", ("fe80::1%eth0", 0, 0, 2))]
        with (
            patch.object(server.socket, "getaddrinfo", return_value=infos),
            patch.object(server, "_interface_addresses", return_value=["10.8.0.2", "[fd00::2]"]),
            patch.object(server, "_primary_address", return_value="192.168.0.10"),
        ):
            assert server.machine_addresses() == [
                "192.168.0.10",
                "[fe80::1]",
                "10.8.0.2",
                "[fd00::2]",
            ]
        with (
            patch.object(server.socket, "getaddrinfo", side_effect=OSError("no network")),
            patch.object(server, "_interface_addresses", return_value=[]),
            patch.object(server, "_primary_address", return_value="10.1.2.3"),
        ):
            assert server.machine_addresses() == ["10.1.2.3"]
        with (
            patch.object(server.socket, "getaddrinfo", return_value=[]),
            patch.object(server, "_interface_addresses", return_value=[]),
            patch.object(server, "_primary_address", return_value=None),
        ):
            assert server.machine_addresses() == []

    def test_addresses_of_every_interface(self, tmp_path: Path) -> None:
        """Not only the default route: the VPN, the second cable, the Wi-Fi, and the IPv6 of each
        one."""
        import socket as real_socket

        from emupipeline.web import server

        def ioctl(fd: int, request: int, arg: bytes) -> bytes:
            assert request == server.SIOCGIFADDR
            name = arg[:16].rstrip(b"\0").decode()
            if name == "wlan0":
                raise OSError("no IPv4")
            ip = {"lo": "127.0.0.1", "eth0": "192.168.0.10", "tun0": "10.8.0.2"}[name]
            return arg[:20] + real_socket.inet_aton(ip) + arg[24:]

        inet6 = tmp_path / "if_inet6"
        inet6.write_text(
            "00000000000000000000000000000001 01 80 10 80       lo\n"
            "fd000000000000000000000000000002 04 40 00 00    wlan0\n",
            encoding="utf-8",
        )
        names = [(1, "lo"), (2, "eth0"), (3, "tun0"), (4, "wlan0")]
        with (
            patch.object(server.socket, "if_nameindex", return_value=names),
            patch.object(server.fcntl, "ioctl", side_effect=ioctl),
            patch.object(server, "IF_INET6", inet6),
        ):
            found = server._interface_addresses()
        assert found == ["127.0.0.1", "192.168.0.10", "10.8.0.2", "[::1]", "[fd00::2]"]

    def test_interface_listing_failures_give_nothing(self, tmp_path: Path) -> None:
        from emupipeline.web import server

        with (
            patch.object(server.socket, "if_nameindex", side_effect=OSError("no")),
            patch.object(server, "IF_INET6", tmp_path / "missing"),
        ):
            assert server._interface_addresses() == []

    def test_primary_address_sends_nothing(self) -> None:
        from unittest.mock import MagicMock

        from emupipeline.web import server

        probe = MagicMock()
        probe.__enter__.return_value = probe
        probe.getsockname.return_value = ("192.168.0.10", 40000)
        with patch.object(server.socket, "socket", return_value=probe) as made:
            assert server._primary_address() == "192.168.0.10"
        made.assert_called_once_with(server.socket.AF_INET, server.socket.SOCK_DGRAM)
        probe.connect.assert_called_once_with(("192.0.2.1", 9))
        probe.send.assert_not_called()
        probe.connect.side_effect = OSError("no route")
        with patch.object(server.socket, "socket", return_value=probe):
            assert server._primary_address() is None

    def test_serve_on_the_network_prints_the_url_with_a_fresh_token(self) -> None:
        from emupipeline.web import server

        lines: list[str] = []
        with (
            patch.object(server, "create_app", wraps=server.create_app) as made,
            patch.object(server, "_make_server") as srv,
            patch.object(server, "_bind", **_BOUND_8765),
            patch.object(server, "machine_addresses", return_value=["192.168.0.10"]),
        ):
            server.serve("0.0.0.0", 8765, open_browser=False, announce=lines.append)  # noqa: S104 — simulated server
            server.serve("0.0.0.0", 8765, open_browser=False, announce=lines.append)  # noqa: S104 — the same
        assert srv.return_value.run.call_count == 2
        tokens = [c.kwargs["token"] for c in made.call_args_list]
        assert all(tokens) and tokens[0] != tokens[1] and len(tokens[0]) >= 32
        assert "192.168.0.10" in made.call_args.kwargs["allowed_hosts"]
        assert "*" not in made.call_args.kwargs["allowed_hosts"]
        text = "\n".join(lines)
        assert f"http://192.168.0.10:8765/?token={tokens[1]}" in text
        assert "token" in text.lower() and "CAUTION" in text

    def test_serve_on_loopback_has_no_token(self) -> None:
        from emupipeline.web import server

        lines: list[str] = []
        with (
            patch.object(server, "create_app", wraps=server.create_app) as made,
            patch.object(server, "_make_server"),
            patch.object(server, "_bind", **_BOUND_8765),
        ):
            server.serve("127.0.0.1", 8765, open_browser=False, announce=lines.append)
        assert made.call_args.kwargs["token"] is None
        assert "http://127.0.0.1:8765/\n" in "\n".join(lines) + "\n"
        assert "token" not in "\n".join(lines)


_BOUND_8765 = {"return_value.getsockname.return_value": ("127.0.0.1", 8765)}


class TestPortInUse:
    """Port in use: refuse before a token is shown or the browser opens (the other panel)."""

    @pytest.fixture
    def busy_port(self):
        import socket

        other = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        other.bind(("127.0.0.1", 0))
        other.listen(1)
        yield other.getsockname()[1]
        other.close()

    @pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])  # noqa: S104 — port in use
    def test_refused_without_token_or_browser(self, busy_port: int, host: str) -> None:
        from emupipeline.web import server

        lines: list[str] = []
        with (
            patch.object(server, "_make_server") as srv,
            patch.object(server.webbrowser, "open") as browser,
            patch.object(server, "machine_addresses", return_value=[]),
            pytest.raises(SystemExit) as info,
        ):
            server.serve(host, busy_port, open_browser=True, announce=lines.append)
        assert info.value.code == 2
        text = "\n".join(lines)
        assert f"the port {busy_port} is in use; use --port {busy_port + 1}" in text
        assert "token" not in text and "http" not in text
        browser.assert_not_called()
        srv.assert_not_called()

    def test_free_port_is_bound_once_and_handed_to_uvicorn(self) -> None:
        from emupipeline.web import server

        with patch.object(server, "_make_server") as srv:
            server.serve("127.0.0.1", 0, open_browser=False, announce=None)
        (sockets,) = srv.return_value.run.call_args.kwargs.values()
        assert len(sockets) == 1 and sockets[0].getsockname()[0] == "127.0.0.1"
        sockets[0].close()

    def test_two_panels_at_once_second_is_refused(self) -> None:
        """With SO_REUSEADDR, two binds without listen passed: the second panel started too."""
        import errno
        import socket

        from emupipeline.web import server

        first = server._bind("127.0.0.1", 0)
        try:
            with pytest.raises(OSError) as info:
                server._bind("127.0.0.1", first.getsockname()[1])
            assert info.value.errno == errno.EADDRINUSE
            # Already listening: a client connects before uvicorn takes the socket.
            client = socket.create_connection(first.getsockname(), timeout=2)
            client.close()
        finally:
            first.close()

    def test_ipv6_host_binds_an_ipv6_socket(self) -> None:
        import socket

        from emupipeline.web import server

        if not socket.has_ipv6:
            pytest.skip("no IPv6")
        try:
            sock = server._bind("::1", 0)
        except OSError:
            pytest.skip("no ::1 on this computer")
        assert sock.family == socket.AF_INET6
        sock.close()


# ---------------------------------------------------------------------------
# Kept files (EVS-WO-007 T0)
# ---------------------------------------------------------------------------


class TestOriginals:
    RUN = "20200101-000000-abcdef"

    @pytest.fixture
    def kept(self, client, tmp_project: Path) -> Path:
        """A discarded file (kept in .emupipeline-original)."""
        from emupipeline.core.trash import Trash

        src = tmp_project / "output" / "images" / "sf2.png"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b"x" * 2048)
        Trash(tmp_project, self.RUN).discard(src, step="Convert", reason="converted")
        return src

    def test_empty(self, client) -> None:
        data = client.get("/api/originals").json()
        assert (data["runs"], data["total_bytes"], data["total_files"]) == ([], 0, 0)

    def test_list(self, client, kept: Path) -> None:
        data = client.get("/api/originals").json()
        (run,) = data["runs"]
        assert run["run_id"] == self.RUN and run["files"] == 1 and run["bytes"] == 2048
        assert run["folders"] == [str(kept.parent / ".emupipeline-original" / self.RUN)]
        assert (data["total_files"], data["total_bytes"]) == (1, 2048)

    def test_restore_dry_run_then_real(self, client, kept: Path) -> None:
        r = client.post("/api/originals/restore", json={"run_id": self.RUN, "dry_run": True})
        assert r.status_code == 200 and r.json()["restored"] == [str(kept)]
        assert not kept.exists()
        r = client.post("/api/originals/restore", json={"run_id": self.RUN})
        assert r.json()["restored"] == [str(kept)] and kept.read_bytes() == b"x" * 2048
        # A run with nothing kept goes out of the list (the panel shows only what still uses disk
        # space).
        assert client.get("/api/originals").json()["runs"] == []

    def test_restore_conflict_is_reported_not_overwritten(self, client, kept: Path) -> None:
        kept.write_bytes(b"new")
        r = client.post("/api/originals/restore", json={"run_id": self.RUN})
        assert r.json()["conflicts"] == [str(kept)] and kept.read_bytes() == b"new"
        r = client.post(
            "/api/originals/restore", json={"run_id": self.RUN, "replace_existing": True}
        )
        assert r.json()["replaced"] == [str(kept)] and kept.read_bytes() == b"x" * 2048

    def test_restore_unknown_run(self, client) -> None:
        r = client.post("/api/originals/restore", json={"run_id": "does-not-exist"})
        assert r.status_code == 404

    def test_purge_by_age(self, client, kept: Path, tmp_project: Path) -> None:
        from emupipeline.core import state

        with state.connect(tmp_project) as conn:
            conn.execute("UPDATE trash_dirs SET created = '2020-01-01T00:00:00'")
        r = client.post("/api/originals/purge", json={"older_than_days": 1, "dry_run": True})
        assert r.json()["runs"][0]["run_id"] == self.RUN and r.json()["freed_bytes"] == 2048
        assert client.get("/api/originals").json()["runs"]  # a simulation does not delete
        r = client.post("/api/originals/purge", json={"older_than_days": 1})
        assert r.json()["freed_bytes"] == 2048 and r.json()["dry_run"] is False
        assert client.get("/api/originals").json()["runs"] == []

    def test_purge_zero_days_needs_the_flag(self, client, kept: Path) -> None:
        """To delete all (0 days) is not one click only: the panel sends `everything`."""
        r = client.post("/api/originals/purge", json={"older_than_days": 0})
        assert r.status_code == 422
        r = client.post("/api/originals/purge", json={"older_than_days": 0, "everything": True})
        assert r.status_code == 200 and r.json()["freed_bytes"] == 2048

    def test_refused_while_a_job_runs(self, client, kept: Path) -> None:
        with patch.object(type(client.manager), "running", True):
            assert client.get("/api/originals").status_code == 200  # a read is permitted
            for path, body in (
                ("/api/originals/restore", {"run_id": self.RUN}),
                ("/api/originals/purge", {"older_than_days": 1}),
            ):
                assert client.post(path, json=body).status_code == 409

    def test_refused_while_another_process_holds_the_lock(
        self, client, kept: Path, tmp_project: Path
    ) -> None:
        from emupipeline.core import runlock

        with runlock.hold(tmp_project, "run in the terminal"):
            r = client.post("/api/originals/restore", json={"run_id": self.RUN})
            assert r.status_code == 409 and "run in the terminal" in r.json()["detail"]
            r = client.post("/api/originals/purge", json={"older_than_days": 0, "everything": True})
            assert r.status_code == 409
        assert not kept.exists()

    @pytest.mark.parametrize(
        ("name", "path", "body", "word"),
        [
            ("restore", "/api/originals/restore", {"run_id": RUN}, "restore"),
            ("purge", "/api/originals/purge", {"older_than_days": 1}, "deletion of kept files"),
        ],
    )
    def test_nothing_else_starts_while_originals_change(
        self, client, kept: Path, name: str, path: str, body: dict[str, Any], word: str
    ) -> None:
        """Restore/delete did not mark the panel as busy: a run started in the middle."""
        import threading

        from emupipeline.web import originals_api

        inside, release = threading.Event(), threading.Event()
        real = getattr(originals_api, name)

        def slow(*args: Any, **kwargs: Any) -> Any:
            inside.set()
            release.wait(5)
            return real(*args, **kwargs)

        done: list[Any] = []
        with patch.object(originals_api, name, side_effect=slow):
            worker = threading.Thread(target=lambda: done.append(client.post(path, json=body)))
            worker.start()
            assert inside.wait(5)
            try:
                for other, payload in (
                    ("/api/run", {"steps": ["compare_folders"], "mode": "dry-run"}),
                    ("/api/bench", {}),
                    ("/api/tools/run", {"tools": ["chdman"], "prefix": "user"}),
                    ("/api/originals/purge", {"older_than_days": 1, "dry_run": True}),
                    ("/api/originals/restore", {"run_id": self.RUN, "dry_run": True}),
                ):
                    r = client.post(other, json=payload)
                    assert r.status_code == 409 and word in r.json()["detail"], other
            finally:
                release.set()
                worker.join(5)
        assert done[0].status_code == 200
        # It ended: the panel is free again.
        r = client.post("/api/originals/purge", json={"older_than_days": 1, "dry_run": True})
        assert r.status_code == 200

    def test_a_refused_request_does_not_leave_the_panel_busy(self, client) -> None:
        r = client.post("/api/originals/restore", json={"run_id": "does-not-exist"})
        assert r.status_code == 404
        r = client.post("/api/originals/purge", json={"older_than_days": 1, "dry_run": True})
        assert r.status_code == 200

    def test_from_other_origin_is_refused(self, client, kept: Path) -> None:
        r = client.post(
            "/api/originals/purge",
            json={"older_than_days": 0, "everything": True},
            headers={"Origin": "https://evil.example"},
        )
        assert r.status_code == 403


class TestFavorites:
    """Favorites in the panel: the same as in the terminal (core.favorites)."""

    FAV = {"name": "Night", "steps": ["convert_webp", "organize_images"], "mode": "normal"}

    def test_save_list_replace_delete(self, client) -> None:
        assert client.get("/api/favorites").json() == {"favorites": []}
        r = client.post("/api/favorites", json={**self.FAV, "threads": 2, "reverify": True})
        assert r.status_code == 200 and r.json()["favorite"]["steps"] == self.FAV["steps"]
        (fav,) = client.get("/api/favorites").json()["favorites"]
        assert fav["threads"] == 2 and fav["stop_on_error"] is True and fav["reverify"] is True
        again = {**self.FAV, "steps": ["convert_webp"]}
        r = client.post("/api/favorites", json=again)
        assert r.status_code == 409 and "Night" in r.json()["detail"]
        assert client.post("/api/favorites", json={**again, "replace": True}).status_code == 200
        assert client.post("/api/favorites/delete", json={"name": "night"}).status_code == 200
        assert client.post("/api/favorites/delete", json={"name": "night"}).status_code == 404
        assert client.get("/api/favorites").json() == {"favorites": []}

    def test_bad_favorite_is_refused(self, client) -> None:
        r = client.post("/api/favorites", json={**self.FAV, "steps": ["does_not_exist"]})
        assert r.status_code == 400 and "does_not_exist" in r.json()["detail"]

    def test_database_problem_is_told(self, client) -> None:
        from emupipeline.core.settings import SettingsError

        with patch("emupipeline.core.favorites.all_favorites", side_effect=SettingsError("new")):
            r = client.get("/api/favorites")
        assert r.status_code == 500 and r.json()["detail"] == "new"

    def test_run_keeps_the_order_sent(self, client) -> None:
        body = {"steps": ["compare_folders", "dat_split"], "mode": "dry-run", "keep_order": True}
        job = client.post("/api/run", json=body).json()["job"]
        assert [s["id"] for s in job["steps"]] == ["compare_folders", "dat_split"]
        client.manager.wait(10)
        job = client.get("/api/status").json()["job"]
        assert [s["id"] for s in job["steps"]] == ["compare_folders", "dat_split"]

    def test_steps_bring_place_and_hints(self, client) -> None:
        steps = {s["id"]: s for s in client.get("/api/steps").json()["steps"]}
        assert steps["upscale_images"]["place"] < steps["convert_webp"]["place"]
        hints = {h["step"]: h["why"] for h in steps["convert_webp"]["after"]}
        assert "WebP" in hints["upscale_images"]
