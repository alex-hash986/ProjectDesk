import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app

URL = "/projects/1/chat/export-recent"


@pytest.fixture
def client():
    with TestClient(app) as web:
        yield web


def test_recent_order_and_limit(client):
    with db.connect() as c:
        c.executemany(
            """INSERT INTO messages(project_id, created, sender_direction, text)
               VALUES(1, ?, ?, ?)""",
            [
                ("2026-05-01 10:11:00", "in", "Смета\n[Файл: смета.pdf]"),
                ("2026-05-01 10:10:00", "in", "Вне выборки"),
                ("2026-05-01 10:11:00", "out", "Получил"),
                ("2026-05-01 10:12:00", "in", "Спасибо"),
            ],
        )
    response = client.get(URL, params={"limit": 3})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-message-count"] == "3"
    assert response.text == (
        "[2026-05-01 10:11:00] Клиент: Смета\n[Файл: смета.pdf]\n"
        "[2026-05-01 10:11:00] Я: Получил\n"
        "[2026-05-01 10:12:00] Клиент: Спасибо"
    )


def test_recent_isolated_by_project(client, tmp_path):
    with db.connect() as c:
        db.add_project(c, "Другой", "other", tmp_path, "Клиент")
        c.executemany(
            "INSERT INTO messages(project_id, text) VALUES(?, ?)",
            [(1, "Первый"), (2, "Второй")],
        )
    for pid, expected in [(1, "Первый"), (2, "Второй")]:
        response = client.get(f"/projects/{pid}/chat/export-recent")
        assert response.headers["x-message-count"] == "1"
        assert response.text.endswith("Клиент: " + expected)


def test_recent_empty(client):
    response = client.get(URL)
    assert response.status_code == 200
    assert response.headers["x-message-count"] == "0"
    assert response.text == ""


def test_recent_default_and_bounds(client):
    with db.connect() as c:
        c.executemany(
            "INSERT INTO messages(project_id, text) VALUES(1, ?)",
            [(str(i),) for i in range(12)],
        )
    assert client.get(URL).headers["x-message-count"] == "10"
    for limit in (0, 51):
        assert client.get(URL, params={"limit": limit}).status_code == 422
