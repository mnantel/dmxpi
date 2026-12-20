"""How evenly something happens: for finding where a frame was late."""
import time


class Pace:
    """Counts events and remembers the longest wait between two, and how many waits ran long."""

    def __init__(self, late):
        self.late_after = late      # seconds: a wait longer than this counts as late
        self.reset()
        self.last = None

    def reset(self):
        self.count, self.worst, self.late, self.since = 0, 0.0, 0, time.monotonic()

    def mark(self, now=None):
        now = time.monotonic() if now is None else now
        if self.last is not None:
            gap = now - self.last
            self.worst = max(self.worst, gap)
            self.late += gap > self.late_after
        self.last, self.count = now, self.count + 1

    def report(self):
        secs = max(time.monotonic() - self.since, 1e-3)
        out = {"per_second": round(self.count / secs, 1), "worst_ms": round(1000 * self.worst), "late": self.late, "seconds": round(secs)}
        self.reset()
        return out
