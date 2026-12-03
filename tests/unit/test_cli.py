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
            _main("--web", "--host", "0.0.0.0", "--port", "9000", "--no-browser")
        launch.assert_called_once_with("0.0.0.0", 9000, open_browser=False)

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
        serve.assert_called_once_with(host="127.0.0.1", port=8765, open_browser=False)


class TestRemovedTui:
    def test_tui_points_to_web(self, config_factory, capsys):
        config_factory()
        with pytest.raises(SystemExit) as exc:
            _main("--tui")
        assert exc.value.code == 2
        assert "--web" in capsys.readouterr().out
