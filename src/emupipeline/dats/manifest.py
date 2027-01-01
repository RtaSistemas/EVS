"""
Where the DATs come from (EVS-WO-008, D25).

Only GitHub repositories, as for the tools (`tools/manifest.py`): the address comes from here, never
from the user. Each source tells how to find the file:

  repo-files     — files in a folder of a repository (`raw.githubusercontent.com`). The name of the
                   file comes from the user and is validated in `dats/store.py`.
  release-asset  — a file (zip with the XML) of the newest release; `asset` is the regex.

The addresses and patterns below are what is known about the sources; they were not checked against
the network from here. `emupipeline dats check` checks them from a computer with internet.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DatSource:
    """A source of DATs."""

    id: str
    label: str
    kind: str  # "repo-files" | "release-asset"
    location: str  # "owner/repo" on GitHub
    folder: str = ""  # repo-files: folder in the repository
    ref: str = "master"  # repo-files: branch
    asset: str = ""  # release-asset: regex of the file (optional group "version")
    default_names: tuple[str, ...] = ()  # what `dats fetch <source>` downloads without names
    note: str = ""


SOURCES: tuple[DatSource, ...] = (
    DatSource(
        id="fbneo",
        label="FinalBurn Neo",
        kind="repo-files",
        location="finalburnneo/FBNeo",
        folder="dats",
        default_names=("FinalBurn Neo (ClrMame Pro XML, Arcade only).dat",),
        note="DATs from FBNeo (arcade and consoles).",
    ),
    DatSource(
        id="libretro",
        label="libretro-database",
        kind="repo-files",
        location="libretro/libretro-database",
        folder="dat",
        note=(
            "One DAT for each system (copies of No-Intro and Redump); select by name: dats "
            "list libretro."
        ),
    ),
    DatSource(
        id="mame",
        label="MAME (listxml)",
        kind="release-asset",
        location="mamedev/mame",
        asset=r"^mame(?P<version>\d+)lx\.zip$",
        note="The MAME XML of the newest release (a zip with the listxml).",
    ),
)


def get_source(source_id: str) -> DatSource:
    """The source by its id. KeyError if it does not exist."""
    for source in SOURCES:
        if source.id == source_id:
            return source
    known = ", ".join(s.id for s in SOURCES)
    raise KeyError(f"unknown DAT source: {source_id} (known: {known})")
