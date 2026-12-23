import asyncio
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile

from app.db import project, render
from app.services.events import emit
from app.services.file_storage import publish, stage, validate_upload

router = APIRouter()


@router.get("/files")
async def files(request: Request, p=Depends(project)):
    return await asyncio.to_thread(file_list, request, p)


def file_list(request, p, notice=""):
    root = Path(p["downloads_path"])
    rows = sorted(
        [
            f.relative_to(root).as_posix()
            for f in root.rglob("*")
            if not f.name.startswith(".pd-upload-") and f.is_file()
        ],
        reverse=True,
    )
    return render(request, p, "files", rows=rows, notice=notice)


@router.post("/files")
async def upload(request: Request, file: UploadFile, p=Depends(project)):
    return await asyncio.to_thread(save_upload, request, file, p)


def save_upload(request, file, p):
    name = file.filename or ""
    temp = stage(p, name)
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
    return file_list(request, p, notice)
