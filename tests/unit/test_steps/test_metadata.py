"""
Testes para MetadataGenerator.

Cobertura: sem DAT, NORMAL (cria gamelist.xml), DRY_RUN (não grava),
AUDIT (registra operação), AUDIT sem AuditReport, catver.ini.
"""

from __future__ import annotations

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode


@pytest.fixture
def dat(sample_dat):
    from emupipeline.core.dat_manager import DatMaster

    return DatMaster(sample_dat)


@pytest.fixture
def generator(dat, config_factory):
    config_factory()
    from emupipeline.steps.step_metadata import MetadataGenerator

    return MetadataGenerator(dat=dat)


# ---------------------------------------------------------------------------
# Guarda de entrada
# ---------------------------------------------------------------------------


class TestInputGuards:
    def test_no_dat_returns_early(self, config_factory, tmp_project):
        config_factory()
        from emupipeline.steps.step_metadata import MetadataGenerator

        gen = MetadataGenerator(dat=None)
        gen.run()  # não deve levantar exceção
        xml_out = tmp_project / "output" / "gamelist.xml"
        assert not xml_out.exists()

    def test_dat_passed_via_run(self, dat, config_factory, tmp_project):
        """DAT pode ser passado via run(dat=...) em vez do construtor."""
        config_factory()
        from emupipeline.steps.step_metadata import MetadataGenerator

        gen = MetadataGenerator()
        gen.run(dat=dat)  # não deve levantar exceção


# ---------------------------------------------------------------------------
# Modo NORMAL
# ---------------------------------------------------------------------------


