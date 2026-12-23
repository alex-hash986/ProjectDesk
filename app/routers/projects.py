from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from app.adapters.llm.base import provider
from app.db import connect, project, templates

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
                "projects": c.execute(
                    "SELECT * FROM projects WHERE is_active=1 ORDER BY id"
                ).fetchall(),
                "model": model,
                "setup_hint": hint,
            },
        )
