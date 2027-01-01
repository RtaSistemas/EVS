"""
Contrato de interface para todos os steps do pipeline.

Usa Protocol (tipagem estrutural) ao invés de ABC nominal —
steps externos podem satisfazer a interface sem herdar de BaseProcessor.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class After:
    """Este step rende mais depois de outro (a ordem ao contrário gera aviso, não recusa)."""

    step: str  # id do step que deve vir antes
    why: str  # o que acontece na ordem errada


@dataclass(frozen=True)
class StepMeta:
    """Metadados declarativos de um step — sem instanciação da classe."""

    id: str  # identificador único: "dat_split"
    menu_number: int  # número no menu interativo: 1
    label: str  # rótulo no menu: "Split DAT por driver"
    group: str  # grupo no menu: "ROMs & DATs"
    description: str  # exibido em --help
    requires_dat: bool = False  # se True, DatMaster é passado via run(dat=...)
    pipeline_order: int = 999  # ordem no pipeline completo; 999 = excluído
    # True se o step escreve, move ou apaga arquivos do usuário. Exige testes nos
    # 3 modos e guarda de modo antes de I/O (tests/conventions/test_rules.py).
    destructive: bool = False
    # Campos do config com a pasta ou o arquivo de entrada ("paths.images"): sem ele o
    # step não tem o que fazer, e o painel avisa antes de rodar.
    needs: tuple[str, ...] = ()
    # Lugar na sequência recomendada, também dos manuais (None: o mesmo de pipeline_order).
    position: int | None = None
    after: tuple[After, ...] = ()

    @property
    def place(self) -> int:
        """Lugar na sequência recomendada."""
        return self.pipeline_order if self.position is None else self.position


@runtime_checkable
class StepProtocol(Protocol):
    """Contrato mínimo que todo step deve satisfazer."""

    meta: StepMeta  # atributo de CLASSE (não instância)

    def run(self, **kwargs: Any) -> None: ...
    def get_stats(self) -> dict[str, int]: ...
