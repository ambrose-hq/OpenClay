import logging
import signal
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from shared.db import engine, workers
from shared.provider_runtime import clear_expired
from worker.automatic import tick_automatic
from worker.emails import send_one
from worker.engine import work_one
from worker.invite_requests import forget_old
from worker.notifications import deliver_one
from worker.replies import check_one
from worker.schedule import tick
from worker.webhooks import deliver_one as deliver_webhook

stop = Event()
signal.signal(signal.SIGTERM, lambda *_: stop.set())
log = logging.getLogger(__name__)


def consume(process, idle=1):
    while not stop.is_set():
        try:
            with Session(engine) as db, db.begin():
                worked = process(db)
            if not worked:
                stop.wait(idle)
        except SQLAlchemyError:
            # Never log bound SQL parameters or provider responses.
            log.error("Database operation failed. Retrying in five seconds.")
            stop.wait(5)
        except Exception as error:
            # A dead thread would silently stop this work for every workspace.
            log.error("%s failed: %s", process.__name__, type(error).__name__)
            stop.wait(5)


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=workers + 10) as pool:
        tasks = [pool.submit(consume, work_one) for _ in range(workers)]
        tasks.append(pool.submit(consume, deliver_one))
        tasks.append(pool.submit(consume, deliver_webhook))
        tasks.append(pool.submit(consume, tick))
        tasks.append(pool.submit(consume, tick_automatic))
        tasks.append(pool.submit(consume, clear_expired, 300))
        tasks.append(pool.submit(consume, forget_old, 3600))
        # Two, so one slow mail server does not hold up every other workspace.
        tasks += [pool.submit(consume, send_one) for _ in range(2)]
        tasks += [pool.submit(consume, check_one, 30) for _ in range(2)]
        for task in tasks:
            task.result()
