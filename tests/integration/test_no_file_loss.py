"""
No file of the user is lost (simulation of all the flows).

Makes a collection with files "of the user" in each folder that a step touches, runs the program as
in the terminal, with the real tools, and checks with the SHA-256: the contents of each file that
existed before are still on the disk, in place or in the folder of kept files. Then it restores all
and checks that each file came back to its place.

A script replaces upscayl-bin (no GPU in the test); all the others are real.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path
from typing import Any

import pytest

_NEEDED = ("magick", "chdman", "igir", "ffmpeg", "ffprobe")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(shutil.which(t) is None for t in _NEEDED), reason="real programs are missing"
    ),
]

MAGICK = shutil.which("magick") or ""
ORIGINALS = ".emupipeline-original"
STEPS = (
    "dat_split",
    "rom_manager",
    "validate_roms",
    "compare_folders",
    "organize_images",
    "convert_webp",
    "upscale_images",
    "optimize_videos",
    "generate_metadata",
    "ports_launchers",
    "compress_roms",
    "image_presets",
    "image_triage",
    "image_normalize",
)
# Folders and files of the program itself (not of the user).
OURS = (".emupipeline", ".cache", "rep", "logs", "home")

FAKE_UPSCAYL = """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in -i) i="$2";; -o) o="$2";; -s) s="$2";; esac; shift
done
exec magick "${i}[0]" -resize "$((s * 100))%" "$o"
"""


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(base: Path) -> dict[str, str]:
    """Relative path → SHA-256 of each file of the user (without the ones of the program)."""
    found = {}
    for folder, dirs, files in os.walk(base):
        rel = Path(folder).relative_to(base)
        if rel == Path():
            dirs[:] = [d for d in dirs if d not in OURS]
        dirs[:] = [d for d in dirs if d != ORIGINALS]
        for name in files:
            path = Path(folder) / name
            if path.is_file():
                found[(rel / name).as_posix()] = _sha(path)
    return found


def contents(base: Path) -> set[str]:
    """SHA-256 of all that is on the disk, with the folders of kept files."""
    return {_sha(p) for p in base.rglob("*") if p.is_file()}


class Library:
    """A test collection and the program that runs on it."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.home = base / "home"
        self.home.mkdir(parents=True)
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "EMUPIPELINE_SETTINGS": str(self.home / "settings.db"),
            "XDG_CONFIG_HOME": str(self.home / "c"),
            "XDG_DATA_HOME": str(self.home / "d"),
            "PYTHONPATH": str(Path(__file__).parents[2] / "src"),
        }
        self._fill()
        self._configure()

    def put(self, rel: str, data: bytes | str) -> Path:
        path = self.base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        return path

    def magick(self, *args: str, to: str) -> None:
        path = self.base / to
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([MAGICK, *args, str(path)], check=True, capture_output=True)

    def _fill(self) -> None:
        xml = "<datafile><header><name>T</name></header>"
        for name, title in (("sf2", "Street Fighter II"), ("kof97", "KOF 97")):
            rom = f"rom of {name}".encode()
            xml += (
                f'<game name="{name}" sourcefile="cps/d.cpp"><description>{title}</description>'
                f'<rom name="p.bin" size="{len(rom)}" crc="{zlib.crc32(rom):08x}"/></game>'
            )
            path = self.base / "roms" / f"{name}.zip"
            path.parent.mkdir(exist_ok=True)
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("p.bin", rom)
        self.put("t.dat", xml + "</datafile>")
        # In the output folders, files of the user with the names that the steps write.
        self.put("out/roms/sf2.zip", "my sf2.zip, edited")
        self.put("out/roms/save.sav", "meu save")
        self.put("out/dats/cps.dat", "my DAT of cps")
        self.put("out/dats/other.dat", "<datafile><header><name>Meu</name></header></datafile>")
        self.put(
            "out/roms/gamelist.xml",
            "<gameList><game><path>./sf2.zip</path><name>Meu</name></game></gameList>",
        )
        self.put("launch/Game/autorun.sh", "# meu launcher")
        self.put("launch/Game.desktop", "meu desktop")
        self.put("ports/Game/game.sh", "#!/bin/sh")
        # Discs
        self.put("roms/psx/a.bin", bytes(range(256)) * 9 * 200 + b"\0" * (2352 * 200 - 460800))
        self.put(
            "roms/psx/a.cue",
            'FILE "a.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n',
        )
        self.put("roms/psx/a.iso", b"I" * 2048 * 20)
        self.put("roms/ps2/b.iso", b"B" * 2048 * 300)
        self.put("roms/ps2/bad.cue", 'FILE "missing.bin" BINARY\n')
        # Pictures
        self.magick("-size", "60x80", "plasma:red-blue", to="img/psx/covers/cover.png")
        self.magick("-size", "60x80", "plasma:tan-navy", to="img/psx/covers/photo.jpg")
        self.magick("-size", "60x80", "plasma:gold-navy", to="img/psx/covers/par.png")
        self.magick("-size", "60x80", "plasma:lime-navy", to="img/psx/covers/par.jpg")
        self.magick("-size", "60x80", "plasma:pink-navy", to="img/psx/covers/par.webp")
        self.magick("-size", "90x40", "xc:none", "-fill", "#f00", "-draw", "circle 40,20 40,5",
                    to="img/psx/marquees/logo.png")  # fmt: skip
        self.magick("-size", "16x16", "pattern:checkerboard", to="img/psx/screenshots/px.png")
        self.put("img/psx/covers/bad.png", b"\x89PNG broken")
        self.put("img/psx/covers/leia.txt", "my notes")
        self.magick("-size", "50x50", "plasma:cyan-black", to="inbox/sf2.png")
        self.magick("-size", "50x50", "plasma:cyan-red", to="inbox/Street Fighter 2.png")
        self.magick("-size", "50x50", "plasma:white-red", to="inbox/unknown.png")
        self.magick("-size", "50x50", "plasma:blue-red", to="img/cps/kof97.png")
        # Videos
        for name, codec in (("a.avi", "mpeg4"), ("b.mp4", "mpeg4"), ("c.mkv", "libx264")):
            path = self.base / "vid" / name
            path.parent.mkdir(exist_ok=True)
            subprocess.run(
                [shutil.which("ffmpeg") or "", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=64x48:d=1:r=5",
                 "-c:v", codec, str(path)], check=True,
            )  # fmt: skip
        self.put("vid/bad.mkv", "not a video")
        # Compare folders
        self.put("cmp_a/x.rom", "same")
        self.put("cmp_b/x.rom", "same")
        self.put("cmp_a/y.rom", "from A")
        self.put("cmp_b/y.rom", "from B")

    def _configure(self) -> None:
        exe = self.home / "upscayl-bin"
        exe.write_text(FAKE_UPSCAYL)
        exe.chmod(0o755)
        for ext in ("param", "bin"):
            (self.home / "models").mkdir(exist_ok=True)
            (self.home / "models" / f"realesrgan-x4plus.{ext}").write_text("7767517\n")
        b = str(self.base)
        self.config: dict[str, Any] = {
            "schema_version": 7,
            "global": {"base_dir": b},
            "paths": {
                "dat_file": "t.dat", "input_roms": "roms", "output_roms": "out/roms",
                "images": "img", "images_inbox": "inbox", "videos": "vid",
                "output_xml": "out/roms/gamelist.xml", "output_dats": "out/dats",
                "output_reports": "rep", "output_logs": "logs",
            },
            "tools": {"upscayl": {"path": str(exe)}},
            "upscale": {"models_dir": str(self.home / "models")},
            "compress": {"delete_original": True},
            "compare": {
                "source_a": f"{b}/cmp_a", "source_b": f"{b}/cmp_b",
            },
            "ports": {"source_dir": f"{b}/ports", "output_dir": f"{b}/launch"},
        }  # fmt: skip
        self.configure({})

    def configure(self, changes: dict[str, Any]) -> None:
        for section, values in changes.items():
            self.config.setdefault(section, {}).update(values)
        path = self.home / "c.json"
        path.write_text(json.dumps(self.config))
        done = self.run("config", "import", str(path))
        assert done.returncode == 0, done.stdout + done.stderr

    def command(self, *args: str) -> list[str]:
        return [sys.executable, "-m", "emupipeline", *args]

    def run(self, *args: str, env: dict[str, str] | None = None) -> Any:
        return subprocess.run(
            self.command(*args), env={**self.env, **(env or {})}, cwd=self.home,
            capture_output=True, text=True, timeout=170, check=False, stdin=subprocess.DEVNULL,
        )  # fmt: skip

    def copy(self, base: Path) -> Library:
        """The same collection in a different folder (which is made again)."""
        shutil.rmtree(base, ignore_errors=True)
        shutil.copytree(self.base, base, symlinks=True)
        other = Library.__new__(Library)
        other.base, other.home = base, base / "home"
        old, new = str(self.base), str(base)
        other.env = {k: v.replace(old, new) for k, v in self.env.items()}
        other.config = json.loads(json.dumps(self.config).replace(old, new))
        other.configure({})
        return other

    def restore_all(self) -> None:
        """Undo each run, from the newest to the oldest."""
        from emupipeline.core import state, trash

        with state.connect(self.base) as conn:  # rowid: two runs in the same second
            rows = conn.execute("SELECT run_id FROM trash_dirs ORDER BY rowid DESC").fetchall()
        runs = [r for r in dict.fromkeys(row[0] for row in rows) if "restore" not in r]
        for run_id in runs:
            trash.restore(self.base, run_id, replace_existing=True)


