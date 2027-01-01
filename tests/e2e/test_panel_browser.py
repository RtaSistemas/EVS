"""
Painel num navegador de verdade (WO-001 T15): sem erro de console e sem violação
de CSP ao abrir o painel e rodar uma simulação.

Precisa de Node e dos pacotes "playwright" (com o Chromium) e "axe-core" do Node. Sem eles, é
pulado (no CI, com EMUPIPELINE_REQUIRE_BROWSER=1, falha: fixture browser_ready). No ambiente de desenvolvimento: `npm i -g playwright axe-core && npx playwright
install chromium`.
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
PC_WINDOWS = [("1366", "768"), ("1920", "1080")]  # D27: só tamanhos de janela de PC


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _run_with_panel(script: Path, *args: str) -> dict:
    """Sobe o painel (o banco de configurações do teste), roda o script e lê o relatório."""
    import os

    port = _free_port()
    server = subprocess.Popen(
        [sys.executable, "-m", "emupipeline", "--web", "--no-browser", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=dict(os.environ),  # EMUPIPELINE_SETTINGS: o banco do teste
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
    """O que o axe-core consegue conferir da WCAG 2.2 A e AA, em cada tela e janela."""
    config_factory()
    report = _run_with_panel(A11Y_SCRIPT)
    assert report["problems"] == [], "\n".join(report["problems"])
    assert len(report["screens"]) > 15, report["screens"]


@pytest.mark.usefixtures("browser_ready")
def test_settings_screen_refuses_saves_and_shows_history(config_factory) -> None:
    """EVS-WO-006 T4: a tela recusa campo a campo, grava, mostra o que mudou."""
    from emupipeline.core import settings

    cfg = config_factory()
    (cfg.get("paths", "images") / "snes").mkdir(parents=True)  # o seletor começa aqui
    report = _run_with_panel(SETTINGS_SCRIPT, "edit")
    assert report["problems"] == [], report
    assert "51" in report["refused"]  # o limite do schema
    assert report["where"].startswith(f"Version {report['before'] + 1} ")
    assert "(panel)" in report["where"]
    assert report["revisions"] == report["before"] + 1
    assert report["diff"] == "videos.crf 28 → 22"
    assert report["picked"] is True and report["dirty"] is True  # escolhido, ainda não gravado
    now = settings.current()
    assert now is not None and now.data["videos"]["crf"] == 22


@pytest.mark.usefixtures("browser_ready")
def test_panel_opens_on_settings_when_nothing_is_configured(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
    report = _run_with_panel(SETTINGS_SCRIPT, "empty")
    assert report["problems"] == [], report
    assert report["opened"] is True and "Nothing is configured" in report["alert"]
    assert report["alertColor"] == report["warnColor"]  # falta algo, não é erro
    assert report["noIcon"] == []
    assert report["waiting"] == []  # nenhum cartão fica em "Carregando…" para sempre
    assert all("onfigur" in text for text in report["cards"].values()), report["cards"]


@pytest.mark.usefixtures("browser_ready")
@pytest.mark.skipif(shutil.which("magick") is None, reason="needs ImageMagick (CI has it)")
def test_first_run_from_settings_to_undo(tmp_path, monkeypatch) -> None:
    """Quem só quer converter capas: um campo, um clique, e o Desfazer no resultado."""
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
    assert "paths.images" in report["keys"]  # a chave do terminal continua à vista
    assert report["selected"] == ["convert_webp"]
    assert report["listTop"] < 300  # sem rolar
    assert "missing: Master DAT" in report["splitTags"]
    assert "icons/warn.svg" in report["missingIcon"]
    assert report["webpTags"] == ["changes files"]
    assert "Split DAT" in report["leftOut"]  # o que ficou de fora é dito
    assert "3 replaced file(s)" in report["note"] and "emupipeline trash" not in report["note"]
    assert "Run completed" in report["log"]
    assert "dot-ok" in report["logsDot"]  # a tela não fica com o estado de antes da execução
    assert report["stillSelected"] == ["convert_webp"]
    assert "Undone" in report["after"]
    assert {p: p.read_bytes() for p in covers.glob("*.png")} == pictures
    assert list(covers.glob("*.webp")) == []


@pytest.mark.usefixtures("browser_ready")
def test_everything_works_from_the_keyboard_and_zoomed() -> None:
    """Tab por tudo: nome legível, foco visível e não coberto; leitor de tela; zoom de 400%."""
    report = _run_with_panel(KEYBOARD_SCRIPT)
    assert report["problems"] == [], "\n".join(report["problems"])
    assert report["stops"] > 40


@pytest.mark.usefixtures("browser_ready")
def test_originals_card_restores_a_file(config_factory, tmp_project) -> None:
    """EVS-WO-007 T0/T1: o cartão lista, pergunta e restaura; reverificar começa desligado."""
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
    """D32: nada é apagado; o painel diz qual pasta não achou em vez de "Apagado: 0 B"."""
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
    """EVS-WO-007 T4: varre uma pasta pelo painel e o resumo aparece no cartão."""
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
    # Nada some sem aviso (D31).
    assert "different folder of pictures" in report["triage"]
    assert "500 of 502" in report["pvBefore"]
    assert report["pvOptions"] == 1 and report["pvAfter"] == ""
    assert "Quick only" in report["head"]
    assert report["trimmedBefore"] and not report["trimmedAfter"]
    assert "is not complete" in report["partial"]


@pytest.mark.usefixtures("browser_ready")
def test_pickers_choose_a_file_and_make_a_folder(config_factory, tmp_path) -> None:
    """Seletor: arquivo (DAT) clicando nele, pasta com "Nova pasta…", e ocultos sob pedido."""
    config_factory()
    root = tmp_path / "select"
    (root / ".hidden").mkdir(parents=True)
    (root / "a.dat").write_text("<datafile/>", encoding="utf-8")
    report = _run_with_panel(PICKER_SCRIPT, str(root))
    assert report["problems"] == [], report
    assert report["stayed"] is True  # resposta antiga não troca a pasta que o usuário pediu
    assert report["title"] == "Select a file" and report["chooseHidden"] is True
    assert (report["hiddenBefore"], report["hiddenAfter"]) == (0, 1)
    assert report["datValue"] == str(root / "a.dat")
    assert report["folderTitle"] == "Select a folder" and report["mkdirVisible"] is True
    assert report["shortcuts"] >= 1
    assert report["typedKept"] is True  # a lista que chega não apaga o caminho digitado
    assert report["imagesValue"] == str(root / "New folder") and (root / "New folder").is_dir()


@pytest.mark.usefixtures("browser_ready")
def test_dats_card_opens_the_forms_and_packs_in_dry_run(config_factory) -> None:
    """EVS-WO-008 T4: o cartão de DATs lista as fontes e empacota só mostrando."""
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
    assert report["cancelHiddenIdle"] is True  # Cancelar só aparece com um comando rodando
    assert report["packPosts"] == 1  # clique duplo em Executar: um pedido só
    assert report["unlabeled"] == []


@pytest.mark.usefixtures("browser_ready")
def test_dialogs_work_from_the_keyboard(config_factory) -> None:
    """Diálogos: o foco entra, Esc fecha e o foco volta ao botão; todo controle tem nome."""
    config_factory()
    report = _run_with_panel(DIALOGS_SCRIPT)
    assert report["problems"] == [], report
    assert report["unnamed"] == [] and report["duplicateIds"] == []
    for opener, result in report["dialogs"].items():
        assert result == {"focusInside": True, "escCloses": True, "focusBack": True}, opener
    assert report["tabStaysInSettings"] is True  # Tab num campo vai ao próximo, não ao topo
    # A confirmação de "Executar" lê a config de agora (mudada depois de a página abrir).
    assert "moves the original disc image; it stays in" in report["confirm"], report["confirm"]


@pytest.mark.usefixtures("browser_ready")
@pytest.mark.parametrize(("width", "height"), PC_WINDOWS)
def test_settings_errors_conflicts_and_drafts(config_factory, width: str, height: str) -> None:
    """Erros sem campo e de grupo aparecem; 409 relê e mantém; JSON pela metade fica."""
    config_factory()
    report = _run_with_panel(FIXES_SCRIPT, "settings", width, height)
    assert report["problems"] == [], report
    # 1: erro sem campo vai para o aviso no topo; a seção mostrada continua existindo.
    assert "full configuration refused" in report["banner"]
    assert report["sectionAfter422"] == "imaging"
    assert "full configuration refused" in report["bannerInImaging"]
    # 2: erro do grupo e erro aninhado (imaging.presets.meu) aparecem na seção.
    assert any("group imaging refused" in t for t in report["imagingErrors"]), report
    assert any("unknown operation" in t for t in report["imagingErrors"]), report
    # 6: o rascunho de JSON inválido sobrevive a redesenhos e conta como mudança.
    assert report["draftKept"] == '{"meu": [' and report["draftAfterRedraw"] == '{"meu": ['
    assert report["draftError"] == "this JSON is not valid"
    assert report["draftDirty"] is True and report["draftSaveEnabled"] is True
    assert report["closeAsked"] is True
    # 5: 409 relê, mantém a edição e a segunda tentativa grava as duas coisas.
    assert "examine them" in report["conflictToast"].lower()
    assert report["keptAfterConflict"] == "21"
    assert "is saved" in report["secondSave"]
    assert report["mergedLogLevel"] == "DEBUG"  # o que a outra aba gravou continua
    # 7: clique duplo em "restaurar" grava uma versão só.
    assert report["restoreAdded"] == 1


@pytest.mark.usefixtures("browser_ready")
@pytest.mark.parametrize(("width", "height"), PC_WINDOWS)
def test_panel_run_install_and_command_guards(
    config_factory, tmp_project: Path, width: str, height: str
) -> None:
    """Recusa não apaga o log; clique duplo em Instalar; erro geral; comando que roda."""
    from emupipeline.core import runlock

    cfg = config_factory()
    with runlock.hold(Path(cfg.base_dir), "test of the panel"):  # a execução real falha inteira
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
    """Seletor e "faltam ferramentas": o foco entra, fica dentro e volta a quem abriu."""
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
    """Relatório abre com o <style> e as miniaturas embutidas; script nenhum roda."""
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
    assert audit_page["background"] == "rgb(26, 26, 26)"  # o <style> do relatório vale
    triage_page = report["triage-test.html"]
    assert triage_page["background"] == "rgb(18, 52, 86)" and triage_page["images"] == [1]
    assert report["evil.html"]["dialogs"] == []  # nenhum script rodou
    assert report["jsStatus"] == 404


@pytest.mark.usefixtures("browser_ready")
@pytest.mark.parametrize(("width", "height"), PC_WINDOWS)
def test_events_closed_by_a_new_token_show_how_to_get_back(
    config_factory, width: str, height: str
) -> None:
    """Painel na rede reiniciado: /api/events dá 401, a conexão fecha de vez e a tela dizia
    "SERVIDOR OFFLINE" para sempre. Agora um aviso fixo manda abrir o endereço novo."""
    config_factory()
    report = _run_with_panel(RECONNECT_SCRIPT, "token", width, height)
    assert report["problems"] == [], report
    assert report["bannerVisible"] is True, report
    assert "address" in report["bannerText"] and "terminal" in report["bannerText"]
    assert "Connected" not in report["badgeWhileRefused"]
    # Aberto o endereço novo (mesmo cookie, outra aba), a tela volta sozinha.
    assert "Connected" in report["badgeAfter"] and report["bannerVisibleAfter"] is False


@pytest.mark.usefixtures("browser_ready")
@pytest.mark.parametrize(("width", "height"), PC_WINDOWS)
def test_events_closed_by_a_server_error_retry_until_it_is_back(
    config_factory, width: str, height: str
) -> None:
    """Uma resposta de erro fechava o EventSource para sempre; agora tenta de novo com espera."""
    config_factory()
    report = _run_with_panel(RECONNECT_SCRIPT, "down", width, height)
    assert report["problems"] == [], report
    assert report["bannerVisible"] is False  # não é caso de token: só tenta de novo
    assert "No connection" in report["badgeWhileRefused"]
    assert report["triesWhileRefused"] >= 2, report  # a primeira recusa e pelo menos uma nova
    assert "Connected" in report["badgeAfter"], report


@pytest.mark.usefixtures("browser_ready")
def test_sequence_and_favorites(config_factory) -> None:
    """Mudar a ordem (botões, mouse), salvar com nome, recarregar, substituir, apagar e rodar."""
    from emupipeline.core import favorites

    config_factory()
    report = _run_with_panel(FAVORITES_SCRIPT)
    assert report["problems"] == [], report
    fav = favorites.get("Night")
    assert fav.steps == ("convert_webp", "upscale_images", "organize_images")
    assert (fav.mode, fav.threads, fav.stop_on_error) == ("audit", 2, False)
    assert favorites.names() == ["Night"]  # o outro foi apagado pela tela


@pytest.mark.usefixtures("browser_ready")
def test_areas_theme_and_readable_text(config_factory) -> None:
    """Uma área por vez, letra de 13 px para cima, um botão principal, tema claro lembrado."""
    config_factory()
    report = _run_with_panel(AREAS_SCRIPT)
    assert report["problems"] == [], "\n".join(report["problems"])
