"""
Global fixtures for all the tests.

Design:
  - config_factory: saves a config in the settings database of the test and points the singleton to
    it
  - sample_dat: XML DAT with 3 games (sf2 parent, sf2ce clone, kof97)
  - tmp_project: folder structure of the project
"""

from __future__ import annotations

import json
import os
import textwrap
from pathlib import Path
from typing import Any

import pytest
import yaml


@pytest.fixture
def tmp_project(tmp_path: Path) -> Path:
    """Make the minimum folder structure of the project."""
    for d in [
        "dats",
        "source/roms",
        "source/images",
        "source/videos",
        "output/roms",
        "output/images",
        "output/dats",
        "output/reports",
        "output/logs",
    ]:
        (tmp_path / d).mkdir(parents=True)
    return tmp_path


@pytest.fixture
def sample_dat(tmp_project: Path) -> Path:
    """Minimum XML DAT with 3 games for tests."""
    content = textwrap.dedent("""\
        <?xml version="1.0"?>
        <datafile>
          <header><n>TestDAT</n><version>1.0</version></header>
          <game name="sf2" sourcefile="capcom/cps1.cpp">
            <description>Street Fighter II: The World Warrior</description>
            <rom name="sf2.zip" size="1000" crc="deadbeef"/>
          </game>
          <game name="sf2ce" cloneof="sf2" sourcefile="capcom/cps1.cpp">
            <description>Street Fighter II': Champion Edition</description>
            <rom name="sf2ce.zip" size="900" crc="cafebabe"/>
          </game>
          <game name="kof97" sourcefile="snk/neogeo.cpp">
            <description>The King of Fighters '97</description>
            <rom name="kof97.zip" size="2000" crc="12345678"/>
          </game>
          <game name="mahjong_game" sourcefile="misc.cpp">
            <description>Super Mahjong Tournament</description>
            <rom name="mahjong.zip" size="500" crc="aabbccdd"/>
          </game>
        </datafile>
    """)
    dat_path = tmp_project / "dats" / "test.dat"
    dat_path.write_text(content, encoding="utf-8")
    return dat_path


