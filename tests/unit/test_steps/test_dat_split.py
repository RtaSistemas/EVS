"""
Testes para DatSplitter.

Verifica filtros, geração de DATs e integração com StagingTransaction.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.romset import write_dat
from emupipeline.steps.step_dat_split import DatSplitter


class TestDatSplitter:
    def test_split_creates_dat_per_driver(self, config_factory, sample_dat, tmp_project):
        config_factory()
        splitter = DatSplitter()
        splitter.run()

        out_dir = tmp_project / "output" / "dats"
        dats = list(out_dir.glob("*.dat"))
        assert len(dats) >= 2  # capcom.dat, snk.dat (misc.dat excluído por blacklist)

    def test_blacklist_excludes_games(self, config_factory, sample_dat, tmp_project):
        config_factory()
        splitter = DatSplitter()
        splitter.run()

        out_dir = tmp_project / "output" / "dats"
        # Verifica que nenhum DAT contém 'mahjong'
        for dat_file in out_dir.glob("*.dat"):
            root = ET.parse(dat_file).getroot()  # noqa: S314 — XML local; o expat não resolve entidades externas (Python >= 3.7.1)
            for machine in root:
                desc = (machine.findtext("description") or "").lower()
                assert "mahjong" not in desc, f"Jogo blacklistado encontrado em {dat_file.name}"

    def test_clones_stay_for_step_2_to_choose(self, config_factory, sample_dat, tmp_project):
        """Tirados aqui, quem só tinha o clone ficava sem jogo nenhum (D30)."""
        config_factory({"roms": {"exclude_clones": True}})
        DatSplitter().run()
        out_dir = tmp_project / "output" / "dats"
        assert 'name="sf2ce"' in "".join(f.read_text() for f in out_dir.glob("*.dat"))

    @pytest.mark.parametrize("separate", [True, False])
    def test_bios_always_goes(self, config_factory, tmp_project, separate):
        """Antes ela sumia, e os jogos de Neo Geo não abriam. Nem a blacklist a tira."""
        (tmp_project / "dats" / "test.dat").write_text(
            '<datafile><game name="neogeo" isbios="yes" sourcefile="snk/neogeo.cpp">'
            "<description>Neo-Geo BIOS</description></game></datafile>"
        )
        config_factory({"roms": {"generate_bios_file": separate, "blacklist": ["bios"]}})
        DatSplitter().run()
        (dat,) = (tmp_project / "output" / "dats").glob("*.dat")
        assert dat.name == ("00_BIOS_Global.dat" if separate else "snk.dat")
        assert 'name="neogeo"' in dat.read_text()

    def test_stats_count_dats_created(self, config_factory, sample_dat):
        config_factory()
        splitter = DatSplitter()
        splitter.run()
        assert splitter.get_stats().get("dats_created", 0) >= 1

    def test_dry_run_creates_no_files(self, config_factory, sample_dat, tmp_project):
        config_factory()
        out_dir = tmp_project / "output" / "dats"
        splitter = DatSplitter(mode=ExecutionMode.DRY_RUN)
        splitter.run()
        assert len(list(out_dir.glob("*.dat"))) == 0

    def test_audit_records_without_writing(self, config_factory, sample_dat, tmp_project):
        config_factory()
        audit = AuditReport()
        out_dir = tmp_project / "output" / "dats"

        splitter = DatSplitter(mode=ExecutionMode.AUDIT, audit=audit)
        splitter.run()

        assert audit.total > 0
        assert len(list(out_dir.glob("*.dat"))) == 0

    def test_output_is_valid_xml(self, config_factory, sample_dat, tmp_project):
        config_factory()
        splitter = DatSplitter()
        splitter.run()

        out_dir = tmp_project / "output" / "dats"
        for dat_file in out_dir.glob("*.dat"):
            # Não deve lançar exceção
            ET.parse(dat_file)  # noqa: S314 — XML local; o expat não resolve entidades externas (Python >= 3.7.1)

    def test_output_dir_is_replaced(self, config_factory, sample_dat, tmp_project):
        """Segunda execução não mistura com resultados anteriores."""
        config_factory()
        splitter = DatSplitter()
        splitter.run()
        first_run = {f.name for f in (tmp_project / "output" / "dats").glob("*.dat")}
        splitter.run()
        second_run = {f.name for f in (tmp_project / "output" / "dats").glob("*.dat")}
        assert first_run == second_run  # conteúdo idêntico, não acumulado


class TestDatSplitterEdgeCases:
    def test_process_file_returns_not_applicable(self, config_factory, sample_dat):
        """process_file() é stub — sempre retorna 'not_applicable'."""
        config_factory()
        result = DatSplitter().process_file(Path())
        assert result == "not_applicable"

    def test_missing_dat_file_returns_without_output(self, config_factory, tmp_project):
        # Sem sample_dat, o arquivo test.dat não existe — cobre o early return
        config_factory()
        DatSplitter().run()
        assert len(list((tmp_project / "output" / "dats").glob("*.dat"))) == 0

    def test_invalid_xml_logs_error_and_returns(self, config_factory, tmp_project):
        config_factory()
        (tmp_project / "dats" / "test.dat").write_text("NOT_VALID_XML", encoding="utf-8")
        DatSplitter().run()
        assert len(list((tmp_project / "output" / "dats").glob("*.dat"))) == 0

    def test_audit_without_report_returns_early(self, config_factory, sample_dat, tmp_project):
        """AUDIT sem AuditReport: não deve criar arquivos nem levantar exceção."""
        config_factory()
        DatSplitter(mode=ExecutionMode.AUDIT, audit=None).run()
        assert len(list((tmp_project / "output" / "dats").glob("*.dat"))) == 0

    def test_combined_mode_creates_single_dat(self, config_factory, sample_dat, tmp_project):
        """split_by_driver=False deve gerar um único DAT combinado."""
        config_factory({"roms": {"split_by_driver": False}})
        DatSplitter().run()
        dats = list((tmp_project / "output" / "dats").glob("*.dat"))
        assert len(dats) == 1

    def test_write_dat_without_header(self, tmp_path):
        """_write_dat com header=None deve gerar XML válido sem <header>."""
        dest = tmp_path / "no_header.dat"
        machine = ET.Element("game", attrib={"name": "test_game"})
        write_dat(dest, [machine], None)
        assert dest.exists()
        root = ET.parse(dest).getroot()  # noqa: S314 — XML local; o expat não resolve entidades externas (Python >= 3.7.1)
        assert root.tag == "datafile"
        assert root.find("header") is None

    def test_gen_bios_creates_bios_dat(self, config_factory, tmp_project):
        """generate_bios_file=True deve criar DAT separado com máquinas BIOS."""
        import textwrap

        dat_content = textwrap.dedent("""\
            <?xml version="1.0"?>
            <datafile>
              <header><n>Test</n></header>
              <game name="neogeo" isbios="yes" sourcefile="snk/neogeo.cpp">
                <description>Neo-Geo BIOS</description>
              </game>
              <game name="kof97" sourcefile="snk/neogeo.cpp">
                <description>The King of Fighters '97</description>
              </game>
            </datafile>
        """)
        (tmp_project / "dats").mkdir(exist_ok=True)
        (tmp_project / "dats" / "test.dat").write_text(dat_content, encoding="utf-8")
        config_factory({"roms": {"generate_bios_file": True, "blacklist": []}})

        DatSplitter().run()

        out_dir = tmp_project / "output" / "dats"
        bios_dat = out_dir / "00_BIOS_Global.dat"
        assert bios_dat.exists(), "DAT de BIOS deve ser criado"
        root = ET.parse(bios_dat).getroot()  # noqa: S314 — XML local; o expat não resolve entidades externas (Python >= 3.7.1)
        names = [m.get("name") for m in root.findall("game")]
        assert "neogeo" in names


class TestOutputIsExactlyThisRun:
    """A pasta fica só com o que esta execução gerou (o step rom_manager passa *.dat ao igir)."""

    def _names(self, tmp_project):
        return sorted(p.name for p in (tmp_project / "output" / "dats").glob("*.dat"))

    def _kept(self, tmp_project):
        out = tmp_project / "output" / "dats"
        return sorted(p.name for p in out.glob(".emupipeline-original/*/files/*"))

    def test_driver_without_games_left_loses_its_dat(self, config_factory, sample_dat, tmp_project):
        """Antes: snk.dat ficava de uma execução anterior e o igir ainda o usava."""
        config_factory({"roms": {"blacklist": ["mahjong"]}})
        DatSplitter().run()
        assert "snk.dat" in self._names(tmp_project)
        config_factory({"roms": {"blacklist": ["mahjong", "king of fighters"]}})
        DatSplitter().run()
        assert "snk.dat" not in self._names(tmp_project)
        assert self._kept(tmp_project) == ["snk.dat"]

    def test_switching_to_combined_drops_the_per_driver_dats(
        self, config_factory, sample_dat, tmp_project
    ):
        config_factory()
        DatSplitter().run()
        config_factory({"roms": {"split_by_driver": False}})
        DatSplitter().run()
        assert self._names(tmp_project) == ["FBNeo_Optimized.dat"]

    def test_bios_dat_goes_when_turned_off(self, config_factory, tmp_project):
        (tmp_project / "dats" / "test.dat").write_text(
            '<?xml version="1.0"?><datafile>'
            '<game name="neogeo" isbios="yes" sourcefile="snk/neogeo.cpp">'
            "<description>Neo-Geo BIOS</description></game>"
            '<game name="kof97" sourcefile="snk/neogeo.cpp">'
            "<description>KOF 97</description></game></datafile>",
            encoding="utf-8",
        )
        config_factory({"roms": {"generate_bios_file": True, "blacklist": []}})
        DatSplitter().run()
        assert "00_BIOS_Global.dat" in self._names(tmp_project)
        config_factory({"roms": {"generate_bios_file": False, "blacklist": []}})
        DatSplitter().run()
        assert self._names(tmp_project) == ["snk.dat"]

    def test_same_output_keeps_nothing(self, config_factory, sample_dat, tmp_project):
        config_factory()
        DatSplitter().run()
        DatSplitter().run()
        assert self._kept(tmp_project) == []

    def test_other_files_are_left_alone(self, config_factory, sample_dat, tmp_project):
        out = tmp_project / "output" / "dats"
        out.mkdir(parents=True, exist_ok=True)
        (out / "notas.txt").write_text("do usuário")
        config_factory()
        DatSplitter().run()
        assert (out / "notas.txt").read_text() == "do usuário"

    def test_dry_run_and_audit_keep_stale_dats(self, config_factory, sample_dat, tmp_project):
        out = tmp_project / "output" / "dats"
        out.mkdir(parents=True, exist_ok=True)
        (out / "velho.dat").write_text("<datafile/>")
        config_factory()
        DatSplitter(mode=ExecutionMode.DRY_RUN).run()
        DatSplitter(mode=ExecutionMode.AUDIT, audit=AuditReport()).run()
        assert (out / "velho.dat").exists()


class TestOnlyOwnDatsAreDiscarded:
    """Só sai da pasta o DAT que o step gerou numa execução anterior (manifesto)."""

    MANIFEST = ".emupipeline-dat-split.json"

    def _out(self, tmp_project):
        return tmp_project / "output" / "dats"

    def test_user_dat_in_the_folder_stays(self, config_factory, sample_dat, tmp_project):
        """Antes: todo *.dat que esta execução não gerou ia para a pasta de originais."""
        out = self._out(tmp_project)
        out.mkdir(parents=True, exist_ok=True)
        (out / "meu.dat").write_text("<datafile/>")
        config_factory()
        DatSplitter().run()
        DatSplitter().run()
        assert (out / "meu.dat").read_text() == "<datafile/>"

    def test_without_manifest_nothing_is_discarded(self, config_factory, sample_dat, tmp_project):
        """Pasta de uma versão anterior (sem manifesto): não dá para saber o que é nosso."""
        out = self._out(tmp_project)
        out.mkdir(parents=True, exist_ok=True)
        (out / "cps1.dat").write_text("<datafile/>")
        config_factory()
        DatSplitter().run()
        assert (out / "cps1.dat").exists()

    def test_manifest_lists_what_this_run_wrote(self, config_factory, sample_dat, tmp_project):
        import json

        config_factory()
        DatSplitter().run()
        data = json.loads((self._out(tmp_project) / self.MANIFEST).read_text())
        assert sorted(data["written"]) == ["capcom.dat", "snk.dat"]

    def test_unreadable_manifest_discards_nothing(self, config_factory, sample_dat, tmp_project):
        out = self._out(tmp_project)
        out.mkdir(parents=True, exist_ok=True)
        (out / "velho.dat").write_text("<datafile/>")
        (out / self.MANIFEST).write_text("{não é json")
        config_factory()
        DatSplitter().run()
        assert (out / "velho.dat").exists()

    def test_manifest_with_odd_names_is_ignored(self, config_factory, sample_dat, tmp_project):
        """Só nomes simples de *.dat da própria pasta: nada de subpasta nem caminho."""
        out = self._out(tmp_project)
        (out / "sub").mkdir(parents=True)
        (out / "sub" / "x.dat").write_text("<datafile/>")
        (out / "notas.txt").write_text("do usuário")
        (out / self.MANIFEST).write_text('{"written": ["sub/x.dat", "notas.txt", 3]}')
        config_factory()
        DatSplitter().run()
        assert (out / "sub" / "x.dat").exists()
        assert (out / "notas.txt").exists()

    def test_manifest_not_a_list_is_ignored(self, config_factory, sample_dat, tmp_project):
        out = self._out(tmp_project)
        out.mkdir(parents=True, exist_ok=True)
        (out / "velho.dat").write_text("<datafile/>")
        (out / self.MANIFEST).write_text('{"written": "velho.dat"}')
        config_factory()
        DatSplitter().run()
        assert (out / "velho.dat").exists()

    def test_master_dat_is_never_discarded(
        self, config_factory, sample_dat, tmp_project, monkeypatch
    ):
        """Mesmo listado no manifesto (o config recusa essa pasta; aqui a guarda do step)."""
        monkeypatch.setattr("emupipeline.core.config._check_safe_paths", lambda *a: None)
        dats = tmp_project / "dats"
        (dats / self.MANIFEST).write_text('{"written": ["test.dat", "velho.dat"]}')
        (dats / "velho.dat").write_text("<datafile/>")
        config_factory({"paths": {"output_dats": str(dats)}})
        DatSplitter().run()
        assert (dats / "test.dat").exists()
        assert not (dats / "velho.dat").exists()


_TWO_GAMES = (
    '<datafile><game name="neogeo" isbios="yes" sourcefile="snk/neogeo.cpp">'
    "<description>Neo-Geo BIOS</description></game>"
    '<game name="shackled" sourcefile="dataeast/dec8.cpp">'
    "<description>Shackled (US)</description></game>"
    '<game name="sf2h" sourcefile="capcom/cps1.cpp">'
    "<description>Street Fighter II (Hack)</description></game></datafile>"
)


class TestSimulationTellsTheTruth:
    """Simular dizia 21 DATs; executar gravava 22 (com BIOS à parte) ou 2 (um DAT só)."""

    @pytest.mark.parametrize("split", [True, False])
    @pytest.mark.parametrize("bios", [True, False])
    def test_the_same_files_in_every_mode(self, config_factory, tmp_project, split, bios):
        (tmp_project / "dats" / "test.dat").write_text(_TWO_GAMES)
        config_factory({"roms": {"split_by_driver": split, "generate_bios_file": bios}})
        audit = AuditReport()
        DatSplitter(mode=ExecutionMode.AUDIT, audit=audit).run()
        dry = DatSplitter(mode=ExecutionMode.DRY_RUN)
        with patch.object(dry.logger, "info") as info:
            dry.run()
        DatSplitter().run()
        written = {f.name for f in (tmp_project / "output" / "dats").glob("*.dat")}
        assert {Path(e.dest).name for e in audit.entries()} == written
        said = " ".join(str(c.args[0]) for c in info.call_args_list)
        assert f"Geraria {len(written)} DAT" in said


class TestBigDat:
    """O DAT do MAME tem centenas de MB: ler e gravar jogo a jogo (antes, 2 GB de memória)."""

    def test_memory_does_not_grow_with_the_dat(self, config_factory, tmp_project):
        import tracemalloc

        rom = '<rom name="a.bin" size="4" crc="01020304"/>' * 40
        with (tmp_project / "dats" / "test.dat").open("w") as fh:
            fh.write("<mame>")
            for i in range(4000):
                fh.write(
                    f'<machine name="g{i}" sourcefile="maker{i % 9}/x.cpp">'
                    f"<description>Game {i}</description>{rom}</machine>"
                )
            fh.write("</mame>")
        size = (tmp_project / "dats" / "test.dat").stat().st_size
        config_factory()
        step = DatSplitter()
        tracemalloc.start()
        step.run()
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        out = tmp_project / "output" / "dats"
        names = [m.get("name") for f in out.glob("*.dat") for m in ET.parse(f).getroot()]  # noqa: S314 — XML do teste
        assert sorted(names) == sorted(f"g{i}" for i in range(4000))
        assert peak < size  # com a árvore inteira na memória: 10 vezes o arquivo

    def test_the_result_is_the_same_as_writing_at_once(
        self, config_factory, sample_dat, tmp_project
    ):
        config_factory({"roms": {"split_by_driver": False, "blacklist": []}})
        DatSplitter().run()
        root = ET.parse(sample_dat).getroot()  # noqa: S314 — XML do teste
        whole = tmp_project / "whole.dat"
        write_dat(whole, [m for m in root if m.tag != "header"], root.find("header"))
        (dat,) = (tmp_project / "output" / "dats").glob("*.dat")
        assert dat.read_bytes() == whole.read_bytes()


class TestBlacklist:
    def test_a_word_not_a_piece_of_a_word(self, config_factory, tmp_project):
        """No FBNeo, "hack" tirava Shackled, Chack'n Pop e Nunchackun."""
        (tmp_project / "dats" / "test.dat").write_text(_TWO_GAMES)
        config_factory({"roms": {"blacklist": ["HACK"]}})
        DatSplitter().run()
        names = {f.name for f in (tmp_project / "output" / "dats").glob("*.dat")}
        assert names == {"dataeast.dat", "snk.dat"}

    def test_says_which_games_are_out(self, config_factory, tmp_project):
        (tmp_project / "dats" / "test.dat").write_text(_TWO_GAMES)
        config_factory({"roms": {"blacklist": ["hack"]}})
        step = DatSplitter()
        with patch.object(step.logger, "info") as info:
            step.run()
        assert any("Street Fighter II (Hack)" in str(c.args[0]) for c in info.call_args_list)
        report = tmp_project / "output" / "reports" / "blacklisted_games.txt"
        assert report.read_text(encoding="utf-8") == "sf2h\tStreet Fighter II (Hack)\n"


