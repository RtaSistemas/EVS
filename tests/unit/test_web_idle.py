"""web/idle.py: processo do painel parado e calado por tempo demais é encerrado."""

from __future__ import annotations

import threading
import time

from emupipeline.web.idle import IdleGuard


class _Proc:
    def __init__(self) -> None:
        self.terminated = threading.Event()
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated.set()


class TestIdleGuard:
    def test_a_silent_process_is_terminated(self) -> None:
        proc = _Proc()
        with IdleGuard(proc, limit_s=0.05, check_s=0.01) as guard:
            assert proc.terminated.wait(2)
        assert guard.expired is True

    def test_output_keeps_it_alive(self) -> None:
        proc = _Proc()
        with IdleGuard(proc, limit_s=0.2, check_s=0.01) as guard:
            for _ in range(10):
                time.sleep(0.05)
                guard.touch()
        assert guard.expired is False and not proc.terminated.is_set()

    def test_a_finished_process_is_left_alone(self) -> None:
        proc = _Proc()
        proc.returncode = 0
        with IdleGuard(proc, limit_s=0.02, check_s=0.01) as guard:
            time.sleep(0.1)
        assert guard.expired is False and not proc.terminated.is_set()

    def test_the_watcher_stops_with_the_block(self) -> None:
        proc = _Proc()
        before = threading.active_count()
        with IdleGuard(proc, limit_s=60, check_s=0.01):
            assert threading.active_count() == before + 1
        time.sleep(0.05)
        assert threading.active_count() == before
        assert not proc.terminated.is_set()

    def test_message_says_how_long(self) -> None:
        assert IdleGuard(_Proc(), limit_s=1800).message() == (
            "Parado: 30 min sem nenhuma saída (travado?). O processo foi encerrado."
        )