class TestNormalMode:
    def test_creates_gamelist_xml(self, generator, tmp_project):
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")
        generator.run()
        xml_out = tmp_project / "output" / "gamelist.xml"
        assert xml_out.exists()

    def test_xml_contains_game_entry(self, generator, tmp_project):
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")
        generator.run()
        text = (tmp_project / "output" / "gamelist.xml").read_text()
        assert "<game>" in text or "<gameList>" in text

    def test_xml_has_game_name(self, generator, tmp_project):
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")
        generator.run()
        text = (tmp_project / "output" / "gamelist.xml").read_text()
        # sf2 tem descrição "Street Fighter II"
        assert "Street Fighter" in text

    def test_the_name_tag_is_name(self, generator, tmp_project):
        """O ES-DE lê <name>; com <n> os jogos apareciam sem nome."""
        import xml.etree.ElementTree as ET

        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")
        generator.run()
        game = ET.parse(tmp_project / "output" / "gamelist.xml").getroot().find("game")  # noqa: S314 — XML gerado pelo próprio teste
        assert game is not None and game.findtext("name", "").startswith("Street Fighter")
        assert game.find("n") is None

    def test_images_outside_the_gamelist_folder_use_the_full_path(
        self, dat, config_factory, tmp_project, tmp_path
    ):
        """paths.images em outro lugar (ex.: downloaded_media do ES-DE): o step não quebra."""
        import xml.etree.ElementTree as ET

        images = tmp_path / "es-de" / "downloaded_media"
        (images / "capcom").mkdir(parents=True)
        (images / "capcom" / "sf2.webp").write_bytes(b"WEBP")
        config_factory({"paths": {"images": str(images)}})
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")
        from emupipeline.steps.step_metadata import MetadataGenerator

        MetadataGenerator(dat=dat).run()
        game = ET.parse(tmp_project / "output" / "gamelist.xml").getroot().find("game")  # noqa: S314 — XML gerado pelo próprio teste
        assert game is not None and game.findtext("image") == str(images / "capcom" / "sf2.webp")

    def test_rom_path_is_relative_to_the_gamelist_folder(self, dat, config_factory, tmp_project):
        """gamelist.xml dentro da pasta das ROMs (como o ES lê): <path> é ./sf2.zip.

        Antes era relativo à pasta acima das ROMs (./roms/sf2.zip), e o ES não achava o jogo.
        """
        roms = tmp_project / "output" / "roms"
        config_factory({"paths": {"output_xml": str(roms / "gamelist.xml")}})
        (roms / "sf2.zip").write_bytes(b"ROM")
        from emupipeline.steps.step_metadata import MetadataGenerator

        MetadataGenerator(dat=dat).run()
        game = _parse(roms / "gamelist.xml").find("game")
        assert game is not None and game.findtext("path") == "./sf2.zip"

    def test_paths_are_relative_to_the_rom_folder(self, dat, config_factory, tmp_project, tmp_path):
        xml = tmp_path / "gamelists" / "mame" / "gamelist.xml"
        xml.parent.mkdir(parents=True)
        config_factory({"paths": {"output_xml": str(xml)}})
        rom = tmp_project / "output" / "roms" / "sf2.zip"
        rom.write_bytes(b"ROM")
        from emupipeline.steps.step_metadata import MetadataGenerator

        MetadataGenerator(dat=dat).run()
        game = _parse(xml).find("game")
        # O ES-DE resolve "./" pela pasta do sistema (as ROMs), e grava de volta assim.
        assert game is not None and game.findtext("path") == "./sf2.zip"

    @pytest.mark.parametrize("wrapped", [False, True])
    def test_alternative_emulator_of_es_de(self, dat, config_factory, tmp_project, wrapped):
        """O ES-DE grava <alternativeEmulator> fora do <gameList>: não é XML de uma raiz só.

        Antes: "ilegível"; o arquivo era trocado e os favoritos sumiam do ES-DE.
        """
        xml = tmp_project / "gamelists" / "arcade" / "gamelist.xml"
        xml.parent.mkdir(parents=True)
        config_factory({"paths": {"output_xml": str(xml)}})
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")
        choice = "<alternativeEmulator>\n\t<label>FinalBurn Neo</label>\n</alternativeEmulator>"
        game = "<game><path>./sf2.zip</path><favorite>true</favorite></game>"
        body = f"<gameList>{choice}{game}</gameList>" if wrapped else (
            f"{choice}<gameList>{game}</gameList>"
        )  # fmt: skip
        xml.write_text(f'<?xml version="1.0"?>\n{body}', encoding="utf-8")
        from emupipeline.steps.step_metadata import MetadataGenerator

        MetadataGenerator(dat=dat).run()
        written = xml.read_text(encoding="utf-8")
        assert written.count("FinalBurn Neo") == 1 and written.count("<path>") == 1
        # Fica onde o ES-DE a pôs; as duas formas são lidas por ele.
        outside = written.index("<alternativeEmulator>") < written.index("<gameList>")
        assert outside is not wrapped
        assert "<favorite>true</favorite>" in written and written.startswith("<?xml")
        MetadataGenerator(dat=dat).run()
        assert xml.read_text(encoding="utf-8") == written

    def test_entry_written_with_the_old_path_is_merged(self, dat, config_factory, tmp_project):
        """Gamelist gravado antes da correção (./roms/sf2.zip): os campos do usuário vêm junto."""
        roms = tmp_project / "output" / "roms"
        xml = roms / "gamelist.xml"
        config_factory({"paths": {"output_xml": str(xml)}})
        xml.write_text(
            "<gameList><game><path>./roms/sf2.zip</path><favorite>true</favorite></game>"
            "</gameList>",
            encoding="utf-8",
        )
        (roms / "sf2.zip").write_bytes(b"ROM")
        from emupipeline.steps.step_metadata import MetadataGenerator

        MetadataGenerator(dat=dat).run()
        games = _parse(xml).findall("game")
        assert [g.findtext("path") for g in games] == ["./sf2.zip"]
        assert games[0].findtext("favorite") == "true"

    def test_entries_stat_set(self, generator, tmp_project):
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")
        generator.run()
        assert generator.get_stats().get("entries", 0) >= 1

    def test_no_roms_in_dir_produces_empty_gamelist(self, generator, tmp_project):
        """Diretório output/roms vazio → gamelist.xml com zero entradas."""
        generator.run()
        xml_out = tmp_project / "output" / "gamelist.xml"
        assert xml_out.exists()
        text = xml_out.read_text()
        assert "<game>" not in text

    def test_includes_image_path_when_image_exists(self, dat, config_factory, tmp_project):
        """Quando imagem existe em output/images/<driver>/<rom>.webp, inclui <image>."""
        config_factory()
        # Cria ROM e imagem correspondente
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")
        img_dir = tmp_project / "output" / "images" / "capcom"
        img_dir.mkdir(parents=True, exist_ok=True)
        (img_dir / "sf2.webp").write_bytes(b"WEBP")

        from emupipeline.steps.step_metadata import MetadataGenerator

        gen = MetadataGenerator(dat=dat)
        gen.run()

        text = (tmp_project / "output" / "gamelist.xml").read_text()
        assert "<image>" in text


