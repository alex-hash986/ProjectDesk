import re
from pathlib import Path

from app.db import connect, read_md


def recent_decisions(path):
    if not path:
        return ""
    text = re.sub(r"(?m)^<!-- op_id: [\da-f-]+ -->\n?", "", read_md(path))
    entries = re.split(r"(?m)(?=^## )", text)
    if len(entries) > 1:
        entries = entries[1:]
    return "".join(entries[-10:]).strip()[-6000:]


def build_context(p):
    status = "(STATUS.md не найден)"
    if p["status_file"]:
        try:
            status = Path(p["status_file"]).read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            pass
    decisions = recent_decisions(p["decisions_file"])
    with connect() as c:
        rows = c.execute(
            """SELECT created, sender_direction, text FROM messages
               WHERE project_id=? AND selected=1 ORDER BY created, id""",
            (p["id"],),
        )
        messages = "\n".join(
            f"- [{row['created']}] {row['sender_direction']}: "
            + row["text"].replace("\n", "\n  ")
            for row in rows
        )
    return (
        f"# Контекст проекта: {p['name']}\n\n"
        f"## Актуальный статус (STATUS.md)\n{status.rstrip()}\n\n"
        f"## Последние решения (DECISIONS.md)\n{decisions or '(решений нет)'}\n\n"
        f"## Выбранные сообщения клиента\n{messages or '(сообщения не выбраны)'}\n"
    )
