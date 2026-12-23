import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.routers import assistant, decisions, files


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB", tmp_path / "test.db")
    monkeypatch.setenv("ENABLE_TG_BOT", "false")
    with TestClient(app) as client:
        with db.connect() as c:
            c.execute("DELETE FROM projects")
            db.add_project(c, "test", "test", tmp_path, "test")
        yield client


def test_upload_retry(client, tmp_path, monkeypatch):
    def interrupt(src, dst):
        dst.write(src.read(2))
        raise OSError("interrupted")

    def upload(data):
        return client.post("/p/1/files", files={"file": ("test.txt", data)}).status_code

    with monkeypatch.context() as patch:
        patch.setattr(files.shutil, "copyfileobj", interrupt)
        assert upload(b"abcdef") == 400
    root = tmp_path / "downloads"
    assert not any(f.is_file() for f in root.rglob("*"))
    events = []
    monkeypatch.setattr(files, "emit", lambda event, *a, **kw: events.append(event))
    payloads = [b"abcdef", b"second"]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(upload, payloads))
    assert sorted(results) == [200, 409]
    assert events == ["file_received"]
    (saved,) = [f for f in root.rglob("*") if f.is_file()]
    assert (
        saved.name == "test.txt" and saved.read_bytes() == payloads[results.index(200)]
    )


@pytest.mark.parametrize("failure", ["commit", "before", "after"])
def test_decision_recovery(client, tmp_path, monkeypatch, failure):
    path = tmp_path / "docs/DECISIONS.md"
    path.parent.mkdir()
    path.write_bytes(b"external\r\n")
    url = "/p/1/decisions"
    data = {"text": "unique decision", "op_id": str(uuid4())}
    publish = decisions.publish

    @contextmanager
    def rollback():
        with db.connect() as c:
            yield c
            raise sqlite3.OperationalError("commit failed")

    def interrupt(*args):
        if failure == "after":
            publish(*args)
        raise OSError("disk error")

    with monkeypatch.context() as patch:
        if failure == "commit":
            patch.setattr(decisions, "connect", rollback)
            with pytest.raises(sqlite3.OperationalError):
                client.post(url, data=data)
        else:
            patch.setattr(decisions, "publish", interrupt)
            assert client.post(url, data=data).status_code == 400
    assert path.read_text().count(data["text"]) == int(failure == "after")
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM decisions").fetchone()[0] == int(
            failure != "commit"
        )
    if failure != "commit":
        assert data["text"] in client.get(url).text
    for _ in range(2):
        assert client.post(url, data=data).status_code == 200
    assert path.read_bytes().startswith(b"external\r\n")
    assert (
        path.read_text().count(data["text"])
        == path.read_text().count(data["op_id"])
        == 1
    )
    with db.connect() as c:
        (row,) = c.execute("SELECT text,op_id,exported FROM decisions")
        assert tuple(row) == (data["text"], data["op_id"], 1)


@pytest.mark.parametrize("provider", ["typo", ""])
def test_invalid_provider(client, monkeypatch, provider):
    monkeypatch.setenv("LLM_PROVIDER", provider)
    page = client.get("/")
    assert page.status_code == 200 and "LLM_PROVIDER" in page.text
    assert client.post("/p/1/assistant", data={"text": "hi"}).status_code == 400
    client.post("/p/1/chat", data={"text": "local"})
    assert "local" in client.post("/p/1/assistant", data={"action": "codex"}).text


def test_sqlite_wait_does_not_block_static(client, monkeypatch):
    started = threading.Event()

    @contextmanager
    def observed():
        with db.connect() as c:
            c.set_trace_callback(
                lambda sql: started.set() if sql == "BEGIN IMMEDIATE" else None
            )
            yield c

    monkeypatch.setattr(assistant, "connect", observed)
    client.post("/p/1/chat", data={"text": "local"})
    with ThreadPoolExecutor(2) as pool:
        with db.connect() as lock:
            lock.execute("BEGIN IMMEDIATE")
            pending = pool.submit(
                client.post, "/p/1/assistant", data={"action": "codex"}
            )
            assert started.wait(3)
            static = pool.submit(client.get, "/static/app.js")
            assert static.result(timeout=3).status_code == 200
            assert not pending.done()
        assert pending.result(timeout=3).status_code == 200
