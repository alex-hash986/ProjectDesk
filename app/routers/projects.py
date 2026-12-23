import asyncio
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import PlainTextResponse, RedirectResponse

from app.adapters.llm.base import provider
from app.db import WORK_STATUSES, connect, project, render, templates
from app.services.file_storage import CATEGORIES
from app.services.focus_sync import read_focus
from app.services.gemini_context import build_context

router = APIRouter()


@router.get("/")
def home():
    with connect() as c:
        p = c.execute(
            "SELECT id FROM projects WHERE is_active=1 ORDER BY id"
        ).fetchone()
        return RedirectResponse(f"/p/{p[0]}") if p else "Нет активных проектов"


@router.get("/p/{project_id}")
def dashboard(request: Request, p=Depends(project)):
    try:
        llm = provider()
        model, hint = llm.model, llm.setup_hint
    except ValueError as exc:
        model, hint = "ИИ не настроен", str(exc)
    with connect() as c:
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "p": p,
                "statuses": WORK_STATUSES,
                "categories": CATEGORIES,
                "projects": c.execute(
                    "SELECT * FROM projects WHERE is_active=1 ORDER BY id"
                ).fetchall(),
                "model": model,
                "tg_limit": request.app.state.telegram.limit,
                "setup_hint": hint,
            },
        )


@router.post("/projects/{project_id}/focus")
def save_focus(
    request: Request,
    p=Depends(project),
    work_status: str = Form(...),
    current_task: str = Form("", max_length=250),
    next_step: str = Form("", max_length=250),
    due_date: str = Form(""),
):
    if work_status not in WORK_STATUSES:
        raise HTTPException(400, "Неизвестный статус проекта")
    if due_date:
        try:
            if date.fromisoformat(due_date).isoformat() != due_date:
                raise ValueError
        except ValueError as exc:
            raise HTTPException(400, "Проверьте дату дедлайна") from exc
    task, step = (" ".join(value.split()) for value in (current_task, next_step))
    with connect() as c:
        updated = c.execute(
            """UPDATE projects SET work_status=?, current_task=?, next_step=?,
               due_date=?, focus_updated_at=datetime('now','localtime')
               WHERE id=? AND is_active=1 RETURNING *""",
            (work_status, task, step, due_date, p["id"]),
        ).fetchone()
    if not updated:
        raise HTTPException(404, "Проект не найден")
    return render(
        request, updated, "focus_bar", statuses=WORK_STATUSES, message="Сохранено"
    )


def _refresh_focus(p):
    fields, message = read_focus(p["status_file"])
    if not fields:
        return p, message
    # Column names come only from the parser's fixed field map.
    assignments = ", ".join(f"{key}=?" for key in fields)
    changes = " OR ".join(f"{key} IS NOT ?" for key in fields)
    with connect() as c:
        updated = c.execute(
            f"""UPDATE projects SET {assignments}, focus_updated_at=datetime('now','localtime')
                WHERE id=? AND is_active=1 AND ({changes}) RETURNING *""",
            (*fields.values(), p["id"], *fields.values()),
        ).fetchone()
    if not updated:
        return project(p["id"]), "Новых данных не найдено"
    return updated, "Обновлено из STATUS.md"


@router.post("/projects/{project_id}/focus/refresh")
async def refresh_focus(request: Request, p=Depends(project)):
    updated, message = await asyncio.to_thread(_refresh_focus, p)
    return render(
        request, updated, "focus_bar", statuses=WORK_STATUSES, message=message
    )


@router.get("/projects/{project_id}/gemini-context", response_class=PlainTextResponse)
async def gemini_context(p=Depends(project)):
    content = await asyncio.to_thread(build_context, p)
    return PlainTextResponse(content, headers={"Cache-Control": "no-store"})


@router.get("/projects/{project_id}/status-preview")
def status_preview(request: Request, p=Depends(project)):
    content = ""
    message = "Файл STATUS.md не найден."
    if p["status_file"]:
        try:
            content = Path(p["status_file"]).read_text(encoding="utf-8-sig")
            message = "Файл STATUS.md пуст."
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError):
            message = (
                "Не удалось прочитать STATUS.md. Проверьте доступ и кодировку UTF-8."
            )
    return render(request, p, "status_preview", content=content, message=message)
