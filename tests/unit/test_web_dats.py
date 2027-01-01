"""DATs from the internet and backup pack in the panel (EVS-WO-008): web/command_jobs.py +
/api/dats."""

from __future__ import annotations

import io
import sys
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("fastapi", reason="the extra [web] is not installed")
pytest.importorskip("httpx", reason="httpx is not installed")

from fastapi.testclient import TestClient  # noqa: E402 — importorskip before the import

from emupipeline.web import command_jobs as cj  # noqa: E402 — importorskip before the import
from emupipeline.web.runner import (  # noqa: E402 — importorskip before the import
    EventLog,
    JobManager,
)
from emupipeline.web.server import create_app  # noqa: E402 — importorskip before the import

if TYPE_CHECKING:
    from pathlib import Path

BASE = [sys.executable, "-m", "emupipeline"]


def _build(kind: str, params: dict[str, Any]) -> list[str]:
    return cj.CommandJobs(EventLog()).build_command(kind, params)


def _refused(kind: str, params: dict[str, Any]) -> str:
    with pytest.raises(cj.CommandError) as info:
        _build(kind, params)
    return str(info.value)


def _proc(code: int = 0) -> MagicMock:
    proc = MagicMock()
    proc.stdout = io.StringIO("")
    proc.wait.return_value = code
    proc.returncode = code
    return proc


@pytest.fixture
def client(config_factory: Any) -> Any:
    config_factory()
    with TestClient(create_app(JobManager())) as c:
        c.command_jobs = c.app.state.command_jobs  # type: ignore[attr-defined]  # — extra attribute
        yield c
    c.command_jobs.wait(5)


class TestDatsFetchCommand:
    def test_default_name(self) -> None:
        assert _build("dats-fetch", {"source": "fbneo"}) == [*BASE, "dats", "fetch", "fbneo"]

    def test_names_and_match(self) -> None:
        cmd = _build(
            "dats-fetch",
            {"source": "libretro", "names": ["Sony - PlayStation.dat", "a.dat"], "match": "snes"},
        )
        assert cmd == [
            *BASE, "dats", "fetch", "libretro", "Sony - PlayStation.dat", "a.dat",
            "--match", "snes",
        ]  # fmt: skip

    def test_refusals(self) -> None:
        assert _refused("dats-fetch", {"source": "nothing"}) == "source: unknown DAT source."
        assert _refused("dats-fetch", {}) == "source: unknown DAT source."
        for bad in (["../x.dat"], ["-x.dat"], [1], "a.dat", ["a/b.dat"], ["a"] * 11, {"a.dat": 1}):
            assert _refused("dats-fetch", {"source": "fbneo", "names": bad}) == (
                "names: up to 10 valid names of DAT files."
            )
        for bad in ("-x", "a" * 101, 5, "a/b"):
            assert _refused("dats-fetch", {"source": "fbneo", "match": bad}) == (
                "match: simple text of up to 100 characters."
            )

    def test_ten_names_are_the_limit(self) -> None:
        names = [f"n{i}.dat" for i in range(10)]
        assert _build("dats-fetch", {"source": "libretro", "names": names})[-10:] == names


class TestArchivePackCommand:
    def test_pack(self) -> None:
        assert _build("archive-pack", {}) == [*BASE, "archive", "pack"]

    def test_dry_run(self) -> None:
        assert _build("archive-pack", {"dry_run": True}) == [*BASE, "archive", "pack", "--dry-run"]


class TestApi:
    def test_view_lists_sources_and_nothing_downloaded(self, client: Any) -> None:
        data = client.get("/api/dats").json()
        assert [s["id"] for s in data["sources"]] == ["fbneo", "libretro", "mame"]
        assert data["sources"][0]["default_names"] == [
            "FinalBurn Neo (ClrMame Pro XML, Arcade only).dat"
        ]
        assert data["downloaded"] == [] and data["root"].endswith("dats")

    def test_view_shows_a_downloaded_dat_and_its_state(
        self, client: Any, tmp_project: Path
    ) -> None:
        from emupipeline.dats import manifest, store
        from tests.unit.test_dats import NAME, Net, _dat, _url

        with pytest.MonkeyPatch.context() as mp:
            Net(mp).files[_url()] = _dat("3.0")
            store.DatStore(tmp_project / "dats").fetch(manifest.get_source("fbneo"))
        (row,) = client.get("/api/dats").json()["downloaded"]
        assert (row["source"], row["name"], row["state"]) == ("fbneo", NAME, "ok")
        assert (row["dat_version"], row["games"]) == ("3.0", 2)
        (tmp_project / "dats" / "fbneo" / NAME).write_bytes(b"x")
        assert client.get("/api/dats").json()["downloaded"][0]["state"] == "changed"

    def test_fetch_starts_the_terminal_command(self, client: Any) -> None:
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc()) as popen:
            r = client.post("/api/dats/fetch", json={"source": "fbneo"})
            client.command_jobs.wait(5)
        assert r.status_code == 202 and r.json()["job"]["kind"] == "dats-fetch"
        assert popen.call_args.args[0][-3:] == ["dats", "fetch", "fbneo"]

    def test_pack_starts_the_terminal_command(self, client: Any) -> None:
        with patch("emupipeline.core.exec.subprocess.Popen", return_value=_proc()) as popen:
            r = client.post("/api/archive/pack", json={"dry_run": True})
            client.command_jobs.wait(5)
        assert r.status_code == 202 and r.json()["job"]["kind"] == "archive-pack"
        assert popen.call_args.args[0][-3:] == ["archive", "pack", "--dry-run"]

    def test_bad_request_and_other_origin(self, client: Any) -> None:
        assert client.post("/api/dats/fetch", json={"source": "nothing"}).status_code == 400
        r = client.post("/api/archive/pack", json={}, headers={"Origin": "https://evil.example"})
        assert r.status_code == 403

    def test_refused_while_steps_run(self, client: Any) -> None:
        with patch.object(type(client.app.state.jobs), "running", True):
            assert client.post("/api/archive/pack", json={}).status_code == 409
