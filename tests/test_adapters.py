import asyncio
import json

import httpx

from app.adapters.llm.base import provider


def test_openai_compat(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai_compat")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:9999/v1/")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    messages = [{"role": "user", "content": "test"}]

    def handler(request):
        assert request.headers["Authorization"] == "Bearer test"
        assert str(request.url) == "http://localhost:9999/v1/chat/completions"
        assert json.loads(request.content)["messages"] == messages
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client)
    assert asyncio.run(provider().chat(messages)) == "OK"


def test_gemini(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import db
    from app.main import app

    monkeypatch.setattr(db, "DB", tmp_path / "test.db")
    monkeypatch.setenv("ENABLE_TG_BOT", "false")
    monkeypatch.setenv("LLM_PROVIDER", "openai_compat")
    url = "https://generativelanguage.googleapis.com/v1beta/openai/"
    monkeypatch.setenv("OPENAI_BASE_URL", url)
    monkeypatch.setenv("OPENAI_MODEL", "gemini-test")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    requests = []

    async def post(self, endpoint, *, headers, json):
        requests.append(json)
        assert endpoint == url + "chat/completions"
        assert headers["Authorization"] == "Bearer fake"
        return httpx.Response(
            200 if len(requests) == 1 else 429,
            request=httpx.Request("POST", endpoint),
            json={"choices": [{"message": {"content": "accepted"}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with TestClient(app) as client:
        with db.connect() as c:
            db.add_project(c, "Example", "example", tmp_path, "Example")
            pid = c.execute("SELECT id FROM projects WHERE slug='example'").fetchone()[
                0
            ]
        path = f"/p/{pid}"
        page = client.get(path)
        assert (
            page.status_code == 200
            and "gemini-test" in page.text
            and "OPENAI_API_KEY" in page.text
        )
        r = client.post(path + "/assistant", data={"text": "hello"})
        assert r.status_code == 400 and ".env" in r.text and not requests
        (tmp_path / "STATUS.md").write_text("status-test")
        client.post(path + "/decisions", data={"text": "decision-test"})
        client.post(path + "/chat", data={"text": "chosen"})
        client.post(path + "/chat/1/selected")
        client.post(path + "/chat", data={"text": "excluded"})
        monkeypatch.setenv("OPENAI_API_KEY", "fake")
        assert (
            "accepted" in client.post(path + "/assistant", data={"text": "hello"}).text
        )
        assert requests[0]["model"] == "gemini-test"
        system, user = requests[0]["messages"]
        assert system["role"] == "system" and user == {
            "role": "user",
            "content": "hello",
        }
        assert all(
            v in system["content"] for v in ("status-test", "decision-test", "chosen")
        )
        assert "excluded" not in system["content"]
        assert (
            "квоту" in client.post(path + "/assistant", data={"action": "draft"}).text
        )
