"""
Interface contract for all the steps of the pipeline.

It uses a Protocol (structural types), not a nominal ABC: external steps can satisfy the interface
and do not have to inherit from BaseProcessor.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class After:
    """This step is better after a different one (the opposite sequence causes a warning, not a
    refusal)."""

    step: str  # id of the step that must come first
    why: str  # what occurs in the incorrect sequence


@dataclass(frozen=True)
class StepMeta:
    """Declared metadata of a step, without an instance of the class."""

    id: str  # unique name, also in the terminal (--step): "dat_split"
    label: str  # label in the menu: "Divide the DAT by driver"
    group: str  # group in the menu: "ROMs & DATs"
    description: str  # shown in --help
    requires_dat: bool = False  # if True, DatMaster is given with run(dat=...)
    pipeline_order: int = 999  # position in the full pipeline; 999 = excluded
    # True if the step writes, moves, or deletes files of the user. It needs tests in the 3 modes,
    # and a guard of the mode before the I/O (tests/conventions/test_rules.py).
    destructive: bool = False
    # Fields of the config with the input folder or file ("paths.images"): without it the step has
    # nothing to do, and the panel tells this before the run.
    needs: tuple[str, ...] = ()
    # Place in the recommended sequence, also for the manual ones (None: the same as
    # pipeline_order).
    position: int | None = None
    after: tuple[After, ...] = ()

    @property
    def place(self) -> int:
        """Place in the recommended sequence."""
        return self.pipeline_order if self.position is None else self.position


@runtime_checkable
class StepProtocol(Protocol):
    """Minimum contract that each step must satisfy."""

    meta: StepMeta  # attribute of the CLASS (not of the instance)

    def run(self, **kwargs: Any) -> None: ...
    def get_stats(self) -> dict[str, int]: ...
