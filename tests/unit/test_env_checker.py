"""
Testes para EnvironmentChecker.

Cobertura alvo: 85%
Foco em:
  - detecção de ferramenta presente vs ausente
  - comparação de versão (ge, lt)
  - relatório legível
  - fail_fast aborta com SystemExit
  - ferramentas opcionais não bloqueiam fail_fast
  - verificação de binários por path
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from emupipeline.core.env_checker import DepStatus, EnvironmentChecker


@pytest.fixture
def checker(config_factory):
    config_factory()
    from emupipeline.core.config import get_config

    cfg = get_config()

    return EnvironmentChecker(cfg)


# ---------------------------------------------------------------------------
# Comparação de versão
# ---------------------------------------------------------------------------


class TestVersionComparison:
    def test_equal_versions_pass(self, checker):
        assert checker._version_ge("4.0", "4.0") is True

    def test_higher_version_passes(self, checker):
        assert checker._version_ge("5.1", "4.0") is True

    def test_lower_version_fails(self, checker):
        assert checker._version_ge("3.9", "4.0") is False

    def test_patch_version_matters(self, checker):
        assert checker._version_ge("4.0.1", "4.0.2") is False
        assert checker._version_ge("4.0.3", "4.0.2") is True

    def test_malformed_version_passes(self, checker):
        """Versão que não pode ser parseada assume OK (não bloqueia)."""
        assert checker._version_ge("unknown", "4.0") is True


# ---------------------------------------------------------------------------
# Detecção de ferramentas
# ---------------------------------------------------------------------------


class TestToolDetection:
    """A detecção usa o localizador de ferramentas (config → gerenciada → /opt → PATH)."""

    def _fake_locate(self, found: set[str]):
        from pathlib import Path

        from emupipeline.tools.locate import Located

        def fake(binary, tool):
            if binary.name in found:
                return Located(binary.name, Path(f"/usr/bin/{binary.name}"), "path")
            return Located(binary.name, None, None)

        return fake

    def test_found_tool_marks_found(self, checker):
        with (
            patch("emupipeline.tools.locate.locate", self._fake_locate({"ffmpeg", "ffprobe"})),
            patch("emupipeline.tools.locate.read_version", return_value="6.1"),
        ):
            results = {r.name: r for r in checker.check_all(["optimize_videos"])}
        assert set(results) == {"ffmpeg"}
        ff = results["ffmpeg"]
        assert ff.found and ff.version == "6.1" and ff.required and ff.origin == "path"

    def test_missing_tool_marks_not_found(self, checker):
        with patch("emupipeline.tools.locate.locate", self._fake_locate(set())):
            results = {r.name: r for r in checker.check_all(["optimize_videos"])}
        assert results["ffmpeg"].found is False
        assert "emupipeline tools install ffmpeg" in results["ffmpeg"].hint
        assert checker.has_critical_failures() is True

    def test_old_version_marks_version_not_ok(self, checker):
        with (
            patch("emupipeline.tools.locate.locate", self._fake_locate({"ffmpeg", "ffprobe"})),
            patch("emupipeline.tools.locate.read_version", return_value="3.4"),
        ):
            ff = checker.check_all(["optimize_videos"])[0]
        assert ff.version_ok is False

    def test_check_all_without_filter_lists_every_tool(self, checker):
        from emupipeline.tools.manifest import TOOLS

        with patch("emupipeline.tools.locate.locate", self._fake_locate(set())):
            results = checker.check_all()
        assert [r.name for r in results] == [t.id for t in TOOLS]
        required = {r.name for r in results if r.required}
        assert "ffmpeg" in required
        assert "igir" not in required  # roms.enable_igir = false no config de teste
        assert "waifu2x" not in required  # upscale é step manual

    def test_igir_required_when_enabled(self, config_factory):
        config_factory({"roms": {"enable_igir": True}})
        from emupipeline.core.config import get_config

        cfg = get_config()

        checker = EnvironmentChecker(cfg.schema)
        with patch("emupipeline.tools.locate.locate", self._fake_locate(set())):
            results = {r.name: r for r in checker.check_all()}
        assert results["igir"].required is True


# ---------------------------------------------------------------------------
# has_critical_failures
# ---------------------------------------------------------------------------


class TestCriticalFailures:
    def test_required_missing_is_critical(self, checker):
        checker._results = [DepStatus(name="ffmpeg", required=True, found=False, hint="install")]
        assert checker.has_critical_failures() is True

    def test_optional_missing_is_not_critical(self, checker):
        checker._results = [DepStatus(name="waifu2x", required=False, found=False, hint="optional")]
        assert checker.has_critical_failures() is False

    def test_required_found_but_old_version_is_critical(self, checker):
        checker._results = [
            DepStatus(
                name="ffmpeg",
                required=True,
                found=True,
                version="3.4",
                min_version="4.0",
                version_ok=False,
                hint="",
            )
        ]
        assert checker.has_critical_failures() is True

    def test_all_ok_is_not_critical(self, checker):
        checker._results = [
            DepStatus(name="ffmpeg", required=True, found=True, version_ok=True),
            DepStatus(name="ffprobe", required=True, found=True, version_ok=True),
        ]
        assert checker.has_critical_failures() is False


# ---------------------------------------------------------------------------
# Report legível
# ---------------------------------------------------------------------------


class TestReport:
    def test_report_contains_tool_names(self, checker):
        checker._results = [
            DepStatus(name="ffmpeg", required=True, found=True, version="6.1"),
            DepStatus(name="igir", required=False, found=False, hint="npm install -g igir"),
        ]
        report = checker.report()
        assert "ffmpeg" in report
        assert "igir" in report

    def test_report_marks_missing_with_icon(self, checker):
        checker._results = [DepStatus(name="ffmpeg", required=True, found=False, hint="install it")]
        report = checker.report()
        assert "❌" in report
        assert "NÃO ENCONTRADO" in report

    def test_report_marks_found_with_check(self, checker):
        checker._results = [DepStatus(name="ffmpeg", required=True, found=True, version="6.1")]
        report = checker.report()
        assert "✅" in report


# ---------------------------------------------------------------------------
# fail_fast
# ---------------------------------------------------------------------------


class TestFailFast:
    def test_fail_fast_raises_on_critical(self, checker):
        with patch.object(checker, "check_all"):
            checker._results = [
                DepStatus(name="ffmpeg", required=True, found=False, hint="install")
            ]
            with pytest.raises(SystemExit):
                checker.fail_fast()

    def test_fail_fast_passes_when_all_ok(self, checker):
        with patch.object(checker, "check_all"):
            checker._results = [
                DepStatus(name="ffmpeg", required=True, found=True, version_ok=True)
            ]
            # Não deve levantar exceção
            checker.fail_fast()
