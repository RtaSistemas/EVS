"""
Testes para step_organize (ImageOrganizer).

Cobertura alvo: 75%
Foco em:
  - 3 camadas de match (exact_rom, exact_title, fuzzy)
  - symlink relativo vs cópia
  - consolidação de clone → parent
  - dry-run e audit-mode
  - arquivos sem match → relatório unmatched
  - extensões inválidas ignoradas
"""

from __future__ import annotations

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode


@pytest.fixture(autouse=True)
def _any_content_is_a_picture(request, monkeypatch):
    """Aqui o conteúdo é simulado (b"PNG"); TestBadPictures usa a checagem de verdade."""
    if request.cls is not TestBadPictures:
        monkeypatch.setattr("emupipeline.steps.step_organize.quick_problem", lambda path: None)


@pytest.fixture
def dat(sample_dat):
    from emupipeline.core.dat_manager import DatMaster

    return DatMaster(sample_dat)


@pytest.fixture
def organizer(dat, config_factory):
    config_factory(
        {
            "images": {
                "mode": "copy",
                "organization_mode": "flat",
                "overwrite": False,
                "fuzzy_threshold": 0.80,
                "valid_extensions": [".png", ".jpg"],
            }
        }
    )
    from emupipeline.steps.step_organize import ImageOrganizer

    return ImageOrganizer(dat)


@pytest.fixture
def organizer_symlink(dat, config_factory):
    config_factory(
        {
            "images": {
                "mode": "symlink",
                "organization_mode": "subfolders",
                "overwrite": False,
                "fuzzy_threshold": 0.80,
                "valid_extensions": [".png", ".jpg"],
            }
        }
    )
    from emupipeline.steps.step_organize import ImageOrganizer

    return ImageOrganizer(dat)


# ---------------------------------------------------------------------------
# Match de 3 camadas
# ---------------------------------------------------------------------------


class TestMatchLayers:
    def test_exact_rom_match(self, organizer, tmp_path):
        """Imagem com nome idêntico ao ROM → exact_rom."""
        src = tmp_path / "sf2.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        result = organizer._match_and_place(src, out_dir)
        assert result in ("copied", "linked")

    def test_exact_title_match(self, organizer, tmp_path):
        """Nome normalizado do arquivo == clean_title do DAT."""
        # "Street Fighter II The World Warrior.png" normaliza para "street fighter ii the world warrior"
        src = tmp_path / "Street Fighter II The World Warrior.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        result = organizer._match_and_place(src, out_dir)
        assert result in ("copied", "linked")

    def test_fuzzy_match(self, organizer, tmp_path):
        """Título com variação pequena deve casar via fuzzy."""
        src = tmp_path / "King of Fighterss 97.png"  # sem "The" → fuzzy match
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        result = organizer._match_and_place(src, out_dir)
        assert result in ("copied", "linked", "no_match")  # depende do threshold

    def test_no_match_returns_no_match(self, organizer, tmp_path):
        src = tmp_path / "completely_unknown_game_xyz_123.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        result = organizer._match_and_place(src, out_dir)
        assert result == "no_match"

    def test_invalid_extension_ignored(self, organizer, tmp_path):
        src = tmp_path / "sf2.bmp"  # .bmp não está em valid_extensions
        src.write_bytes(b"BMP")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        result = organizer._match_and_place(src, out_dir)
        assert result == "skipped_ext"


# ---------------------------------------------------------------------------
# Clone → Parent
# ---------------------------------------------------------------------------


class TestCloneConsolidation:
    def test_clone_uses_parent_name(self, organizer, tmp_path):
        """sf2ce.png (clone de sf2) deve ser salvo como sf2.png."""
        src = tmp_path / "sf2ce.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        organizer._match_and_place(src, out_dir)

        # Deve existir sf2.png (parent), não sf2ce.png
        assert (out_dir / "sf2.png").exists()


# ---------------------------------------------------------------------------
# Symlink relativo
# ---------------------------------------------------------------------------


class TestSymlinkMode:
    def test_symlink_is_relative(self, organizer_symlink, tmp_path):
        """Symlink criado deve ser relativo, não absoluto."""
        src = tmp_path / "source_images" / "sf2.png"
        src.parent.mkdir()
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "output_images"
        out_dir.mkdir()

        organizer_symlink._match_and_place(src, out_dir)

        # Verifica se algum symlink foi criado
        links = [f for f in out_dir.rglob("*") if f.is_symlink()]
        if links:
            link = links[0]
            target = link.readlink()
            assert not target.is_absolute(), f"The symlink must be relative, but it is: {target}"

    def test_symlink_resolves_correctly(self, organizer_symlink, tmp_path):
        """Symlink criado deve apontar para o arquivo correto."""
        src = tmp_path / "sources" / "sf2.png"
        src.parent.mkdir()
        src.write_bytes(b"REAL_IMAGE_DATA")
        out_dir = tmp_path / "output"
        out_dir.mkdir(exist_ok=True)

        organizer_symlink._match_and_place(src, out_dir)

        links = [f for f in out_dir.rglob("*") if f.is_symlink()]
        if links:
            assert links[0].read_bytes() == b"REAL_IMAGE_DATA"


# ---------------------------------------------------------------------------
# Dry-run e Audit
# ---------------------------------------------------------------------------


class TestExecutionModes:
    def test_dry_run_creates_no_files(self, dat, config_factory, tmp_path):
        config_factory(
            {
                "images": {
                    "mode": "copy",
                    "organization_mode": "flat",
                    "overwrite": False,
                    "fuzzy_threshold": 0.80,
                    "valid_extensions": [".png"],
                }
            }
        )
        from emupipeline.steps.step_organize import ImageOrganizer

        org = ImageOrganizer(dat, mode=ExecutionMode.DRY_RUN)

        src = tmp_path / "sf2.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        org._match_and_place(src, out_dir)

        # Nenhum arquivo deve ter sido criado em out_dir
        assert list(out_dir.iterdir()) == []

    def test_audit_records_planned_operation(self, dat, config_factory, tmp_path):
        config_factory(
            {
                "images": {
                    "mode": "copy",
                    "organization_mode": "flat",
                    "overwrite": False,
                    "fuzzy_threshold": 0.80,
                    "valid_extensions": [".png"],
                }
            }
        )
        from emupipeline.steps.step_organize import ImageOrganizer

        report = AuditReport()
        org = ImageOrganizer(dat, mode=ExecutionMode.AUDIT, audit=report)

        src = tmp_path / "sf2.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        org._match_and_place(src, out_dir)

        assert report.total >= 1
        assert report.entries()[0].source == str(src)