# ---------------------------------------------------------------------------
# Modo DRY_RUN
# ---------------------------------------------------------------------------


class TestDryRunMode:
    def test_dry_run_does_not_create_xml(self, dat, config_factory, tmp_project):
        config_factory()
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")

        from emupipeline.steps.step_metadata import MetadataGenerator

        MetadataGenerator(dat=dat, mode=ExecutionMode.DRY_RUN).run()

        xml_out = tmp_project / "output" / "gamelist.xml"
        assert not xml_out.exists()

    def test_dry_run_does_not_set_entries_stat(self, dat, config_factory, tmp_project):
        config_factory()
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")

        from emupipeline.steps.step_metadata import MetadataGenerator

        gen = MetadataGenerator(dat=dat, mode=ExecutionMode.DRY_RUN)
        gen.run()
        assert "entries" not in gen.get_stats()


# ---------------------------------------------------------------------------
# Modo AUDIT
# ---------------------------------------------------------------------------


class TestAuditMode:
    def test_audit_records_operation(self, dat, config_factory, tmp_project):
        config_factory()
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")

        audit = AuditReport()
        from emupipeline.steps.step_metadata import MetadataGenerator

        MetadataGenerator(dat=dat, mode=ExecutionMode.AUDIT, audit=audit).run()

        assert audit.total >= 1
        assert audit.entries()[0].action == "create_gamelist_xml"

    def test_audit_does_not_create_xml(self, dat, config_factory, tmp_project):
        config_factory()
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")

        audit = AuditReport()
        from emupipeline.steps.step_metadata import MetadataGenerator

        MetadataGenerator(dat=dat, mode=ExecutionMode.AUDIT, audit=audit).run()

        xml_out = tmp_project / "output" / "gamelist.xml"
        assert not xml_out.exists()

    def test_audit_without_report_object_returns_early(self, dat, config_factory, tmp_project):
        config_factory()
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")

        from emupipeline.steps.step_metadata import MetadataGenerator

        gen = MetadataGenerator(dat=dat, mode=ExecutionMode.AUDIT, audit=None)
        gen.run()  # não deve levantar exceção
        xml_out = tmp_project / "output" / "gamelist.xml"
        assert not xml_out.exists()

    def test_audit_does_not_create_parent_dir(self, dat, config_factory, tmp_project):
        """AUDIT mode não cria diretórios no disco."""
        config_factory()
        # Remove output/roms para o test ser limpo; XML ficaria em output/
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")

        # Verifica que xml_out.parent não é criado em AUDIT
        xml_parent = tmp_project / "output"
        initial_contents = set(xml_parent.iterdir())

        audit = AuditReport()
        from emupipeline.steps.step_metadata import MetadataGenerator

        MetadataGenerator(dat=dat, mode=ExecutionMode.AUDIT, audit=audit).run()

        # Nenhum novo diretório deve ter sido criado
        new_contents = set(xml_parent.iterdir())
        assert new_contents == initial_contents


# ---------------------------------------------------------------------------
# _load_catver helper
# ---------------------------------------------------------------------------


class TestLoadCatver:
    def test_parses_category_section(self, tmp_path):
        from emupipeline.steps.step_metadata import MetadataGenerator

        catver = tmp_path / "catver.ini"
        catver.write_text(
            "[Category]\nsf2=Fighter / Versus\nkof97=Fighter / Versus\n[Other]\n",
            encoding="utf-8",
        )
        genres = MetadataGenerator._load_catver(catver)
        assert genres["sf2"] == "Fighter / Versus"
        assert genres["kof97"] == "Fighter / Versus"

    def test_ignores_content_before_category(self, tmp_path):
        from emupipeline.steps.step_metadata import MetadataGenerator

        catver = tmp_path / "catver.ini"
        catver.write_text(
            "[Header]\nVersion=1.0\n[Category]\ngame1=Shooter\n",
            encoding="utf-8",
        )
        genres = MetadataGenerator._load_catver(catver)
        assert "game1" in genres
        assert "Version" not in genres

    def test_stops_at_next_section(self, tmp_path):
        from emupipeline.steps.step_metadata import MetadataGenerator

        catver = tmp_path / "catver.ini"
        catver.write_text(
            "[Category]\ngame1=Shooter\n[OtherSection]\ngame2=Racing\n",
            encoding="utf-8",
        )
        genres = MetadataGenerator._load_catver(catver)
        assert "game1" in genres
        assert "game2" not in genres