@pytest.fixture
def config_factory(tmp_project: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Factory of configs for tests (saves a version in the database of the test).

    Use:
        def test_foo(config_factory):
            cfg = config_factory()          # default config
            cfg = config_factory({"videos": {"crf": 20}})  # with different values
    """

    def _make(overrides: dict | None = None) -> object:
        base = tmp_project

        config: dict = {
            "schema_version": 7,
            "global": {
                "base_dir": str(base),
                "logging_level": "DEBUG",
                "threads": 2,
                "structured_logging": False,
            },
            "paths": {
                "dat_file": str(base / "dats" / "test.dat"),
                "catver_ini": str(base / "dats" / "catver.ini"),
                "input_roms": str(base / "source" / "roms"),
                "output_roms": str(base / "output" / "roms"),
                # One folder for each type of media (WO-005): library, inbox, videos.
                "images": str(base / "output" / "images"),
                "images_inbox": str(base / "source" / "images"),
                "output_xml": str(base / "output" / "gamelist.xml"),
                "output_dats": str(base / "output" / "dats"),
                "output_reports": str(base / "output" / "reports"),
                "output_logs": str(base / "output" / "logs"),
                "videos": str(base / "source" / "videos"),
            },
            "roms": {
                "enable_igir": False,
                "split_by_driver": True,
                "exclude_clones": True,
                "generate_bios_file": False,
                "blacklist": ["mahjong"],
                "merge_mode": "nonmerged",
                "filter_regions": "WORLD,USA",
                "threads_io": 2,
            },
            "images": {
                "organization_mode": "subfolders",
                "mode": "copy",
                "overwrite": False,
                "fuzzy_threshold": 0.80,
                "valid_extensions": [".png", ".jpg", ".jpeg", ".webp"],
            },
            "webp": {
                "quality": 85,
                "source_extensions": [".png", ".jpg"],
            },
            "videos": {
                "codec": "libx265",
                "crf": 28,
                "preset": "fast",
                "smart_skip": True,
                "extensions": [".mp4", ".avi"],
            },
            "upscale": {
                "model": "realesrgan-x4plus",
                "scale": 2,
                "output_format": "webp",
                "post_preset": None,
            },
            # Two folders that exist: compare_folders is the step that the tests of the executor
            # run.
            "compare": {
                "source_a": str(base / "source" / "roms"),
                "source_b": str(base / "output" / "roms"),
            },
            "compress": {
                "delete_original": False,
                "output_dir": "",
                "rvz_compression": "zstd",
                "rvz_level": 5,
                "psp_format": "cso",
            },
            "ports": {
                "source_dir": str(base / "ports"),
                "output_dir": str(base / "output" / "ports_launchers"),
                "windows_runner": "wine",
                "enable_gamemode": False,
                "enable_mangohud": False,
                "windows_extensions": [".exe"],
                "windows_environment": {},
            },
        }

        if overrides:
            for section, values in overrides.items():
                if isinstance(values, dict) and section in config:
                    config[section].update(values)
                else:
                    config[section] = values

        # Save to the settings database of the test (EVS-WO-006), and make this the config of the
        # process (get_config() then returns it).
        from emupipeline.core import settings
        from emupipeline.core.config import load_config, set_config

        settings.save(config, source="test")
        app = load_config()
        set_config(app)
        return app

    return _make


_MINIMAL_CONFIG = """\
global:
  base_dir: "{base}"
  threads: 2
paths:
  dat_file: "dats/test.dat"
  input_roms: "source/roms"
  output_roms: "output/roms"
  images: "output/images"
  output_xml: "output/gamelist.xml"
  output_dats: "output/dats"
  output_reports: "output/reports"
  output_logs: "output/logs"
"""


def _seed_settings(root: Path) -> None:
    """Save the minimum config to the settings database of the simulated computer (WO-006)."""
    from emupipeline.core import settings

    settings.save(
        yaml.safe_load(_MINIMAL_CONFIG.format(base=root / "base")), source="test computer"
    )


_SESSION_ENV: dict[str, str | None] = {}
_SESSION_CWD: list[str] = []


class FakePrograms:
    """
    External programs, simulated at the only point that runs them (core.exec).

    `on("ffmpeg", handler)`: handler(cmd) returns (code, stdout, stderr) or None (= code 0, empty
    output); it can raise (example: TimeoutExpired). A program without a handler: code 0, empty
    output. `calls` keeps each command.
    """

    def __init__(self) -> None:
        self.handlers: dict[str, Any] = {}
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str]] = []  # the extra `env` of each call (core.exec)
        self.kwargs: list[dict[str, Any]] = []  # timeout, text… of each call

    def on(self, name: str, handler: Any = None, *, out: str = "", rc: int = 0) -> None:
        self.handlers[name] = handler if handler is not None else (lambda cmd: (rc, out, ""))

    def called(self, name: str) -> list[list[str]]:
        return [c for c in self.calls if Path(c[0]).name == name]

    def __call__(self, cmd: list[str], **kw: Any) -> Any:
        import subprocess

        cmd = [str(c) for c in cmd]
        self.calls.append(cmd)
        self.envs.append(dict(kw.get("env") or {}))
        self.kwargs.append(kw)
        handler = self.handlers.get(Path(cmd[0]).name)
        result = handler(cmd) if handler is not None else None
        rc, out, err = result if result is not None else (0, "", "")
        if kw.get("text") is False:
            out = out.encode() if isinstance(out, str) else out
            err = err.encode() if isinstance(err, str) else err
        return subprocess.CompletedProcess(cmd, rc, out, err)


@pytest.fixture
def programs(monkeypatch: pytest.MonkeyPatch) -> FakePrograms:
    """Simulate the external programs (see FakePrograms)."""
    fake = FakePrograms()
    monkeypatch.setattr("emupipeline.core.exec.subprocess.run", fake)
    return fake


_FIXTURES = Path(__file__).resolve().parent / "fixtures"


LOOK = bytes(range(256)) * 3  # 16x16: a gradient


def measured(  # noqa: PLR0913 — the measures that the simulated magick answers
    cmd: list[str], *, size: tuple[int, int] = (10, 10), colors: int = 5000, spread: float = 0.2,
    contrast: float = 0.9, sharpness: float = 0.6, hard: bool = False, look: bytes = LOOK,
) -> tuple[int, bytes, bytes] | None:  # fmt: skip
    """Answer of the two calls of `imaging.measure` (None: `cmd` is not one of them)."""
    if cmd[-1] != "gray:-":
        return None
    if "-separate" in cmd:
        text = f"PNG {size[0]} {size[1]} {colors} {spread} {contrast} {sharpness} 1.0 "
        return (0, text.encode() + look, b"")
    total = size[0] * min(size[1], 128)
    line = (b"\x00\x00\xc8" if hard else b"\x00\x64\xc8\x64") * total
    return (0, line[:total], b"")


class FakeMagick:
    """
    Simulated ImageMagick (unit tests; the real one is in tests/integration).

    - decode (`… null:`): fails if the file does not exist, if it is equal to
      fixtures/truncated.webp, or if the name is in `bad`;
    - conversion (`… webp:/destination`): writes fixtures/valid.webp to the destination;
    - other outputs with a format (`png:/destination`): copies the source;
    - `identify`: answers "PNG 10 10" (and the output of upscayl-bin, 2× this); 1 frame, sRGB;
    - comparison of two pictures: equal (`difference`), for an original with a variation of 0.2.
    """

    def __init__(self) -> None:
        self.bad: set[str] = set()
        self.scale = 2
        self.seen = "4000 4000 TopLeft sRGB"
        self.difference = 0.0
        self._truncated = (_FIXTURES / "truncated.webp").read_bytes()

    def __call__(  # noqa: C901, PLR0911 — one answer for each type of command
        self, cmd: list[str]
    ) -> tuple[int, Any, Any] | None:
        files = [Path(a.split("[")[0]) for a in cmd[1:] if a.startswith("/")]
        if answer := measured(cmd):
            return answer
        if cmd[-1] == "info:" and "%[fx:standard_deviation]" in cmd:
            return (0, "0.2", "")
        if cmd[-1] == "info:" and "-compare" in cmd and "-blur" not in cmd:
            return (0, str(self.difference), "")
        if cmd[1] == "identify" and any("%[orientation]" in c for c in cmd):
            return (0, f"{self.seen}\n", "")  # large: the step image_normalize has work to do
        if cmd[1] == "identify" and "%[colorspace]\n" in cmd:
            return (0, "sRGB\n", "")
        if cmd[1] == "identify" and any("%[opaque]" in c for c in cmd):
            return (0, "True\n", "")
        if cmd[1] == "identify" and "%n\n" in cmd:
            return (0, "1\n", "")
        if cmd[1] == "identify":
            if files and ".raw." in files[0].name:
                return (0, f"PNG {10 * self.scale} {10 * self.scale}\n", "")
            return (0, "PNG 10 10\n", "")
        if cmd[-1] == "null:":
            f = files[0]
            if not f.exists() or f.name in self.bad or f.read_bytes() == self._truncated:
                return (1, "", f"magick: corrupt image `{f.name}'")
            return (0, "WEBP 10 10\n", "")
        out = cmd[cmd.index("-write") + 1] if "-write" in cmd else cmd[-1]
        if ":" in out and out.split(":", 1)[1].startswith("/"):
            fmt, dest = out.split(":", 1)
            data = (
                (_FIXTURES / "valid.webp").read_bytes() if fmt == "webp" else files[0].read_bytes()
            )
            Path(dest).write_bytes(data)
        return None


@pytest.fixture
def fake_magick(programs: FakePrograms, monkeypatch: pytest.MonkeyPatch) -> FakeMagick:
    """Simulated ImageMagick in core.exec (see FakeMagick)."""
    monkeypatch.setattr("emupipeline.core.imaging._binary", lambda: "/usr/bin/magick")
    from emupipeline.tools import locate as _locate

    real_locate = _locate.locate

    def locate(binary: Any, tool: Any) -> Any:
        # The step checks magick at the start (D13, BaseProcessor.require_tools).
        if binary.name == "magick":
            return _locate.Located("magick", Path("/usr/bin/magick"), "path")
        return real_locate(binary, tool)

    monkeypatch.setattr(_locate, "locate", locate)
    fake = FakeMagick()
    programs.on("magick", fake)
    return fake


def probed(codec: str, *more: dict[str, Any], duration: str = "10.0") -> str:
    """The answer of ffprobe (core.media.probe) for a video in `codec`, with other tracks."""
    video = {"codec_type": "video", "codec_name": codec, "width": 320, "height": 240}
    return json.dumps({"streams": [video, *more], "format": {"duration": duration}})


@pytest.fixture
def fake_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    """ffmpeg and ffprobe "found" (the step optimize_videos checks them at the start, D13); the
    fixture `programs` still simulates their run. The unit CI has no ffmpeg."""
    from emupipeline.tools import locate as _locate

    real_locate = _locate.locate

    def locate(binary: Any, tool: Any) -> Any:
        if binary.name in ("ffmpeg", "ffprobe") and _locate._config_value(tool) is None:
            return _locate.Located(binary.name, Path(f"/usr/bin/{binary.name}"), "path")
        return real_locate(binary, tool)

    monkeypatch.setattr(_locate, "locate", locate)


def _fake_machine(root: Path) -> dict[str, str]:
    """Make the home, XDG, current folder, and minimum config in `root`; return the environment."""
    for sub in ("home", "cwd", "base", "xdg/config", "xdg/data", "xdg/cache", "xdg/state"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    return {
        "HOME": str(root / "home"),
        "XDG_CONFIG_HOME": str(root / "xdg" / "config"),
        "XDG_DATA_HOME": str(root / "xdg" / "data"),
        "XDG_CACHE_HOME": str(root / "xdg" / "cache"),
        "XDG_STATE_HOME": str(root / "xdg" / "state"),
        # Database with the minimum config (_seed_settings); config_factory saves one more version.
        "EMUPIPELINE_SETTINGS": str(root / "settings.db"),
        "EMUPIPELINE_TOOLS_ROOTS": str(root / "no-tools"),
    }


def pytest_configure(config: pytest.Config) -> None:
    """
    Isolate the session before the collection (WO-001 T6).

    Modules that make a logger at their import read the config during the collection, before any
    fixture. Without this, the log went to the folders of the real configuration of the developer.
    """
    import os
    import tempfile
    from pathlib import Path

    root = Path(tempfile.mkdtemp(prefix="emupipeline-tests-"))
    for key, value in _fake_machine(root).items():
        _SESSION_ENV.setdefault(key, os.environ.get(key))
        os.environ[key] = value
    # An old config.yaml that the environment points to would be imported (EVS-WO-006).
    _SESSION_ENV.setdefault("EMUPIPELINE_CONFIG", os.environ.pop("EMUPIPELINE_CONFIG", None))
    _seed_settings(root)
    _SESSION_CWD.append(str(Path.cwd()))
    os.chdir(root / "cwd")


def pytest_unconfigure(config: pytest.Config) -> None:
    """Put back the environment and the current folder of the session."""
    import os

    for key, value in _SESSION_ENV.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    _SESSION_ENV.clear()
    if _SESSION_CWD:
        os.chdir(_SESSION_CWD.pop())


@pytest.fixture(autouse=True)
def _isolated_machine(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch):
    """
    No test sees the real computer (WO-001 T6).

    - EMUPIPELINE_SETTINGS points to a temporary database with a minimum config;
    - HOME and XDG_* point to temporary folders;
    - the current folder is temporary (an old ./config.yaml would be imported);
    - the config singleton and the log handlers are made again before and after;
    - the managed tools of the computer are not found or changed.
    """
    root = tmp_path_factory.mktemp("machine")
    for key, value in _fake_machine(root).items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("EMUPIPELINE_CONFIG", raising=False)
    _seed_settings(root)
    monkeypatch.chdir(root / "cwd")
    # /opt and /usr/local/bin: as root, a test would write to the real tools.
    for module in ("locate", "prefix"):
        monkeypatch.setattr(f"emupipeline.tools.{module}.SYSTEM_ROOT", root / "opt" / "tools")
        monkeypatch.setattr(f"emupipeline.tools.{module}.SYSTEM_BIN", root / "opt" / "bin")

    # No network in the tests: a test that needs a download simulates urlopen itself.
    import urllib.request

    def _no_network(*args: object, **kwargs: object) -> None:
        raise AssertionError(f"a test tried to use the network: {args[:1]}")

    def _no_network_opener(self: object, *args: object, **kwargs: object) -> None:
        raise AssertionError(f"a test tried to use the network: {args[:1]}")

    monkeypatch.setattr(urllib.request, "urlopen", _no_network)
    # tools.sources opens with its own opener (redirect only to HTTPS).
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", _no_network_opener)

    from emupipeline.core.config import reset_config
    from emupipeline.core.logger import reset_loggers

    reset_loggers(clear_global=True)
    reset_config()  # each test loads its own config (late)
    yield
    reset_loggers(clear_global=True)
    reset_config()


# ── Real browser (Node + playwright) ─────────────────────────────────────


def node_playwright() -> bool:
    """Is Node available, with the packages "playwright" (and Chromium) and "axe-core"?"""
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        return False
    probe = subprocess.run(  # noqa: S603 — fixed arguments, no shell
        [node, "-e", "require('playwright'); require('axe-core')"],
        capture_output=True,
        timeout=30,
        check=False,
    )
    return probe.returncode == 0


@pytest.fixture
def browser_ready() -> None:
    """
    Test that opens a real browser.

    Without Node + playwright: skipped on the computer of a developer, but it **fails** when
    `EMUPIPELINE_REQUIRE_BROWSER=1` (the CI): a browser test does not go away without a message.
    """
    if node_playwright():
        return
    reason = (
        "Node + playwright + axe-core are not installed (npm i -g playwright axe-core && npx "
        "playwright install chromium)"
    )
    if os.environ.get("EMUPIPELINE_REQUIRE_BROWSER") == "1":
        pytest.fail(f"{reason}; EMUPIPELINE_REQUIRE_BROWSER=1 makes the browser mandatory")
    pytest.skip(reason)


@pytest.fixture
def strict_stdio() -> Any:
    """
    stdout and stderr in strict UTF-8 (terminal with a UTF-8 locale): a surrogate raises.

    Use (pytest changes sys.stdout between the setup and the test: thus a `with`):
        with strict_stdio() as read:
            main([...])
        out, err = read()
    """
    import contextlib
    import io

    @contextlib.contextmanager
    def strict() -> Any:
        raw = (io.BytesIO(), io.BytesIO())
        out, err = (io.TextIOWrapper(b, encoding="utf-8", errors="strict") for b in raw)

        def read() -> tuple[str, str]:
            out.flush()
            err.flush()
            return raw[0].getvalue().decode("utf-8"), raw[1].getvalue().decode("utf-8")

        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            yield read
        read()

    return strict
