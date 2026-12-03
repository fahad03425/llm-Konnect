"""
Foreground Contention Tracker for Home Isolation.

Tracks active foreground operations (Chat streaming, Report generation, Ingestion)
so background Home materialization can yield/back off during foreground bursts.
"""

import threading
import time
from contextlib import contextmanager
from typing import Generator

class ForegroundContentionTracker:
    def __init__(self):
        self._lock = threading.RLock()
        self._chat_active = 0
        self._report_active = 0
        self._ingestion_active = 0
        self._last_activity = 0.0

    @contextmanager
    def track_chat(self) -> Generator[None, None, None]:
        with self._lock:
            self._chat_active += 1
            self._last_activity = time.monotonic()
        try:
            yield
        finally:
            with self._lock:
                self._chat_active = max(0, self._chat_active - 1)
                self._last_activity = time.monotonic()

    @contextmanager
    def track_report(self) -> Generator[None, None, None]:
        with self._lock:
            self._report_active += 1
            self._last_activity = time.monotonic()
        try:
            yield
        finally:
            with self._lock:
                self._report_active = max(0, self._report_active - 1)
                self._last_activity = time.monotonic()

    @contextmanager
    def track_ingestion(self) -> Generator[None, None, None]:
        with self._lock:
            self._ingestion_active += 1
            self._last_activity = time.monotonic()
        try:
            yield
        finally:
            with self._lock:
                self._ingestion_active = max(0, self._ingestion_active - 1)
                self._last_activity = time.monotonic()

    def is_busy(self, quiet_window_sec: float = 0.0) -> bool:
        """Returns True if foreground work is actively in flight or finished very recently."""
        with self._lock:
            if self._chat_active > 0 or self._report_active > 0 or self._ingestion_active > 0:
                return True
            if quiet_window_sec > 0 and (time.monotonic() - self._last_activity) < quiet_window_sec:
                return True
            return False

    def get_status(self) -> dict:
        with self._lock:
            return {
                "active_chat": self._chat_active,
                "active_report": self._report_active,
                "active_ingestion": self._ingestion_active,
                "is_busy": self.is_busy(),
            }

foreground_tracker = ForegroundContentionTracker()

