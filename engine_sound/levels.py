"""One second of post-gain PCM from one preview writer. No Qt or audio device."""
from dataclasses import dataclass
import math
from numbers import Integral

import numpy as np

_FLOAT_LIMIT = float(np.finfo(np.float32).max)


@dataclass(frozen=True, eq=False)
class Levels:
    frames: int
    rate: int
    mono: np.ndarray
    rms: float
    peak: float
    highest: float
    rpm: int | None


class PCMFeed:
    """One writer, any number of readers. A new play session gets a new feed.

    The writer never waits for the UI, queues callbacks or retains Output's
    buffers. An odd revision means a write is in progress. Readers skip a
    racing copy and try the newest window on the next display tick.
    """

    STATES = ("starting", "playing", "paused", "stopped", "ended", "error")

    def __init__(self, rate):
        if not isinstance(rate, Integral) or not 1 <= rate <= 384000:
            raise ValueError("Invalid preview sample rate")
        self.rate = int(rate)
        self._ring = np.empty((self.rate, 2), dtype=np.float32)
        self._revision = self.frames = 0
        self._highest = 0.
        self._rpm = None
        self.status = "starting"

    def set_status(self, status):
        if status not in self.STATES:
            raise ValueError("Unknown preview state")
        self.status = status

    def push(self, samples, rpm=None):
        """Call after a successful write. Accept normalized float mono or stereo."""
        data = np.asarray(samples)
        if data.ndim == 1:
            data = data[:, None]
        if (data.ndim != 2 or data.shape[1] not in (1, 2)
                or data.dtype.kind != "f" or not len(data)):
            return False
        peak = max(abs(float(data.min())), abs(float(data.max())))
        if not math.isfinite(peak) or peak > _FLOAT_LIMIT:
            return False
        speed = round(rpm) if rpm is not None and math.isfinite(rpm) and rpm >= 0 else None
        end = self.frames + len(data)
        tail = data[-self.rate:]
        start = (end - len(tail)) % self.rate
        first = min(len(tail), self.rate - start)
        self._revision += 1
        try:
            self._ring[start:start+first] = tail[:first]
            if first < len(tail):
                self._ring[:len(tail)-first] = tail[first:]
            self._rpm = speed
            self._highest = max(self._highest, peak)
            self.frames = end
            self.status = "playing"
        finally:
            self._revision += 1
        return True

    def snapshot(self, after=0):
        """Return a stable display copy, or None for an unchanged or busy ring."""
        revision = self._revision
        end = self.frames
        if revision & 1 or end <= after:
            return None
        highest, rpm = self._highest, self._rpm
        n = min(end, self.rate)
        start = (end - n) % self.rate
        data = np.empty((n, 2), dtype=np.float32)
        first = min(n, self.rate - start)
        data[:first] = self._ring[start:start+first]
        if first < n:
            data[first:] = self._ring[:n-first]
        if revision != self._revision:
            return None

        # Do the work on the reader. A mono plot may cancel opposite phases.
        # Meter both original channels over the same last 100 ms at every zoom.
        recent = data[-max(1, self.rate//10):]
        rms = math.sqrt(float(np.square(recent, dtype=np.float64).mean()))
        peak = float(np.max(np.abs(recent)))
        mono = .5 * data[:, 0] + .5 * data[:, 1]
        mono.flags.writeable = False
        return Levels(end, self.rate, mono, rms, peak, highest, rpm)
