"""O que o pacote instala por padrão (EVS-WO-003 D13: sem extras que viram fallback)."""

from __future__ import annotations

import re
from importlib.metadata import requires


def _base_requirements() -> set[str]:
    """Nomes das dependências sem marcador de extra."""
    names = set()
    for req in requires("emupipeline") or []:
        if re.search(r"extra\s*==", req):
            continue
        names.add(re.split(r"[<>=!~ ;\[]", req, maxsplit=1)[0].lower())
    return names


class TestBaseDependencies:
    def test_pydantic_is_required(self) -> None:
        """A validação do config é uma só (pydantic); não há verificação básica de reserva."""
        assert "pydantic" in _base_requirements()

    def test_validation_extra_is_only_an_alias(self) -> None:
        """`pip install emupipeline[validation]` continua funcionando, mas não traz nada a mais."""
        marker = re.compile(r"extra\s*==\s*['\"]validation['\"]")
        extra = [r for r in requires("emupipeline") or [] if marker.search(r)]
        assert extra == []