def test_kept_originals_are_not_in_the_gamelist(config_factory, tmp_project, sample_dat):
    """EVS-WO-004 T0: ROM guardada em .emupipeline-original não entra no gamelist."""
    from emupipeline.core.dat_manager import DatMaster
    from emupipeline.steps.step_metadata import MetadataGenerator

    config_factory()
    roms = tmp_project / "output" / "roms"
    kept = roms / ".emupipeline-original" / "r1" / "files"
    kept.mkdir(parents=True)
    (roms / "sf2.zip").write_bytes(b"x")
    (kept / "kof97.zip").write_bytes(b"x")
    step = MetadataGenerator()
    step.run(dat=DatMaster(sample_dat))
    assert step.get_stats()["entries"] == 1


# ---------------------------------------------------------------------------
# gamelist.xml que já existe (ES-DE grava favoritos, contagem de partidas…)
# ---------------------------------------------------------------------------


def _parse(path):
    import xml.etree.ElementTree as ET

    return ET.parse(path).getroot()  # noqa: S314 — XML gerado pelo próprio teste


class TestExistingGamelist:
    OLD = (
        "<gameList><game><path>./roms/sf2.zip</path><name>Name of the "
        "user</name><favorite>true</favorite><playcount>42</playcount></game><game><path>./roms/ff7.chd</path><name>FF7</name><favorite>true</favorite></game></gameList>"
    )

    def _run(self, dat, config_factory, tmp_project, old: str, errors: int = 0):
        config_factory()
        from emupipeline.steps.step_metadata import MetadataGenerator

        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")
        xml = tmp_project / "output" / "gamelist.xml"
        xml.write_text(old, encoding="utf-8")
        step = MetadataGenerator(dat=dat)
        step.run()
        assert step.get_stats().get("error", 0) == errors
        return xml

    def test_user_fields_are_kept(self, dat, config_factory, tmp_project):
        """Antes: tree.write apagava favorite/playcount de todos os jogos."""
        xml = self._run(dat, config_factory, tmp_project, self.OLD)
        games = {g.findtext("path"): g for g in _parse(xml).findall("game")}
        sf2 = games["./sf2.zip"]
        assert sf2.findtext("favorite") == "true" and sf2.findtext("playcount") == "42"
        assert sf2.findtext("name") == "Name of the user"
        assert len(sf2.findall("name")) == 1

    def test_entries_the_step_does_not_generate_are_kept(self, dat, config_factory, tmp_project):
        xml = self._run(dat, config_factory, tmp_project, self.OLD)
        games = {g.findtext("path"): g for g in _parse(xml).findall("game")}
        assert games["./roms/ff7.chd"].findtext("favorite") == "true"

    def test_old_gamelist_goes_to_the_originals_folder(self, dat, config_factory, tmp_project):
        xml = self._run(dat, config_factory, tmp_project, self.OLD)
        (kept,) = xml.parent.glob(".emupipeline-original/*/files/gamelist.xml")
        assert kept.read_text(encoding="utf-8") == self.OLD

    def test_other_encoding(self, dat, config_factory, tmp_project):
        config_factory()
        xml = tmp_project / "output" / "gamelist.xml"
        text = '<?xml version="1.0" encoding="ISO-8859-1"?><{0}><game><path>./é.chd</path></game></{0}>'
        from emupipeline.steps.step_metadata import MetadataGenerator

        xml.write_bytes(text.format("gameList").encode("latin-1"))
        MetadataGenerator(dat=dat).run()
        assert [g.findtext("path") for g in _parse(xml).findall("game")] == ["./é.chd"]
        xml.write_bytes(text.format("other").encode("latin-1"))
        step = MetadataGenerator(dat=dat)
        step.run()
        assert step.get_stats()["error"] == 1

    @pytest.mark.parametrize("broken", ["<gameList><game>", "<other/>", ""])
    def test_unreadable_gamelist_is_not_touched(self, dat, config_factory, tmp_project, broken):
        """Ele pode ter os favoritos do usuário: o step para e diz o que fazer."""
        xml = self._run(dat, config_factory, tmp_project, broken, errors=1)
        assert xml.read_text(encoding="utf-8") == broken
        assert not (xml.parent / ".emupipeline-original").exists()

    def test_second_run_with_nothing_new_does_not_rewrite(self, dat, config_factory, tmp_project):
        """Antes: cada execução regravava o gamelist e guardava uma cópia nos originais."""
        xml = self._run(dat, config_factory, tmp_project, self.OLD)
        written = xml.read_bytes()
        inode = xml.stat().st_ino
        from emupipeline.steps.step_metadata import MetadataGenerator

        step = MetadataGenerator(dat=dat)
        step.run()
        assert xml.read_bytes() == written
        assert xml.stat().st_ino == inode  # não foi trocado
        assert len(list(xml.parent.glob(".emupipeline-original/*/files/gamelist.xml"))) == 1
        assert step.get_stats().get("entries") == 1

    def test_a_change_is_written(self, dat, config_factory, tmp_project):
        xml = self._run(dat, config_factory, tmp_project, self.OLD)
        (tmp_project / "output" / "roms" / "kof97.zip").write_bytes(b"ROM")
        from emupipeline.steps.step_metadata import MetadataGenerator

        MetadataGenerator(dat=dat).run()
        assert "./kof97.zip" in {g.findtext("path") for g in _parse(xml).findall("game")}
        assert len(list(xml.parent.glob(".emupipeline-original/*/files/gamelist.xml"))) == 2

    def test_no_previous_gamelist_keeps_nothing(self, generator, tmp_project):
        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")
        generator.run()
        assert not list((tmp_project / "output").glob(".emupipeline-original/*/files/*"))


