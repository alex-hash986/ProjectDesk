import logging
from collections import defaultdict

handlers = defaultdict(list)


def subscribe(event, handler):
    handlers[event].append(handler)


def emit(event, project_id, **data):
    for handler in tuple(handlers[event]):
        try:
            handler(project_id=project_id, **data)
        except Exception:
            logging.getLogger(__name__).exception("Ошибка обработчика %s", event)
