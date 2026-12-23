import asyncio
import logging
import os
from pathlib import Path

from telethon import TelegramClient, events
from telethon.sessions import SQLiteSession

from app.db import BASE, connect
from app.services.events import emit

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


def save(targets, messages):
    inserted = []
    with connect() as c:
        for pid, binding in targets.items():
            for msg in messages:
                cursor = c.execute(
                    """INSERT INTO messages
                       (project_id,text,external_message_id,sender_direction,fresh,created)
                       SELECT id,?,?,?,?,? FROM projects
                       WHERE id=? AND is_active=1 AND lower(trim(tg_chat_id))=?
                       ON CONFLICT(project_id,external_message_id)
                       WHERE external_message_id IS NOT NULL DO NOTHING""",
                    (
                        msg.raw_text,
                        str(msg.id),
                        "out" if msg.out else "in",
                        int(not msg.out),
                        msg.date.astimezone().strftime("%Y-%m-%d %H:%M:%S"),
                        pid,
                        binding,
                    ),
                )
                if cursor.rowcount:
                    inserted.append((pid, cursor.lastrowid, msg.out))
    for pid, mid, outgoing in inserted:
        if not outgoing:
            emit("message_received", pid, message_id=mid)
    return len(inserted)


class TelethonClient:
    def __init__(self):
        self.client = None
        self.status = "Telethon выключен"
        try:
            self.limit = max(1, int(os.getenv("TG_SYNC_LIMIT", "20")))
        except ValueError:
            self.limit = 20

    def start(self):
        if os.getenv("ENABLE_TELETHON", "false").lower() != "true":
            return None
        path = session_path()
        if not path.is_file():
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
        if msg.out or not (msg.raw_text or "").strip():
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
        if targets:
            await asyncio.to_thread(save, targets, [msg])

    async def send_reply(self, project_id, chat_id, text):
        key = str(chat_id).strip().lower()
        msg = await self.client.send_message(
            peer(key), text, parse_mode=None, link_preview=False
        )
        try:
            await asyncio.to_thread(save, {project_id: key}, [msg])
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
            if (msg.raw_text or "").strip():
                batch.append(msg)
                if len(batch) == limit:
                    break
        batch.reverse()
        return await asyncio.to_thread(save, targets, batch)
