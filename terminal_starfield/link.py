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
OPENING = 3_000                  # bytes in the first frame, which measures the line
MUTE = 3.0                       # seconds without any answer before giving up on getting one
LEAST = 300                      # a frame smaller than this is not worth sending


class Pacer:
    """Finds the rate the line can carry with about 50 ms of queue, and turns it into frame budgets."""

    def __init__(self, ceiling: float = 0.0, start: float = 400_000.0) -> None:
        self.ceiling = float(ceiling) if ceiling > 0 else FASTEST
        self.rate = min(start, self.ceiling)
        self.probes: Deque[Tuple[float, int]] = deque()
        self.sent = self.acked = 0
        self.best_trip: Optional[float] = None
        self.window, self.older, self.newer = 0.0, 1e9, 1e9
        self.trip = 0.0
        self.delivered = 0.0            # measured bytes per second
        self.last_ack: Optional[Tuple[float, int]] = None
        self.answers = 0
        self.held_back = 0.0            # last time the rate was cut
        self.starting = True
        self.credit, self.asked = 0.0, 0.0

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
            # Nothing is known yet. One small frame goes out and its answer says how to go on: sending more
            # first would put seconds of picture into a slow line that can never be taken back.
            if not self.probes:
                return OPENING
            if now - self.probes[0][0] < MUTE:
                return 0
            return max(1200, int(self.rate * frame))      # a terminal that never answers
        # On a very slow line the share of a single frame is too small to draw anything with. Skipped frames
        # save theirs up, so the picture updates less often instead of stopping.
        self.credit = min(self.credit + self.rate * max(0.0, now - self.asked), max(self.rate * frame * 1.6, LEAST * 2.0))
        self.asked = now
        slack = (self.best_trip or 0.0) + 0.05 + frame
        room = max(self.rate * slack, LEAST * 2.0) - self.waiting
        return max(0, int(min(room, self.credit)))

    def wrote(self, now: float, size: int) -> None:
        self.sent += size
        self.credit -= size
        self.probes.append((now, self.sent))

    def answered(self, now: float, limited: bool = True) -> None:
        """One cursor report came back. `limited` says the last frame wanted more than its budget."""
        if not self.probes:
            return
        then, position = self.probes.popleft()
        self.answers += 1
        trip = now - then
        if self.answers == 1:
            self.rate = min(self.ceiling, max(SLOWEST, 1.5 * position / max(trip, 0.002)))
        self.trip = trip if self.answers == 1 else self.trip + (trip - self.trip) * 0.3
        # The shortest trip of this window and the last, so one busy moment cannot become the baseline.
        if now - self.window > 10.0:
            self.window, self.older, self.newer = now, self.newer, trip
        self.newer = min(self.newer, trip)
        self.best_trip = min(self.older, self.newer)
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

