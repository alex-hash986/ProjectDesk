import asyncio
import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from app import db
from app.adapters.channels import telethon_client as tg
from app.main import app
from app.tg_login import bind

CHAT = "/projects/1/chat"


def message(mid, text, out=False):
    return SimpleNamespace(id=mid, raw_text=text, out=out, date=datetime.now(UTC))


def rows():
    with db.connect() as c:
        return [
            tuple(r)
            for r in c.execute(
                "SELECT project_id,external_message_id,sender_direction,fresh FROM messages ORDER BY id"
            )
        ]


@pytest.fixture
def connected(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_TELETHON", "true")
    monkeypatch.setenv("TG_SYNC_LIMIT", "2")
    (tmp_path / "test.session").touch()
    client = Mock()
    client.connect = AsyncMock()
    client.is_user_authorized = AsyncMock(return_value=True)
    client.disconnect = AsyncMock()
    client.run_until_disconnected = asyncio.Event().wait
    monkeypatch.setattr(tg, "create_client", AsyncMock(return_value=client))
    with TestClient(app) as web:
        bind("demo", 101)
        with db.connect() as c:
            db.add_project(c, "Two", "two", tmp_path, "Test")
            c.execute("UPDATE projects SET tg_chat_id='@Second' WHERE id=2")
        assert app.state.telegram.client is client
        yield web, client
    client.disconnect.assert_awaited()


def test_sync_and_poll(connected, monkeypatch):
    web, client = connected
    notify = Mock()
    monkeypatch.setattr(tg, "emit", notify)

    async def history(chat_id, limit):
        assert chat_id == 101
        yield message(4, None)
        yield message(3, "ответ", True)
        yield message(2, "запрос")
        yield message(1, "старое")

    client.iter_messages = history
    page = web.get("/p/1").text
    assert "every 5s" in page and "Отправить в TG" in page
    url = CHAT + "/sync-telegram"
    assert "Загружено 2" in web.post(url).text
    assert "Новых сообщений нет" in web.post(url).text
    assert rows() == [(1, "2", "in", 1), (1, "3", "out", 0)]
    notify.assert_called_once_with("message_received", 1, message_id=1)
    assert "ответ" not in web.get("/projects/2/chat/messages").text
    params = {"q": "ЗАП"}
    fragment = web.get(CHAT + "/messages", params=params).text
    assert (
        "запрос" in fragment and "ответ" not in fragment and "textarea" not in fragment
    )
    params["revision"] = re.search('name="revision" value="(.*?)"', fragment)[1]
    assert web.get(CHAT + "/messages", params=params).status_code == 204
    assert "Загружено 1 новое сообщение" in web.post(url, data={"limit": 3}).text
    assert web.get(CHAT + "/messages", params=params).status_code == 200


def test_listener_isolation_and_duplicates(connected, monkeypatch):
    web, client = connected
    notify = Mock()
    monkeypatch.setattr(tg, "emit", notify)
    handler, event_filter = client.add_event_handler.call_args.args
    assert event_filter.incoming

    def deliver(chat_id, username=None, out=False):
        event = SimpleNamespace(
            message=message(7, f"from-{chat_id}", out),
            chat_id=chat_id,
            get_chat=AsyncMock(return_value=SimpleNamespace(username=username)),
        )
        web.portal.call(handler, event)

    deliver(999)
    deliver(101, out=True)
    deliver(101)
    deliver(101)
    deliver(202, "second")
    assert rows() == [(1, "7", "in", 1), (2, "7", "in", 1)]
    assert notify.call_count == 2
    history = web.get(CHAT + "/messages").text
    assert "from-101" in history and "from-202" not in history


def test_send(connected):
    web, client = connected
    client.send_message = AsyncMock(return_value=message(8, "**текст**", True))
    data = {"text": "**текст**", "recipient": "101"}
    url = CHAT + "/send-telegram"
    assert web.post(url, data=dict(data, recipient="202")).status_code == 409
    client.send_message.assert_not_awaited()
    assert "Отправлено в Telegram" in web.post(url, data=data).text
    client.send_message.assert_awaited_once_with(
        101, "**текст**", parse_mode=None, link_preview=False
    )
    assert rows() == [(1, "8", "out", 0)]
    client.send_message.side_effect = ConnectionError()
    assert web.post(url, data=data).status_code == 502
    assert len(rows()) == 1


@pytest.mark.parametrize(
    "enabled,expected",
    [("false", "Telethon выключен"), ("true", "Нет сессии Telegram")],
)
def test_unavailable(monkeypatch, enabled, expected):
    monkeypatch.setenv("ENABLE_TELETHON", enabled)
    factory = AsyncMock()
    monkeypatch.setattr(tg, "create_client", factory)
    with TestClient(app) as web:
        assert "Не задан tg_chat_id" in web.post(CHAT + "/sync-telegram").text
        bind("demo", 101)
        assert expected in web.post(CHAT + "/sync-telegram").text
        assert (
            web.post(
                CHAT + "/send-telegram", data={"recipient": "101", "text": "test"}
            ).status_code
            == 409
        )
        assert "local" in web.post("/p/1/chat", data={"text": "local"}).text
    factory.assert_not_called()


def test_start_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_TELETHON", "true")
    (tmp_path / "test.session").touch()
    monkeypatch.setattr(tg, "create_client", AsyncMock(side_effect=ConnectionError()))
    with TestClient(app) as web:
        bind("demo", 101)
        assert "Нет связи с Telegram" in web.get(CHAT + "/messages").text
        assert web.get("/p/1").status_code == 200


def test_legacy_messages():
    with db.connect() as c:
        c.execute(
            "CREATE TABLE messages(id INTEGER PRIMARY KEY,project_id INTEGER,text TEXT, fresh INTEGER,selected INTEGER)"
        )
        c.execute("INSERT INTO messages VALUES(1,1,'legacy',1,0)")
    db.init()
    db.init()
    assert rows() == [(1, None, "in", 1)]


def attachment(mid=10, text="Смета", name="estimate.pdf", data=b"1234"):
    msg = message(mid, text)
    msg.document = SimpleNamespace(size=len(data)) if name else None
    msg.photo = None if name else SimpleNamespace()
    msg.file = SimpleNamespace(name=name, size=len(data))
    msg.data = data
    return msg


async def download(msg, file, progress_callback):
    file.write(msg.data[:2])
    await progress_callback(file.tell(), len(msg.data))
    file.write(msg.data[2:])
    await progress_callback(file.tell(), len(msg.data))
    return file


def deliver_file(web, client, msg):
    handler = client.add_event_handler.call_args.args[0]
    web.portal.call(handler, SimpleNamespace(message=msg, chat_id=101))


def downloaded():
    root = Path(db.project(1)["downloads_path"])
    return sorted(p for p in root.rglob("*") if p.is_file())


def texts():
    with db.connect() as c:
        return [r[0] for r in c.execute("SELECT text FROM messages ORDER BY id")]


def test_document_and_collision(connected, monkeypatch):
    web, client = connected
    notify = Mock()
    monkeypatch.setattr(tg, "emit", notify)
    client.download_media = AsyncMock(side_effect=download)
    deliver_file(web, client, attachment())
    (saved,) = downloaded()
    assert saved.parent == Path(db.project(1)["downloads_path"]) / "_inbox"
    assert saved.name == "estimate.pdf" and saved.read_bytes() == b"1234"
    notify.assert_any_call("file_received", 1, path=saved)
    assert "estimate.pdf" in web.get("/p/1/files").text
    assert "estimate.pdf" not in web.get("/p/2/files").text
    deliver_file(web, client, attachment(11, None, data=b"second"))
    assert texts() == ["Смета\n[Файл: estimate.pdf]", "[Файл: estimate (1).pdf]"]
    assert saved.read_bytes() == b"1234"
    assert saved.with_name("estimate (1).pdf").read_bytes() == b"second"


def test_photo_sync_and_listener_race(connected):
    web, client = connected
    msg = attachment(text=None, name=None)

    async def history(chat_id, limit):
        yield msg

    client.iter_messages = history
    client.download_media = AsyncMock(side_effect=download)
    handler = client.add_event_handler.call_args.args[0]

    async def concurrent_delivery():
        await asyncio.gather(
            handler(SimpleNamespace(message=msg, chat_id=101)),
            app.state.telegram.fetch_recent_messages("101"),
        )

    web.portal.call(concurrent_delivery)
    for _ in range(2):
        assert "Новых сообщений нет" in web.post(CHAT + "/sync-telegram").text
    client.download_media.assert_awaited_once()
    assert texts() == ["[Файл: photo_10.jpg]"]
    (photo,) = downloaded()
    assert photo.name == "photo_10.jpg" and photo.read_bytes() == msg.data


def test_history_document_without_caption(connected):
    web, client = connected

    async def history(chat_id, limit):
        yield attachment(text="")
        yield attachment(11, "С текстом", "other.pdf")

    client.iter_messages = history
    client.download_media = AsyncMock(side_effect=download)
    assert "Загружено 2" in web.post(CHAT + "/sync-telegram").text
    assert "Новых сообщений нет" in web.post(CHAT + "/sync-telegram").text
    assert client.download_media.await_count == 2
    assert texts() == ["С текстом\n[Файл: other.pdf]", "[Файл: estimate.pdf]"]
    assert len(downloaded()) == 2


def test_oversize_attachment(connected):
    web, client = connected
    msg = attachment()
    msg.document.size = 50 * 1024**2 + 1
    deliver_file(web, client, msg)
    client.download_media.assert_not_called()
    assert texts() == [
        "Смета\n[Вложение пропущено: превышает лимит 50 МБ — estimate.pdf]"
    ]
    assert not downloaded()


@pytest.mark.parametrize("failure", ["network", "zip", "short", "path", "limit"])
def test_attachment_failure(connected, monkeypatch, failure):
    web, client = connected
    notify = Mock()
    monkeypatch.setattr(tg, "emit", notify)
    msg = attachment(
        name={"zip": "bad.zip", "path": "../escape.txt"}.get(failure, "a.pdf")
    )

    async def broken(msg, file, progress_callback):
        file.write(b"12")
        await progress_callback(2, None)
        if failure == "network":
            raise ConnectionError()
        if failure == "limit":
            file.write(b"x" * 1024**2)
        if failure != "short":
            file.write(b"34")

    monkeypatch.setattr(app.state.telegram, "max_file_mb", 1)
    client.download_media = AsyncMock(side_effect=broken)
    deliver_file(web, client, msg)
    if failure == "path":
        client.download_media.assert_not_called()
    if failure == "limit":
        assert "превышает лимит 1 МБ" in texts()[0]
    else:
        assert "Смета\n[Вложение не сохранено:" in texts()[0]
    assert not downloaded()
    notify.assert_called_once_with("message_received", 1, message_id=1)
    assert web.get("/p/1").status_code == 200


def test_cancelled_download_can_retry(connected):
    web, client = connected
    msg = attachment()
    handler = client.add_event_handler.call_args.args[0]

    async def interrupt():
        started = asyncio.Event()

        async def partial(msg, file, progress_callback):
            file.write(b"12")
            await progress_callback(2, 4)
            started.set()
            await asyncio.Event().wait()

        client.download_media = partial
        task = asyncio.create_task(handler(SimpleNamespace(message=msg, chat_id=101)))
        await asyncio.wait_for(started.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    web.portal.call(interrupt)
    assert not downloaded() and not texts()
    client.download_media = download
    deliver_file(web, client, msg)
    assert downloaded()[0].read_bytes() == msg.data


def test_telethon_cached_photo(connected):
    from telethon import TelegramClient, types

    web, client = connected
    # Реальный download_media с фото в памяти, без соединения и файлов сессии.
    client.download_media = TelegramClient(None, 1, "test").download_media
    now = datetime.now(UTC)
    photo = types.Photo(
        id=123,
        access_hash=0,
        file_reference=b"",
        date=now,
        dc_id=1,
        sizes=[types.PhotoCachedSize(type="s", w=10, h=10, bytes=b"cached")],
    )
    msg = types.Message(
        id=44,
        peer_id=types.PeerUser(101),
        date=now,
        message="",
        out=False,
        media=types.MessageMediaPhoto(photo=photo),
    )
    deliver_file(web, client, msg)
    assert texts() == ["[Файл: photo_44.jpg]"]
    assert downloaded()[0].read_bytes() == b"cached"


def test_hidden_telegram_link(connected):
    web, client = connected
    msg = message(77, "Прайс")
    url = "https://example.org/price"
    msg.entities = [SimpleNamespace(url=url)]
    deliver_file(web, client, msg)
    assert url in web.get(CHAT + "/messages").text
    response = web.post("/p/1/links", data={"mid": 1, "url": url})
    assert "Прайс" in response.text and url in response.text


def test_backfill_preserves_message_and_refreshes_files(connected):
    web, client = connected
    msg = attachment()
    with db.connect() as c:
        c.execute(
            """INSERT INTO messages(project_id,external_message_id,text,fresh,selected,created)
               VALUES(1,'10','Смета',0,1,'2024-01-01')"""
        )

    async def history(chat_id, limit):
        yield msg

    client.iter_messages = history
    client.download_media = AsyncMock(side_effect=download)
    before = web.get(CHAT + "/messages").text
    revision = re.search('name="revision" value="(.*?)"', before)[1]
    after = web.post(CHAT + "/sync-telegram").text
    assert "Докачано вложений: 1" in after and "Файл: estimate.pdf" in after
    assert (
        re.search('data-incoming="(.*?)"', before)[1]
        != re.search('data-incoming="(.*?)"', after)[1]
    )
    assert web.get(CHAT + "/messages", params={"revision": revision}).status_code == 200
    with db.connect() as c:
        row = c.execute("SELECT * FROM messages").fetchone()
        assert (row["id"], row["fresh"], row["selected"], row["created"]) == (
            1,
            0,
            1,
            "2024-01-01",
        )
    assert web.post(
        "/projects/1/files/move",
        data={"name": "estimate.pdf", "category": "docs", "source": "_inbox"},
    ).is_success
    web.post(CHAT + "/sync-telegram")
    client.download_media.assert_awaited_once()
    assert len(texts()) == 1
    (saved,) = downloaded()
    assert saved.parent.name == "docs" and saved.read_bytes() == msg.data


def test_manual_retry_after_network_failure(connected, caplog):
    web, client = connected
    msg = attachment(text="private-caption", name="private-file.txt")
    caplog.set_level("INFO", logger=tg.log.name)

    async def history(chat_id, limit):
        yield msg

    client.iter_messages = history
    client.download_media = AsyncMock(side_effect=ConnectionError("private-error"))
    deliver_file(web, client, msg)
    assert "Не сохранено вложений: 1" in web.post(CHAT + "/sync-telegram").text
    assert not downloaded()
    client.download_media = download
    assert "Докачано вложений: 1" in web.post(CHAT + "/sync-telegram").text
    assert texts() == ["private-caption\n[Файл: private-file.txt]"]
    assert "private-" not in caplog.text
    for step in [
        "получено вложение",
        "начинаю скачивание",
        "ConnectionError",
        "сохранено в _inbox",
    ]:
        assert step in caplog.text


def test_forwarded_album_at_history_boundary(connected):
    web, client = connected

    async def history(chat_id, limit):
        for mid in [33, 32, 31, 30]:
            msg = attachment(mid, "", name=None if mid == 32 else f"{mid}.pdf")
            msg.grouped_id = 123 if mid > 30 else None
            msg.fwd_from = object()
            yield msg

    client.iter_messages = history
    client.download_media = AsyncMock(side_effect=download)
    assert "Загружено 3" in web.post(CHAT + "/sync-telegram").text
    assert {p.name for p in downloaded()} == {"33.pdf", "photo_32.jpg", "31.pdf"}


def test_previous_download_marker_survives_migration(connected):
    web, client = connected
    with db.connect() as c:
        c.execute("ALTER TABLE messages DROP COLUMN attachment_saved")
        c.execute(
            """INSERT INTO messages(project_id,external_message_id,text)
               VALUES(1,'10','Смета' || char(10) || '[Файл: estimate.pdf]')"""
        )
    db.init()

    async def history(chat_id, limit):
        yield attachment()

    client.iter_messages = history
    assert "Новых сообщений нет" in web.post(CHAT + "/sync-telegram").text
    client.download_media.assert_not_called()


def test_only_incoming_documents_and_photos(connected):
    web, client = connected
    outgoing = attachment(1, "Исходящее")
    outgoing.out = True
    preview = attachment(2, "https://example.org", name=None)
    preview.web_preview = object()
    service = attachment(3, "", name=None)
    service.action = object()
    forwarded = attachment(4, "", name="forwarded.mp4")
    forwarded.fwd_from = object()

    async def history(chat_id, limit):
        for msg in (forwarded, service, preview, outgoing):
            yield msg

    client.iter_messages = history
    client.download_media = AsyncMock(side_effect=download)
    deliver_file(web, client, forwarded)
    web.post(CHAT + "/sync-telegram", data={"limit": 10})
    client.download_media.assert_awaited_once()
    assert {p.name for p in downloaded()} == {"forwarded.mp4"}
    assert "Исходящее" in texts() and "https://example.org" in texts()
