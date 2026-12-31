"""
Testes para StagingTransaction e atomic_write.

Garantem que operações destrutivas são atômicas
e que falhas não corrompem o destino.
"""

from __future__ import annotations

import pytest

from emupipeline.core.transaction import StagingTransaction, atomic_write


class TestStagingTransaction:
    def test_commit_moves_files_to_dest(self, tmp_path):
        dest = tmp_path / "dest"
        dest.mkdir()

        with StagingTransaction(dest) as txn:
            p = txn.stage_path("output.txt")
            p.write_text("hello")
            txn.commit()

        assert (dest / "output.txt").exists()
        assert (dest / "output.txt").read_text() == "hello"

    def test_rollback_on_exception_leaves_dest_clean(self, tmp_path):
        dest = tmp_path / "dest"
        dest.mkdir()

        with pytest.raises(ValueError), StagingTransaction(dest) as txn:
            p = txn.stage_path("output.txt")
            p.write_text("partial")
            raise ValueError("Erro simulado")

        # Destino não deve conter o arquivo parcial
        assert not (dest / "output.txt").exists()

    def test_staging_dir_cleaned_after_commit(self, tmp_path):
        dest = tmp_path / "dest"
        dest.mkdir()

        with StagingTransaction(dest) as txn:
            staging_dir = txn._staging
            txn.stage_path("f.txt").write_text("x")
            txn.commit()

        # Diretório de staging deve ter sido removido
        assert staging_dir is None or not staging_dir.exists()

    def test_staging_dir_cleaned_after_rollback(self, tmp_path):
        dest = tmp_path / "dest"
        dest.mkdir()

        with pytest.raises(RuntimeError), StagingTransaction(dest) as txn:
            staging_dir = txn._staging
            txn.stage_path("f.txt").write_text("x")
            raise RuntimeError("forçado")

        assert staging_dir is None or not staging_dir.exists()

    def test_multiple_files_committed_atomically(self, tmp_path):
        dest = tmp_path / "dest"
        dest.mkdir()

        with StagingTransaction(dest) as txn:
            for i in range(5):
                txn.stage_path(f"file_{i}.txt").write_text(f"content_{i}")
            txn.commit()

        assert len(list(dest.glob("file_*.txt"))) == 5

    def test_empty_staged_file_raises_on_commit(self, tmp_path):
        dest = tmp_path / "dest"
        dest.mkdir()

        with pytest.raises(ValueError, match="vazio"), StagingTransaction(dest) as txn:
            p = txn.stage_path("empty.txt")
            p.write_bytes(b"")  # arquivo vazio
            txn.commit()

    def test_missing_staged_file_skipped_silently(self, tmp_path):
        """Se o arquivo staged não existir, commit pula sem erro."""
        dest = tmp_path / "dest"
        dest.mkdir()

        with StagingTransaction(dest) as txn:
            txn.stage_path("ghost.txt")  # registra mas não cria
            txn.commit()

        assert not (dest / "ghost.txt").exists()

    def test_dest_dir_created_if_not_exists(self, tmp_path):
        dest = tmp_path / "new" / "nested" / "dest"

        with StagingTransaction(dest) as txn:
            txn.stage_path("f.txt").write_text("x")
            txn.commit()

        assert dest.exists()
        assert (dest / "f.txt").exists()


class TestAtomicWrite:
    def test_file_created_on_success(self, tmp_path):
        dest = tmp_path / "result.txt"

        with atomic_write(dest) as tmp:
            tmp.write_text("content")

        assert dest.exists()
        assert dest.read_text() == "content"

    def test_dest_not_created_on_exception(self, tmp_path):
        dest = tmp_path / "result.txt"

        with pytest.raises(RuntimeError), atomic_write(dest) as tmp:
            tmp.write_text("partial")
            raise RuntimeError("Erro no meio")

        assert not dest.exists()

    def test_tmp_file_cleaned_on_exception(self, tmp_path):
        dest = tmp_path / "result.txt"
        captured_tmp = []

        with pytest.raises(RuntimeError), atomic_write(dest) as tmp:
            captured_tmp.append(tmp)
            raise RuntimeError("falha")

        assert not captured_tmp[0].exists()

    def test_overwrites_existing_destination(self, tmp_path):
        dest = tmp_path / "result.txt"
        dest.write_text("old content")

        with atomic_write(dest) as tmp:
            tmp.write_text("new content")

        assert dest.read_text() == "new content"


