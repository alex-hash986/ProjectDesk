import argparse
from pathlib import Path

from app.db import add_project, connect, init

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ["name", "slug", "root_path", "client_name"]:
        parser.add_argument(key)
    for key in ["downloads_path", "status_file", "decisions_file"]:
        parser.add_argument("--" + key, default="")
    args = parser.parse_args()
    if not Path(args.root_path).is_dir():
        parser.error("Нет каталога проекта")
    init()
    with connect() as c:
        add_project(c, **vars(args))
