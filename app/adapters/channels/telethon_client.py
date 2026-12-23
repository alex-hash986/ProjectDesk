import asyncio
import logging
import os
from collections import defaultdict
from pathlib import Path

from telethon import TelegramClient, events
from telethon.sessions import SQLiteSession

from app.db import BASE, connect
from app.services.events import emit
from app.services.file_storage import INBOX, publish, stage, validate_upload

log = logging.getLogger(__name__)


def session_path():
    path = BASE.parent / (os.getenv("TG_SESSION_PATH") or "data/telegram.session")
    return path if path.suffix == ".session" else Path(str(path) + ".session")


async def create_client(path):
    api_id = int(os.getenv("TG_API_ID") or 0)
    api_hash = os.getenv("TG_API_HASH", "").strip()
    if api_id <= 0 or not api_hash:
        raise ValueError("Заполните TG_API_ID и TG_API_HASH в .env")
    session = await asyncio.to_thread(SQLiteSession, str(path))
    return TelegramClient(session, api_id, api_hash)


def peer(chat_id):
    return chat_id if chat_id.startswith("@") else int(chat_id)


def bindings():
    with connect() as c:
        return {
            row["id"]: row["tg_chat_id"].strip().lower()
            for row in c.execute(
                "SELECT id,tg_chat_id FROM projects WHERE is_active=1 AND tg_chat_id IS NOT NULL"
            )
        }


def has_attachment(msg):
    # Telethon также возвращает фото и документы из превью ссылок.
    if msg.out or getattr(msg, "web_preview", None) or getattr(msg, "action", None):
        return False
    return (
        getattr(msg, "document", None) is not None
        or getattr(msg, "photo", None) is not None
    )


def pending_project(pid, binding, mid):
    with connect() as c:
        return c.execute(
            """SELECT * FROM projects WHERE id=? AND is_active=1 AND lower(trim(tg_chat_id))=?
               AND NOT EXISTS (SELECT 1 FROM messages WHERE project_id=? AND external_message_id=?)""",
            (pid, binding, pid, str(mid)),
        ).fetchone()


def message_text(msg):
    # В raw_text нет адресов, спрятанных за текстом Telegram.
    text = msg.raw_text or ""
    for entity in getattr(msg, "entities", None) or ():
        url = getattr(entity, "url", None)
        if url and url.lower().startswith(("https://", "http://")) and url not in text:
            text += f"\n{url}"
    return text


def annotated(msg, label):
    return f"{message_text(msg).rstrip()}\n[{label}]".lstrip("\n")


def save(pid, binding, msg, *, text=None, temp=None, name=None):
    target = None
    try:
        with connect() as c:
            cursor = c.execute(
                """INSERT INTO messages
                   (project_id,text,external_message_id,sender_direction,fresh,created)
                   SELECT id,?,?,?,?,? FROM projects
                   WHERE id=? AND is_active=1 AND lower(trim(tg_chat_id))=?
                   ON CONFLICT(project_id,external_message_id)
                   WHERE external_message_id IS NOT NULL DO NOTHING""",
                (
                    message_text(msg) if text is None else text,
                    str(msg.id),
                    "out" if msg.out else "in",
                    int(not msg.out),
                    msg.date.astimezone().strftime("%Y-%m-%d %H:%M:%S"),
                    pid,
                    binding,
                ),
            )
            if not cursor.rowcount:
                return 0
            mid = cursor.lastrowid
            if temp is not None:
                target = publish(temp, name, unique=True)
                c.execute(
                    "UPDATE messages SET text=? WHERE id=?",
                    (annotated(msg, f"Файл: {target.name}"), mid),
                )
    except Exception:
        if target:
            target.unlink(missing_ok=True)
        raise
    if target:
        emit("file_received", pid, path=target)
    if not msg.out:
        emit("message_received", pid, message_id=mid)
    return 1


class SizeExceeded(Exception):
    pass


