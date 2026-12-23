import asyncio
import os
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.adapters.channels.telegram_bot import Telegram
from app.adapters.channels.telethon_client import TelethonClient
from app.db import BASE, init
from app.routers import assistant, chat, decisions, files, links, projects


@asynccontextmanager
async def lifespan(app):
    await asyncio.to_thread(init)
    app.state.telegram = TelethonClient()
    listener = await app.state.telegram.start()
    task = None
    if os.getenv("ENABLE_TG_BOT", "false").lower() == "true":
        task = asyncio.create_task(Telegram().run())
    try:
        yield
    finally:
        for running in (listener, task):
            if running:
                running.cancel()
                with suppress(asyncio.CancelledError):
                    await running


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
)


@app.middleware("http")
async def local(request: Request, call_next):
    if request.method == "POST" and request.headers.get(
        "origin", str(request.base_url).rstrip("/")
    ) != str(request.base_url).rstrip("/"):
        return PlainTextResponse("Другой источник", 403)
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    return response


@app.exception_handler(HTTPException)
async def error(request, e):
    return PlainTextResponse(str(e.detail), e.status_code)


@app.exception_handler(OSError)
@app.exception_handler(UnicodeError)
async def disk_error(request, e):
    return PlainTextResponse("Проверьте пути, права доступа и кодировку UTF-8", 400)


app.mount("/static", StaticFiles(directory=BASE / "static"))
app.include_router(projects.router)
app.include_router(files.router, prefix="/projects/{project_id}")
app.include_router(chat.telegram_router, prefix="/projects/{project_id}/chat")
for module in [chat, assistant, files, links, decisions]:
    app.include_router(module.router, prefix="/p/{project_id}")