# ---------------------------------------------------------------------------
# Imagem: o mesmo lugar onde o step organize_images colocou
# ---------------------------------------------------------------------------


class TestImageLookup:
    def _image(self, dat, config_factory, tmp_project, rom: str, image: str, **images):
        config_factory({"images": images} if images else None)
        from emupipeline.steps.step_metadata import MetadataGenerator

        (tmp_project / "output" / "roms" / f"{rom}.zip").write_bytes(b"ROM")
        img = tmp_project / "output" / "images" / image
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b"IMG")
        MetadataGenerator(dat=dat).run()
        game = _parse(tmp_project / "output" / "gamelist.xml").find("game")
        assert game is not None
        return game.findtext("image")

    def test_flat_organization(self, dat, config_factory, tmp_project):
        """Antes: só procurava em images/<driver>/ e o flat ficava sem imagem."""
        found = self._image(
            dat, config_factory, tmp_project, "sf2", "sf2.webp", organization_mode="flat"
        )
        assert found == str(tmp_project / "output" / "images") + "/sf2.webp"

    def test_clone_uses_the_parent_image(self, dat, config_factory, tmp_project):
        found = self._image(dat, config_factory, tmp_project, "sf2ce", "capcom/sf2.png")
        assert found == str(tmp_project / "output" / "images") + "/capcom/sf2.png"

    @pytest.mark.parametrize("ext", [".jpeg", ".gif"])
    def test_other_image_extensions(self, dat, config_factory, tmp_project, ext):
        found = self._image(dat, config_factory, tmp_project, "sf2", f"capcom/sf2{ext}")
        assert found == str(tmp_project / "output" / "images") + f"/capcom/sf2{ext}"

    def test_webp_comes_first(self, dat, config_factory, tmp_project):
        (tmp_project / "output" / "images" / "capcom").mkdir(parents=True, exist_ok=True)
        (tmp_project / "output" / "images" / "capcom" / "sf2.png").write_bytes(b"P")
        found = self._image(dat, config_factory, tmp_project, "sf2", "capcom/sf2.webp")
        assert found == str(tmp_project / "output" / "images") + "/capcom/sf2.webp"


