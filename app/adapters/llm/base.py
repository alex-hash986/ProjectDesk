import os
from abc import ABC, abstractmethod


class LLM(ABC):
    setup_hint = ""

    @abstractmethod
    async def chat(self, messages): ...


def provider():
    from .ollama import Ollama
    from .openai_compat import OpenAICompat

    cls = {"ollama": Ollama, "openai_compat": OpenAICompat}.get(
        os.getenv("LLM_PROVIDER", "ollama")
    )
    if cls is None:
        raise ValueError(
            "Укажите LLM_PROVIDER=ollama или LLM_PROVIDER=openai_compat в .env и перезапустите ProjectDesk."
        )
    return cls()
