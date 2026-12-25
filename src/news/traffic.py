"""One household process. Reserve before I/O, charge received bytes for a full minute."""

import time
import threading
from contextlib import contextmanager
from collections import Counter, deque
from dataclasses import dataclass

from src.config import settings
from src.operations.lifecycle import disk_status


@dataclass
class Transfer:
    received: int = 0


class PullBudget:
    def __init__(self):
        self.lock = threading.Lock()
        self.history = deque()
        self.reserved = 0
        self.active = 0
        self.total = Counter()
        self.deferred = Counter()

    def _used(self):
        cutoff = time.monotonic() - 60
        while self.history and self.history[0][0] <= cutoff:
            self.history.popleft()
        return self.reserved + sum(size for _, size in self.history)

    @staticmethod
    def limit():
        return int(min(5, (settings.measured_wan_mbps or 1000) * 0.01) * 7_500_000)

    def status(self):
        with self.lock:
            return dict(
                bytes_per_minute=self.limit(),
                reserved_or_used=self._used(),
                active=self.active,
                received=dict(self.total),
                deferred=dict(self.deferred),
            )

    @contextmanager
    def pull(self, adapter, maximum):
        from src.news.http import PublicFetchError

        if settings.offline or disk_status()["paused"]:
            raise PublicFetchError("BACKGROUND_PULL_DISABLED")
        transfer = Transfer()
        with self.lock:
            if self.active >= 2 or maximum + self._used() > self.limit():
                self.deferred[adapter] += 1
                raise PublicFetchError("HOUSEHOLD_PULL_BUDGET", retry_after=60)
            self.reserved += maximum
            self.active += 1
        try:
            yield transfer
        finally:
            with self.lock:
                self.active -= 1
                self.reserved -= maximum
                if transfer.received:
                    self.total[adapter] += transfer.received
                    self.history.append((time.monotonic(), transfer.received))


household = PullBudget()
