from abc import ABC, abstractmethod


class Channel(ABC):
    @abstractmethod
    async def run(self): ...
