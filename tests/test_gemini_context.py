from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app

URL = "/projects/1/gemini-context"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "invalid")
    with TestClient(app) as web:
        yield web


def test_context_without_files(client):
    page = client.get("/p/1").text
    assert f'data-url="{URL}"' in page
    assert "Скопировать контекст для Gemini" in page
    assert "🧑‍💻 Собрать ТЗ для Codex" in page
    chat = client.post("/p/1/chat", data={"text": "Заявка"}).text
    assert all(s in chat for s in ("🟠 В задачу Codex", "🧠 В Gemini", "📌 В решения"))
    client.post("/p/1/chat/1/selected")
    response = client.get(URL)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.headers["cache-control"] == "no-store"
    assert "(STATUS.md не найден)" in response.text
    assert "in: Заявка" in response.text
    assert not Path(db.project(1)["decisions_file"]).exists()
    assert "Заявка" in client.post("/p/1/assistant", data={"action": "codex"}).text
    assert "✅ Обработано" in client.get("/p/1/chat").text
    assert client.get(URL).text == response.text


def test_context_is_current_and_scoped(client, tmp_path):
    status = tmp_path / "custom.md"
    status.write_text("Первый этап", encoding="utf-8-sig")
    with db.connect() as c:
        c.execute("UPDATE projects SET status_file=? WHERE id=1", (str(status),))
        db.add_project(c, "Другой", "other", tmp_path, "Другой клиент")
        c.executemany(
            """INSERT INTO messages(project_id,selected,sender_direction,created,text)
               VALUES(?,?,?,?,?)""",
            [
                (1, 1, "out", "2026-01-01 12:00", "Ответ"),
                (1, 1, "in", "2026-01-01 10:00", "Запрос\nДетали"),
                (1, 0, "in", "2026-01-01 11:00", "Пропустить"),
                (2, 1, "in", "2026-01-01 11:00", "Чужое"),
            ],
        )
    assert "Первый этап" in client.get(URL).text
    status.write_text("Следующий этап", encoding="utf-8")
    decisions = Path(db.project(1)["decisions_file"])
    decisions.parent.mkdir()
    decisions.write_text("".join(f"## Пункт {i}\n" for i in range(10)), encoding="utf-8")
    client.post("/p/1/decisions", data={"text": "Одобрено"})
    original = decisions.read_bytes()
    text = client.get(URL).text
    assert text.startswith("# Контекст проекта: Демо\n")
    assert "## Актуальный статус (STATUS.md)\nСледующий этап" in text
    assert "Пункт 1" in text and "Одобрено" in text
    assert all(s not in text for s in ("Пункт 0", "op_id", "Пропустить", "Чужое"))
    assert text.endswith(
        "## Выбранные сообщения клиента\n"
        "- [2026-01-01 10:00] in: Запрос\n  Детали\n"
        "- [2026-01-01 12:00] out: Ответ\n"
    )
    assert decisions.read_bytes() == original
    assert status.read_text(encoding="utf-8") == "Следующий этап"
    other = client.get("/projects/2/gemini-context").text
    assert "Чужое" in other
    assert all(s not in other for s in ("Запрос", "Одобрено", "Следующий этап"))
    assert client.get("/projects/99/gemini-context").status_code == 404
