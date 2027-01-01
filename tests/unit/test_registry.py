"""
Tests for emupipeline.core.registry.

Coverage: register() with/without meta and with a repeated ID, autodiscover() (idempotent, import
failure), get_step() KeyError, find_step(), get_all_steps(), get_pipeline_steps().
"""

from __future__ import annotations

import importlib
import pkgutil
from unittest.mock import MagicMock, patch

import pytest

import emupipeline.core.registry as registry_module
from emupipeline.core.step_interface import StepMeta


@pytest.fixture(autouse=True)
def _every_step_already_imported() -> None:
    """
    The tests replace the register with a temporary one. If one of them was the first to import the
    steps, they would be only in the temporary one, and missing for the tests of the other files.
    """
    registry_module.autodiscover()


# ---------------------------------------------------------------------------
# register() decorator
# ---------------------------------------------------------------------------


class TestRegister:
    def test_no_meta_raises_type_error(self):
        """A class without the attribute `meta` must raise TypeError."""

        class NoMeta:
            pass

        with pytest.raises(TypeError, match="has no `meta` attribute"):
            registry_module.register(NoMeta)

    def test_duplicate_id_different_class_raises_value_error(self, monkeypatch):
        """Two steps with the same ID and different classes must give a ValueError."""

        class StepA:
            meta = StepMeta(id="__dup_test__", label="A", group="G", description="A")

        class StepB:
            meta = StepMeta(id="__dup_test__", label="B", group="G", description="B")

        monkeypatch.setitem(registry_module._REGISTRY, "__dup_test__", StepA)

        with pytest.raises(ValueError, match="Duplicate"):
            registry_module.register(StepB)

    def test_duplicate_same_class_is_idempotent(self, monkeypatch):
        """To register the same class two times must not raise an exception."""

        class StepSame:
            meta = StepMeta(id="__same_test__", label="S", group="G", description="S")

        monkeypatch.setitem(registry_module._REGISTRY, "__same_test__", StepSame)
        result = registry_module.register(StepSame)
        assert result is StepSame

    def test_register_returns_class_unchanged(self, monkeypatch):
        """@register must return the class itself (without a change)."""

        class StepNew:
            meta = StepMeta(id="__new_test__", label="N", group="G", description="N")

        monkeypatch.setitem(registry_module._REGISTRY, "__new_test__", StepNew)
        returned = registry_module.register(StepNew)
        assert returned is StepNew


# ---------------------------------------------------------------------------
# autodiscover()
# ---------------------------------------------------------------------------


class TestAutodiscover:
    def test_idempotent_when_registry_populated(self, monkeypatch):
        """autodiscover() returns immediately when _REGISTRY has items."""
        monkeypatch.setitem(registry_module._REGISTRY, "__dummy_step__", object)
        monkeypatch.setattr(registry_module, "_discovered", True)
        with patch.object(pkgutil, "iter_modules") as mock_iter:
            registry_module.autodiscover()
        mock_iter.assert_not_called()

    def test_partial_registry_still_discovers_all_steps(self, monkeypatch):
        """A step that was imported directly must not prevent the discovery of the others."""
        from emupipeline.steps.step_convert import WebPConverter

        monkeypatch.setattr(registry_module, "_REGISTRY", {"convert_webp": WebPConverter})
        monkeypatch.setattr(registry_module, "_discovered", False)
        with patch.object(importlib, "import_module") as mock_import:
            registry_module.autodiscover()
        assert mock_import.call_count > 1
        assert registry_module._discovered is True

    def test_failing_import_logs_warning_not_raises(self, monkeypatch, caplog):
        """An import failure of a step must give a WARNING, not an exception."""
        import logging

        monkeypatch.setattr(registry_module, "_REGISTRY", {})

        fake_info = MagicMock()
        fake_info.name = "step_broken"

        with (
            patch.object(pkgutil, "iter_modules", return_value=[fake_info]),
            patch.object(importlib, "import_module", side_effect=ImportError("broken")),
            caplog.at_level(logging.WARNING, logger="Registry"),
        ):
            registry_module.autodiscover()

        assert "step_broken" in caplog.text

    def test_entry_points_failure_is_silenced(self, monkeypatch):
        """A failure of entry_points must be caught (no exception)."""
        monkeypatch.setattr(registry_module, "_REGISTRY", {})

        with (
            patch.object(pkgutil, "iter_modules", return_value=[]),
            patch("importlib.metadata.entry_points", side_effect=RuntimeError("no ep")),
        ):
            registry_module.autodiscover()

    def test_plugin_load_failure_logs_warning_not_raises(self, monkeypatch, caplog):
        """A failure of a plugin in ep.load() gives a WARNING, not an exception (lines 73-76)."""
        import logging

        monkeypatch.setattr(registry_module, "_REGISTRY", {})

        fake_ep = MagicMock()
        fake_ep.name = "broken_plugin"
        fake_ep.load.side_effect = RuntimeError("plugin broken")

        with (
            patch.object(pkgutil, "iter_modules", return_value=[]),
            patch("importlib.metadata.entry_points", return_value=[fake_ep]),
            caplog.at_level(logging.WARNING, logger="Registry"),
        ):
            registry_module.autodiscover()

        assert "broken_plugin" in caplog.text


