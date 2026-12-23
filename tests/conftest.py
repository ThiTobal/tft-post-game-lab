import pytest


@pytest.fixture(autouse=True)
def notion_ids(monkeypatch):
    """Made-up data source IDs; the real ones are repository secrets."""
    monkeypatch.setenv("NOTION_GAME_LOG_ID", "game-log-ds")
    monkeypatch.setenv("NOTION_COMPS_ID", "comps-ds")
