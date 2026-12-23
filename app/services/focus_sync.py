import re
from datetime import date
from pathlib import Path

import yaml

from app.db import WORK_STATUSES

START = "<!-- PROJECTDESK:FOCUS:START -->"
END = "<!-- PROJECTDESK:FOCUS:END -->"
FIELDS = {
    "статус": "work_status",
    "status": "work_status",
    "work_status": "work_status",
    "текущая задача": "current_task",
    "current_task": "current_task",
    "следующий шаг": "next_step",
    "next_step": "next_step",
    "дедлайн": "due_date",
    "deadline": "due_date",
    "due_date": "due_date",
}


def _normalize(value: str) -> str:
    return value.casefold().replace("ё", "е").replace("_", " ").replace("-", " ")


STATUSES = {
    _normalize(alias): key
    for key, label in WORK_STATUSES.items()
    for alias in (key, label)
}
STATUSES["waiting for client"] = "waiting_client"


def _fallback(text: str):
    front = re.match(r"^---[ \t]*\n(.*?)^---[ \t]*$", text, re.MULTILINE | re.DOTALL)
    if front:
        try:
            # Read scalar text without constructing objects or coercing dates.
            data = yaml.compose(front[1], Loader=yaml.SafeLoader)
        except (yaml.YAMLError, RecursionError):
            data = None
        if isinstance(data, yaml.MappingNode):
            for key, value in data.value:
                if isinstance(key, yaml.ScalarNode) and value.tag in {
                    "tag:yaml.org,2002:str",
                    "tag:yaml.org,2002:timestamp",
                }:
                    yield key.value, value.value
        text = text[front.end() :]

    heading = None
    fence = None
    for line in text.splitlines():
        line = line.strip()
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = None
        elif line.startswith(("```", "~~~")):
            fence = line[:3]
            heading = None
        elif line.startswith("#"):
            heading = line[3:].strip() if line.startswith("## ") else None
        elif heading and line:
            if not line.startswith(("<!--", "---")):
                yield heading, re.sub(r"^[-*+]\s+", "", line)
            heading = None


def parse_focus(text: str) -> dict[str, str]:
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    if START in text or END in text:
        _, start, tail = text.partition(START)
        block, end, _ = tail.partition(END)
        if not start or not end or START in block:
            return {}
        pairs = (line.split(":", 1) for line in block.splitlines() if ":" in line)
    else:
        pairs = _fallback(text)

    fields = {}
    for key, raw in pairs:
        field = FIELDS.get(key.strip().casefold())
        if not field or field in fields:
            continue
        if not raw.strip():
            continue
        value = " ".join(raw.strip().splitlines()[0].split())
        if field == "work_status":
            value = STATUSES.get(_normalize(value))
        elif field == "due_date":
            try:
                if date.fromisoformat(value).isoformat() != value:
                    continue
            except ValueError:
                continue
        if value:
            fields[field] = value[:250]
    return fields


def read_focus(status_file: str) -> tuple[dict[str, str], str]:
    if not status_file:
        return {}, "STATUS.md не найден"
    try:
        text = Path(status_file).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}, "STATUS.md не найден"
    except (OSError, ValueError):
        return {}, "Не удалось прочитать STATUS.md"
    # Ручное обновление БД требует явной границы между задачами и техотчётом.
    fields = parse_focus(text) if START in text and END in text else {}
    if not fields:
        return {}, "Блок фокуса в STATUS.md не найден. Заполните поля вручную."
    return fields, ""