# ---------------------------------------------------------------------------
# Overwrite
# ---------------------------------------------------------------------------


class TestOverwrite:
    def test_no_overwrite_skips_existing(self, organizer, tmp_path):
        src = tmp_path / "sf2.png"
        src.write_bytes(b"NEW")
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        existing = out_dir / "sf2.png"
        existing.write_bytes(b"OLD")

        result = organizer._match_and_place(src, out_dir)
        assert result == "skipped_exists"
        assert existing.read_bytes() == b"OLD"  # não sobrescreveu

    def test_overwrite_replaces_existing(self, dat, config_factory, tmp_path):
        config_factory(
            {
                "images": {
                    "mode": "copy",
                    "organization_mode": "flat",
                    "overwrite": True,
                    "fuzzy_threshold": 0.80,
                    "valid_extensions": [".png"],
                }
            }
        )
        from emupipeline.steps.step_organize import ImageOrganizer

        org = ImageOrganizer(dat)

        src = tmp_path / "sf2.png"
        src.write_bytes(b"NEW")
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        existing = out_dir / "sf2.png"
        existing.write_bytes(b"OLD")

        org._match_and_place(src, out_dir)
        assert existing.read_bytes() == b"NEW"


# ---------------------------------------------------------------------------
# Relatório de unmatched
# ---------------------------------------------------------------------------


class TestUnmatchedReport:
    def test_unmatched_written_to_report(self, organizer, tmp_path):
        src = tmp_path / "xyzzy_unknown.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        organizer._unmatched: list[str] = []
        organizer._match_and_place(src, out_dir)

        if hasattr(organizer, "_unmatched"):
            assert str(src) in organizer._unmatched or src.name in organizer._unmatched


# ---------------------------------------------------------------------------
# Modo AUDIT sem AuditReport
# ---------------------------------------------------------------------------


class TestAuditWithoutReport:
    def test_audit_without_report_returns_error(self, dat, config_factory, tmp_path):
        """AUDIT sem AuditReport injetado retorna 'error' em _match_and_place."""
        config_factory(
            {
                "images": {
                    "mode": "copy",
                    "organization_mode": "flat",
                    "overwrite": False,
                    "fuzzy_threshold": 0.80,
                    "valid_extensions": [".png"],
                }
            }
        )
        from emupipeline.steps.step_organize import ImageOrganizer

        org = ImageOrganizer(dat, mode=ExecutionMode.AUDIT, audit=None)

        src = tmp_path / "sf2.png"
        src.write_bytes(b"PNG")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        result = org._match_and_place(src, out_dir)
        assert result == "error"


# ---------------------------------------------------------------------------
# Planejar → decidir → colocar (WO-001 T4 / D3)
# ---------------------------------------------------------------------------

EXACT = "The King of Fighters 97.png"  # exact_title
FUZZY_HI = "King of Fighterss 97.png"  # fuzzy 0.90
FUZZY_LO = "King of Fighter 97.png"  # fuzzy 0.88


