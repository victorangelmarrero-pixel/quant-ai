"""Keep research out of the way of the live paper tests: lowest priority, hourly pause, battery and memory limits."""

from __future__ import annotations

import os
import re
import resource
import subprocess
import time
from collections.abc import Callable
from datetime import datetime


class Cancelled(Exception):
    pass


def hourly_pause(moment: datetime | None = None) -> bool:
    """Minute 58 to minute 5: the hourly paper tests trade then."""
    m = (moment or datetime.now()).minute
    return m >= 58 or m < 5


def battery_low(limit=15) -> bool:
    try:
        text = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    level = re.search(r"(\d+)%", text)
    return "Battery Power" in text and level is not None and int(level[1]) < limit


def free_memory_mb() -> float | None:
    """Free plus reclaimable memory on macOS; None elsewhere."""
    try:
        text = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    page = re.search(r"page size of (\d+)", text)
    if not page:
        return None
    pages = sum(int(re.search(rf"Pages {k}:\s+(\d+)", text)[1]) for k in ("free", "inactive", "speculative"))
    return pages * int(page[1]) / 1e6


def peak_mb() -> float:
    used = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return used / 1e6 if os.uname().sysname == "Darwin" else used / 1e3


class Guard:
    """Call `tick()` often. It blocks while paused and raises Cancelled. Only working time is counted."""

    def __init__(self, control: Callable[[], str | None], on_pause: Callable[[str | None], None] = lambda r: None, *,
                 respect_hours=True, every=1.0, sleep=time.sleep):  # fmt: skip
        self.control, self.on_pause, self.respect_hours = control, on_pause, respect_hours
        self.every, self.sleep = every, sleep
        self.paused, self._last, self._battery, self._low = 0.0, 0.0, 0.0, False
        self.started = time.monotonic()

    def lower_priority(self):
        try:
            os.nice(20)
        except OSError:
            pass  # a sandbox may refuse; the run still works

    @property
    def seconds(self) -> float:
        return time.monotonic() - self.started - self.paused

    def reason(self) -> str | None:
        order = self.control()
        if order == "cancel":
            raise Cancelled
        if order == "pause":
            return "pausado por el usuario"
        if self.respect_hours and hourly_pause():
            return "pausa de cada hora para no estorbar a los bots"
        if time.monotonic() - self._battery > 60:
            self._battery, self._low = time.monotonic(), battery_low()
        return "batería baja" if self._low else None

    def tick(self):
        if time.monotonic() - self._last < self.every:
            return
        began, why, shown = time.monotonic(), self.reason(), None
        while why:
            if why != shown:
                self.on_pause(why)
                shown = why
            self.sleep(2)
            why = self.reason()
        if shown:
            self.paused += time.monotonic() - began
            self.on_pause(None)
        self._last = time.monotonic()

    def parts(self) -> int:
        """Smaller blocks when memory is short."""
        free = free_memory_mb()
        return 1 if free is None or free > 2500 else 2 if free > 1500 else 5
