import os
import shutil
import tempfile
import zipfile
import zlib
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile

from app.db import project, render
from app.services.events import emit

router = APIRouter()


@router.get("/files")
def files(request: Request, p=Depends(project), notice: str = ""):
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
def upload(request: Request, file: UploadFile, p=Depends(project)):
    name = file.filename or ""
    if (
        not name
        or Path(name).name != name
        or name.lower().startswith(".pd-upload-")
        or Path(name).is_reserved()
        or name.endswith((" ", "."))
        or any(x in name for x in ':\\/<>|?*"')
    ):
        raise HTTPException(400, "Недопустимое имя файла")
    if not Path(p["root_path"]).is_dir():
        raise HTTPException(400, "Нет каталога проекта")
    root = Path(p["downloads_path"]).resolve()
    folder = root / date.today().strftime("%Y-%m")
    if folder.resolve().parent != root:
        raise HTTPException(400, "Недопустимый каталог")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=folder, prefix=".pd-upload-", delete=False
        ) as out:
            temp = Path(out.name)
            shutil.copyfileobj(file.file, out)
        if file.size is not None and temp.stat().st_size != file.size:
            raise HTTPException(400, "Файл загружен не полностью")
        notice = validate_upload(temp, name)
        try:
            if os.name == "nt":
                os.rename(temp, target)
            else:
                os.link(temp, target)
        except FileExistsError as e:
            raise HTTPException(409, "Файл уже существует. Выберите другое имя.") from e
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    emit("file_received", p["id"], path=target)
    return files(request, p, notice)


def validate_upload(temp, name):
    notice = "Файл сохранён"
    if name.lower().endswith(".zip"):
        try:
            with zipfile.ZipFile(temp) as archive:
                if sum(i.file_size for i in archive.infolist()) > 2**30:
                    raise HTTPException(413, "Распакованный ZIP больше 1 ГиБ")
                if archive.testzip() is not None:
                    raise zipfile.BadZipFile()
        except (
            zipfile.BadZipFile,
            RuntimeError,
            zlib.error,
            EOFError,
            OSError,
            ValueError,
        ) as e:
            raise HTTPException(400, "ZIP повреждён или не поддерживается") from e
        notice = "ZIP проверен и сохранён"
    return notice