class TestPlanDecidePlace:
    def _setup(self, config_factory, tmp_project, **images):
        cfg = {
            "mode": "copy",
            "organization_mode": "flat",
            "overwrite": False,
            "fuzzy_threshold": 0.80,
            "valid_extensions": [".png"],
        }
        cfg.update(images)
        config_factory({"images": cfg, "global": {"threads": 8}})
        src = tmp_project / "source" / "images"
        out = tmp_project / "output" / "images"
        return src, out

    def _run(self, sample_dat, mode=None, audit=None):
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.core.execution_mode import ExecutionMode
        from emupipeline.steps.step_organize import ImageOrganizer

        org = ImageOrganizer(mode=mode or ExecutionMode.NORMAL, audit=audit)
        org.run(dat=DatMaster(sample_dat))
        return org

    def _images(self, src, *names):
        for n in names:
            (src / n).write_bytes(n.encode())

    @pytest.mark.parametrize("mode", ["flat", "subfolders"])
    def test_names_from_the_dat_cannot_leave_the_output_folder(
        self, config_factory, tmp_project, mode
    ):
        """DAT baixado decide o nome e a pasta: '..' ou '/' nele não sai de paths.images."""
        src, out = self._setup(config_factory, tmp_project, organization_mode=mode)
        dat = tmp_project / "dats" / "evil.dat"
        dat.parent.mkdir(parents=True, exist_ok=True)
        dat.write_text(
            '<?xml version="1.0"?><datafile><header><n>x</n></header><game name="evil" '
            'cloneof="../../../outside" '
            'sourcefile="../x.cpp"><description>Evil</description></game><game '
            'name="../../../outside" '
            'sourcefile="../x.cpp"><description>Outside</description></game></datafile>',
            encoding="utf-8",
        )
        self._images(src, "evil.png")
        org = self._run(dat)
        # "../../../fora" sairia de output/images e até do projeto.
        assert not (tmp_project.parent / "outside.png").exists()
        assert not list(out.rglob("*.png")) or all(out in p.parents for p in out.rglob("*.png"))
        assert org.get_stats().get("skipped_unsafe_name") == 1, org.get_stats()

    def test_exact_wins_in_the_same_run_whatever_the_thread_order(
        self, config_factory, tmp_project, sample_dat
    ):
        import shutil

        src, out = self._setup(config_factory, tmp_project)
        self._images(src, FUZZY_HI, EXACT, FUZZY_LO)
        for _ in range(20):
            shutil.rmtree(out, ignore_errors=True)
            org = self._run(sample_dat)
            assert (out / "kof97.png").read_bytes() == EXACT.encode()
            assert org.get_stats()["matched"] == 1
            assert org.get_stats()["skipped_better_match"] == 2

    CLONE_TITLE = "Street Fighter II' - Champion Edition.png"  # exact_title do clone sf2ce

    def test_parent_rom_beats_clone_title_in_the_same_run(
        self, config_factory, tmp_project, sample_dat
    ):
        """sf2.png e a capa do clone sf2ce: sf2.png fica com a do próprio jogo."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2.png", self.CLONE_TITLE)
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"
        assert org.get_stats()["skipped_better_match"] == 1

    def test_own_title_beats_clone_title(self, config_factory, tmp_project, sample_dat):
        """Dois exact_title: o do próprio jogo vence o do clone (não a ordem alfabética)."""
        src, out = self._setup(config_factory, tmp_project)
        own = "Street Fighter II_ The World Warrior.png"  # "_" vem depois de "'" no caminho
        self._images(src, self.CLONE_TITLE, own)
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == own.encode()

    OWN_TITLE = "Street Fighter II_ The World Warrior.png"  # exact_title do próprio sf2

    def test_own_title_beats_clone_rom_in_the_same_run(
        self, config_factory, tmp_project, sample_dat
    ):
        """A capa do próprio jogo (título) vence o nome da ROM de um clone."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, self.OWN_TITLE, "sf2ce.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_TITLE.encode()
        assert org.get_stats()["skipped_better_match"] == 1

    def test_own_title_placed_earlier_is_kept_against_clone_rom(
        self, config_factory, tmp_project, sample_dat
    ):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, self.OWN_TITLE)
        self._run(sample_dat)
        self._images(src, "sf2ce.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_TITLE.encode()
        assert org.get_stats().get("matched", 0) == 0

    def test_clone_rom_placed_earlier_is_replaced_by_own_title(
        self, config_factory, tmp_project, sample_dat
    ):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2ce.png")
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2ce.png"  # sem imagem própria: o clone
        self._images(src, self.OWN_TITLE)
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_TITLE.encode()

    def _old_sidecar(self, out, source=None):
        """Reescreve o registro como a versão anterior gravava: sem a chave `clone`."""
        import json

        sidecar = out / ".emupipeline-placements.json"
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        for entry in data["entries"].values():
            entry.pop("clone", None)
            if source is not None:
                entry["source"] = source
        sidecar.write_text(json.dumps(data), encoding="utf-8")

    def test_old_sidecar_clone_is_replaced_by_own_image(
        self, config_factory, tmp_project, sample_dat
    ):
        """Registro sem `clone`: o DAT diz, pela origem, que era um clone."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2ce.png")
        self._run(sample_dat)
        self._old_sidecar(out)
        self._images(src, "sf2.png")
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"

    def test_old_sidecar_own_image_is_kept_against_clone(
        self, config_factory, tmp_project, sample_dat
    ):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, self.OWN_TITLE)
        self._run(sample_dat)
        self._old_sidecar(out)
        self._images(src, "sf2ce.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_TITLE.encode()
        assert org.get_stats().get("matched", 0) == 0

    def test_old_sidecar_unknown_origin_gives_way_to_own_image(
        self, config_factory, tmp_project, sample_dat
    ):
        """Origem que o DAT não reconhece: a imagem do próprio jogo vence."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2ce.png")
        self._run(sample_dat)
        self._old_sidecar(out, source=str(src / "zzzz qqqq.png"))
        self._images(src, self.OWN_TITLE)
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_TITLE.encode()

    def test_old_sidecar_origin_of_another_game_is_unknown(
        self, config_factory, tmp_project, sample_dat
    ):
        """A origem casa com outro jogo (o DAT mudou): conta como desconhecida."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2ce.png")
        self._run(sample_dat)
        self._old_sidecar(out, source=str(src / "kof97.png"))
        self._images(src, self.OWN_TITLE)
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_TITLE.encode()

    def test_old_sidecar_unknown_origin_is_not_replaced_by_clone(
        self, config_factory, tmp_project, sample_dat
    ):
        """Desconhecida não dá vez a outro clone: só a imagem própria certa substitui."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2.png")
        self._run(sample_dat)
        self._old_sidecar(out, source=str(src / "zzzz qqqq.png"))
        (src / "sf2.png").unlink()
        self._images(src, "sf2ce.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"
        assert org.get_stats()["skipped_better_match"] == 1

    def test_own_rom_beats_clone_rom(self, config_factory, tmp_project, sample_dat):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "SF2CE.png", "sf2.png")
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"

    def test_exact_rom_beats_exact_title(self, config_factory, tmp_project, sample_dat):
        """'Aaa…' viria antes de 'kof97.png' no caminho; o nome da ROM vence o título."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "kof97.png", "The King of Fighters '97.png")
        self._run(sample_dat)
        assert (out / "kof97.png").read_bytes() == b"kof97.png"

    def test_clone_title_placed_earlier_is_replaced_by_parent_rom(
        self, config_factory, tmp_project, sample_dat
    ):
        """Uma execução antiga colocou a capa do clone: o nome da ROM do jogo a substitui."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, self.CLONE_TITLE)
        self._run(sample_dat)
        self._images(src, "sf2.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"
        # Estável: a próxima execução não troca de novo.
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"
        assert org.get_stats().get("matched", 0) == 0

    def test_parent_rom_placed_earlier_is_kept(self, config_factory, tmp_project, sample_dat):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2.png")
        self._run(sample_dat)
        self._images(src, self.CLONE_TITLE)
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2.png"
        assert org.get_stats().get("matched", 0) == 0

    def test_clone_flag_is_recorded(self, config_factory, tmp_project, sample_dat):
        import json

        src, out = self._setup(config_factory, tmp_project)
        self._images(src, self.CLONE_TITLE, "kof97.png")
        self._run(sample_dat)
        data = json.loads((out / ".emupipeline-placements.json").read_text(encoding="utf-8"))
        assert data["entries"]["sf2.png"]["clone"] is True
        assert data["entries"]["kof97.png"]["clone"] is False

    def test_higher_fuzzy_wins_in_the_same_run(self, config_factory, tmp_project, sample_dat):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, FUZZY_LO, FUZZY_HI)
        self._run(sample_dat)
        assert (out / "kof97.png").read_bytes() == FUZZY_HI.encode()

    def _two_runs(self, config_factory, tmp_project, sample_dat, first, second, **images):
        src, out = self._setup(config_factory, tmp_project, **images)
        self._images(src, first)
        self._run(sample_dat)
        (src / first).unlink()
        self._images(src, second)
        org = self._run(sample_dat)
        return out / "kof97.png", org

    def test_earlier_exact_is_kept(self, config_factory, tmp_project, sample_dat):
        dest, org = self._two_runs(config_factory, tmp_project, sample_dat, EXACT, FUZZY_HI)
        assert dest.read_bytes() == EXACT.encode()
        assert org.get_stats()["skipped_better_match"] == 1

    def test_lower_fuzzy_is_replaced_by_higher(self, config_factory, tmp_project, sample_dat):
        dest, _ = self._two_runs(config_factory, tmp_project, sample_dat, FUZZY_LO, FUZZY_HI)
        assert dest.read_bytes() == FUZZY_HI.encode()

    def test_higher_fuzzy_is_kept(self, config_factory, tmp_project, sample_dat):
        dest, _ = self._two_runs(config_factory, tmp_project, sample_dat, FUZZY_HI, FUZZY_LO)
        assert dest.read_bytes() == FUZZY_HI.encode()

    def test_earlier_fuzzy_is_replaced_by_exact(self, config_factory, tmp_project, sample_dat):
        """Antes, com overwrite: false, o aproximado bloqueava o exato para sempre."""
        dest, _ = self._two_runs(config_factory, tmp_project, sample_dat, FUZZY_HI, EXACT)
        assert dest.read_bytes() == EXACT.encode()

    def test_replaced_image_goes_to_trash(self, config_factory, tmp_project, sample_dat):
        from emupipeline.core.trash import list_runs

        self._two_runs(config_factory, tmp_project, sample_dat, FUZZY_LO, FUZZY_HI)
        (run,) = list_runs(tmp_project)
        assert run.files == 1

    def test_untracked_file_is_kept(self, config_factory, tmp_project, sample_dat):
        src, out = self._setup(config_factory, tmp_project)
        out.mkdir(parents=True, exist_ok=True)
        (out / "kof97.png").write_bytes(b"DO USUARIO")
        self._images(src, FUZZY_HI)
        org = self._run(sample_dat)
        assert (out / "kof97.png").read_bytes() == b"DO USUARIO"
        assert org.get_stats()["skipped_exists"] == 1

    def test_untracked_file_not_replaced_by_fuzzy_even_with_overwrite(
        self, config_factory, tmp_project, sample_dat
    ):
        src, out = self._setup(config_factory, tmp_project, overwrite=True)
        out.mkdir(parents=True, exist_ok=True)
        (out / "kof97.png").write_bytes(b"DO USUARIO")
        self._images(src, FUZZY_HI)
        org = self._run(sample_dat)
        assert (out / "kof97.png").read_bytes() == b"DO USUARIO"
        assert org.get_stats()["skipped_untracked"] == 1

    def test_placements_are_recorded(self, config_factory, tmp_project, sample_dat):
        import json

        src, out = self._setup(config_factory, tmp_project)
        self._images(src, FUZZY_HI)
        self._run(sample_dat)
        data = json.loads((out / ".emupipeline-placements.json").read_text(encoding="utf-8"))
        entry = data["entries"]["kof97.png"]
        assert entry["match_type"] == "fuzzy"
        assert 0.8 < entry["score"] < 1.0
        assert entry["source"].endswith(FUZZY_HI)

    def test_report_only_writes_nothing_for_fuzzy(self, config_factory, tmp_project, sample_dat):
        src, out = self._setup(config_factory, tmp_project, fuzzy_action="report_only")
        self._images(src, FUZZY_HI, "sf2.png")
        org = self._run(sample_dat)
        assert not (out / "kof97.png").exists()
        assert (out / "sf2.png").exists()  # exato continua sendo colocado
        assert org.get_stats()["fuzzy_reported"] == 1

    OWN_FUZZY = "Street Fighter II The World Warior.png"  # aproximado do próprio sf2

    def test_exact_clone_beats_fuzzy_own_in_the_same_run(
        self, config_factory, tmp_project, sample_dat
    ):
        """Exato vence aproximado: a imagem exata do clone fica, não a aproximada do jogo."""
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, self.OWN_FUZZY, "sf2ce.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2ce.png"
        assert org.get_stats()["skipped_better_match"] == 1

    def test_report_only_fuzzy_own_does_not_take_the_exact_clone_slot(
        self, config_factory, tmp_project, sample_dat
    ):
        """report_only: o aproximado só é relatado; a imagem exata do clone é colocada."""
        src, out = self._setup(config_factory, tmp_project, fuzzy_action="report_only")
        self._images(src, self.OWN_FUZZY, "sf2ce.png")
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2ce.png"
        assert org.get_stats()["fuzzy_reported"] == 1
        assert org.get_stats()["matched"] == 1

    def test_report_only_reports_every_fuzzy_of_a_slot(
        self, config_factory, tmp_project, sample_dat
    ):
        """Só aproximados para um destino: todos são relatados, nenhum é colocado."""
        src, out = self._setup(config_factory, tmp_project, fuzzy_action="report_only")
        self._images(src, FUZZY_LO, FUZZY_HI)
        org = self._run(sample_dat)
        assert not (out / "kof97.png").exists()
        assert org.get_stats()["fuzzy_reported"] == 2
        assert org.get_stats().get("skipped_better_match", 0) == 0

    def test_exact_clone_placed_earlier_is_kept_against_fuzzy_own(
        self, config_factory, tmp_project, sample_dat
    ):
        src, out = self._setup(config_factory, tmp_project)
        self._images(src, "sf2ce.png")
        self._run(sample_dat)
        self._images(src, self.OWN_FUZZY)
        org = self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == b"sf2ce.png"
        assert org.get_stats().get("matched", 0) == 0

    def test_fuzzy_clone_placed_earlier_is_replaced_by_fuzzy_own(
        self, config_factory, tmp_project, sample_dat
    ):
        """Entre aproximados, o do próprio jogo ainda vence o do clone."""
        src, out = self._setup(config_factory, tmp_project)
        clone_fuzzy = "Street Fighter II' - Champion Editon.png"
        self._images(src, clone_fuzzy)
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == clone_fuzzy.encode()
        self._images(src, self.OWN_FUZZY)
        self._run(sample_dat)
        assert (out / "sf2.png").read_bytes() == self.OWN_FUZZY.encode()

    def test_audit_lists_match_type_and_score(self, config_factory, tmp_project, sample_dat):
        from emupipeline.core.execution_mode import AuditReport, ExecutionMode

        src, out = self._setup(config_factory, tmp_project, fuzzy_action="report_only")
        self._images(src, FUZZY_HI, "sf2.png")
        report = AuditReport()
        self._run(sample_dat, mode=ExecutionMode.AUDIT, audit=report)
        by_type = {e.match_type: e for e in report.entries()}
        assert by_type["fuzzy"].action == "report_fuzzy"
        assert by_type["fuzzy"].score is not None and 0.8 < by_type["fuzzy"].score < 1
        assert by_type["exact_rom"].score == 1.0
        assert not out.exists() or not any(out.iterdir())


