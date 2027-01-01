"""What the package installs by default (EVS-WO-003 D13: no extras that become a fallback)."""

from __future__ import annotations

import re
from importlib.metadata import requires


def _base_requirements() -> set[str]:
    """Names of the dependencies without a marker of an extra."""
    names = set()
    for req in requires("emupipeline") or []:
        if re.search(r"extra\s*==", req):
            continue
        names.add(re.split(r"[<>=!~ ;\[]", req, maxsplit=1)[0].lower())
    return names


class TestBaseDependencies:
    def test_pydantic_is_required(self) -> None:
        """There is only one validation of the config (pydantic); there is no basic check as a
        reserve."""
        assert "pydantic" in _base_requirements()

    def test_validation_extra_is_only_an_alias(self) -> None:
        """`pip install emupipeline[validation]` still operates, but it brings nothing more."""
        marker = re.compile(r"extra\s*==\s*['\"]validation['\"]")
        extra = [r for r in requires("emupipeline") or [] if marker.search(r)]
        assert extra == []
