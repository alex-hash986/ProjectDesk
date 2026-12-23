import argparse
import asyncio

from telethon import utils

from app import db
from app.adapters.channels.telethon_client import create_client, peer, session_path


def bind(slug, chat_id):
    db.init()
    with db.connect() as c:
        if not c.execute(
            "UPDATE projects SET tg_chat_id=? WHERE slug=? AND is_active=1",
            (str(chat_id), slug),
        ).rowcount:
            raise ValueError("Активный проект с таким slug не найден")


async def login(binding):
    path = session_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    client = await create_client(path)
    try:
        await client.start()
        print("chat_id | имя | @username")
        async for dialog in client.iter_dialogs(limit=25):
            username = getattr(dialog.entity, "username", None)
            print(
                f"{dialog.id} | {dialog.name} | {'@' + username if username else '—'}"
            )
        if binding:
            slug, chat = binding
            entity = await client.get_entity(peer(chat.strip()))
            chat_id = utils.get_peer_id(entity)
            await asyncio.to_thread(bind, slug, chat_id)
            print(f"{slug} → {chat_id} | {utils.get_display_name(entity)}")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Вход в Telegram для ProjectDesk")
    parser.add_argument("--bind", nargs=2, metavar=("SLUG", "CHAT_ID"))
    try:
        asyncio.run(login(parser.parse_args().bind))
    except ValueError as exc:
        parser.error(str(exc))
