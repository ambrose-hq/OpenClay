import logging
import signal
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from shared.db import engine, workers
from worker.engine import work_one

stop = Event()
signal.signal(signal.SIGTERM, lambda *_: stop.set())
log = logging.getLogger(__name__)


def consume():
    while not stop.is_set():
        try:
            with Session(engine) as db, db.begin():
                worked = work_one(db)
            if not worked:
                stop.wait(1)
        except SQLAlchemyError:
            # Never log bound SQL parameters or provider responses.
            log.error("Database operation failed. Retrying in five seconds.")
            stop.wait(5)


with ThreadPoolExecutor(max_workers=workers) as pool:
    tasks = [pool.submit(consume) for _ in range(workers)]
    for task in tasks:
        task.result()