class TestWhatIsNotReadIsTold:
    def test_other_formats_are_in_the_log(self, config_factory, sample_dat, tmp_project, caplog):
        """Só .zip conta; um .7z sumia sem uma palavra."""
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.core.logger import add_global_handler, remove_global_handler
        from emupipeline.steps.step_metadata import MetadataGenerator

        config_factory()
        folder = tmp_project / "output/roms"
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("sf2.zip", "homebrew.zip", "kof97.7z"):
            (folder / name).write_bytes(b"x")
        add_global_handler(caplog.handler)
        try:
            MetadataGenerator().run(dat=DatMaster(sample_dat))
        finally:
            remove_global_handler(caplog.handler)
        assert "Not read by this step: 1 .7z" in caplog.text
        assert (
            "1 zip(s) that are not in the DAT do not go into gamelist.xml: homebrew.zip"
            in caplog.text
        )


class TestTheUserTextWins:
    """O nome, a descrição, o gênero e a imagem do scraper não dão lugar aos do DAT."""

    def _entry(self, dat, config_factory, tmp_project, fields: str, catver: str = ""):
        paths = {}
        if catver:
            ini = tmp_project / "catver.ini"
            ini.write_text(f"[Category]\n{catver}\n", encoding="utf-8")
            paths["catver_ini"] = str(ini)
        config_factory({"paths": paths})
        from emupipeline.steps.step_metadata import MetadataGenerator

        (tmp_project / "output" / "roms" / "sf2.zip").write_bytes(b"ROM")
        xml = tmp_project / "output" / "gamelist.xml"
        xml.write_text(
            f"<gameList><game><path>./roms/sf2.zip</path>{fields}</game></gameList>",
            encoding="utf-8",
        )
        step = MetadataGenerator(dat=dat)
        step.run()
        (game,) = _parse(xml).findall("game")
        assert len({c.tag for c in game}) == len(list(game))  # nenhum campo repetido
        return game, step

    def test_name_description_and_genre_are_kept(self, dat, config_factory, tmp_project):
        game, step = self._entry(
            dat,
            config_factory,
            tmp_project,
            "<name>My name</name><desc>My text</desc><genre>Fighting</genre>",
            catver="sf2=Fighter / Versus",
        )
        assert [game.findtext(t) for t in ("name", "desc", "genre")] == [
            "My name",
            "My text",
            "Fighting",
        ]
        assert step.get_stats()["kept_texts"] == 1

    def test_empty_fields_and_our_own_description_are_filled(
        self, dat, config_factory, tmp_project
    ):
        game, step = self._entry(
            dat,
            config_factory,
            tmp_project,
            "<name> </name><desc>Driver: old</desc><genre/>",
            catver="sf2=Fighter / Versus",
        )
        assert game.findtext("name").startswith("Street Fighter")
        assert game.findtext("desc") == "Driver: capcom"
        assert game.findtext("genre") == "Fighter / Versus"
        assert "kept_texts" not in step.get_stats()

    @pytest.mark.parametrize("exists", [True, False])
    def test_an_image_that_exists_is_kept(self, dat, config_factory, tmp_project, exists):
        """A do scraper fica; a que não existe mais (virou WebP) dá lugar à atual."""
        ours = tmp_project / "output" / "images" / "capcom" / "sf2.webp"
        ours.parent.mkdir(parents=True, exist_ok=True)
        ours.write_bytes(b"RIFF")
        if exists:
            (tmp_project / "output" / "mine.png").write_bytes(b"PNG")
        game, _ = self._entry(dat, config_factory, tmp_project, "<image>./mine.png</image>")
        assert game.findtext("image") == (
            "./mine.png" if exists else str(tmp_project / "output/images/capcom/sf2.webp")
        )


