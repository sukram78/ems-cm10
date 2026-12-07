"""Short HA outages pause control; recovery must replan before resuming writes."""

import logging
import threading
import time
from contextlib import contextmanager

import requests

logger = logging.getLogger(__name__)


class HAUnavailable(requests.RequestException):
    def __init__(self, message, *, pending):
        super().__init__(message)
        self.notification_pending = pending


class HAAvailability:
    def __init__(self, grace_seconds=120, clock=time.monotonic):
        self.grace_seconds = grace_seconds
        self.clock = clock
        self._since = None
        self._generation = 0
        self._lock = threading.RLock()
        self._local = threading.local()

    @property
    def paused(self):
        with self._lock:
            return self._since is not None

    @property
    def pending(self):
        with self._lock:
            return (
                self._since is not None
                and self.clock() - self._since < self.grace_seconds
            )

    def failed(self, error):
        with self._lock:
            self._generation += 1
            if self._since is None:
                self._since = self.clock()
                logger.warning(
                    "HA_CONNECTION_WAIT: pausing control, grace=%ss: %s",
                    self.grace_seconds,
                    error,
                )
        return HAUnavailable(str(error), pending=self.pending)

    def check_write(self):
        if self.paused and not getattr(self._local, "recovery", False):
            raise HAUnavailable(
                "Waiting for Home Assistant and a fresh schedule; write skipped",
                pending=self.pending,
            )

    @contextmanager
    def recovery(self):
        """Only this thread may apply a freshly computed recovery schedule."""
        self._local.recovery = True
        with self._lock:
            generation = self._generation
        try:
            yield generation
        finally:
            self._local.recovery = False

    def recovered(self, generation):
        with self._lock:
            if self._generation != generation:
                return False
            self._since = None
        logger.info("HA_CONNECTION_RECOVERED: fresh schedule applied; control resumed")
        return True


def is_connection_outage(error):
    if isinstance(error, HAUnavailable):
        return False
    if isinstance(error, (requests.ConnectionError, requests.Timeout)):
        return True
    return error.response is not None and error.response.status_code in (502, 503, 504)