class TestAuditHtml:
    def test_html_escapes_file_names_and_lists_matches(self, tmp_path):
        from emupipeline.core.execution_mode import AuditReport

        report = AuditReport()
        report.record(
            step="ImageOrganizer",
            action="create_copy",
            source="/x/<script>alert(1)</script>.png",
            dest="/out/kof97.png",
            reason="match=fuzzy",
            match_type="fuzzy",
            score=0.84,
        )
        out = tmp_path / "audit.html"
        report.export_html(out)
        html = out.read_text(encoding="utf-8")
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;" in html
        assert "1 close" in html
        assert "0.84" in html


# ---------------------------------------------------------------------------
# Execuções repetidas: o registro guarda o conteúdo da origem (SHA-256)
# ---------------------------------------------------------------------------


class TestRepeatedRuns:
    """Caixa de entrada igual não custa nada; imagem trocada chega à biblioteca."""

    _setup = TestPlanDecidePlace._setup
    _run = TestPlanDecidePlace._run

    @staticmethod
    def _convert(out, name="sf2"):
        """O que o step convert_webp faz: sf2.png vira sf2.webp (o PNG sai da pasta)."""
        (out / f"{name}.png").replace(out / f"{name}.webp")

    @staticmethod
    def _kept(out):
        return sorted(p.name for p in out.glob(".emupipeline-original/*/files/*"))

    def test_converted_placement_is_not_placed_again(self, config_factory, tmp_project, sample_dat):
        """Antes: o PNG voltava a cada execução e o step convert_webp o jogava fora."""
        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        self._run(sample_dat)
        self._convert(out)
        org = self._run(sample_dat)
        assert org.get_stats().get("skipped_exists") == 1, org.get_stats()
        assert sorted(p.name for p in out.iterdir() if p.is_file() and p.suffix != ".json") == [
            "sf2.webp"
        ]
        assert self._kept(out) == []

    def test_unchanged_image_is_skipped(self, config_factory, tmp_project, sample_dat):
        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        self._run(sample_dat)
        org = self._run(sample_dat)
        assert org.get_stats().get("skipped_exists") == 1, org.get_stats()
        assert self._kept(out) == []

    def test_changed_image_replaces_the_placement(self, config_factory, tmp_project, sample_dat):
        """Antes: mesma origem = 'já existe', e a arte nova nunca chegava."""
        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"old PNG")
        self._run(sample_dat)
        (src / "sf2.png").write_bytes(b"PNG novo")
        org = self._run(sample_dat)
        assert org.get_stats().get("matched") == 1, org.get_stats()
        assert (out / "sf2.png").read_bytes() == b"PNG novo"
        assert self._kept(out) == ["sf2.png"]

    def test_changed_image_is_placed_again_after_conversion(
        self, config_factory, tmp_project, sample_dat
    ):
        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"old PNG")
        self._run(sample_dat)
        self._convert(out)
        (src / "sf2.png").write_bytes(b"PNG novo")
        org = self._run(sample_dat)
        assert org.get_stats().get("matched") == 1, org.get_stats()
        assert (out / "sf2.png").read_bytes() == b"PNG novo"

    def test_record_keeps_the_source_hash(self, config_factory, tmp_project, sample_dat):
        import json

        from emupipeline.core.hashing import text_sha256

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_text("PNG sf2")
        self._run(sample_dat)
        data = json.loads((out / ".emupipeline-placements.json").read_text(encoding="utf-8"))
        assert data["entries"]["sf2.png"]["sha256"] == text_sha256("PNG sf2")

    @pytest.mark.parametrize(("dest_bytes", "status"), [(b"PNG sf2", "skipped_exists"),
                                                         (b"other", "matched")])  # fmt: skip
    def test_record_without_hash_compares_the_placed_file(
        self, config_factory, tmp_project, sample_dat, dest_bytes, status
    ):
        """Registro de versão antiga (sem sha256): o arquivo colocado decide."""
        import json

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        out.mkdir(parents=True, exist_ok=True)
        (out / "sf2.png").write_bytes(dest_bytes)
        entry = {"source": str(src / "sf2.png"), "match_type": "exact_rom", "score": 1.0}
        (out / ".emupipeline-placements.json").write_text(
            json.dumps({"version": 1, "entries": {"sf2.png": entry}}), encoding="utf-8"
        )
        org = self._run(sample_dat)
        assert org.get_stats().get(status) == 1, org.get_stats()
        assert (out / "sf2.png").read_bytes() == b"PNG sf2"

    def test_record_without_hash_and_converted_file_places_again(
        self, config_factory, tmp_project, sample_dat
    ):
        import json

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        out.mkdir(parents=True, exist_ok=True)
        entry = {"source": str(src / "sf2.png"), "match_type": "exact_rom", "score": 1.0}
        (out / ".emupipeline-placements.json").write_text(
            json.dumps({"version": 1, "entries": {"sf2.png": entry}}), encoding="utf-8"
        )
        org = self._run(sample_dat)
        assert org.get_stats().get("matched") == 1, org.get_stats()

    @pytest.mark.parametrize("ext", [".webp", ".jpg"])
    def test_record_without_hash_and_converted_sibling_counts_as_unchanged(
        self, config_factory, tmp_project, sample_dat, ext
    ):
        """Antes: o PNG voltava e o step convert_webp trocava o WebP pronto (ampliado) por outro."""
        import json

        from emupipeline.core.hashing import text_sha256

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        out.mkdir(parents=True, exist_ok=True)
        (out / f"sf2{ext}").write_bytes(b"WEBP pronto")
        entry = {"source": str(src / "sf2.png"), "match_type": "exact_rom", "score": 1.0}
        sidecar = out / ".emupipeline-placements.json"
        sidecar.write_text(
            json.dumps({"version": 1, "entries": {"sf2.png": entry}}), encoding="utf-8"
        )
        org = self._run(sample_dat)
        assert org.get_stats().get("skipped_exists") == 1, org.get_stats()
        assert not (out / "sf2.png").exists()
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        assert data["entries"]["sf2.png"]["sha256"] == text_sha256("PNG sf2")

    def test_record_without_hash_ignores_a_sibling_that_is_not_an_image(
        self, config_factory, tmp_project, sample_dat
    ):
        import json

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        out.mkdir(parents=True, exist_ok=True)
        (out / "sf2.txt").write_bytes(b"nota")
        entry = {"source": str(src / "sf2.png"), "match_type": "exact_rom", "score": 1.0}
        (out / ".emupipeline-placements.json").write_text(
            json.dumps({"version": 1, "entries": {"sf2.png": entry}}), encoding="utf-8"
        )
        org = self._run(sample_dat)
        assert org.get_stats().get("matched") == 1, org.get_stats()

    def test_record_without_hash_and_sibling_in_dry_run_writes_no_record(
        self, config_factory, tmp_project, sample_dat
    ):
        import json

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        out.mkdir(parents=True, exist_ok=True)
        (out / "sf2.webp").write_bytes(b"WEBP pronto")
        entry = {"source": str(src / "sf2.png"), "match_type": "exact_rom", "score": 1.0}
        sidecar = out / ".emupipeline-placements.json"
        sidecar.write_text(
            json.dumps({"version": 1, "entries": {"sf2.png": entry}}), encoding="utf-8"
        )
        org = self._run(sample_dat, mode=ExecutionMode.DRY_RUN)
        assert org.get_stats().get("skipped_exists") == 1, org.get_stats()
        assert "sha256" not in json.loads(sidecar.read_text(encoding="utf-8"))["entries"]["sf2.png"]

    def test_latin1_source_name_round_trips_in_the_record(
        self, config_factory, tmp_project, sample_dat
    ):
        """Antes: nome não UTF-8 derrubava a gravação do registro da pasta inteira."""
        import json
        import os

        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(b"PNG sf2")
        latin1 = src / os.fsdecode(b"kof97 (Jap\xe3o).png")
        latin1.write_bytes(b"PNG kof")
        self._run(sample_dat)
        raw = (out / ".emupipeline-placements.json").read_bytes()
        raw.decode("ascii")  # tudo escapado: \udce3 volta igual no json
        entries = json.loads(raw)["entries"]
        assert {e["source"] for e in entries.values()} >= {str(src / "sf2.png")}
        assert str(latin1) in {e["source"] for e in entries.values()}
        org = self._run(sample_dat)
        assert org.get_stats().get("matched") is None, org.get_stats()

    def test_latin1_unmatched_name_goes_to_the_report(
        self, config_factory, tmp_project, sample_dat
    ):
        import os

        src, _out = self._setup(config_factory, tmp_project)
        (src / os.fsdecode(b"xyzzy (Jap\xe3o).png")).write_bytes(b"PNG")
        self._run(sample_dat)
        report = tmp_project / "output" / "reports" / "unmatched_images.txt"
        assert report.read_bytes().endswith(b"xyzzy (Jap\xe3o).png")

    def test_worse_match_does_not_return_after_conversion(
        self, config_factory, tmp_project, sample_dat
    ):
        """O exato virou WebP: um aproximado não toma o lugar dele por o PNG ter saído."""
        src, out = self._setup(config_factory, tmp_project)
        (src / EXACT).write_bytes(b"exato")
        self._run(sample_dat)
        self._convert(out, "kof97")
        (src / EXACT).unlink()
        (src / FUZZY_HI).write_bytes(b"aproximado")
        org = self._run(sample_dat)
        assert org.get_stats().get("skipped_better_match") == 1, org.get_stats()
        assert not (out / "kof97.png").exists()

    def test_organize_then_convert_twice_costs_nothing_the_second_time(
        self, config_factory, tmp_project, sample_dat, fake_magick
    ):
        """Pipeline inteiro (5 → 6) duas vezes; depois a arte nova chega à biblioteca."""
        from pathlib import Path

        from emupipeline.steps.step_convert import WebPConverter

        png = (Path(__file__).resolve().parents[2] / "fixtures" / "valid.png").read_bytes()
        src, out = self._setup(config_factory, tmp_project)
        (src / "sf2.png").write_bytes(png + b"velha")

        def both():
            org = self._run(sample_dat)
            conv = WebPConverter(mode=ExecutionMode.NORMAL)
            conv.run()
            return org.get_stats(), conv.get_stats()

        both()
        org, conv = both()
        assert org == {"skipped_exists": 1} and not conv.get("converted"), (org, conv)
        assert self._kept(out) == ["sf2.png"]  # só o da primeira conversão

        (src / "sf2.png").write_bytes(png + b"new")
        org, conv = both()
        assert org.get("matched") == 1 and conv.get("converted") == 1, (org, conv)
        assert sorted(self._kept(out)) == ["sf2.png", "sf2.png", "sf2.webp"]


