"""Testes de core/state.py: migração do banco de estado entre processos."""

from __future__ import annotations

import multiprocessing as mp
import sqlite3
from pathlib import Path  # noqa: TC003 — usado em tempo de execução (filho do Pool)

import pytest

from emupipeline.core import state


def _open(base: Path) -> str:
    """Num processo filho: abre (e migra) o banco de estado."""
    try:
        with state.connect(base) as conn:
            conn.execute("SELECT count(*) FROM produced").fetchone()
        return "ok"
    except Exception as exc:  # noqa: BLE001 — o pai mostra qualquer erro do filho
        return f"{type(exc).__name__}: {exc}"


class TestMigrationRace:
    """Dois processos abrindo um banco novo ao mesmo tempo: os dois funcionam."""

    def test_another_process_migrates_between_read_and_create(self, tmp_path, monkeypatch):
        """Outro processo migra logo depois desta conexão ler user_version."""
        real_connect = sqlite3.connect
        path = state.state_path(tmp_path)
        path.parent.mkdir(parents=True)
        raced: list[str] = []
        seen: list[str] = []

        def other_process() -> None:
            with real_connect(path, timeout=0.1) as other:
                state._migrate(other, path)

        def connect(*args: object, **kwargs: object) -> sqlite3.Connection:
            conn = real_connect(*args, **kwargs)  # type: ignore[arg-type]  # — repassa

            def trace(sql: str) -> None:
                # O aviso chega antes de cada comando: o seguinte ao que leu a versão.
                if seen and not raced:
                    raced.append(sql)
                    try:
                        other_process()
                    except sqlite3.OperationalError:
                        raced.append("bloqueado")  # esta conexão já tem a trava de escrita
                if "user_version" in sql and "=" not in sql:
                    seen.append(sql)

            conn.set_trace_callback(trace)
            return conn

        monkeypatch.setattr(state.sqlite3, "connect", connect)
        with state.connect(tmp_path) as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == state.SCHEMA_VERSION
        assert raced

    def test_tables_without_version_are_kept(self, tmp_path):
        """Tabela criada, user_version não gravado (queda no meio): abre e completa."""
        path = state.state_path(tmp_path)
        path.parent.mkdir(parents=True)
        with closing_db(path) as conn:
            conn.execute(state._MIGRATIONS[1])
            conn.execute("INSERT INTO trash_dirs VALUES ('r1', '/x', 'agora')")
        with state.connect(tmp_path) as conn:
            assert conn.execute("SELECT run_id FROM trash_dirs").fetchall() == [("r1",)]
            assert conn.execute("PRAGMA user_version").fetchone()[0] == state.SCHEMA_VERSION

    def test_new_database_from_many_processes(self, tmp_path):
        ctx = mp.get_context("fork")
        for i in range(8):
            base = tmp_path / f"b{i}"
            with ctx.Pool(6) as pool:
                results = pool.map(_open, [base] * 6)
            assert results == ["ok"] * 6

    def test_migration_failure_leaves_the_old_version(self, tmp_path, monkeypatch):
        """Erro no meio: nada da migração fica (tudo numa transação)."""
        monkeypatch.setitem(state._MIGRATIONS, 3, "CREATE TABLE produced (x")
        with pytest.raises(sqlite3.OperationalError), state.connect(tmp_path):
            pass
        with closing_db(state.state_path(tmp_path)) as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
            names = conn.execute("SELECT name FROM sqlite_master").fetchall()
            assert names == []

    def test_newer_database_is_refused(self, tmp_path):
        path = state.state_path(tmp_path)
        path.parent.mkdir(parents=True)
        with closing_db(path) as conn:
            conn.execute(f"PRAGMA user_version = {state.SCHEMA_VERSION + 1}")
        with pytest.raises(state.StateError, match="versão mais nova"), state.connect(tmp_path):
            pass

    def test_current_database_is_not_migrated_again(self, tmp_path):
        with state.connect(tmp_path) as conn:
            conn.execute("INSERT INTO produced VALUES ('s', 'h', 'k')")
        with state.connect(tmp_path) as conn:
            assert conn.execute("SELECT step FROM produced").fetchall() == [("s",)]


class _FlakyWal:
    """Conexão falsa: as primeiras `fails` trocas de modo respondem com `error`."""

    def __init__(self, fails: int, error: str = "database is locked") -> None:
        self.fails = fails
        self.error = error
        self.calls = 0

    def execute(self, sql: str) -> _FlakyWal:
        assert sql == "PRAGMA journal_mode=WAL"
        self.calls += 1
        if self.calls <= self.fails:
            raise sqlite3.OperationalError(self.error)
        return self

    def fetchall(self) -> list[tuple[str]]:
        return [("wal",)]


class TestWal:
    """A troca para WAL num banco novo pode responder "locked" sem esperar."""

    def test_locked_is_tried_again(self, monkeypatch):
        monkeypatch.setattr(state.time, "sleep", lambda _s: None)
        conn = _FlakyWal(fails=3)
        state._use_wal(conn)  # type: ignore[arg-type]  # — conexão falsa
        assert conn.calls == 4

    def test_other_errors_are_raised_at_once(self):
        conn = _FlakyWal(fails=1, error="disk I/O error")
        with pytest.raises(sqlite3.OperationalError, match="disk I/O"):
            state._use_wal(conn)  # type: ignore[arg-type]  # — conexão falsa
        assert conn.calls == 1

    def test_gives_up_after_the_wait(self, monkeypatch):
        clock = iter([0.0, 10.0, 31.0])
        monkeypatch.setattr(state.time, "monotonic", lambda: next(clock))
        monkeypatch.setattr(state.time, "sleep", lambda _s: None)
        conn = _FlakyWal(fails=99)
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            state._use_wal(conn, wait_s=30.0)  # type: ignore[arg-type]  # — conexão falsa
        assert conn.calls == 2

    def test_the_database_ends_in_wal(self, tmp_path):
        with state.connect(tmp_path) as conn:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def closing_db(path: Path):  # noqa: ANN201 — context manager simples dos testes
    """Conexão com commit ao sair e fechada depois."""
    from contextlib import closing, contextmanager

    @contextmanager
    def _cm():  # noqa: ANN202 — idem
        with closing(sqlite3.connect(path)) as conn:
            yield conn
            conn.commit()

    return _cm()


def test_a_database_from_before_the_last_table_still_answers(tmp_path: Path) -> None:
    """Atualizar o programa não pode fazer o upscale ampliar de novo o que já ampliou."""
    from emupipeline.core import done

    image = tmp_path / "a.png"
    image.write_bytes(b"a")
    done.mark_done(tmp_path, "upscale", image, "k")
    with state.connect(tmp_path) as conn:
        conn.execute("DROP TABLE archives_ok")
        conn.execute("PRAGMA user_version = 3")
    assert done.is_done(tmp_path, "upscale", image, "k")
