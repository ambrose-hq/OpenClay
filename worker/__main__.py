"""Idle until the job runner is implemented."""

import logging
import signal
from threading import Event

from shared.db import engine

stop = Event()
signal.signal(signal.SIGTERM, lambda *_: stop.set())
with engine.connect() as conn:
    conn.exec_driver_sql("SELECT 1")
logging.getLogger(__name__).warning("Worker connected. Waiting for shutdown.")
stop.wait()