class TestReplaceDirectory:
    @staticmethod
    def _ours(dest):
        """Uma pasta que o próprio replace_directory criou, com `old.txt` dentro."""
        from emupipeline.core.transaction import replace_directory

        with replace_directory(dest) as staging:
            (staging / "old.txt").write_text("old")
        return dest

    def test_replaces_whole_content(self, tmp_path):
        from emupipeline.core.transaction import DIR_MARKER, replace_directory

        dest = self._ours(tmp_path / "out")
        with replace_directory(dest) as staging:
            (staging / "new.txt").write_text("new")
        assert sorted(p.name for p in dest.iterdir()) == sorted([DIR_MARKER, "new.txt"])
        assert sorted(p.name for p in tmp_path.iterdir()) == ["out"]

    def test_error_keeps_old_content(self, tmp_path):
        import pytest

        from emupipeline.core.transaction import DIR_MARKER, replace_directory

        dest = self._ours(tmp_path / "out")
        with pytest.raises(RuntimeError), replace_directory(dest) as staging:
            (staging / "new.txt").write_text("new")
            raise RuntimeError("falhou no meio")
        assert sorted(p.name for p in dest.iterdir()) == sorted([DIR_MARKER, "old.txt"])
        assert sorted(p.name for p in tmp_path.iterdir()) == ["out"]

    def test_refuses_a_folder_it_did_not_create(self, tmp_path):
        """Pasta com arquivos de outra origem (a biblioteca, por engano): nada é apagado."""
        import pytest

        from emupipeline.core.transaction import ForeignDirectoryError, replace_directory

        dest = tmp_path / "out"
        dest.mkdir()
        (dest / "jogo.png").write_text("do usuário")
        ran = []
        with (
            pytest.raises(ForeignDirectoryError, match="este programa não gravou"),
            replace_directory(dest) as staging,
        ):
            ran.append(staging)
        assert ran == []
        assert sorted(p.name for p in dest.iterdir()) == ["jogo.png"]
        assert sorted(p.name for p in tmp_path.iterdir()) == ["out"]

    def test_refuses_a_folder_with_only_hidden_files(self, tmp_path):
        import pytest

        from emupipeline.core.transaction import ForeignDirectoryError, replace_directory

        dest = tmp_path / "out"
        (dest / ".git").mkdir(parents=True)
        with pytest.raises(ForeignDirectoryError), replace_directory(dest):
            pass
        assert (dest / ".git").is_dir()

    def test_a_marker_that_is_a_folder_does_not_count(self, tmp_path):
        import pytest

        from emupipeline.core.transaction import (
            DIR_MARKER,
            ForeignDirectoryError,
            replace_directory,
        )

        dest = tmp_path / "out"
        (dest / DIR_MARKER).mkdir(parents=True)
        (dest / "jogo.png").write_text("do usuário")
        with pytest.raises(ForeignDirectoryError), replace_directory(dest):
            pass
        assert (dest / "jogo.png").exists()

    def test_an_empty_existing_folder_is_taken(self, tmp_path):
        from emupipeline.core.transaction import DIR_MARKER, replace_directory

        dest = tmp_path / "out"
        dest.mkdir()
        with replace_directory(dest) as staging:
            (staging / "x").write_text("x")
        assert sorted(p.name for p in dest.iterdir()) == sorted([DIR_MARKER, "x"])

    def test_previous_version_folder_with_only_names_to_write_is_taken(self, tmp_path):
        """Pasta de compare da versão anterior (sem a marca): antes, recusada para sempre."""
        from emupipeline.core.transaction import DIR_MARKER, replace_directory

        dest = tmp_path / "out"
        dest.mkdir()
        (dest / "sf2.png").write_text("cópia antiga")
        with replace_directory(dest, adopt_names={"sf2.png", "kof.png"}) as staging:
            (staging / "sf2.png").write_text("nova")
        assert sorted(p.name for p in dest.iterdir()) == sorted([DIR_MARKER, "sf2.png"])
        assert (dest / "sf2.png").read_text() == "nova"

    @pytest.mark.parametrize("extra", ["notas.txt", "sub/", "link"])
    def test_previous_version_folder_with_anything_else_is_refused(self, tmp_path, extra):
        from emupipeline.core.transaction import ForeignDirectoryError, replace_directory

        dest = tmp_path / "out"
        dest.mkdir()
        (dest / "sf2.png").write_text("cópia antiga")
        if extra == "sub/":
            (dest / "sub").mkdir()
            names = {"sf2.png", "sub"}
        elif extra == "link":
            (dest / "link").symlink_to(dest / "sf2.png")
            names = {"sf2.png", "link"}
        else:
            (dest / extra).write_text("do usuário")
            names = {"sf2.png"}
        with pytest.raises(ForeignDirectoryError), replace_directory(dest, adopt_names=names):
            pass
        assert (dest / "sf2.png").read_text() == "cópia antiga"

    def test_is_foreign_directory(self, tmp_path):
        from emupipeline.core.transaction import DIR_MARKER, is_foreign_directory

        dest = tmp_path / "out"
        assert not is_foreign_directory(dest)
        dest.mkdir()
        assert not is_foreign_directory(dest)
        (dest / "a.png").write_text("x")
        assert is_foreign_directory(dest)
        assert is_foreign_directory(dest, adopt_names={"b.png"})
        assert not is_foreign_directory(dest, adopt_names={"a.png"})
        (dest / DIR_MARKER).write_text("")  # marca de versão anterior: sem a lista
        assert is_foreign_directory(dest)
        assert not is_foreign_directory(dest, adopt_names={"a.png"})

    def test_creates_when_missing(self, tmp_path):
        from emupipeline.core.transaction import replace_directory

        dest = tmp_path / "a" / "out"
        with replace_directory(dest) as staging:
            (staging / "x").write_text("x")
        assert (dest / "x").read_text() == "x"


