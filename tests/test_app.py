import io
import zipfile

from fastapi.testclient import TestClient

from app import db
from app.adapters.llm.ollama import Ollama
from app.main import app


def test_routes(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB", tmp_path / "test.sqlite")
    monkeypatch.setenv("ENABLE_TG_BOT", "false")
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    seen = []

    async def fake(self, messages):
        seen.append(str(messages))
        return "ответ"

    monkeypatch.setattr(Ollama, "chat", fake)
    with TestClient(app) as client:
        with db.connect() as c:
            c.execute("DELETE FROM projects")
            for slug in ["one", "two"]:
                root = tmp_path / slug
                root.mkdir()
                (root / "STATUS.md").write_text("state-" + slug, encoding="utf8")
                db.add_project(c, slug, slug, root, slug)
        assert client.get("/").status_code == 200
        assert client.get("/p/99").status_code == 404
        a, b = "/p/1", "/p/2"
        for prefix in [a, b]:
            for suffix in [
                "",
                "/chat",
                "/files",
                "/decisions",
                "/blockers",
                "/assistant",
            ]:
                assert client.get(prefix + suffix).status_code == 200

        def post(path, **data):
            r = client.post(a + path, data=data)
            assert r.status_code == 200, r.text
            return r.text

        post("/chat", text="Привет")
        assert "Привет" in client.get(a + "/chat?q=ПРИВ").text
        post("/chat/1/selected")
        post("/chat/1/fresh")
        post("/chat", text="новинка")
        assert client.post(b + "/chat/1/fresh").status_code == 404
        assert client.post(b + "/decisions", data={"mid": 1}).status_code == 404
        post("/decisions", mid=1)
        assert "Привет" in post("/decisions", text="решение")
        assert "решение" in client.get(a + "/decisions").text
        with db.connect() as c:
            assert c.execute("SELECT count(*) FROM decisions").fetchone()[0] == 2
        prompt = post("/assistant", action="codex")
        assert "новинка" in prompt and "Привет" not in prompt
        assert (
            client.post(a + "/assistant", data={"action": "codex"}).status_code == 400
        )
        post("/assistant", action="draft")
        post("/assistant", text="вопрос")
        assert all(
            x in seen[-1] for x in ["Привет", "решение", "state-one", "черновик"]
        )
        assert "новинка" not in seen[-1]
        client.post(b + "/assistant", data={"text": "другое"})
        assert (
            "state-two" in seen[-1]
            and "Привет" not in seen[-1]
            and "вопрос" not in seen[-1]
        )
        post("/blockers", text="уточнение")
        assert client.post(b + "/blockers/1/close").status_code == 404
        assert "уточнение" not in post("/blockers/1/close")

        def upload(name, data):
            return client.post(a + "/files", files={"file": (name, data)})

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("a.txt", "hello")
        assert (
            upload("bad.zip", buf.getvalue().replace(b"hello", b"world")).status_code
            == 400
        )
        assert upload("../bad.txt", b"x").status_code == 400
        assert "good.zip" in upload("good.zip", buf.getvalue()).text
        assert upload("good.zip", buf.getvalue()).status_code == 409
        assert "good.zip" not in client.get(b + "/files").text
        assert "решение" not in client.get(b + "/decisions").text
        assert "Привет" not in client.get(b + "/chat").text
