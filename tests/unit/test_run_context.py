"""core/run_context.py: o contexto de uma execução (EVS-WO-001 T13, EVS-WO-003 T15)."""

from __future__ import annotations

from typing import Any

import pytest

from emupipeline.core.run_context import RunContext


class TestFromConfig:
    @pytest.mark.parametrize("mode", ["trash", "permanent"])
    def test_delete_mode_reaches_the_trash(self, config_factory: Any, mode: str) -> None:
        app = config_factory({"safety": {"delete_mode": mode}})
        ctx = RunContext.from_current_config("r1", app=app)
        assert ctx.trash.delete_mode == mode
        assert ctx.trash.run_id == ctx.run_id == "r1"


class TestSection:
    def test_names_from_the_yaml(self, config_factory: Any) -> None:
        ctx = RunContext.from_current_config("r1", app=config_factory())
        assert ctx.section("paths") is ctx.config.paths
        assert ctx.section("global") is ctx.config.global_
        assert ctx.section("nao_existe") is None


class TestCancel:
    """O pedido de cancelamento da execução chega aos steps pelo contexto."""

    def test_the_given_event_is_the_one_steps_see(self, config_factory: Any) -> None:
        import threading

        event = threading.Event()
        ctx = RunContext.from_current_config("r1", app=config_factory(), cancel=event)
        assert ctx.cancel is event

    def test_without_an_event_each_run_has_its_own_unset_one(self, config_factory: Any) -> None:
        app = config_factory()
        a = RunContext.from_current_config("r1", app=app)
        b = RunContext.from_current_config("r2", app=app)
        assert not a.cancel.is_set() and not b.cancel.is_set()
        a.cancel.set()
        assert not b.cancel.is_set()
