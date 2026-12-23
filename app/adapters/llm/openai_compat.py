import os
from urllib.parse import urlsplit

import httpx

from .base import LLM


class OpenAICompat(LLM):
    def __init__(self):
        self.model = os.getenv("OPENAI_MODEL", "gemini-3.5-flash-lite").strip()
        self.base_url = (
            os.getenv(
                "OPENAI_BASE_URL",
                "https://generativelanguage.googleapis.com/v1beta/openai/",
            )
            .strip()
            .rstrip("/")
        )
        self.key = os.getenv("OPENAI_API_KEY", "").strip()
        try:
            host = urlsplit(self.base_url).hostname
        except ValueError:
            host = None
        if not host:
            self.setup_hint = (
                "Проверьте OPENAI_BASE_URL в .env и перезапустите ProjectDesk."
            )
        elif not self.key and host not in {"localhost", "127.0.0.1", "::1"}:
            self.setup_hint = "Впишите ключ API в OPENAI_API_KEY в файле .env в папке ProjectDesk и перезапустите сервер."

    async def chat(self, messages):
        if self.setup_hint:
            raise ValueError(self.setup_hint)
        async with httpx.AsyncClient(timeout=180) as client:
            r = await client.post(
                self.base_url + "/chat/completions",
                headers={"Authorization": "Bearer " + self.key} if self.key else {},
                json={"model": self.model, "messages": messages},
            )
            return r.raise_for_status().json()["choices"][0]["message"]["content"]
