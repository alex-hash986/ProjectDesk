from fastapi import APIRouter, Depends, Form, HTTPException, Request

from app.db import clean, connect, project, render
from app.services.events import emit

router = APIRouter()


def receive(pid, text):
    with connect() as c:
        mid = c.execute(
            "INSERT INTO messages(project_id,text) VALUES(?,?)", (pid, clean(text))
        ).lastrowid
    emit("message_received", pid, message_id=mid)


@router.get("/chat")
def chat(request: Request, p=Depends(project), q: str = ""):
    with connect() as c:
        rows = c.execute(
            "SELECT * FROM messages WHERE project_id=? ORDER BY id DESC", (p["id"],)
        ).fetchall()
    return render(
        request,
        p,
        "chat",
        rows=[r for r in rows if q.casefold() in r["text"].casefold()],
        selected=sum(r["selected"] for r in rows),
        fresh=sum(r["fresh"] for r in rows),
    )


@router.post("/chat")
def add(request: Request, text: str = Form(), p=Depends(project)):
    receive(p["id"], text)
    return chat(request, p)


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
