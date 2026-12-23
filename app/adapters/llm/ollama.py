import os

import httpx

from .base import LLM


class Ollama(LLM):
    model = os.getenv("OLLAMA_MODEL", "devstral")

    async def chat(self, messages):
        async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
            r = await client.post(
                os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
                + "/api/chat",
                json={"model": self.model, "messages": messages, "stream": False},
            )
            return r.raise_for_status().json()["message"]["content"]
