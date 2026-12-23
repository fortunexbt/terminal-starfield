"""How much may be sent right now?

ssh hides congestion: writes succeed long after the line is full, and the picture falls seconds
behind. The only honest measure is the terminal itself. After each frame we ask it for the cursor
position (`CSI 6 n`). The answer arrives when everything before it has been drawn, so every answer
says how many bytes got through and how long they waited.
"""

from __future__ import annotations

from collections import deque
from typing import Deque, Optional, Tuple

PROBE = "\x1b[6n"
FASTEST = 6_000_000.0            # bytes per second; past this the budget stops mattering
SLOWEST = 1_500.0


class Pacer:
    """Finds the rate the line can carry with about 50 ms of queue, and turns it into frame budgets."""

    def __init__(self, ceiling: float = 0.0, start: float = 400_000.0) -> None:
        self.ceiling = float(ceiling) if ceiling > 0 else FASTEST
        self.rate = min(start, self.ceiling)
        self.probes: Deque[Tuple[float, int]] = deque()
        self.sent = self.acked = 0
        self.best_trip: Optional[float] = None
        self.best_age = 0.0
        self.trip = 0.0
        self.delivered = 0.0            # measured bytes per second
        self.last_ack: Optional[Tuple[float, int]] = None
        self.answers = 0
        self.held_back = 0.0            # last time the rate was cut
        self.starting = True

    @property
    def blind(self) -> bool:
        """The terminal has never answered."""
        return self.answers == 0

    @property
    def waiting(self) -> int:
        return self.sent - self.acked

    def budget(self, now: float, frame: float) -> int:
        """Bytes the next frame may use. 0 means send nothing yet."""
        if self.blind:
            # Nothing is known, so send modest frames and stop altogether if answers never catch up.
            if len(self.probes) > 90:
                self.probes.clear()
            return max(1200, int(min(self.rate, self.ceiling) * frame))
        slack = (self.best_trip or 0.0) + 0.05 + frame
        room = self.rate * slack - self.waiting
        return max(0, int(min(room, self.rate * frame * 1.6)))

    def wrote(self, now: float, size: int) -> None:
        self.sent += size
        self.probes.append((now, self.sent))

    def answered(self, now: float, limited: bool = True) -> None:
        """One cursor report came back. `limited` says the last frame wanted more than its budget."""
        if not self.probes:
            return
        then, position = self.probes.popleft()
        self.answers += 1
        trip = now - then
        self.trip = trip if self.answers == 1 else self.trip + (trip - self.trip) * 0.3
        if self.best_trip is None or trip < self.best_trip or now - self.best_age > 12.0:
            self.best_trip, self.best_age = trip, now
        if self.last_ack is not None and now - self.last_ack[0] > 0.004:
            pace = (position - self.last_ack[1]) / (now - self.last_ack[0])
            self.delivered = pace if not self.delivered else self.delivered + (pace - self.delivered) * 0.25
            self.last_ack = (now, position)
        elif self.last_ack is None:
            self.last_ack = (now, position)
        self.acked = max(self.acked, position)
        queue = trip - self.best_trip
        if queue > 0.09 and now - self.held_back > max(0.12, trip):
            # Behind. What was delivered while the queue was full is what the line can do.
            self.starting = False
            self.held_back = now
            self.rate = max(SLOWEST, min(self.rate * 0.85, self.delivered * 0.92 if self.delivered else self.rate * 0.6))
        elif queue < 0.04 and limited:
            self.rate *= 1.35 if self.starting else 1.03
        self.rate = min(self.rate, self.ceiling)


class Line:
    """A connection of known speed. Bytes wait in it, and what has not arrived is latency.

    `room()` is what a frame may cost without the queue growing past `slack` seconds.
    """

    def __init__(self, bytes_per_second: float, slack: float = 0.05) -> None:
        self.rate, self.slack = float(bytes_per_second), slack
        self.queued = 0.0

    def tick(self, seconds: float) -> None:
        self.queued = max(0.0, self.queued - self.rate * seconds)

    def room(self, seconds: float) -> int:
        """Budget for one frame of this duration."""
        return max(0, int(self.rate * (self.slack + seconds) - self.queued))

    @property
    def clear(self) -> bool:
        return self.queued <= 0.0

    def send(self, size: int) -> None:
        self.queued += size
