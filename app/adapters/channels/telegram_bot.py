import os

from app.db import connect
from app.routers.chat import receive

from .base import Channel


class Telegram(Channel):
    async def run(self):
        from aiogram import Bot, Dispatcher, F

        owner = int(os.environ["TG_OWNER_ID"])
        slug = os.environ["TG_PROJECT_SLUG"]
        dp = Dispatcher()

        @dp.message(
            F.forward_origin, F.text, F.from_user.id == owner, F.chat.type == "private"
        )
        async def forward(message):
            with connect() as c:
                p = c.execute(
                    "SELECT id FROM projects WHERE slug=? AND is_active=1", (slug,)
                ).fetchone()
            if p:
                receive(p[0], message.text)

        await dp.start_polling(Bot(os.environ["TG_TOKEN"]), handle_signals=False)