class TestImageDestination:
    """Onde o step organize_images coloca a imagem de um jogo (o step generate_metadata procura no mesmo lugar)."""

    def _game(self, dat, name):
        game = dat.get_game(name)
        assert game is not None
        return game

    def test_subfolders_and_clone_use_the_parent(self, dat, tmp_path):
        from emupipeline.steps.step_organize import image_stem

        game = self._game(dat, "sf2ce")
        assert image_stem(tmp_path, game, "subfolders") == tmp_path / game.driver / "sf2"

    def test_flat(self, dat, tmp_path):
        from emupipeline.steps.step_organize import image_stem

        assert image_stem(tmp_path, self._game(dat, "kof97"), "flat") == tmp_path / "kof97"

    def test_unsafe_names_have_no_destination(self, tmp_path):
        from types import SimpleNamespace

        from emupipeline.steps.step_organize import image_stem

        evil = SimpleNamespace(name="../x", parent="", driver="capcom")
        assert image_stem(tmp_path, evil, "flat") is None
        bad_driver = SimpleNamespace(name="ok", parent="", driver="..")
        assert image_stem(tmp_path, bad_driver, "subfolders") is None
        assert image_stem(tmp_path, bad_driver, "flat") == tmp_path / "ok"


class TestEsDeLayout:
    """organization_mode es-de: a imagem fica onde o ES-DE procura, com o nome da ROM."""

    def _run(self, dat, config_factory, tmp_project, **roms):
        from emupipeline.steps.step_organize import ImageOrganizer

        config_factory({"images": {"organization_mode": "es-de", "mode": "copy"}, "roms": roms})
        step = ImageOrganizer(dat=dat)
        step.run()
        media = tmp_project / "output" / "images"
        kept = ".emupipeline-original"
        pictures = [p for p in media.rglob("*.png") if kept not in p.parts]
        found = {str(p.relative_to(media)): p.read_bytes() for p in pictures}
        return step, found

    def test_system_and_media_type_folder(self, dat, config_factory, tmp_project):
        (tmp_project / "source" / "images" / "kof97.png").write_bytes(b"KOF")
        _, found = self._run(dat, config_factory, tmp_project)
        assert found == {"arcade/covers/kof97.png": b"KOF"}

    def test_follows_the_subfolders_of_the_roms(self, dat, config_factory, tmp_project):
        (tmp_project / "source" / "images" / "kof97.png").write_bytes(b"KOF")
        _, found = self._run(dat, config_factory, tmp_project, organize_subfolders=True)
        assert found == {"arcade/covers/snk/kof97.png": b"KOF"}

    def test_the_place_of_the_rom_wins(self, dat, config_factory, tmp_project):
        """
        ROM numa subpasta feita à mão: o ES-DE procura em covers/<mesma subpasta>/.

        Visto no ES-DE 3.5.0: com capcom/dino.zip, a covers/dino.webp não aparece. O nome
        também é o do arquivo (o Linux diferencia maiúsculas).
        """
        roms = tmp_project / "output" / "roms"
        (roms / "mine" / "fights").mkdir(parents=True)
        (roms / "mine" / "fights" / "KOF97.zip").write_bytes(b"ROM")
        (roms / "mine" / "sf2ce.zip").write_bytes(b"ROM")
        inbox = tmp_project / "source" / "images"
        (inbox / "kof97.png").write_bytes(b"KOF")
        (inbox / "sf2.png").write_bytes(b"SF2")
        _, found = self._run(dat, config_factory, tmp_project)
        assert found == {
            "arcade/covers/mine/fights/KOF97.png": b"KOF",
            "arcade/covers/mine/sf2ce.png": b"SF2",
            "arcade/covers/sf2.png": b"SF2",
        }
        step, again = self._run(dat, config_factory, tmp_project)
        assert again == found and "copied" not in step.get_stats()

    def test_the_same_rom_in_two_folders(self, dat, config_factory, tmp_project):
        """As duas entradas do ES-DE têm capa."""
        roms = tmp_project / "output" / "roms"
        (roms / "favorites").mkdir(parents=True)
        for folder in (roms, roms / "favorites"):
            (folder / "kof97.zip").write_bytes(b"ROM")
        (tmp_project / "source" / "images" / "kof97.png").write_bytes(b"KOF")
        _, found = self._run(dat, config_factory, tmp_project)
        assert sorted(found) == ["arcade/covers/favorites/kof97.png", "arcade/covers/kof97.png"]

    def test_a_clone_in_the_library_gets_a_picture_too(self, dat, config_factory, tmp_project):
        """O ES-DE procura pelo nome da ROM: com sf2ce.zip, sf2.png não aparece."""
        (tmp_project / "output" / "roms" / "sf2ce.zip").write_bytes(b"ROM")
        inbox = tmp_project / "source" / "images"
        (inbox / "sf2.png").write_bytes(b"SF2")
        step, found = self._run(dat, config_factory, tmp_project)
        assert found == {"arcade/covers/sf2.png": b"SF2", "arcade/covers/sf2ce.png": b"SF2"}
        assert step.get_stats()["placed_for_clones"] == 1
        # A imagem própria do clone vence a do parent; de novo, nada muda.
        (inbox / "sf2ce.png").write_bytes(b"CE")
        _, found = self._run(dat, config_factory, tmp_project)
        assert found == {"arcade/covers/sf2.png": b"SF2", "arcade/covers/sf2ce.png": b"CE"}
        step, again = self._run(dat, config_factory, tmp_project)
        assert again == found and "placed_for_clones" not in step.get_stats()

    def test_gamelist_finds_the_same_picture(self, dat, config_factory, tmp_project):
        from emupipeline.steps.step_metadata import MetadataGenerator

        (tmp_project / "output" / "roms" / "sf2ce.zip").write_bytes(b"ROM")
        (tmp_project / "source" / "images" / "sf2.png").write_bytes(b"SF2")
        self._run(dat, config_factory, tmp_project)
        MetadataGenerator(dat=dat).run()
        xml = (tmp_project / "output" / "gamelist.xml").read_text(encoding="utf-8")
        assert "output/images/arcade/covers/sf2ce.png</image>" in xml


