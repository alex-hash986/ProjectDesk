from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.routers.assistant import prepare
from app.services.focus_sync import parse_focus


def test_focus_migration(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB", tmp_path / "legacy.sqlite")
    with db.connect() as c:
        c.execute(
            "CREATE TABLE projects(id INTEGER PRIMARY KEY, name TEXT, is_active INTEGER)"
        )
        c.execute("INSERT INTO projects VALUES (7, 'Старый проект', 1)")
    db.init()
    p = db.project(7)
    assert p["name"] == "Старый проект"
    assert p["work_status"] == "in_progress"
    assert p["current_task"] == p["next_step"] == p["due_date"] == ""
    assert p["focus_updated_at"] is None
    with db.connect() as c:
        c.execute("UPDATE projects SET current_task='Задача' WHERE id=7")
    db.init()
    assert db.project(7)["current_task"] == "Задача"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB", tmp_path / "focus.sqlite")
    monkeypatch.setenv("ENABLE_TG_BOT", "false")
    with TestClient(app) as client:
        with db.connect() as c:
            db.add_project(
                c, "Другой", "other", tmp_path, "Тест", status_file="other.md"
            )
        yield client


def test_project_focus(client):
    other = db.project(2)
    data = {
        "work_status": "waiting_client",
        "current_task": "Согласовать макет",
        "next_step": "Отправить письмо",
        "due_date": "2027-01-15",
    }
    path = "/projects/1/focus"
    response = client.post(path, data=data)
    assert response.status_code == 200
    assert "Сохранено" in response.text and "<main>" not in response.text
    p = db.project(1)
    assert p["focus_updated_at"] and data.items() <= p.items()
    assert db.project(2) == other
    assert data["current_task"] in client.get("/p/1").text
    assert data["current_task"] not in client.get("/p/2").text
    _, messages = prepare(p, "chat", "Что дальше?")
    assert messages[0]["role"] == "system"
    for value in ("Ждём клиента", data["current_task"], data["next_step"]):
        assert value in messages[0]["content"]
    for invalid in ({"work_status": "unknown"}, {"due_date": "2027-02-30"}):
        assert client.post(path, data=data | invalid).status_code == 400
        assert db.project(1) == p
    assert client.post(path, data={"work_status": "done"}).status_code == 200
    assert db.project(1)["due_date"] == ""


def test_status_preview(client):
    path = Path(db.project(1)["status_file"])
    response = client.get("/projects/1/status-preview")
    assert response.status_code == 200 and "не найден" in response.text
    assert not path.exists()
    other = Path(db.project(2)["status_file"])
    content = "<script>alert(1)</script>"
    other.write_text(content, encoding="utf-8")
    preview = client.get("/projects/2/status-preview").text
    assert "&lt;script&gt;" in preview and "<script>" not in preview
    assert other.read_text(encoding="utf-8") == content
    assert client.get("/projects/99/status-preview").status_code == 404


def test_refresh_focus(client):
    other = db.project(1)
    path = Path(db.project(2)["status_file"])
    content = """---
status: done
---
<!-- PROJECTDESK:FOCUS:START -->
Статус: Ждём клиента
Текущая задача: Согласовать макет
Следующий шаг: Позвонить клиенту в 15:00
Дедлайн: 2027-01-15
<!-- PROJECTDESK:FOCUS:END -->
## Текущая задача
Технический отчёт
Статус: Готово
"""
    path.write_text(content, encoding="utf-8-sig")
    original = path.read_bytes()
    url = "/projects/2/focus/refresh"
    assert f'hx-post="{url}"' in client.get("/p/2").text
    response = client.post(url)
    assert response.status_code == 200
    assert "Обновлено из STATUS.md" in response.text
    assert "Согласовать макет" in response.text
    assert "<main>" not in response.text and "Технический" not in response.text
    p = db.project(2)
    assert p["work_status"] == "waiting_client"
    assert p["current_task"] == "Согласовать макет"
    assert p["next_step"] == "Позвонить клиенту в 15:00"
    assert p["due_date"] == "2027-01-15"
    assert p["focus_updated_at"]
    assert "Новых данных не найдено" in client.post(url).text
    assert db.project(2) == p
    assert db.project(1) == other
    assert path.read_bytes() == original
    assert client.post("/projects/99/focus/refresh").status_code == 404


def test_refresh_preserves_existing_fields(client):
    url = "/projects/1/focus"
    client.post(
        url,
        data={
            "work_status": "paused",
            "current_task": "Согласовать макет",
            "next_step": "Позвонить",
            "due_date": "2027-01-15",
        },
    )
    before = db.project(1)
    path = Path(before["status_file"])
    assert "STATUS.md не найден" in client.post(url + "/refresh").text
    assert not path.exists() and db.project(1) == before
    for content in (
        "## Тесты\nВсе прошли",
        "## Текущая задача\nТехнический отчёт",
        "---\nnext_step: Переписать тесты\n---",
        "```markdown\n## Статус\nГотово\n```",
        "<!-- PROJECTDESK:FOCUS:START -->\n## Статус\nГотово",
        "<!-- PROJECTDESK:FOCUS:START -->\n<!-- PROJECTDESK:FOCUS:END -->\n## Статус\nГотово",
    ):
        path.write_text(content, encoding="utf-8")
        assert "Блок фокуса" in client.post(url + "/refresh").text
        assert db.project(1) == before
    path.write_text(
        "<!-- PROJECTDESK:FOCUS:START -->\nstatus: unknown\ncurrent_task: \ndeadline: 2027-02-30\n"
        "next_step: Написать письмо\n<!-- PROJECTDESK:FOCUS:END -->\nТехнические детали",
        encoding="utf-8",
    )
    assert "Обновлено" in client.post(url + "/refresh").text
    after = db.project(1)
    assert after == before | {
        "next_step": "Написать письмо",
        "focus_updated_at": after["focus_updated_at"],
    }


def test_focus_fallback():
    assert parse_focus("""---
status: In progress
current_task: |
  Согласовать макет
  Детали
due_date: 2027-01-15
---
## Следующий шаг

- Позвонить
- Детали
""") == {
        "work_status": "in_progress",
        "current_task": "Согласовать макет",
        "next_step": "Позвонить",
        "due_date": "2027-01-15",
    }
    assert parse_focus("## Статус\nDone\n## Текущая задача\n" + "я" * 300) == {
        "work_status": "done",
        "current_task": "я" * 250,
    }
    assert parse_focus("## Статус\nНа паузе\n## Дедлайн\n2027-01-15") == {
        "work_status": "paused",
        "due_date": "2027-01-15",
    }