class TestBadMaster:
    """O arquivo errado não pode custar os DATs da última execução."""

    @pytest.mark.parametrize(
        ("content", "says"),
        [
            (b"<html><body>404 Not Found</body></html>", "página da internet"),
            (b"<!DOCTYPE html>\n<html><br></html>", "página da internet"),
            (b"clrmamepro (\n)\ngame (\n)", "formato antigo"),
            (b"PK\x03\x04lixo", "compactado"),
            (b"7z\xbc\xaf\x27\x1clixo", "compactado"),
            (b"", "vazio"),
            (b'<datafile><game name="a">', "cortado"),
            (b"<datafile><header/></datafile>", "nenhum jogo"),
        ],
    )
    def test_is_an_error_and_keeps_the_old_dats(
        self, config_factory, sample_dat, tmp_project, content, says
    ):
        config_factory()
        DatSplitter().run()
        out = tmp_project / "output" / "dats"
        before = {f.name: f.read_bytes() for f in out.glob("*.dat")}
        (tmp_project / "dats" / "test.dat").write_bytes(content)
        step = DatSplitter()
        with patch.object(step.logger, "error") as error:
            step.run()
        assert before and {f.name: f.read_bytes() for f in out.glob("*.dat")} == before
        assert says in error.call_args.args[0] and "test.dat" in error.call_args.args[0]

    def test_a_folder(self, config_factory, tmp_project):
        (tmp_project / "dats" / "test.dat").mkdir(parents=True)
        config_factory()
        step = DatSplitter()
        with patch.object(step.logger, "error") as error:
            step.run()
        assert "test.dat é uma pasta" in error.call_args.args[0]

    def test_a_blacklist_that_takes_everything(self, config_factory, sample_dat, tmp_project):
        config_factory()
        DatSplitter().run()
        out = tmp_project / "output" / "dats"
        before = sorted(f.name for f in out.glob("*.dat"))
        config_factory({"roms": {"blacklist": ["the", "street", "king", "mahjong"]}})
        step = DatSplitter()
        with patch.object(step.logger, "error") as error:
            step.run()
        assert sorted(f.name for f in out.glob("*.dat")) == before
        assert "roms.blacklist" in error.call_args.args[0]

    def test_a_driver_that_would_be_a_hidden_file(self, config_factory, tmp_project):
        (tmp_project / "dats" / "test.dat").write_text(
            '<datafile><game name="a" sourcefile="../../x.cpp"><description>A</description>'
            "</game></datafile>"
        )
        config_factory()
        DatSplitter().run()
        out = tmp_project / "output" / "dats"
        assert [f.name for f in out.glob("*.dat")] == ["misc.dat"]


class TestUndo:
    def test_the_command_at_the_end_of_the_run_works(self, config_factory, sample_dat, tmp_project):
        """O comando mostrado recusava todo arquivo de mesmo nome: "0 arquivo(s) restaurados"."""
        import re
        import shlex

        from emupipeline.core.pipeline import Pipeline, trash_summary_line
        from emupipeline.trash.cli import main

        out = tmp_project / "output" / "dats"
        config_factory({"roms": {"blacklist": []}})
        Pipeline([DatSplitter]).run()
        before = {f.name: f.read_bytes() for f in out.glob("*.dat")}
        config_factory({"roms": {"blacklist": ["champion", "mahjong"]}})
        Pipeline([DatSplitter]).run()
        assert {f.name: f.read_bytes() for f in out.glob("*.dat")} != before
        (kept,) = (d.name for d in (out / ".emupipeline-original").iterdir() if d.is_dir())
        found = re.search(r"emupipeline trash (restore .*)", trash_summary_line(2, 9, kept) or "")
        assert found and main(shlex.split(found[1])) == 0
        assert {f.name: f.read_bytes() for f in out.glob("*.dat")} == before