def lost(before: dict[str, str], base: Path) -> list[str]:
    """Files with contents that are not anywhere on the disk now."""
    now = contents(base)
    return sorted(path for path, digest in before.items() if digest not in now)


@pytest.fixture
def library(tmp_path: Path) -> Library:
    return Library(tmp_path / "base")


def test_every_step_in_sequence_loses_nothing_and_everything_goes_back(library: Library) -> None:
    before = snapshot(library.base)
    for round_ in (1, 2):  # the second time finds what only breaks when it is repeated
        if round_ == 2:  # the user keeps a file in a folder that the program made
            library.put("launch/meu.txt", "my note")
            before = {**before, **{"launch/meu.txt": _sha(library.base / "launch/meu.txt")}}
        for step in STEPS:
            done = library.run("--step", step)
            assert "Traceback" not in done.stdout + done.stderr, done.stderr
            assert lost(before, library.base) == [], f"volta {round_}, step {step}: {done.stdout}"
    library.restore_all()
    after = snapshot(library.base)
    wrong = {p: after.get(p, "lost") for p, d in before.items() if after.get(p) != d}
    assert wrong == {}


@pytest.mark.parametrize("flag", ["--dry-run", "--audit"])
def test_simulate_and_audit_change_nothing(library: Library, flag: str) -> None:
    before = snapshot(library.base)
    for step in STEPS:
        library.run("--step", step, flag)
        assert snapshot(library.base) == before, f"step {step} {flag}"
    assert not list(library.base.rglob(ORIGINALS))


