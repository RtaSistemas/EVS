"""Presets of image processing (EVS-WO-003 T9, D8): closed and validated operations."""

from __future__ import annotations

import re
from typing import Any

import pytest

from emupipeline.core import presets

FORBIDDEN = {"-fx", "-script", "-read", "-write", "-process", "-define", "-set", "-draw"}
CODER = re.compile(r"^[A-Za-z0-9]{2,}:")


class TestParse:
    def test_names_and_dicts(self) -> None:
        chain = presets.parse(["auto_level", {"unsharp": {"sigma": 0.8, "amount": 0.7}}, "strip"])
        assert chain.args() == ["-auto-level", "-unsharp", "0x0.8+0.7+0.02", "-strip"]

    def test_defaults_fill_missing_params(self) -> None:
        assert presets.parse([{"resize": {"width": 640, "height": 480}}]).args() == [
            "-resize",
            "640x480>",
        ]

    @pytest.mark.parametrize(
        ("spec", "message"),
        [
            (["does_not_exist"], "unknown operation"),
            ([{"unsharp": {"sigma": 999}}], "sigma"),
            ([{"unsharp": {"blur": 1}}], "blur"),
            ([{"extent": {"width": 10, "height": 10, "background": "url(x)"}}], "background"),
            ([{"resize": {"width": 10, "height": 10, "fit": "inside;rm"}}], "fit"),
            ([{"unsharp": {"sigma": "1; rm"}}], "sigma"),
            ([], "empty"),
        ],
    )
    def test_invalid_specs(self, spec: Any, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            presets.parse(spec)


def _boundary_values(param: presets.Param) -> list[Any]:
    if param.choices:
        return list(param.choices)
    if param.kind is bool:
        return [False, True]
    if param.kind is int:
        return [param.minimum, param.maximum]
    return [param.minimum, (param.minimum + param.maximum) / 2, param.maximum]


class TestNoUserStringReachesMagick:
    """Property: no permitted combination makes a dangerous argument (D8)."""

    @pytest.mark.parametrize("name", sorted(presets.OPERATIONS))
    def test_every_operation_at_every_boundary(self, name: str) -> None:
        op = presets.OPERATIONS[name]
        combos: list[dict[str, Any]] = [{}]
        for param in op.params:
            combos = [{**c, param.name: v} for c in combos for v in _boundary_values(param)]
        for values in combos:
            for arg in presets.parse([{name: values} if values else name]).args():
                assert not arg.startswith("@"), (name, values, arg)
                assert not CODER.match(arg), (name, values, arg)
                assert arg not in FORBIDDEN, (name, values, arg)
                assert "\n" not in arg and "\x00" not in arg

    def test_builtins_are_valid(self) -> None:
        for name, spec in presets.BUILTIN.items():
            assert presets.parse(spec).args(), name


class TestConfig:
    def test_user_preset_is_validated_at_load(self, config_factory: Any) -> None:
        with pytest.raises(SystemExit, match="sigma"):
            config_factory({"imaging": {"presets": {"meu": [{"unsharp": {"sigma": -1}}]}}})

    def test_user_preset_and_builtins(self, config_factory: Any) -> None:
        config_factory({"imaging": {"presets": {"meu": ["strip"]}}})
        assert presets.resolve("meu").args() == ["-strip"]
        assert presets.resolve("sharpen_light").args()
        with pytest.raises(ValueError, match="does not exist"):
            presets.resolve("ghost")


class TestRunConfig:
    def test_a_save_during_a_run_does_not_change_its_presets(self, config_factory: Any) -> None:
        """A save of the Settings in the middle of a run changed its presets."""
        from emupipeline.core.run_context import RunContext, activate

        config_factory({"imaging": {"presets": {"meu": ["strip"]}}})
        with activate(RunContext.from_current_config()):
            config_factory({"imaging": {"presets": {"meu": ["srgb"]}}})  # saved in the panel
            assert presets.resolve("meu").args() == ["-strip"]
        assert presets.resolve("meu").args() == ["-colorspace", "sRGB"]  # next runs


class TestNewNames:
    def test_the_record_of_done_files_keeps_the_old_name(self) -> None:
        """A new name must not make a step process the same pictures a second time (D41)."""
        assert presets.done_name("normalize_cover") == "normalizar_capa"
        assert presets.done_name("pixel_art") == "pixel_art"


class TestMoreInvalid:
    def test_bool_param_rejects_numbers(self) -> None:
        with pytest.raises(ValueError, match="true or false"):
            presets.parse([{"contrast_stretch": {"per_channel": 1}}])

    def test_int_param_rejects_fraction(self) -> None:
        with pytest.raises(ValueError, match="integer"):
            presets.parse([{"nearest_scale": {"factor": 2.5}}])

    @pytest.mark.parametrize("item", [42, {"a": {}, "b": {}}, ["strip"]])
    def test_item_shape(self, item: Any) -> None:
        with pytest.raises(ValueError, match="this preset item is not valid"):
            presets.parse([item])


def test_transparent_clears_only_what_touches_the_border() -> None:
    chain = presets.parse([{"transparent": {"color": "black", "fuzz": 7}}, "strip"])
    assert chain.args() == [
        "-alpha", "set", "-compose", "Copy", "-bordercolor", "black", "-border", "1",
        "-fuzz", "7%", "-fill", "none", "-floodfill", "+0+0", "black",
        "-shave", "1x1", "-compose", "Over", "-strip",
    ]  # fmt: skip
    assert chain.args(without="transparent") == ["-strip"]
    everywhere = presets.parse([{"transparent": {"inside": True}}])
    assert everywhere.args() == ["-fuzz", "5%", "-transparent", "white"]


def test_apply_failure_raises(fake_magick: Any, programs: Any, tmp_path: Any) -> None:
    from emupipeline.core import imaging

    programs.on("magick", lambda cmd: (1, "", "the preset failed"))
    with pytest.raises(imaging.ImagingError, match="the preset failed"):
        imaging.apply(tmp_path / "a.png", tmp_path / "b", presets.parse(["strip"]), fmt="png")


class TestRestorationOperations:
    """T12: operations measured against pictures with intentional damage."""

    def test_contrast_stretch_per_channel(self) -> None:
        """For each channel: removes the dominant color that the joint adjustment does not remove."""
        spec = {"contrast_stretch": {"black": 0.5, "white": 0.5, "per_channel": True}}
        args = presets.parse([spec]).args()
        assert args == ["-channel", "RGB", "-contrast-stretch", "0.5%x0.5%", "+channel"]
        assert presets.parse(["contrast_stretch"]).args() == ["-contrast-stretch", "0.5%x0.5%"]

    def test_median(self) -> None:
        assert presets.parse([{"median": {"size": 3}}]).args() == ["-statistic", "median", "3x3"]

    @pytest.mark.parametrize("size", [1, 2, 4, 11])
    def test_median_size_is_odd_and_small(self, size: int) -> None:
        with pytest.raises(ValueError, match="size"):
            presets.parse([{"median": {"size": size}}])


class TestExactMessages:
    """The text of the refusal is what the user reads in the config (mutants of T15 survived)."""

    @pytest.mark.parametrize(
        ("spec", "message"),
        [
            ([], "empty preset: give one operation or more"),
            (
                [{"resize": {"fit": "x"}}],
                "resize.fit: use one of inside, cover, exact (the value was 'x')",
            ),
            ([{"unsharp": {"sigma": 99}}], "unsharp.sigma: from 0.1 to 10 (the value was 99)"),
            ([{"unsharp": {"b": 1, "a": 2}}], "unsharp: unknown parameter a, b"),
            (
                ["ghost"],
                "unknown operation: 'ghost'. Known operations: "
                + ", ".join(sorted(presets.OPERATIONS)),
            ),
        ],
    )
    def test_parse(self, spec: Any, message: str) -> None:
        with pytest.raises(ValueError) as info:
            presets.parse(spec)
        assert str(info.value) == message

    def test_resolve_lists_what_exists(self, config_factory: Any) -> None:
        config_factory({"imaging": {"presets": {"meu": ["strip"]}}})
        with pytest.raises(ValueError) as info:
            presets.resolve("ghost")
        known = ", ".join(sorted({*presets.BUILTIN, "meu"}))
        assert str(info.value) == f"the preset 'ghost' does not exist. Available: {known}"
