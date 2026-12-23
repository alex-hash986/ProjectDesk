import pytest

from app import db


@pytest.fixture(autouse=True)
def isolate_project_seed(tmp_path, monkeypatch):
    # Never resolve real project paths from the local seed during startup.
    monkeypatch.setattr(db, "BASE", tmp_path)