class TestCatverProblemsAreTold:
    @pytest.mark.parametrize(
        ("content", "expected"), [(None, "does not exist"), ("sf2=Fighting\n", "no categories")]
    )
    def test_warning(self, dat, config_factory, tmp_project, content, expected):
        """Antes: todos os gêneros saíam vazios, sem uma palavra."""
        from unittest.mock import patch

        ini = tmp_project / "catver.ini"
        if content is not None:
            ini.write_text(content, encoding="utf-8")
        config_factory({"paths": {"catver_ini": str(ini)}})
        from emupipeline.steps.step_metadata import MetadataGenerator

        step = MetadataGenerator(dat=dat)
        with patch.object(step.logger, "warning") as warning:
            step.run()
        said = " ".join(str(c.args[0]) for c in warning.call_args_list)
        assert str(ini) in said and expected in said


_RICH_DAT = """<?xml version="1.0"?>
<datafile><header><name>T</name><version>1</version></header>
<game name="sf2" sourcefile="capcom/d_cps1.cpp"><description>Street Fighter II</description>
<year>1991</year><manufacturer>Capcom</manufacturer><rom name="a" size="1" crc="00000001"/></game>
<game name="sf2ce" cloneof="sf2" sourcefile="capcom/d_cps1.cpp"><description>SF II' CE</description>
<year>199?</year><manufacturer>Capcom (Romstar license)</manufacturer>
<rom name="b" size="1" crc="00000002"/></game>
<game isbios="yes" name="neogeo" sourcefile="neogeo/d_neogeo.cpp"><description>Neo Geo</description>
<year>1990</year><manufacturer>SNK</manufacturer><rom name="c" size="1" crc="00000003"/></game>
</datafile>
"""


class _RichDat:
    """Um DAT com ano, fabricante e BIOS, como o do FBNeo."""

    def _run(self, config_factory, tmp_project, *, mode=ExecutionMode.NORMAL, roms=(), old=None):
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_metadata import MetadataGenerator

        ini = tmp_project / "catver.ini"
        ini.write_text("[Category]\nsf2=Fighter / Versus\n", encoding="utf-8")
        config_factory({"paths": {"catver_ini": str(ini)}})
        dat_file = tmp_project / "dats" / "rich.dat"
        dat_file.write_text(_RICH_DAT, encoding="utf-8")
        for name in roms:
            (tmp_project / "output/roms" / f"{name}.zip").write_bytes(b"ROM")
        xml = tmp_project / "output/gamelist.xml"
        if old is not None:
            xml.write_text(old, encoding="utf-8")
        step = MetadataGenerator(mode=mode, audit=AuditReport())
        # Duas leituras: a segunda vem do cache e tem de dar o mesmo.
        for dat in (DatMaster(dat_file), DatMaster(dat_file)):
            step.run(dat=dat)
        return step, xml


class TestWhatTheDatKnows(_RichDat):
    """Ano, fabricante e BIOS do DAT (vistos num ES-DE real)."""

    def test_year_maker_and_genre_of_each_game(self, config_factory, tmp_project):
        _, xml = self._run(config_factory, tmp_project, roms=("sf2", "sf2ce"))
        sf2, sf2ce = _parse(xml).findall("game")
        tags = ("releasedate", "developer", "publisher", "genre")
        assert [sf2.findtext(t) for t in tags] == [
            "19910101T000000",
            "Capcom",
            None,
            "Fighter / Versus",
        ]
        # Ano incerto não é inventado; o clone sem gênero no catver usa o do original.
        assert [sf2ce.findtext(t) for t in tags] == [None, "Capcom", "Romstar", "Fighter / Versus"]

    def test_a_scraped_date_is_kept(self, config_factory, tmp_project):
        old = (
            "<gameList><game><path>./sf2.zip</path><releasedate>19910206T000000</releasedate>"
            "</game></gameList>"
        )
        _, xml = self._run(config_factory, tmp_project, roms=("sf2",), old=old)
        (game,) = _parse(xml).findall("game")
        assert [e.text for e in game.findall("releasedate")] == ["19910206T000000"]

    def test_a_bios_is_not_a_game(self, config_factory, tmp_project, caplog):
        from emupipeline.core.logger import add_global_handler, remove_global_handler

        caplog.set_level("INFO")
        add_global_handler(caplog.handler)
        try:
            _, xml = self._run(config_factory, tmp_project, roms=("sf2", "neogeo"))
        finally:
            remove_global_handler(caplog.handler)
        assert [g.findtext("path") for g in _parse(xml).findall("game")] == ["./sf2.zip"]
        assert "1 BIOS not in the list (they are not games): neogeo.zip" in caplog.text

    def test_the_numbers_have_readable_names(self):
        """O painel mostrava "entries 16"."""
        from emupipeline.steps.step_metadata import MetadataGenerator

        assert set(MetadataGenerator.default_stat_labels) == {"entries", "kept_texts"}

    def test_no_empty_genre(self, config_factory, tmp_project, dat):
        from emupipeline.steps.step_metadata import MetadataGenerator

        config_factory()
        (tmp_project / "output/roms/sf2.zip").write_bytes(b"ROM")
        MetadataGenerator(dat=dat).run()
        (game,) = _parse(tmp_project / "output/gamelist.xml").findall("game")
        assert game.find("genre") is None

    def test_a_folder_name_that_is_not_utf8_is_told(self, config_factory, tmp_project):
        """Antes: UnicodeEncodeError e nenhum gamelist; agora só esse jogo fica de fora."""
        import os

        bad = tmp_project / "output/roms" / os.fsdecode(b"a\xe7\xe3o")
        bad.mkdir()
        (bad / "sf2ce.zip").write_bytes(b"ROM")
        step, xml = self._run(config_factory, tmp_project, roms=("sf2",))
        assert [g.findtext("path") for g in _parse(xml).findall("game")] == ["./sf2.zip"]
        assert step.get_stats()["error"] == 2  # uma por execução