async def disk_call(func, *args, **kwargs):
    # При отмене синхронизации дождаться завершения записи до удаления файла.
    task = asyncio.create_task(asyncio.to_thread(func, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


class Download:
    """Telethon вызывает write напрямую даже для фото из кэша."""

    def __init__(self, limit):
        self.limit = limit
        self.size = 0
        self.pending = bytearray()
        self.temp = None

    def start(self, project, name):
        self.temp = stage(project, name, INBOX)

    def write(self, data):
        if self.size + len(data) > self.limit:
            raise SizeExceeded
        self.size += len(data)
        self.pending.extend(data)
        return len(data)

    def tell(self):
        return self.size

    def drain(self):
        with self.temp.open("ab") as out:
            out.write(self.pending)
        self.pending.clear()

    async def progress(self, received, total):
        if total and total > self.limit:
            raise SizeExceeded
        if self.pending:
            await disk_call(self.drain)

    def validate(self, name, expected):
        if self.pending:
            self.drain()
        size = self.temp.stat().st_size
        if (
            size != self.size
            or (expected is not None and size != expected)
            or (not size and expected != 0)
        ):
            raise ValueError("Неполная загрузка")
        validate_upload(self.temp, name)


class TelethonClient:
    def __init__(self):
        self.client = None
        self.status = "Telethon выключен"
        self.download_locks = defaultdict(asyncio.Lock)
        try:
            self.max_file_mb = int(os.getenv("TG_MAX_FILE_MB", "50"))
            if self.max_file_mb <= 0:
                self.max_file_mb = 50
        except ValueError:
            self.max_file_mb = 50
        try:
            self.limit = max(1, int(os.getenv("TG_SYNC_LIMIT", "20")))
        except ValueError:
            self.limit = 20

    async def start(self):
        if os.getenv("ENABLE_TELETHON", "false").lower() != "true":
            return None
        path = session_path()
        if not await asyncio.to_thread(path.is_file):
            self.status = "Нет сессии Telegram · выполните python -m app.tg_login"
            log.warning(self.status)
            return None
        self.status = "Подключение к Telegram…"
        return asyncio.create_task(self.run(path))

    async def run(self, path):
        client = None
        try:
            client = await create_client(path)
            client.add_event_handler(self.on_message, events.NewMessage(incoming=True))
            await client.connect()
            if not await client.is_user_authorized():
                self.status = "Войдите в Telegram через python -m app.tg_login"
                log.warning(self.status)
                return
            self.client = client
            self.status = ""
            await client.run_until_disconnected()
            self.status = "Telegram отключён"
            log.warning(self.status)
        except Exception as exc:  # noqa: BLE001 - не выводим данные Telegram в лог
            self.status = "Нет связи с Telegram · проверьте сеть, настройки и сессию"
            log.error("Ошибка подключения Telethon (%s)", type(exc).__name__)
        finally:
            self.client = None
            if client is not None:
                try:
                    await client.disconnect()
                except Exception:
                    log.exception("Не удалось закрыть сессию Telegram")

    async def on_message(self, event):
        msg = event.message
        if msg.out or not ((msg.raw_text or "").strip() or has_attachment(msg)):
            return
        projects = await asyncio.to_thread(bindings)
        keys = {str(event.chat_id)}
        if any(key.startswith("@") for key in projects.values()):
            try:
                username = getattr(await event.get_chat(), "username", None)
                if username:
                    keys.add("@" + username.lower())
            except Exception as exc:  # noqa: BLE001 - не выводим данные Telegram в лог
                log.warning("Не удалось определить имя чата (%s)", type(exc).__name__)
        targets = {pid: key for pid, key in projects.items() if key in keys}
        await self.receive(targets, msg)

    async def receive(self, targets, msg):
        added = 0
        for pid, binding in targets.items():
            if not has_attachment(msg):
                added += await asyncio.to_thread(save, pid, binding, msg)
                continue
            # Слушатель и ручная синхронизация могут увидеть одно сообщение одновременно.
            async with self.download_locks[pid]:
                project = await asyncio.to_thread(pending_project, pid, binding, msg.id)
                if project:
                    added += await self.receive_file(project, binding, msg)
        return added

    async def receive_file(self, project, binding, msg):
        pid = project["id"]
        info = getattr(msg, "file", None)
        document = getattr(msg, "document", None)
        name = getattr(info, "name", None)
        if not name:
            name = (
                f"document_{msg.id}{getattr(info, 'ext', None) or '.bin'}"
                if document is not None
                else f"photo_{msg.id}.jpg"
            )
        size = getattr(document, "size", None)
        if size is None:
            size = getattr(info, "size", None)
        # Для фото Telegram сообщает размер миниатюры, он может отличаться.
        expected = size if document is not None else None
        download = Download(self.max_file_mb * 1024**2)
        try:
            if size and size > download.limit:
                raise SizeExceeded
            await disk_call(download.start, project, name)
            await self.client.download_media(
                msg, file=download, progress_callback=download.progress
            )
            await disk_call(download.validate, name, expected)
            return await disk_call(
                save, pid, binding, msg, temp=download.temp, name=name
            )
        except SizeExceeded:
            label = (
                f"Вложение пропущено: превышает лимит {self.max_file_mb} МБ — {name}"
            )
        except Exception as exc:  # noqa: BLE001 - ошибка одного вложения не прерывает историю
            log.warning(
                "Не удалось сохранить вложение Telegram (%s)", type(exc).__name__
            )
            label = f"Вложение не сохранено: {name}"
        finally:
            if download.temp is not None:
                await asyncio.to_thread(download.temp.unlink, missing_ok=True)
        return await asyncio.to_thread(
            save, pid, binding, msg, text=annotated(msg, label)
        )

    async def send_reply(self, project_id, chat_id, text):
        key = str(chat_id).strip().lower()
        msg = await self.client.send_message(
            peer(key), text, parse_mode=None, link_preview=False
        )
        try:
            await asyncio.to_thread(save, project_id, key, msg)
        except Exception:
            log.exception("Ответ отправлен, но не записан в ProjectDesk")
            return "Отправлено · для обновления истории загрузите из TG"
        return "Отправлено в Telegram"

    async def fetch_recent_messages(self, chat_id, limit=20, *, project_id=None):
        key = str(chat_id).strip().lower()
        targets = {
            pid: binding
            for pid, binding in (await asyncio.to_thread(bindings)).items()
            if binding == key and project_id in (None, pid)
        }
        if not targets or not self.client or limit < 1:
            return 0
        batch = []
        async for msg in self.client.iter_messages(peer(key), limit=None):
            if (msg.raw_text or "").strip() or has_attachment(msg):
                batch.append(msg)
                if len(batch) == limit:
                    break
        added = 0
        for msg in reversed(batch):
            added += await self.receive(targets, msg)
        return added
