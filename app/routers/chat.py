import asyncio
import hashlib
import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, Response

from app.db import clean, connect, project, render
from app.routers.links import LINK_CATEGORIES, extract_urls
from app.services.events import emit

router = APIRouter()
telegram_router = APIRouter()
log = logging.getLogger(__name__)


def receive(pid, text):
    with connect() as c:
        mid = c.execute(
            "INSERT INTO messages(project_id,text) VALUES(?,?)", (pid, clean(text))
        ).lastrowid
    emit("message_received", pid, message_id=mid)


def unavailable(p, tg):
    if not (p["tg_chat_id"] or "").strip():
        return "Не задан tg_chat_id"
    return tg.status


def fragment(request, p, q, notice="", revision=""):
    status = unavailable(p, request.app.state.telegram)
    with connect() as c:
        c.execute("BEGIN")
        stats = c.execute(
            """SELECT group_concat(id || fresh || selected),sum(fresh),sum(selected),
                      max(CASE WHEN sender_direction='in' AND external_message_id IS NOT NULL
                          THEN id END),sum(attachment_saved)
               FROM messages WHERE project_id=?""",
            (p["id"],),
        ).fetchone()
        version = hashlib.sha256(repr((tuple(stats), q, status)).encode()).hexdigest()
        if revision == version:
            return Response(status_code=204)
        rows = c.execute(
            "SELECT * FROM messages WHERE project_id=? ORDER BY created DESC,id DESC",
            (p["id"],),
        ).fetchall()
    return render(
        request,
        p,
        "chat",
        notice=notice or status,
        revision=version,
        latest_incoming=f"{stats[3] or 0}-{stats[4] or 0}",
        rows=[r for r in rows if q.casefold() in r["text"].casefold()],
        extract_urls=extract_urls,
        link_categories=LINK_CATEGORIES,
        selected=stats[2] or 0,
        fresh=stats[1] or 0,
    )


@router.get("/chat")
@telegram_router.get("/messages")
def chat(request: Request, p=Depends(project), q: str = "", revision: str = ""):
    return fragment(request, p, q, revision=revision)


def recent_messages(pid, limit):
    with connect() as c:
        rows = c.execute(
            """SELECT created, sender_direction, text FROM messages
               WHERE project_id=? ORDER BY created DESC, id DESC LIMIT ?""",
            (pid, limit),
        ).fetchall()
    # Telethon уже добавляет пометки о вложениях в текст сообщения.
    lines = [
        f"[{created}] {'Я' if direction == 'out' else 'Клиент'}: {text}"
        for created, direction, text in reversed(rows)
    ]
    return PlainTextResponse(
        "\n".join(lines),
        headers={"Cache-Control": "no-store", "X-Message-Count": str(len(lines))},
    )


@telegram_router.get("/export-recent", response_class=PlainTextResponse)
async def export_recent(p=Depends(project), limit: int = Query(10, ge=1, le=50)):
    return await asyncio.to_thread(recent_messages, p["id"], limit)


def sync_notice(count):
    if not count:
        return "Новых сообщений нет"
    ending = "новых сообщений"
    if count % 100 not in range(11, 15):
        if count % 10 == 1:
            ending = "новое сообщение"
        elif count % 10 in (2, 3, 4):
            ending = "новых сообщения"
    return f"Загружено {count} {ending}"


@telegram_router.post("/sync-telegram")
async def sync_telegram(
    request: Request,
    p=Depends(project),
    q: str = Form(""),
    limit: int | None = Form(None, gt=0),
    query_limit: int | None = Query(None, alias="limit", gt=0),
):
    tg = request.app.state.telegram
    notice = unavailable(p, tg)
    if not notice:
        try:
            count = limit or query_limit or tg.limit
            async with asyncio.timeout(45):
                added = await tg.fetch_recent_messages(
                    p["tg_chat_id"], count, project_id=p["id"]
                )
            notice = sync_notice(added.messages)
            if added.recovered:
                notice += f" · Докачано вложений: {added.recovered}"
            if added.failed:
                notice += f" · Не сохранено вложений: {added.failed}"
        except Exception as exc:  # noqa: BLE001 - не выводим данные Telegram в лог
            log.warning("Ошибка загрузки Telegram (%s)", type(exc).__name__)
            notice = "Не удалось загрузить сообщения · проверьте чат и связь с Telegram"
    return await asyncio.to_thread(fragment, request, p, q, notice)


@telegram_router.post("/send-telegram")
async def send_telegram(
    request: Request,
    text: str = Form(max_length=4096),
    q: str = Form(""),
    recipient: str = Form(),
    p=Depends(project),
):
    tg = request.app.state.telegram
    problem = unavailable(p, tg)
    if problem:
        raise HTTPException(409, problem)
    if recipient != p["tg_chat_id"]:
        raise HTTPException(409, "Чат изменился · обновите страницу")
    reply = clean(text)
    try:
        async with asyncio.timeout(45):
            notice = await tg.send_reply(p["id"], recipient, reply)
    except Exception as exc:
        log.warning("Ошибка отправки Telegram (%s)", type(exc).__name__)
        raise HTTPException(
            502, "Отправка не подтверждена · проверьте чат перед повтором"
        ) from exc
    return await asyncio.to_thread(fragment, request, p, q, notice)


@router.post("/chat")
def add(request: Request, text: str = Form(), p=Depends(project), q: str = Form("")):
    receive(p["id"], text)
    return chat(request, p, q)


@router.post("/chat/{mid}/{flag}")
def toggle(
    request: Request, mid: int, flag: str, p=Depends(project), q: str = Form("")
):
    if flag not in ("fresh", "selected"):
        raise HTTPException(404)
    with connect() as c:
        if not c.execute(
            f"UPDATE messages SET {flag}=1-{flag} WHERE project_id=? AND id=?",
            (p["id"], mid),
        ).rowcount:
            raise HTTPException(404)
    return chat(request, p, q)
