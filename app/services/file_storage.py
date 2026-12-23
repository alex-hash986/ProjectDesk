import os
import tempfile
import zipfile
import zlib
from datetime import date
from itertools import count
from pathlib import Path

from fastapi import HTTPException


def stage(p, name):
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
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=root, prefix=".pd-upload-", delete=False
    ) as tmp:
        return Path(tmp.name)


def publish(temp, name, *, unique=False):
    root = temp.parent
    folder = root / date.today().strftime("%Y-%m")
    if folder.resolve().parent != root:
        raise HTTPException(400, "Недопустимый каталог")
    folder.mkdir(parents=True, exist_ok=True)
    # Переносим проверенный файл под скрытым именем. Конечное имя
    # публикуем без замены даже при одновременной записи другим процессом.
    ready = folder / temp.name
    os.replace(temp, ready)
    try:
        original = folder / name
        for i in count():
            target = original if not i else original.with_stem(f"{original.stem} ({i})")
            try:
                if os.name == "nt":
                    os.rename(ready, target)
                else:
                    os.link(ready, target)
                return target
            except FileExistsError as exc:
                if not unique:
                    raise HTTPException(
                        409, "Файл уже существует. Выберите другое имя."
                    ) from exc
    finally:
        ready.unlink(missing_ok=True)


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
