import re
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response

from app.db import connect, project, render

router = APIRouter()
LINK_CATEGORIES = {
    "other": "Другое",
    "competitors": "Конкурент",
    "clients": "Клиент",
    "tech": "Тех/API",
}
URL = re.compile(
    r"""(?<![\w@])(?:https?://|www\.|t\.me/)[^\s<>"'«»“”\\]+""", re.IGNORECASE
)


def extract_urls(text):
    urls = []
    for match in URL.finditer(text):
        url = match.group().rstrip(".,;:!?…")
        while url.endswith((")", "]", "}")):
            closing = url[-1]
            opening = {")": "(", "]": "[", "}": "{"}[closing]
            if url.count(closing) <= url.count(opening):
                break
            url = url[:-1]
        if not url.lower().startswith(("http://", "https://")):
            url = "https://" + url
        try:
            if urlsplit(url).hostname and url not in urls:
                urls.append(url)
        except ValueError:
            continue
    return urls


def registry(pid):
    with connect() as c:
        return c.execute(
            "SELECT * FROM project_links WHERE project_id=? ORDER BY id DESC", (pid,)
        ).fetchall()


def panel(request, p, notice=""):
    return render(
        request,
        p,
        "links",
        rows=registry(p["id"]),
        categories=LINK_CATEGORIES,
        notice=notice,
    )


@router.get("/links")
def links(request: Request, p=Depends(project)):
    return panel(request, p)


@router.post("/links")
def save_link(
    request: Request,
    mid: int = Form(),
    url: str = Form(),
    category: str = Form("other"),
    p=Depends(project),
):
    if category not in LINK_CATEGORIES:
        raise HTTPException(400, "Недопустимая категория ссылки")
    with connect() as c:
        message = c.execute(
            "SELECT text FROM messages WHERE project_id=? AND id=?", (p["id"], mid)
        ).fetchone()
        if not message:
            raise HTTPException(404, "Сообщение не найдено")
        if url not in extract_urls(message["text"]):
            raise HTTPException(400, "Ссылки нет в сообщении")
        comment = " ".join(URL.sub(" ", message["text"]).split()).strip(" .,:;—-()")[
            :160
        ]
        c.execute(
            """INSERT INTO project_links(project_id,url,category,comment) VALUES(?,?,?,?)
               ON CONFLICT(project_id,url) DO UPDATE SET
               category=excluded.category, comment=excluded.comment""",
            (p["id"], url, category, comment),
        )
    return panel(request, p, "Ссылка сохранена")


@router.get("/links.md")
def export_links(p=Depends(project)):
    lines = ["# Ссылки", ""]
    for row in registry(p["id"]):
        lines.append(
            f"- {row['created']} · {LINK_CATEGORIES[row['category']]} · <{row['url']}>"
        )
        if row["comment"]:
            comment = re.sub(r"([\\\x60*_{}\[\]()<>#!|])", r"\\\1", row["comment"])
            lines.append(f"  {comment}")
    return Response(
        "\n".join(lines) + "\n",
        media_type="text/markdown",
        headers={"Content-Disposition": 'attachment; filename="links.md"'},
    )
