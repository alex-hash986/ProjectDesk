import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app

MOVE = "/projects/1/files/move"
FILE = {"source": "_inbox", "name": "report.txt", "category": "docs"}


@pytest.fixture
def client(tmp_path):
    with TestClient(app) as web:
        with db.connect() as c:
            db.add_project(c, "Second", "second", tmp_path, "Test")
        yield web


def upload(client, **fields):
    return client.post(
        "/p/1/files", files={"file": ("report.txt", b"first")}, data=fields
    )


def test_upload_move_and_conflict(client):
    root = Path(db.project(1)["downloads_path"])
    inbox = root / "_inbox/report.txt"
    docs = root / "docs/report.txt"
    response = upload(client)
    assert MOVE in response.text and inbox.read_bytes() == b"first"
    assert client.post(MOVE, data=FILE).status_code == 200
    assert not inbox.exists() and docs.read_bytes() == b"first"
    assert upload(client, category="clients").status_code == 200
    other = root / "clients/report.txt"
    other.write_bytes(b"second")
    assert client.post(MOVE, data={**FILE, "source": "clients"}).status_code == 409
    assert other.read_bytes() == b"second" and docs.read_bytes() == b"first"
    assert "report.txt" not in client.get("/p/2/files").text


@pytest.mark.parametrize(
    "fields",
    [
        {"source": "../docs"},
        {"category": "../outside"},
        {"category": "custom"},
        {"name": "../report.txt"},
        {"name": r"..\report.txt"},
        {"name": "C:report.txt"},
        {"name": ".pd-upload-secret"},
    ],
)
def test_move_rejects_unsafe_paths(client, fields):
    assert upload(client).status_code == 200
    root = Path(db.project(1)["downloads_path"])
    assert client.post(MOVE, data={**FILE, **fields}).status_code == 400
    assert (root / "_inbox/report.txt").read_bytes() == b"first"
    assert not (root.parent / "outside").exists()


def test_month_folder_is_unchanged_until_move(client):
    root = Path(db.project(1)["downloads_path"])
    old = root / "2025-12/report.txt"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"legacy")
    assert "2025-12/report.txt" in client.get("/p/1/files").text
    assert old.exists()
    assert client.post(MOVE, data={**FILE, "source": "2025-12"}).status_code == 200
    assert not old.exists() and (root / "docs/report.txt").read_bytes() == b"legacy"


def test_links_are_scoped_to_message_and_project(client):
    url = "https://example.org/api(v2)?a=1&b=2"
    chat = client.post("/p/1/chat", data={"text": f"Справка ({url}), t.me/example."})
    assert chat.text.count('hx-post="/p/1/links"') == 2
    assert "https://t.me/example" in chat.text
    data = {"mid": 1, "url": url, "category": "tech"}
    assert client.post("/p/2/links", data=data).status_code == 404
    for invalid in [
        {"url": "javascript:alert(1)"},
        {"url": "https://other.org"},
        {"category": "unknown"},
    ]:
        assert client.post("/p/1/links", data={**data, **invalid}).status_code == 400
    saved = client.post("/p/1/links", data=data)
    assert "Тех/API" in saved.text and "Справка" in saved.text
    assert re.search(r"\d{4}-\d\d-\d\d", saved.text)
    assert (
        client.post("/p/1/links", data={**data, "category": "clients"}).status_code
        == 200
    )
    assert "Клиент" in client.get("/p/1/links").text
    export = client.get("/p/1/links.md")
    assert "links.md" in export.headers["content-disposition"]
    assert export.text.count(url) == 1 and "Справка" in export.text
    for suffix in ["", ".md"]:
        assert "example.org" not in client.get("/p/2/links" + suffix).text


def test_directory_redirect(client, tmp_path):
    assert upload(client).status_code == 200
    root = Path(db.project(1)["downloads_path"])
    outside = tmp_path / "other"
    outside.mkdir()
    redirect = root / "docs"
    try:
        redirect.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        # Windows без прав на символические ссылки допускает junction.
        import _winapi

        _winapi.CreateJunction(str(outside), str(redirect))
    assert client.post(MOVE, data=FILE).status_code == 400
    assert upload(client, category="docs").status_code == 400
    assert not list(outside.iterdir())
    assert (root / "_inbox/report.txt").read_bytes() == b"first"