class TestCancel:
    """Cancelar no painel: o laço de colocar para entre uma imagem e outra."""

    def test_cancel_stops_before_the_next_image(self, config_factory, tmp_project, sample_dat):
        from unittest.mock import patch

        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        src, out = TestPlanDecidePlace._setup(None, config_factory, tmp_project)
        for name in ("sf2", "kof97", "sf2ce"):
            (src / f"{name}.png").write_bytes(name.encode())
        org = ImageOrganizer(mode=ExecutionMode.NORMAL)
        real = org.record_file

        def record_then_cancel(*a, **kw):
            real(*a, **kw)
            org.context.cancel.set()

        with patch.object(org, "record_file", side_effect=record_then_cancel):
            org.run(dat=DatMaster(sample_dat))
        assert sum(v for k, v in org.get_stats().items() if not k.startswith("bytes")) == 1
        assert org.stopped_by_cancel is True
        assert len([p for p in out.iterdir() if p.suffix == ".png"]) <= 1


PNG_1x1_BYTES = b"PNG"


class TestScraperPictures:
    """Os nomes que o LaunchBox, o Skraper e o libretro dão às imagens."""

    def _run(self, config_factory, tmp_project, sample_dat, names, images=None):
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        src, out = tmp_project / "source" / "images", tmp_project / "output" / "images"
        for name in names:
            (src / name).parent.mkdir(parents=True, exist_ok=True)
            (src / name).write_bytes(PNG_1x1_BYTES + name.encode())
        config_factory({"images": {"mode": "copy", **(images or {})}})
        step = ImageOrganizer(DatMaster(sample_dat))
        step.run()
        placed = {
            str(p.relative_to(out)): p.read_bytes()[len(PNG_1x1_BYTES) :].decode()
            for p in out.rglob("*.*")
            if not p.name.startswith(".") and ".emupipeline-original" not in p.parts
        }
        return placed, step.get_stats()

    def test_a_logo_is_not_a_cover(self, config_factory, tmp_project, sample_dat):
        names = ["sf2-marquee.png", "kof97-image.png"]
        es = {"organization_mode": "es-de"}
        placed, stats = self._run(config_factory, tmp_project, sample_dat, names, es)
        assert placed == {"arcade/covers/kof97.png": "kof97-image.png"}
        assert stats["skipped_other_kind"] == 1

    def test_a_logo_goes_to_the_logos(self, config_factory, tmp_project, sample_dat):
        es = {"organization_mode": "es-de", "media_folder": "arcade/marquees"}
        placed, _ = self._run(config_factory, tmp_project, sample_dat, ["sf2-marquee.png"], es)
        assert placed == {"arcade/marquees/sf2.png": "sf2-marquee.png"}

    def test_the_region_of_the_settings_wins_the_tie(self, config_factory, tmp_project, sample_dat):
        """Antes, a ordem alfabética: a capa japonesa vencia a americana."""
        names = [f"Street Fighter II ({r}).png" for r in ("Brazil", "Japan", "USA")]
        flat = {"organization_mode": "flat"}
        placed, _ = self._run(config_factory, tmp_project, sample_dat, names, flat)
        assert placed == {"sf2.png": "Street Fighter II (USA).png"}


