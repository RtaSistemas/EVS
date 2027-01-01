"""
De onde vêm os DATs (EVS-WO-008, D25).

Só repositórios do GitHub, como as ferramentas (`tools/manifest.py`): o endereço
vem daqui, nunca do usuário. Cada fonte diz como achar o arquivo:

  repo-files     — arquivos numa pasta de um repositório (`raw.githubusercontent.com`).
                   O nome do arquivo é do usuário e é validado em `dats/store.py`.
  release-asset  — um arquivo (zip com o XML) da release mais nova; `asset` é a regex.

Os endereços e padrões abaixo são o que se sabe das fontes, não foram conferidos
contra a rede daqui: `emupipeline dats check` confere de uma máquina com internet.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DatSource:
    """Uma fonte de DATs."""

    id: str
    label: str
    kind: str  # "repo-files" | "release-asset"
    location: str  # "dono/repo" no GitHub
    folder: str = ""  # repo-files: pasta dentro do repositório
    ref: str = "master"  # repo-files: ramo
    asset: str = ""  # release-asset: regex do arquivo (grupo "version" opcional)
    default_names: tuple[str, ...] = ()  # o que `dats fetch <fonte>` baixa sem nomes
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
    """A fonte pelo id. KeyError se não existe."""
    for source in SOURCES:
        if source.id == source_id:
            return source
    known = ", ".join(s.id for s in SOURCES)
    raise KeyError(f"unknown DAT source: {source_id} (known: {known})")
