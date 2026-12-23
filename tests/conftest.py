import pytest

from app import db


@pytest.fixture(autouse=True)
def isolate_project_seed(tmp_path, monkeypatch):
    # Never resolve real project paths from the local seed during startup.
    monkeypatch.setattr(db, "BASE", tmp_path)
    monkeypatch.setattr(db, "DB", tmp_path / "isolated.sqlite")
    monkeypatch.setenv("ENABLE_TELETHON", "false")
    monkeypatch.setenv("TG_SESSION_PATH", str(tmp_path / "test.session"))
    monkeypatch.setenv("TG_SYNC_LIMIT", "20")
    monkeypatch.setenv("TG_MAX_FILE_MB", "50")
    monkeypatch.setenv("ENABLE_TG_BOT", "false")