# ---------------------------------------------------------------------------
# get_step()
# ---------------------------------------------------------------------------


class TestGetStep:
    def test_known_step_returns_class(self):
        cls = registry_module.get_step("dat_split")
        assert cls is not None
        assert cls.__name__ == "DatSplitter"

    def test_another_known_step(self):
        cls = registry_module.get_step("convert_webp")
        assert cls.__name__ == "WebPConverter"

    def test_unknown_step_raises_key_error(self):
        with pytest.raises(KeyError):
            registry_module.get_step("__nonexistent_step_id_xyz__")

    def test_key_error_message_lists_available(self):
        with pytest.raises(KeyError, match="Available"):
            registry_module.get_step("__nonexistent_xyz__")

    def test_calls_autodiscover_when_registry_empty(self, monkeypatch):
        """get_step() calls autodiscover() when _REGISTRY is empty (line 83)."""
        monkeypatch.setattr(registry_module, "_REGISTRY", {})

        with (
            patch.object(registry_module, "autodiscover") as mock_auto,
            pytest.raises(KeyError),
        ):
            registry_module.get_step("__any__")

        mock_auto.assert_called_once()


# ---------------------------------------------------------------------------
# find_step() and steps_by_group()
# ---------------------------------------------------------------------------


class TestFindStep:
    def test_a_name_gives_the_step(self):
        assert registry_module.find_step(" convert_webp ").__name__ == "WebPConverter"

    def test_an_old_number_says_the_name(self):
        with pytest.raises(ValueError, match="is now compress_roms"):
            registry_module.find_step("12")

    @pytest.mark.parametrize("name", ["10", "nothing", ""])
    def test_what_does_not_exist_points_to_the_list(self, name):
        with pytest.raises(ValueError, match="--list-steps"):
            registry_module.find_step(name)

    def test_every_old_number_points_to_a_step_that_exists(self):
        assert set(registry_module._OLD_NUMBERS.values()) <= set(registry_module.get_all_steps())


def test_groups_and_steps_come_in_the_recommended_order():
    groups = registry_module.steps_by_group()
    for steps in groups.values():
        places = [c.meta.place for c in steps]
        assert places == sorted(places)
    first = [steps[0].meta.place for steps in groups.values()]
    assert first == sorted(first)
    assert sum(map(len, groups.values())) == len(registry_module.get_all_steps())


# ---------------------------------------------------------------------------
# get_all_steps()
# ---------------------------------------------------------------------------


class TestGetAllSteps:
    def test_returns_nonempty_dict(self):
        steps = registry_module.get_all_steps()
        assert isinstance(steps, dict)
        assert len(steps) > 0

    def test_returns_copy_not_reference(self):
        """A change of the result must not change the internal register."""
        steps = registry_module.get_all_steps()
        steps["__injected__"] = None
        assert "__injected__" not in registry_module._REGISTRY

    def test_calls_autodiscover_when_registry_empty(self, monkeypatch):
        """get_all_steps() calls autodiscover() when _REGISTRY is empty (line 103)."""
        monkeypatch.setattr(registry_module, "_REGISTRY", {})

        with patch.object(registry_module, "autodiscover") as mock_auto:
            result = registry_module.get_all_steps()

        mock_auto.assert_called_once()
        assert result == {}

    def test_known_steps_present(self):
        steps = registry_module.get_all_steps()
        assert "dat_split" in steps
        assert "convert_webp" in steps


# ---------------------------------------------------------------------------
# get_pipeline_steps()
# ---------------------------------------------------------------------------


class TestGetPipelineSteps:
    def test_returns_list(self):
        steps = registry_module.get_pipeline_steps()
        assert isinstance(steps, list)
        assert len(steps) > 0

    def test_sorted_by_pipeline_order(self):
        steps = registry_module.get_pipeline_steps()
        orders = [cls.meta.pipeline_order for cls in steps]
        assert orders == sorted(orders)

    def test_excludes_steps_with_order_999_or_higher(self):
        steps = registry_module.get_pipeline_steps()
        assert all(cls.meta.pipeline_order < 999 for cls in steps)