# Kill the process immediately before the Nth operation that changes the disk (audit hook of
# Python).
KILLER = """
import os, signal, sys
left, base = int(os.environ["KILL_AT"]), os.environ["KILL_BASE"]
CHANGES = {"os.rename", "os.remove", "os.link", "os.symlink", "os.rmdir", "os.truncate",
           "shutil.copyfile", "shutil.move", "shutil.rmtree", "subprocess.Popen"}
def writes(event, args):
    return (event == "open" and isinstance(args[2], int) and args[2] & (os.O_WRONLY | os.O_RDWR)
            and str(args[0]).startswith(base) and "/logs/" not in str(args[0]))
def hook(event, args):
    global left
    if event in CHANGES or writes(event, args):
        left -= 1
        if left == 0:
            os.kill(os.getpid(), signal.SIGKILL)
sys.addaudithook(hook)
from emupipeline.cli import main
main()
"""


# (step, each how many operations): the ones of pictures and video have tens of them, all equal.
@pytest.mark.parametrize(
    ("step", "every"),
    [("dat_split", 2), ("rom_manager", 1), ("compare_folders", 1), ("organize_images", 2), ("convert_webp", 7), ("upscale_images", 11), ("optimize_videos", 7), ("generate_metadata", 1), ("ports_launchers", 2), ("compress_roms", 3), ("image_presets", 7),
     ("image_normalize", 7)],
)  # fmt: skip
def test_killed_at_any_moment_loses_nothing(tmp_path: Path, step: str, every: int) -> None:
    template = Library(tmp_path / "t")
    at = 1
    while True:
        library = template.copy(tmp_path / "k")
        before = snapshot(library.base)
        killed = subprocess.run(
            [sys.executable, "-c", KILLER, "--step", step],
            env={**library.env, "KILL_AT": str(at), "KILL_BASE": str(library.base)},
            cwd=library.home, capture_output=True, timeout=170, check=False,
        )  # fmt: skip
        assert lost(before, library.base) == [], f"operation {at}"
        library.run("--step", step)  # the next run continues from there
        assert lost(before, library.base) == [], f"operation {at}, on the way back"
        library.restore_all()
        after = snapshot(library.base)
        assert [p for p, d in before.items() if after.get(p) != d] == [], f"operation {at}"
        if killed.returncode != -9:
            break
        at += every
    assert at > 1


def test_restore_killed_at_any_moment_loses_nothing(tmp_path: Path) -> None:
    library = Library(tmp_path / "base")  # always in the same place: the record is absolute
    before = snapshot(library.base)
    library.run("--step", "convert_webp")
    produced = {**before, **snapshot(library.base)}
    shutil.copytree(library.base, tmp_path / "saved", symlinks=True)
    at, code = 1, -9
    while code == -9:
        shutil.rmtree(library.base)
        shutil.copytree(tmp_path / "saved", library.base, symlinks=True)
        (run_id,) = {p.name for p in library.base.rglob(f"{ORIGINALS}/*") if p.is_dir()}
        code = subprocess.run(
            [sys.executable, "-c", KILLER, "trash", "restore", run_id],
            env={**library.env, "KILL_AT": str(at), "KILL_BASE": str(library.base)},
            cwd=library.home, capture_output=True, timeout=170, check=False,
        ).returncode  # fmt: skip
        assert lost(produced, library.base) == [], f"operation {at}"
        library.restore_all()
        after = snapshot(library.base)
        assert [p for p, d in before.items() if after.get(p) != d] == [], f"operation {at}"
        at += 5
    assert code == 0
    assert at > 6