class TestDurability:
    def test_the_new_content_is_on_disk_before_the_rename(self, tmp_path, monkeypatch):
        """Queda de energia logo depois: nada de arquivo de 0 byte no lugar do jogo."""
        import os

        events: list[str] = []
        real_fsync = os.fsync
        real_replace = type(tmp_path).replace

        def fsync(fd: int) -> None:
            events.append("fsync")
            real_fsync(fd)

        def replace(self, target):
            events.append("replace")
            return real_replace(self, target)

        monkeypatch.setattr(os, "fsync", fsync)
        monkeypatch.setattr(type(tmp_path), "replace", replace)
        with atomic_write(tmp_path / "a.bin") as tmp:
            tmp.write_bytes(b"conteudo")
        assert events == ["fsync", "replace"]


class TestStalePartials:
    def _old(self, path, age: float = 7200):
        import os
        import time

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        then = time.time() - age
        os.utime(path, (then, then))
        return path

    def test_removes_only_old_leftovers_of_this_program(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, remove_stale_partials

        jogos = tmp_path / "jogos"
        stale = self._old(jogos / f"{PARTIAL_PREFIX}sf2-1a2b3c4d.chd")
        stale2 = self._old(jogos / f"{PARTIAL_PREFIX}kof.chd")
        fresh = self._old(jogos / f"{PARTIAL_PREFIX}mk.chd", age=10)
        game = self._old(jogos / "sf2.chd")
        assert remove_stale_partials(jogos) == 2
        assert not stale.exists() and not stale2.exists()
        assert fresh.exists() and game.exists()

    @pytest.mark.parametrize(
        "name",
        [
            "Game (Disc 1).partial.iso",
            "sf2.partial.chd",
            ".tmp_notas.txt",
            ".tmp_sf2_abc123.chd",
            "emupipeline-partial-sem-ponto.chd",
            "x.emupipeline-partial-y.chd",
        ],
    )
    def test_user_files_with_similar_names_are_kept(self, tmp_path, name):
        """Antes, `*.partial.*` e `.tmp_*` com mais de 1 h eram apagados para sempre."""
        from emupipeline.core.transaction import remove_stale_partials

        kept = self._old(tmp_path / name)
        assert remove_stale_partials(tmp_path) == 0
        assert kept.exists()

    def test_subfolders_are_not_entered(self, tmp_path):
        """Só a pasta em que o step grava: nada de varrer a árvore inteira."""
        from emupipeline.core.transaction import PARTIAL_PREFIX, remove_stale_partials

        deep = self._old(tmp_path / "sub" / f"{PARTIAL_PREFIX}a.chd")
        kept = self._old(tmp_path / ".emupipeline-original" / "r1" / f"{PARTIAL_PREFIX}v.mkv")
        assert remove_stale_partials(tmp_path) == 0
        assert deep.exists() and kept.exists()

    def test_links_and_folders_with_the_prefix_are_kept(self, tmp_path):
        import os
        import time

        from emupipeline.core.transaction import PARTIAL_PREFIX, remove_stale_partials

        target = self._old(tmp_path / "jogo.iso")
        link = tmp_path / f"{PARTIAL_PREFIX}link.iso"
        link.symlink_to(target)
        then = time.time() - 7200
        os.utime(link, (then, then), follow_symlinks=False)
        folder = tmp_path / f"{PARTIAL_PREFIX}pasta"
        folder.mkdir()
        os.utime(folder, (then, then))
        assert remove_stale_partials(tmp_path) == 0
        assert link.is_symlink() and target.exists() and folder.is_dir()

    def test_missing_folder_is_zero(self, tmp_path):
        from emupipeline.core.transaction import remove_stale_partials

        assert remove_stale_partials(tmp_path / "nao-existe") == 0

    @pytest.mark.parametrize("name", ["game.partial.chd", ".tmp_game_a1_b2c3d.chd"])
    def test_previous_version_leftovers_of_a_known_dest_are_removed(self, tmp_path, name):
        """Antes: só o prefixo novo saía; os da versão anterior ficavam para sempre."""
        from emupipeline.core.transaction import remove_stale_partials

        stale = self._old(tmp_path / name)
        fresh = self._old(tmp_path / name.replace("game", "kof"), age=10)
        dests = [tmp_path / "game.chd", tmp_path / "kof.chd"]
        assert remove_stale_partials(tmp_path, legacy_dests=dests) == 1
        assert not stale.exists() and fresh.exists()

    @pytest.mark.parametrize(
        "name",
        [
            "outro.partial.chd",
            "game.partial.rvz",
            "game.partial.chd.bak",
            ".tmp_game_abc123.chd",
            ".tmp_game_abc12345x.chd",
            ".tmp_game_ABCDEFGH.chd",
            ".tmp_game_abc-efgh.chd",
            ".tmp_game_abcdefgh.png",
            ".tmp_outro_abcdefgh.chd",
            "x.tmp_game_abcdefgh.chd",
        ],
    )
    def test_previous_version_lookalikes_are_kept(self, tmp_path, name):
        from emupipeline.core.transaction import remove_stale_partials

        kept = self._old(tmp_path / name)
        assert remove_stale_partials(tmp_path, legacy_dests=[tmp_path / "game.chd"]) == 0
        assert kept.exists()

    def test_previous_version_leftover_of_a_dest_in_another_folder_is_kept(self, tmp_path):
        from emupipeline.core.transaction import remove_stale_partials

        kept = self._old(tmp_path / "game.partial.chd")
        dests = [tmp_path / "outra" / "game.chd"]
        assert remove_stale_partials(tmp_path, legacy_dests=dests) == 0
        assert kept.exists()

    def test_atomic_write_temp_uses_the_prefix(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX

        with atomic_write(tmp_path / "capa.png") as tmp:
            assert tmp.name.startswith(PARTIAL_PREFIX)
            assert tmp.name.endswith(".png")
            assert tmp.parent == tmp_path
            tmp.write_bytes(b"x")

    def test_partial_path_is_hidden_and_keeps_the_extension(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, partial_path

        p = partial_path(tmp_path / "ps1" / "game.chd")
        assert p == tmp_path / "ps1" / f"{PARTIAL_PREFIX}game.chd"
        assert PARTIAL_PREFIX == ".emupipeline-partial-"


class TestFileMode:
    """Gravar no lugar não muda as permissões: antes, todo arquivo saía 0600 (mkstemp)."""

    @staticmethod
    def _mode(path) -> int:
        import stat

        return stat.S_IMODE(path.stat().st_mode)

    @pytest.fixture
    def umask(self):
        import os

        old = os.umask(0o022)
        yield os.umask
        os.umask(old)

    @pytest.mark.parametrize("mode", [0o644, 0o640, 0o755])
    def test_replacing_keeps_the_old_mode(self, tmp_path, umask, mode):
        dest = tmp_path / "cover.png"
        dest.write_bytes(b"old")
        dest.chmod(mode)
        with atomic_write(dest) as tmp:
            tmp.write_bytes(b"new")
        assert self._mode(dest) == mode

    def test_mode_survives_discarding_the_old_file(self, tmp_path, umask):
        dest = tmp_path / "cover.png"
        dest.write_bytes(b"old")
        dest.chmod(0o640)
        kept = tmp_path / "kept.png"
        with atomic_write(dest, discard_existing=lambda old: old.replace(kept)) as tmp:
            tmp.write_bytes(b"new")
        assert dest.read_bytes() == b"new"
        assert self._mode(dest) == 0o640

    @pytest.mark.parametrize(("mask", "expected"), [(0o022, 0o644), (0o077, 0o600), (0, 0o666)])
    def test_a_new_file_follows_the_umask(self, tmp_path, umask, mask, expected):
        umask(mask)
        dest = tmp_path / "novo.png"
        with atomic_write(dest) as tmp:
            assert self._mode(tmp) == expected
            tmp.write_bytes(b"new")
        assert self._mode(dest) == expected


class TestLongNames:
    """Um nome válido de até 255 bytes também grava: o temporário cabe no limite."""

    @pytest.mark.parametrize(
        "name",
        [
            "A" * 236 + ".png",
            "A" * 251 + ".png",
            "é" * 125 + ".png",
            "Jogo " + "ç" * 120 + ".webp",
            "B" * 255,
            "x." + "y" * 253,
        ],
    )
    def test_atomic_write_with_a_long_name(self, tmp_path, name):
        import os

        dest = tmp_path / name
        assert len(os.fsencode(dest.name)) <= 255
        dest.write_bytes(b"velho")
        with atomic_write(dest) as tmp:
            assert len(os.fsencode(tmp.name)) <= 255
            tmp.name.encode("utf-8")  # cortado no limite de um caractere
            tmp.write_bytes(b"novo")
        assert dest.read_bytes() == b"novo"
        assert sorted(p.name for p in tmp_path.iterdir()) == [name]

    def test_long_name_keeps_the_extension(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, partial_path

        p = partial_path(tmp_path / ("A" * 240 + ".chd"), "-1a2b3c4d")
        assert p.name.startswith(PARTIAL_PREFIX + "A")
        assert p.name.endswith("A-1a2b3c4d.chd")
        assert len(p.name.encode()) == 255

    def test_short_name_is_not_cut(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, partial_path

        stem = "A" * (255 - len(PARTIAL_PREFIX) - len(".chd"))
        assert partial_path(tmp_path / f"{stem}.chd").name == f"{PARTIAL_PREFIX}{stem}.chd"

    def test_non_utf8_name_is_cut_in_bytes(self, tmp_path):
        import os

        from emupipeline.core.transaction import partial_path

        name = os.fsdecode(b"\xe9" * 240 + b".png")
        p = partial_path(tmp_path / name, "-1a2b3c4d")
        assert len(os.fsencode(p.name)) == 255
        assert p.name.endswith("-1a2b3c4d.png")

    def test_extension_limit_is_32_bytes(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, partial_path

        ok = "." + "e" * 31
        assert partial_path(tmp_path / f"a{ok}", "-t").name == f"{PARTIAL_PREFIX}a-t{ok}"
        long = "." + "e" * 32
        assert partial_path(tmp_path / f"a{long}", "-t").name == f"{PARTIAL_PREFIX}a{long}-t"


class TestPercentInPartialNames:
    """O magick expande `%d` no nome: o parcial de `50%d off.png` ia para `500 off`."""

    def test_partial_name_has_no_percent(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, partial_path

        p = partial_path(tmp_path / "50%d off.p%ng", "-t")
        assert p.name == f"{PARTIAL_PREFIX}50_d off-t.p_ng"
        assert p.parent == tmp_path

    def test_long_extension_with_percent(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, partial_path

        long = "." + "%" * 32
        assert partial_path(tmp_path / f"a{long}").name == f"{PARTIAL_PREFIX}a.{'_' * 32}"

    def test_atomic_write_temp_has_no_percent(self, tmp_path):
        from emupipeline.core.transaction import atomic_write

        dest = tmp_path / "50%d off.webp"
        with atomic_write(dest) as tmp:
            assert "%" not in tmp.name
            tmp.write_bytes(b"x")
        assert dest.read_bytes() == b"x"


class TestReplaceDirectoryKeepsTheUsersFiles:
    """D33: a pasta é nossa, mas o que o usuário pôs ou mudou nela não é."""

    def _made(self, tmp_path):
        from emupipeline.core.transaction import replace_directory

        dest = tmp_path / "comum"
        with replace_directory(dest) as staging:
            (staging / "sub").mkdir()
            (staging / "sub" / "a.rom").write_text("a")
        return dest

    def test_a_file_the_user_added_is_kept(self, tmp_path):
        from emupipeline.core.transaction import ForeignDirectoryError, replace_directory

        dest = self._made(tmp_path)
        (dest / "sub" / "meu.txt").write_text("meu")
        with pytest.raises(ForeignDirectoryError, match="meu.txt"), replace_directory(dest):
            pass
        assert (dest / "sub" / "meu.txt").read_text() == "meu"

    def test_a_copy_the_user_changed_is_kept(self, tmp_path):
        from emupipeline.core.transaction import ForeignDirectoryError, replace_directory

        dest = self._made(tmp_path)
        (dest / "sub" / "a.rom").write_text("editado")
        with pytest.raises(ForeignDirectoryError, match="a.rom"), replace_directory(dest):
            pass
        assert (dest / "sub" / "a.rom").read_text() == "editado"

    def test_what_we_made_is_replaced(self, tmp_path):
        from emupipeline.core.transaction import replace_directory

        dest = self._made(tmp_path)
        with replace_directory(dest) as staging:
            (staging / "b.rom").write_text("b")
        assert not (dest / "sub").exists()
        assert (dest / "b.rom").read_text() == "b"
