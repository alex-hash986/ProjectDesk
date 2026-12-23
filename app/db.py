import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException
from fastapi.templating import Jinja2Templates

BASE = Path(__file__).resolve().parent
load_dotenv(BASE.parent / ".env")
DB = Path(os.getenv("PROJECTDESK_DB", BASE.parent / "data/projectdesk.sqlite3"))
templates = Jinja2Templates(directory=BASE / "templates")
WORK_STATUSES = {
    "in_progress": "В работе",
    "waiting_client": "Ждём клиента",
    "paused": "На паузе",
    "done": "Готово",
}


@contextmanager
def connect():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    try:
        with c:
            yield c
    finally:
        c.close()


def add_project(
    c,
    name,
    slug,
    root_path,
    client_name,
    downloads_path="",
    status_file="",
    decisions_file="",
):
    root = Path(root_path).resolve()
    paths = [
        str((root / (v or default)).resolve())
        for v, default in zip(
            [downloads_path, status_file, decisions_file],
            ["downloads", "STATUS.md", "docs/DECISIONS.md"],
        )
    ]
    c.execute(
        "INSERT INTO projects(name,slug,root_path,client_name,downloads_path,status_file,decisions_file) VALUES(?,?,?,?,?,?,?)",
        (name, slug, str(root), client_name, *paths),
    )


def init():
    DB.parent.mkdir(exist_ok=True, parents=True)
    with connect() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY,name TEXT,slug TEXT UNIQUE,root_path TEXT,downloads_path TEXT,status_file TEXT,decisions_file TEXT,client_name TEXT,is_active INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,project_id INTEGER REFERENCES projects,text TEXT,selected INTEGER DEFAULT 0,fresh INTEGER DEFAULT 1,created TEXT DEFAULT (datetime('now','localtime')));
        CREATE TABLE IF NOT EXISTS project_links(
            id INTEGER PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            url TEXT NOT NULL, category TEXT NOT NULL, comment TEXT NOT NULL,
            created TEXT NOT NULL DEFAULT (datetime('now','localtime')),
            UNIQUE(project_id,url)
        );
        CREATE TABLE IF NOT EXISTS turns(id INTEGER PRIMARY KEY,project_id INTEGER REFERENCES projects,question TEXT,answer TEXT,kind TEXT,created TEXT DEFAULT (datetime('now','localtime')));
        CREATE TABLE IF NOT EXISTS blockers(id INTEGER PRIMARY KEY,project_id INTEGER REFERENCES projects,text TEXT,closed INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY,project_id INTEGER REFERENCES projects,text TEXT,created TEXT DEFAULT (datetime('now','localtime')));
        """)
        c.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in c.execute("PRAGMA table_info(projects)")}
        for name, definition in {
            "work_status": (
                "TEXT NOT NULL DEFAULT 'in_progress' "
                "CHECK(work_status IN ('in_progress','waiting_client','paused','done'))"
            ),
            "current_task": "TEXT NOT NULL DEFAULT ''",
            "next_step": "TEXT NOT NULL DEFAULT ''",
            "due_date": "TEXT NOT NULL DEFAULT ''",
            "focus_updated_at": "TEXT",
            "tg_chat_id": "TEXT",
        }.items():
            if name not in columns:
                c.execute(f"ALTER TABLE projects ADD COLUMN {name} {definition}")
        columns = {row["name"] for row in c.execute("PRAGMA table_info(messages)")}
        if "external_message_id" not in columns:
            c.execute("ALTER TABLE messages ADD COLUMN external_message_id TEXT")
        if "attachment_saved" not in columns:
            c.execute(
                "ALTER TABLE messages ADD COLUMN attachment_saved INTEGER NOT NULL DEFAULT 0"
            )
            # Раньше успешную загрузку отмечали только в последней строке.
            # Не ищем файл по пути: пользователь мог уже переместить его.
            c.execute(
                """UPDATE messages SET attachment_saved=1
                   WHERE external_message_id IS NOT NULL AND
                   (text LIKE '[Файл: %]' OR text LIKE '%' || char(10) || '[Файл: %]')"""
            )
        if "sender_direction" not in columns:
            c.execute(
                "ALTER TABLE messages ADD COLUMN sender_direction TEXT DEFAULT 'in'"
            )
        c.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS telegram_messages "
            "ON messages(project_id,external_message_id) WHERE external_message_id IS NOT NULL"
        )
        c.execute(
            "CREATE INDEX IF NOT EXISTS chat_flags ON messages(project_id,fresh,selected)"
        )
        columns = {row["name"] for row in c.execute("PRAGMA table_info(decisions)")}
        if "op_id" not in columns:
            c.execute("ALTER TABLE decisions ADD COLUMN op_id TEXT")
            # Legacy rows were already appended by the old writer.
            c.execute(
                "ALTER TABLE decisions ADD COLUMN exported INTEGER NOT NULL DEFAULT 1"
            )
        c.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS decision_ops ON decisions(project_id,op_id)"
        )
        if not c.execute("SELECT 1 FROM projects").fetchone():
            seed = BASE / "seed.json"
            if seed.is_file():
                add_project(c, **json.loads(seed.read_text(encoding="utf-8")))
            else:
                root = DB.parent / "demo"
                root.mkdir(exist_ok=True)
                add_project(c, "Демо", "demo", root, "Пример клиента")


def project(project_id: int):
    with connect() as c:
        row = c.execute(
            "SELECT * FROM projects WHERE id=? AND is_active=1", (project_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Проект не найден")
        return dict(row)


def read_md(path):
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ""


def render(request, p, part, **data):
    return templates.TemplateResponse(
        request=request, name=f"partials/{part}.html", context=dict(p=p, **data)
    )


def clean(value):
    if not value.strip():
        raise HTTPException(400, "Введите текст")
    return value.strip()