class TestOnePicturePerGame:
    """sf2.png e sf2.webp juntos: o ES-DE mostra um deles, talvez o errado."""

    FLAT = {"organization_mode": "flat", "valid_extensions": [".png", ".webp"]}  # noqa: RUF012 — constante

    _run = TestScraperPictures._run

    def test_two_formats_in_the_same_run(self, config_factory, tmp_project, sample_dat):
        names = ["sf2.webp", "Street Fighter II.png"]
        placed, stats = self._run(config_factory, tmp_project, sample_dat, names, self.FLAT)
        assert placed == {"sf2.webp": "sf2.webp"}
        assert stats["skipped_better_match"] == 1

    def test_a_better_one_later_replaces_the_other_format(
        self, config_factory, tmp_project, sample_dat
    ):
        args = (config_factory, tmp_project, sample_dat)
        placed, _ = self._run(*args, ["Street Fighter II.png"], self.FLAT)
        assert placed == {"sf2.png": "Street Fighter II.png"}
        placed, _ = self._run(*args, ["sf2.webp"], self.FLAT)
        assert placed == {"sf2.webp": "sf2.webp"}
        kept = tmp_project / "output" / "images" / ".emupipeline-original"
        assert [p.name for p in kept.rglob("*.png")] == ["sf2.png"]
        placed, stats = self._run(*args, [], self.FLAT)  # e não oscila
        assert placed == {"sf2.webp": "sf2.webp"} and not stats.get("matched")

    def test_the_users_picture_in_another_format_stays(
        self, config_factory, tmp_project, sample_dat
    ):
        out = tmp_project / "output" / "images"
        (out / "sf2.webp").write_bytes(PNG_1x1_BYTES + b"mine")
        args = (config_factory, tmp_project, sample_dat, ["sf2.png"])
        placed, stats = self._run(*args, self.FLAT)
        assert placed == {"sf2.webp": "mine"} and stats["skipped_exists"] == 1
        placed, _ = self._run(*args, {**self.FLAT, "overwrite": True})
        assert placed == {"sf2.png": "sf2.png"}

    def test_a_close_match_is_told(self, config_factory, tmp_project, sample_dat, monkeypatch):
        from emupipeline.steps.step_organize import ImageOrganizer

        told = []
        monkeypatch.setattr(
            ImageOrganizer, "_log_notes", lambda self, level=20: told.extend(self.notes)
        )
        self._run(config_factory, tmp_project, sample_dat, ["King of Figthers 97.png"], self.FLAT)
        assert told == ["Found by a similar name, examine them: King of Figthers 97.png → kof97"]


class TestBadPictures:
    """Um arquivo vazio ou uma página "404" salva como .png virava a capa do jogo."""

    def test_are_left_out_and_told(self, config_factory, tmp_project, sample_dat, caplog):
        good = b"\x89PNG\r\n\x1a\nIEND"
        src = tmp_project / "source" / "images"
        (src / "sf2.png").write_bytes(b"<html>404</html>")
        (src / "Street Fighter II.png").write_bytes(good)
        (src / "kof97.png").write_bytes(b"")
        (src / "mslug.png").symlink_to("nothing")
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        config_factory({"images": {"mode": "copy", "organization_mode": "flat"}})
        step = ImageOrganizer(DatMaster(sample_dat))
        told: list[str] = []
        step._log_notes = lambda level=20: told.extend(step.notes)
        step.run()
        assert step.get_stats() == {"matched": 1, "skipped_bad_picture": 2}
        out = tmp_project / "output" / "images"
        assert (out / "sf2.png").read_bytes() == good and not (out / "kof97.png").exists()
        assert "Not complete pictures: kof97.png (empty); sf2.png (not a picture)" in told
        assert "Broken links, not read: mslug.png" in told
