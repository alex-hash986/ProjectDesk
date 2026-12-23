import os
import re
import tempfile
import zipfile
import zlib
from itertools import count
from pathlib import Path

from fastapi import HTTPException

INBOX = "_inbox"
CATEGORIES = {
    INBOX: "На разбор",
    "competitors": "Конкуренты",
    "clients": "Клиенты",
    "docs": "Услуги и документы",
    "tech": "Техподдержка и API",
    "media": "Медиа",
}
MONTH = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")


def check_name(name):
    if (
        not name
        or any(ord(ch) < 32 for ch in name)
        or Path(name).name != name
        or name.lower().startswith(".pd-upload-")
        or Path(name).is_reserved()
        or name.endswith((" ", "."))
        or any(x in name for x in ':\\/<>|?*"')
    ):
        raise HTTPException(400, "Недопустимое имя файла")


def downloads(p):
    # При регистрации проекта путь уже приведён к абсолютному виду.
    root = Path(p["downloads_path"])
    if root.resolve() != root:
        raise HTTPException(400, "Недопустимый каталог загрузок")
    return root


def folder(p, category, *, source=False):
    if category not in CATEGORIES and not (source and MONTH.fullmatch(category)):
        raise HTTPException(400, "Недопустимая категория")
    if not Path(p["root_path"]).is_dir():
        raise HTTPException(400, "Нет каталога проекта")
    path = downloads(p) / category
    if path.is_symlink() or path.resolve() != path:
        raise HTTPException(400, "Недопустимый каталог")
    if not source:
        path.mkdir(parents=True, exist_ok=True)
    return path


def stage(p, name, category=INBOX):
    check_name(name)
    with tempfile.NamedTemporaryFile(
        dir=folder(p, category), prefix=".pd-upload-", delete=False
    ) as tmp:
        return Path(tmp.name)


def transfer(source, target, *, unique=False):
    # Оба способа исключают замену даже при одновременной записи.
    for i in count():
        dest = target if not i else target.with_stem(f"{target.stem} ({i})")
        try:
            if os.name == "nt":
                os.rename(source, dest)
            else:
                os.link(source, dest)
                source.unlink()
            return dest
        except FileExistsError as exc:
            if not unique:
                raise HTTPException(
                    409, "В этой папке уже есть файл с таким именем."
                ) from exc


def publish(temp, name, *, unique=False):
    check_name(name)
    return transfer(temp, temp.parent / name, unique=unique)


def move_file(p, source, name, category):
    check_name(name)
    current = folder(p, source, source=True) / name
    if current.is_symlink() or current.resolve() != current:
        raise HTTPException(400, "Недопустимый путь файла")
    if not current.is_file():
        raise HTTPException(404, "Файл не найден")
    if source == category:
        raise HTTPException(400, "Выберите другую категорию")
    target = folder(p, category) / name
    return transfer(current, target)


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
