import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Request

from app.db import clean, connect, project, read_md, render
from app.services.events import emit

router = APIRouter()


def publish(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            temp = Path(tmp.name)
            tmp.write(data)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def sync_decisions(p):
    pid = p["id"]
    path = Path(p["decisions_file"])
    with connect() as c:
        pending = (
            "SELECT * FROM decisions WHERE project_id=? AND exported=0 ORDER BY id"
        )
        if not c.execute(pending, (pid,)).fetchone():
            return
        # Serialize exporters, including across server processes.
        c.execute("BEGIN IMMEDIATE")
        rows = c.execute(pending, (pid,)).fetchall()
        if not rows:
            return
        if not Path(p["root_path"]).is_dir():
            raise HTTPException(400, "Нет каталога проекта")
        try:
            original = path.read_bytes()
        except FileNotFoundError:
            original = b""
        lines = set(original.decode("utf-8-sig").splitlines())
        blocks = []
        for row in rows:
            marker = f"<!-- op_id: {row['op_id']} -->"
            if marker not in lines:
                blocks.append(
                    f"\n## {row['created'][:16]}\n\n{row['text']}\n{marker}\n"
                )
        if blocks:
            data = original or "# Решения\n".encode()
            publish(path, data + "".join(blocks).encode())
        c.execute(
            "UPDATE decisions SET exported=1 WHERE project_id=? AND exported=0", (pid,)
        )


@router.get("/decisions")
def log(request: Request, p=Depends(project)):
    sync_decisions(p)
    return render(request, p, "decisions", content=read_md(p["decisions_file"]))


@router.post("/decisions")
def decide(
    request: Request,
    p=Depends(project),
    text: str = Form(""),
    mid: int = Form(0),
    op_id: Annotated[UUID | None, Form()] = None,
):
    pid = p["id"]
    if not Path(p["root_path"]).is_dir():
        raise HTTPException(400, "Нет каталога проекта")
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        if mid:
            row = c.execute(
                "SELECT text FROM messages WHERE project_id=? AND id=?", (pid, mid)
            ).fetchone()
            if not row:
                raise HTTPException(404)
            text = row[0]
        text = clean(text)
        if op_id:
            previous = c.execute(
                "SELECT text FROM decisions WHERE project_id=? AND op_id=?",
                (pid, str(op_id)),
            ).fetchone()
        else:
            previous = c.execute(
                "SELECT text FROM decisions WHERE project_id=? AND exported=0 AND text=?",
                (pid, text),
            ).fetchone()
        if previous and previous["text"] != text:
            raise HTTPException(409, "Идентификатор операции уже использован")
        if not previous:
            did = c.execute(
                "INSERT INTO decisions(project_id,text,op_id,exported) VALUES(?,?,?,0)",
                (pid, text, str(op_id or uuid4())),
            ).lastrowid
    if not previous:
        emit("decision_added", pid, decision_id=did)
    return log(request, p)


@router.get("/blockers")
def blockers(request: Request, p=Depends(project)):
    with connect() as c:
        rows = c.execute(
            "SELECT * FROM blockers WHERE project_id=? AND closed=0 ORDER BY id DESC",
            (p["id"],),
        ).fetchall()
    return render(request, p, "blockers", rows=rows)


@router.post("/blockers")
def add(request: Request, text: str = Form(), p=Depends(project)):
    with connect() as c:
        c.execute(
            "INSERT INTO blockers(project_id,text) VALUES(?,?)", (p["id"], clean(text))
        )
    return blockers(request, p)


@router.post("/blockers/{bid}/close")
def close(request: Request, bid: int, p=Depends(project)):
    with connect() as c:
        if not c.execute(
            "UPDATE blockers SET closed=1 WHERE project_id=? AND id=?", (p["id"], bid)
        ).rowcount:
            raise HTTPException(404)
    return blockers(request, p)
