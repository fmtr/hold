from hold.entrypoint import main
from hold.settings import Settings


def test_main_launches_settings_instance(monkeypatch):
    monkeypatch.setattr(Settings, "__init__", lambda self: None)
    instance = Settings.instance
    monkeypatch.setattr(Settings, "launch", lambda self: 7)

    assert instance is Settings.instance
    assert not callable(instance)
    assert main() == 7
