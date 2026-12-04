"""
Testes para as opções de interface do emupipeline.cli (--web e o aviso de --tui).
"""

from __future__ import annotations

import sys
from unittest.mock import patch

import pytest

from emupipeline import cli


def _main(*argv: str) -> None:
    with patch.object(sys, "argv", ["emupipeline", *argv]):
        cli.main()


class TestWebOption:
    def test_web_calls_launcher_with_defaults(self, config_factory):
        config_factory()
        with patch.object(cli, "_launch_web") as launch:
            _main("--web")
        launch.assert_called_once_with("127.0.0.1", 8765, open_browser=True)

    def test_web_accepts_host_port_and_no_browser(self, config_factory):
        config_factory()
        with patch.object(cli, "_launch_web") as launch:
            _main("--web", "--host", "0.0.0.0", "--port", "9000", "--no-browser")  # noqa: S104 — valor de teste; nada é aberto
        launch.assert_called_once_with("0.0.0.0", 9000, open_browser=False)  # noqa: S104 — valor de teste; nada é aberto

    def test_launcher_explains_missing_extra(self, capsys):
        with (
            patch.dict(sys.modules, {"emupipeline.web.server": None}),
            pytest.raises(SystemExit) as exc,
        ):
            cli._launch_web("127.0.0.1", 8765)
        assert exc.value.code == 1
        assert "emupipeline[web]" in capsys.readouterr().out

    def test_launcher_calls_serve(self):
        pytest.importorskip("fastapi")
        with patch("emupipeline.web.server.serve") as serve:
            cli._launch_web("127.0.0.1", 8765, open_browser=False)
        # O cli.py imprime o endereço (sem print fora de cli.py — WO-001 T7).
        serve.assert_called_once_with(
            host="127.0.0.1", port=8765, open_browser=False, announce=print
        )


class TestRemovedTui:
    def test_tui_points_to_web(self, config_factory, capsys):
        config_factory()
        with pytest.raises(SystemExit) as exc:
            _main("--tui")
        assert exc.value.code == 2
        assert "--web" in capsys.readouterr().out


class TestReverifyFlag:
    def test_reverify_reaches_pipeline(self, config_factory, monkeypatch) -> None:
        import sys
        from unittest.mock import patch

        import pytest

        from emupipeline import cli

        config_factory()
        seen: list[bool] = []

        def fake_run(self, **kw) -> None:
            from emupipeline.core.context import reverify_requested

            seen.append(reverify_requested())

        from emupipeline.core.registry import get_by_menu_number

        cls = get_by_menu_number(10)
        monkeypatch.setattr(sys, "argv", ["emupipeline", "--step", "10", "--reverify"])
        with patch.object(cls, "run", fake_run), pytest.raises(SystemExit):
            cli.main()
        assert seen == [True]
