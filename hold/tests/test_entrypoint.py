from runpy import run_path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from hold import settings
from hold.entrypoint import main
from hold.paths import paths


@pytest.fixture
def settings_launch(monkeypatch: pytest.MonkeyPatch) -> Mock:
    launch = Mock(return_value=7)
    monkeypatch.setattr(settings, 'Settings', SimpleNamespace(instance=SimpleNamespace(launch=launch)))
    return launch


def test_main_launches_settings_instance(settings_launch: Mock) -> None:
    assert main() == 7
    settings_launch.assert_called_once_with()


def test_script_launches_settings_instance(settings_launch: Mock) -> None:
    run_path(str(paths.entrypoint), run_name='__main__')
    settings_launch.assert_called_once_with()