class TestTheSimulationTellsTheTruth(_RichDat):
    """A simulação lê o gamelist atual e diz o que a execução faria com ele."""

    @pytest.mark.parametrize("mode", [ExecutionMode.DRY_RUN, ExecutionMode.AUDIT])
    def test_unreadable_gamelist_is_an_error_too(self, config_factory, tmp_project, mode):
        step, xml = self._run(config_factory, tmp_project, mode=mode, roms=("sf2",), old="<game")
        assert step.get_stats()["error"] == 2
        assert xml.read_text() == "<game"

    @pytest.mark.parametrize("same", [True, False])
    def test_says_what_would_change(self, config_factory, tmp_project, caplog, same):
        from emupipeline.core.logger import add_global_handler, remove_global_handler

        old = "<gameList><game><path>./sf2.zip</path><favorite>true</favorite></game></gameList>"
        _, xml = self._run(config_factory, tmp_project, roms=("sf2",), old=old)
        if not same:
            (tmp_project / "output/roms/sf2ce.zip").write_bytes(b"ROM")
        before = xml.read_bytes()
        caplog.set_level("INFO")
        add_global_handler(caplog.handler)
        try:
            self._run(config_factory, tmp_project, mode=ExecutionMode.DRY_RUN)
        finally:
            remove_global_handler(caplog.handler)
        expected = "is up to date" if same else "2 games (1 new)"
        assert expected in caplog.text
        assert xml.read_bytes() == before


class TestFirstSimulation:
    """A primeira simulação do pipeline: a pasta de ROMs de saída ainda não foi criada."""

    @pytest.mark.parametrize("mode", [ExecutionMode.DRY_RUN, ExecutionMode.AUDIT])
    def test_missing_rom_folder_is_a_warning(
        self, config_factory, tmp_path, sample_dat, mode, caplog
    ) -> None:
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_metadata import MetadataGenerator

        config_factory({"paths": {"output_roms": str(tmp_path / "not-yet")}})
        step = MetadataGenerator(mode=mode, audit=AuditReport())
        step.logger.propagate = True
        step.run(dat=DatMaster(str(sample_dat)))
        assert "error" not in step.get_stats()
        assert not [r for r in caplog.records if r.levelname == "ERROR"]
        assert "“Organize ROMs” makes" in caplog.text

    def test_missing_rom_folder_in_a_real_run_is_an_error(
        self, config_factory, tmp_path, sample_dat, caplog
    ) -> None:
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_metadata import MetadataGenerator

        config_factory({"paths": {"output_roms": str(tmp_path / "not-yet")}})
        step = MetadataGenerator()
        step.logger.propagate = True
        step.run(dat=DatMaster(str(sample_dat)))
        assert [r for r in caplog.records if r.levelname == "ERROR"]
