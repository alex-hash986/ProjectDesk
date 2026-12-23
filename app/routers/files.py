import asyncio
import os
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile

from app.db import project, render
from app.services.events import emit
from app.services.file_storage import (
    CATEGORIES,
    INBOX,
    MONTH,
    downloads,
    move_file,
    publish,
    stage,
    validate_upload,
)

router = APIRouter()


@router.get("/files")
async def files(request: Request, p=Depends(project)):
    return await asyncio.to_thread(file_list, request, p)


def file_list(request, p, notice="", active=INBOX):
    root = downloads(p)
    groups = {key: [] for key in CATEGORIES}
    legacy = []
    for base, dirs, names in os.walk(root):
        path = Path(base)
        dirs[:] = [d for d in dirs if (path / d).resolve() == path / d]
        source = path.relative_to(root).as_posix()
        for name in names:
            file = path / name
            if (
                name.lower().startswith(".pd-upload-")
                or file.is_symlink()
                or not file.is_file()
            ):
                continue
            if source in groups:
                groups[source].append(name)
            else:
                legacy.append(
                    (
                        file.relative_to(root).as_posix(),
                        source if MONTH.fullmatch(source) else None,
                        name,
                    )
                )
    for names in groups.values():
        names.sort(key=str.casefold)
    return render(
        request,
        p,
        "files",
        categories=CATEGORIES,
        groups=groups,
        legacy=sorted(legacy, reverse=True),
        active=active,
        notice=notice,
    )


@router.post("/files/move")
def move(
    request: Request,
    source: str = Form(),
    name: str = Form(),
    category: str = Form(),
    p=Depends(project),
):
    move_file(p, source, name, category)
    return file_list(request, p, f"{name} → {CATEGORIES[category]}", source)


@router.post("/files")
async def upload(
    request: Request, file: UploadFile, category: str = Form(INBOX), p=Depends(project)
):
    return await asyncio.to_thread(save_upload, request, file, p, category)


def save_upload(request, file, p, category):
    name = file.filename or ""
    temp = stage(p, name, category)
    try:
        with temp.open("wb") as out:
            shutil.copyfileobj(file.file, out)
        if file.size is not None and temp.stat().st_size != file.size:
            raise HTTPException(400, "Файл загружен не полностью")
        notice = validate_upload(temp, name)
        target = publish(temp, name)
    finally:
        temp.unlink(missing_ok=True)
    emit("file_received", p["id"], path=target)
    return file_list(request, p, notice, category)
