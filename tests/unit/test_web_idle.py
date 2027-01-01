"""web/idle.py: a process of the panel that gives no output for too long is stopped."""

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

    def send_signal(self, sig: int) -> None:
        self.terminated.set()
        self.returncode = -2

    def kill(self) -> None:
        self.returncode = -9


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
            "Stopped: 30 min with no output. The process was stopped."
        )


class _GentleProc:
    """Process that ends when it gets SIGINT (Python runs its `finally`), or does not."""

    def __init__(self, obeys_sigint: bool = True, refuse: type[Exception] | None = None) -> None:
        self.signals: list[str] = []
        self.returncode: int | None = None
        self.obeys = obeys_sigint
        self.refuse = refuse

    def poll(self) -> int | None:
        return self.returncode

    def send_signal(self, sig: int) -> None:
        import signal

        if self.refuse is not None:
            raise self.refuse("no permission (a process of root)")
        self.signals.append(signal.Signals(sig).name)
        if self.obeys:
            self.returncode = -2

    def terminate(self) -> None:
        if self.refuse is not None:
            raise self.refuse("No permission")
        self.signals.append("SIGTERM")
        self.returncode = -15

    def kill(self) -> None:
        self.signals.append("SIGKILL")
        self.returncode = -9


class TestStopGently:
    """Stop = SIGINT first (the cleanup runs), SIGTERM only if it does not end."""

    def test_sigint_first(self) -> None:
        from emupipeline.web.idle import stop_gently

        proc = _GentleProc()
        assert stop_gently(proc, grace_s=1) is True
        time.sleep(0.05)
        assert proc.signals == ["SIGINT"]

    def test_escalates_when_it_does_not_leave(self) -> None:
        from emupipeline.web.idle import stop_gently

        proc = _GentleProc(obeys_sigint=False)
        assert stop_gently(proc, grace_s=0.05) is True
        for _ in range(100):
            if proc.returncode is not None:
                break
            time.sleep(0.01)
        assert proc.signals == ["SIGINT", "SIGTERM"]

    def test_a_root_process_cannot_be_stopped(self) -> None:
        """Installation in /opt after the password: it runs as root; the panel cannot stop it."""
        from emupipeline.web.idle import stop_gently

        assert stop_gently(_GentleProc(refuse=PermissionError), grace_s=1) is False
        assert stop_gently(_GentleProc(refuse=ProcessLookupError), grace_s=1) is False

    def test_the_guard_survives_a_root_process(self) -> None:
        proc = _GentleProc(refuse=PermissionError)
        with IdleGuard(proc, limit_s=0.02) as guard:
            time.sleep(0.1)
        assert guard.expired is False  # it does not tell "stopped" if it could not stop it
