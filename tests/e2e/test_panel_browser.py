"""
Panel in a real browser (WO-001 T15): no console error and no CSP violation when the panel opens and
runs a simulation.

It needs Node and the Node packages "playwright" (with Chromium) and "axe-core". Without them, it is
skipped (in the CI, with EMUPIPELINE_REQUIRE_BROWSER=1, it fails: fixture browser_ready). In the
development environment: `npm i -g playwright axe-core && npx playwright install chromium`.
"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).with_name("browser") / "panel_check.js"
SETTINGS_SCRIPT = Path(__file__).with_name("browser") / "settings_check.js"
ORIGINALS_SCRIPT = Path(__file__).with_name("browser") / "originals_check.js"
CATALOG_SCRIPT = Path(__file__).with_name("browser") / "catalog_check.js"
PICKER_SCRIPT = Path(__file__).with_name("browser") / "picker_check.js"
DATS_SCRIPT = Path(__file__).with_name("browser") / "dats_check.js"
DIALOGS_SCRIPT = Path(__file__).with_name("browser") / "dialogs_check.js"
FIXES_SCRIPT = Path(__file__).with_name("browser") / "fixes_check.js"
RECONNECT_SCRIPT = Path(__file__).with_name("browser") / "reconnect_check.js"
A11Y_SCRIPT = Path(__file__).with_name("browser") / "a11y_check.js"
FAVORITES_SCRIPT = Path(__file__).with_name("browser") / "favorites_check.js"
AREAS_SCRIPT = Path(__file__).with_name("browser") / "areas_check.js"
FIRST_RUN_SCRIPT = Path(__file__).with_name("browser") / "first_run_check.js"
KEYBOARD_SCRIPT = Path(__file__).with_name("browser") / "keyboard_check.js"
PC_WINDOWS = [("1366", "768"), ("1920", "1080")]  # D27: only PC window sizes


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _run_with_panel(script: Path, *args: str) -> dict:
    """Start the panel (the settings database of the test), run the script, and read the report."""
    import os

    port = _free_port()
    server = subprocess.Popen(
        [sys.executable, "-m", "emupipeline", "--web", "--no-browser", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=dict(os.environ),  # EMUPIPELINE_SETTINGS: the database of the test
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.2)
        result = subprocess.run(
            [shutil.which("node") or "node", str(script), f"http://127.0.0.1:{port}/", *args],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    finally:
        server.terminate()
        server.wait(timeout=10)
    report: dict = json.loads(result.stdout.strip().splitlines()[-1])
    return report


@pytest.mark.usefixtures("browser_ready")
def test_panel_has_no_console_errors_or_csp_violations(config_factory) -> None:
    config_factory()
    report = _run_with_panel(SCRIPT)
    assert report["problems"] == [], report
    assert report["fontsOk"] is True
    assert "simul" in report["badge"]


@pytest.mark.usefixtures("browser_ready")
def test_every_screen_meets_wcag_22_aa(config_factory) -> None:
    """What axe-core can check of WCAG 2.2 A and AA, on each screen and dialog."""
    config_factory()
    report = _run_with_panel(A11Y_SCRIPT)
    assert report["problems"] == [], "\n".join(report["problems"])
    assert len(report["screens"]) > 15, report["screens"]


@pytest.mark.usefixtures("browser_ready")
def test_settings_screen_refuses_saves_and_shows_history(config_factory) -> None:
    """EVS-WO-006 T4: the screen refuses field by field, saves, and shows what changed."""
    from emupipeline.core import settings

    cfg = config_factory()
    (cfg.get("paths", "images") / "snes").mkdir(parents=True)  # the selector starts here
    report = _run_with_panel(SETTINGS_SCRIPT, "edit")
    assert report["problems"] == [], report
    assert "51" in report["refused"]  # the limit of the schema
    assert report["where"].startswith(f"Version {report['before'] + 1} ")
    assert "(panel)" in report["where"]
    assert report["revisions"] == report["before"] + 1
    assert report["diff"] == "videos.crf 28 → 22"
    assert report["picked"] is True and report["dirty"] is True  # selected, not saved yet
    now = settings.current()
    assert now is not None and now.data["videos"]["crf"] == 22


@pytest.mark.usefixtures("browser_ready")
def test_panel_opens_on_settings_when_nothing_is_configured(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
    report = _run_with_panel(SETTINGS_SCRIPT, "empty")
    assert report["problems"] == [], report
    assert report["opened"] is True and "Nothing is configured" in report["alert"]
    assert report["alertColor"] == report["warnColor"]  # something is missing, it is not an error
    assert report["noIcon"] == []
    assert report["waiting"] == []  # no card stays at "Loading…" forever
    assert all("onfigur" in text for text in report["cards"].values()), report["cards"]


@pytest.mark.usefixtures("browser_ready")
@pytest.mark.skipif(shutil.which("magick") is None, reason="needs ImageMagick (CI has it)")
def test_first_run_from_settings_to_undo(tmp_path, monkeypatch) -> None:
    """A user who only wants to convert covers: one field, one click, and the Undo in the result."""
    monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
    base = tmp_path / "games"
    covers = base / "media" / "covers"
    covers.mkdir(parents=True)
    pictures = {}
    for n in range(3):
        path = covers / f"Éclair {n}.png"
        picture = f"gradient:rgb({n * 40},9,9)-white"
        subprocess.run([shutil.which("magick"), "-size", "64x64", picture, str(path)], check=True)
        pictures[path] = path.read_bytes()

    report = _run_with_panel(FIRST_RUN_SCRIPT, str(base))
    assert report["problems"] == [], report
    assert len(report["fields"]) <= 6 and "Base folder" in report["fields"]
    assert "paths.images" in report["keys"]  # the key of the terminal is still visible
    assert report["selected"] == ["convert_webp"]
    assert report["listTop"] < 300  # without a scroll
    assert "missing: Master DAT" in report["splitTags"]
    assert "icons/warn.svg" in report["missingIcon"]
    assert report["webpTags"] == ["changes files"]
    assert "Split DAT" in report["leftOut"]  # what was left out is told
    assert "3 replaced file(s)" in report["note"] and "emupipeline trash" not in report["note"]
    assert "Run completed" in report["log"]
    assert "dot-ok" in report["logsDot"]  # the screen does not keep the state from before the run
    assert report["stillSelected"] == ["convert_webp"]
    assert "Undone" in report["after"]
    assert {p: p.read_bytes() for p in covers.glob("*.png")} == pictures
    assert list(covers.glob("*.webp")) == []


@pytest.mark.usefixtures("browser_ready")
def test_everything_works_from_the_keyboard_and_zoomed() -> None:
    """Tab through all: readable name, visible and uncovered focus; screen reader; zoom of 400%."""
    report = _run_with_panel(KEYBOARD_SCRIPT)
    assert report["problems"] == [], "\n".join(report["problems"])
    assert report["stops"] > 40


@pytest.mark.usefixtures("browser_ready")
def test_originals_card_restores_a_file(config_factory, tmp_project) -> None:
    """EVS-WO-007 T0/T1: the card lists, asks, and restores; the check of finished files starts off."""
    from emupipeline.core.trash import Trash

    config_factory()
    src = tmp_project / "output" / "images" / "sf2.png"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(b"png original")
    Trash(tmp_project, "20200101-000000-abcdef").discard(src, step="Convert", reason=("converted"))
    report = _run_with_panel(ORIGINALS_SCRIPT)
    assert report["problems"] == [], report
    assert "1 kept file(s)" in report["summary"] and report["reverifyDefault"] is False
    assert report["after"] == "There are no kept files."
    assert "Restore 20200101-000000-abcdef?" in report["dialogs"][0]
    assert src.read_bytes() == b"png original"


@pytest.mark.usefixtures("browser_ready")
def test_purge_with_the_disk_unplugged(config_factory, tmp_project) -> None:
    """D32: nothing is deleted; the panel tells which folder it did not find, not "Deleted: 0 B"."""
    from emupipeline.core import state
    from emupipeline.core.trash import Trash

    config_factory()
    src = tmp_project / "output" / "a.png"
    src.parent.mkdir(parents=True, exist_ok=True)
    for run_id in ("20200101-000000-abcdef", "20200102-000000-abcdef"):
        src.write_bytes(b"png")
        Trash(tmp_project, run_id).discard(src, step="s", reason="x")
    kept = src.parent / ".emupipeline-original"
    kept.rename(src.parent / "turned-off")
    with state.connect(tmp_project) as conn:
        conn.execute("UPDATE trash_dirs SET created = '2020-01-01T00:00:00'")
    report = _run_with_panel(ORIGINALS_SCRIPT, "unplugged")
    assert report["problems"] == [], report
    assert str(kept) in report["said"] and "is the disk off?" in report["said"]
    assert report["dialogs"] == []


@pytest.mark.usefixtures("browser_ready")
def test_catalog_scan_from_the_panel(config_factory, tmp_path) -> None:
    """EVS-WO-007 T4: scans a folder from the panel, and the summary is shown in the card."""
    cfg = config_factory()
    roms = tmp_path / "Emulation" / "roms" / "snes"
    roms.mkdir(parents=True)
    (roms / "game.sfc").write_bytes(b"rom" * 100)
    images = Path(str(cfg.get("paths", "images")))
    images.mkdir(parents=True, exist_ok=True)
    for n in range(502):
        (images / f"i{n:03}.png").write_bytes(b"x")
    reports = Path(str(cfg.get("paths", "output_reports")))
    reports.mkdir(parents=True, exist_ok=True)
    (reports / "triage-20260101-000000.csv").write_text(
        "file,classes,duplicate_group,width,height\n/other/a.png,small,,1,1\n"
    )
    report = _run_with_panel(CATALOG_SCRIPT, str(roms))
    assert report["problems"] == [], report
    assert "There is no catalog yet" in report["before"]
    assert report["benchTitle"] == "Upscale benchmark" and report["benchFields"] == 4
    assert "Completed" in report["log"]
    assert report["after"].startswith("1 volume(s)") and report["rows"] >= 1
    # Nothing goes away without a message (D31).
    assert "different folder of pictures" in report["triage"]
    assert "500 of 502" in report["pvBefore"]
    assert report["pvOptions"] == 1 and report["pvAfter"] == ""
    assert "Quick only" in report["head"]
    assert report["trimmedBefore"] and not report["trimmedAfter"]
    assert "is not complete" in report["partial"]


@pytest.mark.usefixtures("browser_ready")
def test_pickers_choose_a_file_and_make_a_folder(config_factory, tmp_path) -> None:
    """Selector: a file (DAT) with a click, a folder with "New folder…", and hidden ones on request."""
    config_factory()
    root = tmp_path / "select"
    (root / ".hidden").mkdir(parents=True)
    (root / "a.dat").write_text("<datafile/>", encoding="utf-8")
    report = _run_with_panel(PICKER_SCRIPT, str(root))
    assert report["problems"] == [], report
    assert (
        report["stayed"] is True
    )  # an old answer does not replace the folder that the user asked for
    assert report["title"] == "Select a file" and report["chooseHidden"] is True
    assert (report["hiddenBefore"], report["hiddenAfter"]) == (0, 1)
    assert report["datValue"] == str(root / "a.dat")
    assert report["folderTitle"] == "Select a folder" and report["mkdirVisible"] is True
    assert report["shortcuts"] >= 1
    assert report["typedKept"] is True  # the list that arrives does not delete the typed path
    assert report["imagesValue"] == str(root / "New folder") and (root / "New folder").is_dir()


@pytest.mark.usefixtures("browser_ready")
def test_dats_card_opens_the_forms_and_packs_in_dry_run(config_factory) -> None:
    """EVS-WO-008 T4: the card of DATs lists the sources, and the pack only shows what it would do."""
    config_factory()
    report = _run_with_panel(DATS_SCRIPT)
    assert report["problems"] == [], report
    assert "There are no downloaded DATs" in report["summary"]
    assert report["fetchTitle"] == "Download DATs from the internet"
    assert [s.rsplit("(", 1)[1] for s in report["sources"]] == ["fbneo)", "libretro)", "mame)"]
    assert (
        report["packTitle"] == "Make a pack of the downloaded files"
        and report["dryChecked"] is True
    )
    assert "Nothing is downloaded yet" in report["log"] and "Completed" in report["log"]
    assert report["cancelHiddenIdle"] is True  # Cancel is shown only with a command in progress
    assert report["packPosts"] == 1  # double click on Run: one request only
    assert report["unlabeled"] == []


@pytest.mark.usefixtures("browser_ready")
def test_dialogs_work_from_the_keyboard(config_factory) -> None:
    """Dialogs: the focus goes in, Esc closes, the focus returns to the button; each control has a
    name."""
    config_factory()
    report = _run_with_panel(DIALOGS_SCRIPT)
    assert report["problems"] == [], report
    assert report["unnamed"] == [] and report["duplicateIds"] == []
    for opener, result in report["dialogs"].items():
        assert result == {"focusInside": True, "escCloses": True, "focusBack": True}, opener
    assert (
        report["tabStaysInSettings"] is True
    )  # Tab in a field goes to the next one, not to the top
    # The confirmation of "Run" reads the current config (changed after the page opened).
    assert "moves the original disc image; it stays in" in report["confirm"], report["confirm"]


@pytest.mark.usefixtures("browser_ready")
@pytest.mark.parametrize(("width", "height"), PC_WINDOWS)
def test_settings_errors_conflicts_and_drafts(config_factory, width: str, height: str) -> None:
    """Errors without a field and of a group are shown; 409 reads again and keeps; a partial JSON
    stays."""
    config_factory()
    report = _run_with_panel(FIXES_SCRIPT, "settings", width, height)
    assert report["problems"] == [], report
    # 1: an error without a field goes to the message at the top; the shown section still exists.
    assert "full configuration refused" in report["banner"]
    assert report["sectionAfter422"] == "imaging"
    assert "full configuration refused" in report["bannerInImaging"]
    # 2: the error of a group and a nested error (imaging.presets.mine) are shown in the section.
    assert any("group imaging refused" in t for t in report["imagingErrors"]), report
    assert any("unknown operation" in t for t in report["imagingErrors"]), report
    # 6: the draft of an incorrect JSON stays after a new draw, and counts as a change.
    assert report["draftKept"] == '{"meu": [' and report["draftAfterRedraw"] == '{"meu": ['
    assert report["draftError"] == "this JSON is not valid"
    assert report["draftDirty"] is True and report["draftSaveEnabled"] is True
    assert report["closeAsked"] is True
    # 5: 409 reads again, keeps the edit, and the second attempt saves the two.
    assert "examine them" in report["conflictToast"].lower()
    assert report["keptAfterConflict"] == "21"
    assert "is saved" in report["secondSave"]
    assert report["mergedLogLevel"] == "DEBUG"  # what the other tab saved stays
    # 7: a double click on "restore" saves one version only.
    assert report["restoreAdded"] == 1


@pytest.mark.usefixtures("browser_ready")
@pytest.mark.parametrize(("width", "height"), PC_WINDOWS)
def test_panel_run_install_and_command_guards(
    config_factory, tmp_project: Path, width: str, height: str
) -> None:
    """A refusal does not delete the log; double click on Install; general error; a command that
    runs."""
    from emupipeline.core import runlock

    cfg = config_factory()
    with runlock.hold(Path(cfg.base_dir), "test of the panel"):  # the real run fails fully
        report = _run_with_panel(FIXES_SCRIPT, "panel", width, height)
    assert report["problems"] == [], report
    assert report["logKept"] is True  # 10
    assert report["runDisabledWhileCommand"] is True and report["runEnabledAfter"] is True
    assert report["cmdLog"] == "live line\n" and report["cmdPath"] == "/srv/roms-that-run"  # 12
    assert report["cmdTitleOther"] == "Catalog: scan a folder"
    assert report["installPosts"] == 1  # 8
    assert report["jobErrorVisible"] is True and "RunInProgress" in report["jobError"]  # 9


@pytest.mark.usefixtures("browser_ready")
@pytest.mark.parametrize(("width", "height"), PC_WINDOWS)
def test_dialog_focus_is_trapped_and_restored(config_factory, width: str, height: str) -> None:
    """Selector and "tools are missing": the focus goes in, stays in, and returns to its origin."""
    config_factory()
    report = _run_with_panel(FIXES_SCRIPT, "focus", width, height)
    assert report["problems"] == [], report
    assert report["pickerFocusInside"] is True
    assert report["pickerTabInside"] is True and report["pickerShiftTabInside"] is True
    assert report["pickerClosed"] is True and report["settingsStillOpen"] is True
    assert report["pickerFocusBack"] is True
    assert report["chooseFocus"] is True
    assert report["settingsTabInside"] is True
    assert report["missingTabInside"] is True and report["missingFocusBack"] is True


@pytest.mark.usefixtures("browser_ready")
@pytest.mark.parametrize(("width", "height"), PC_WINDOWS)
def test_reports_open_sandboxed_with_their_styles(
    config_factory, tmp_project: Path, width: str, height: str
) -> None:
    """A report opens with its <style> and its thumbnails; no script runs."""
    from emupipeline.core.execution_mode import AuditReport

    config_factory()
    reports = tmp_project / "output" / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    audit = AuditReport()
    audit.record(step="Test", action="move", source="/x/a.png")
    audit.export_html(reports / "audit_report.html")
    pixel = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg=="
    (reports / "triage-test.html").write_text(
        f"<!doctype html><title>Triage</title><style>body{{background:#123456}}</style><img "
        f'src="data:image/png;base64,{pixel}" alt="">',
        encoding="utf-8",
    )
    (reports / "evil.js").write_text("alert('js')", encoding="utf-8")
    (reports / "evil.html").write_text(
        "<!doctype html><title>Mal</title><script>alert('inline')</script>"
        '<script src="evil.js"></script>',
        encoding="utf-8",
    )
    report = _run_with_panel(FIXES_SCRIPT, "reports", width, height)
    assert report["problems"] == [], report
    audit_page = report["audit_report.html"]
    assert audit_page["status"] == 200
    assert audit_page["background"] == "rgb(26, 26, 26)"  # the <style> of the report is valid
    triage_page = report["triage-test.html"]
    assert triage_page["background"] == "rgb(18, 52, 86)" and triage_page["images"] == [1]
    assert report["evil.html"]["dialogs"] == []  # no script ran
    assert report["jsStatus"] == 404


@pytest.mark.usefixtures("browser_ready")
@pytest.mark.parametrize(("width", "height"), PC_WINDOWS)
def test_events_closed_by_a_new_token_show_how_to_get_back(
    config_factory, width: str, height: str
) -> None:
    """Panel on the network, started again: /api/events gives 401, the connection closes
    permanently, and the screen showed "SERVER OFFLINE" forever. Now a fixed message tells the user
    to open the new address."""
    config_factory()
    report = _run_with_panel(RECONNECT_SCRIPT, "token", width, height)
    assert report["problems"] == [], report
    assert report["bannerVisible"] is True, report
    assert "address" in report["bannerText"] and "terminal" in report["bannerText"]
    assert "Connected" not in report["badgeWhileRefused"]
    # After the new address is open (same cookie, different tab), the screen comes back by itself.
    assert "Connected" in report["badgeAfter"] and report["bannerVisibleAfter"] is False


@pytest.mark.usefixtures("browser_ready")
@pytest.mark.parametrize(("width", "height"), PC_WINDOWS)
def test_events_closed_by_a_server_error_retry_until_it_is_back(
    config_factory, width: str, height: str
) -> None:
    """An error answer closed the EventSource forever; now it tries again after a wait."""
    config_factory()
    report = _run_with_panel(RECONNECT_SCRIPT, "down", width, height)
    assert report["problems"] == [], report
    assert report["bannerVisible"] is False  # not a token problem: it only tries again
    assert "No connection" in report["badgeWhileRefused"]
    assert report["triesWhileRefused"] >= 2, report  # the first refusal and one more or more
    assert "Connected" in report["badgeAfter"], report


@pytest.mark.usefixtures("browser_ready")
def test_sequence_and_favorites(config_factory) -> None:
    """Change the sequence (buttons, mouse), save with a name, load again, replace, delete, and run."""
    from emupipeline.core import favorites

    config_factory()
    report = _run_with_panel(FAVORITES_SCRIPT)
    assert report["problems"] == [], report
    fav = favorites.get("Night")
    assert fav.steps == ("convert_webp", "upscale_images", "organize_images")
    assert (fav.mode, fav.threads, fav.stop_on_error) == ("audit", 2, False)
    assert favorites.names() == ["Night"]  # the other one was deleted on the screen


@pytest.mark.usefixtures("browser_ready")
def test_areas_theme_and_readable_text(config_factory) -> None:
    """One area at a time, text of 13 px or more, one main button, the light theme is remembered."""
    config_factory()
    report = _run_with_panel(AREAS_SCRIPT)
    assert report["problems"] == [], "\n".join(report["problems"])
