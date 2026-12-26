"""Console progress for the AI speaker: stages, monotonic percentages, heartbeat."""
import re
import time
from typing import Callable, Optional

HEARTBEAT_S = 30.0
PREFIX = "    [ai] "

_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_RATIO_RE = re.compile(r"\[\s*(\d+)\s*/\s*(\d+)\s*\]")


def parse_percent(line: str) -> Optional[float]:
    """Return a value in 0..100 found in ``line`` ("37%|", "37 %", "[37/100]"), else None."""
    if not isinstance(line, str):
        return None
    m = _PERCENT_RE.search(line)
    if m:
        value = float(m.group(1))
    else:
        m = _RATIO_RE.search(line)
        if not m:
            return None
        total = int(m.group(2))
        if total <= 0:
            return None
        value = int(m.group(1)) * 100.0 / total
    if value != value or value < 0 or value > 100:
        return None
    return value


class ProgressReporter:
    """Prints stage lines, non-decreasing percentages and a 30 s elapsed-time heartbeat."""

    def __init__(self, printer: Callable[[str], None] = print,
                 clock: Callable[[], float] = time.monotonic):
        self._print = printer
        self._clock = clock
        self._start = clock()
        self._last_output = self._start
        self._last_percent = -1.0

    def _emit(self, text: str, now: Optional[float] = None) -> None:
        self._last_output = self._clock() if now is None else now
        self._print(PREFIX + text)

    def stage(self, name: str) -> None:
        self._emit(name)

    def feed_line(self, line: str) -> None:
        pct = parse_percent(line)
        if pct is None or pct <= self._last_percent:
            return
        self._last_percent = pct
        self._emit(f"  {pct:.0f}%")

    def heartbeat(self, now: float) -> None:
        """Print the elapsed time if nothing was printed for 30 s."""
        if now - self._last_output >= HEARTBEAT_S:
            self._emit(f"still working... {int(now - self._start)} s", now)
