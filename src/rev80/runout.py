"""Slow-roll runout: the DC gap signal of a displacement probe while the shaft turns slowly.

`RunoutTrend` reads the continuous recording (`rev80.recording`) of one
channel in whole point windows. Each window gives one point: the mean of its
raw mV samples (no high-pass, no integration). The operator reads the range
(max - min) of the trend: the electrical runout of the probe track.

A window that touches overflow, a degraded block or a gap gives NaN: a break
in the line, left out of the range. Tachometer edges in the read range are
the 1x marks. There is no time-to-angle map: a shaft turned by hand has no
steady speed between the marks.

No dearpygui. README.md, "Slow-roll runout".
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from rev80.recording import Recording
from rev80.util import DISPLACEMENT_UNITS

DEFAULT_INTERVAL_S: float = 0.010
MIN_INTERVAL_S: float = 0.001
MAX_INTERVAL_S: float = 1.0
# 100 000 points: 16.7 min at 10 ms. A hand-turned slow roll takes minutes.
MAX_RUNOUT_POINTS: int = 100_000


@dataclass(frozen=True)
class RunoutStats:
    """The readouts of a trend, in mV. None when the trend has no valid point."""

    last_mv: 'float | None'
    min_mv: 'float | None'
    max_mv: 'float | None'

    @property
    def range_mv(self) -> 'float | None':
        if self.min_mv is None or self.max_mv is None:
            return None
        return self.max_mv - self.min_mv


def displacement_unit(sensor) -> 'tuple[str, float] | None':
    """(unit, mV per unit) of a displacement sensor, else None."""
    if sensor is None or sensor.engineering_units not in DISPLACEMENT_UNITS:
        return None
    if not sensor.sensitivity:
        return None
    return sensor.engineering_units, float(sensor.sensitivity)


class RunoutTrend:
    """The point trend of one channel of the recording.

    Call `begin()` with the recording of the moment of the start: the trend
    then holds no samples from before the start. A recording that is new
    after that (a started stream, a cleared cache) is read from its tail,
    after a break in the line if the trend has points.
    """

    def __init__(self, ch: int, interval_s: float = DEFAULT_INTERVAL_S,
                 tach_ch: 'int | None' = None):
        if not MIN_INTERVAL_S <= interval_s <= MAX_INTERVAL_S:
            raise ValueError(f'point interval {interval_s} s is outside '
                             f'{MIN_INTERVAL_S} to {MAX_INTERVAL_S} s')
        self.ch = ch
        self.interval_s = float(interval_s)
        self.tach_ch = tach_ch
        self._rec: 'Recording | None' = None
        self._cursor = 0
        self._t: deque = deque(maxlen=MAX_RUNOUT_POINTS)
        self._v: deque = deque(maxlen=MAX_RUNOUT_POINTS)
        self._marks: deque = deque(maxlen=MAX_RUNOUT_POINTS)

    # -- data -------------------------------------------------------------

    @property
    def times(self) -> np.ndarray:
        """Seconds from the stream start, one for each point."""
        return np.fromiter(self._t, dtype=np.float64, count=len(self._t))

    @property
    def values_mv(self) -> np.ndarray:
        return np.fromiter(self._v, dtype=np.float64, count=len(self._v))

    @property
    def marks(self) -> np.ndarray:
        """Times of the 1x marks, seconds from the stream start."""
        return np.fromiter(self._marks, dtype=np.float64, count=len(self._marks))

    @property
    def full(self) -> bool:
        return len(self._v) == MAX_RUNOUT_POINTS

    def stats(self) -> RunoutStats:
        v = self.values_mv
        ok = v[np.isfinite(v)]
        if ok.size == 0:
            return RunoutStats(None, None, None)
        last = v[np.isfinite(v)][-1]
        return RunoutStats(float(last), float(ok.min()), float(ok.max()))

    def clear(self) -> None:
        """Remove all points. The next points come from the head."""
        self._t.clear()
        self._v.clear()
        self._marks.clear()
        if self._rec is not None:
            self._cursor = self._rec.head

    # -- reading ----------------------------------------------------------

    def begin(self, rec: 'Recording | None') -> None:
        """Start now: skip what `rec` holds. With None, the next recording is read whole."""
        self._rec = rec
        self._cursor = rec.head if rec is not None else 0

    def _break(self, t: float) -> None:
        if self._v and np.isfinite(self._v[-1]):
            self._t.append(t)
            self._v.append(np.nan)

    def update(self, rec: 'Recording | None') -> int:
        """Read the new whole windows of `rec`. Return the number of new points."""
        if rec is None or self.ch not in rec.channels:
            return 0
        if rec is not self._rec:
            self._rec = rec
            self._cursor = rec.tail
            if self._t:
                self._break(self._t[-1])
        n = max(1, int(round(self.interval_s * rec.samplerate)))
        head, tail = rec.head, rec.tail
        if self._cursor < tail:
            # The reader fell more than the recording window behind.
            self._break(float(rec.time_of(tail)))
            self._cursor = tail
        k = (head - self._cursor) // n
        if k <= 0:
            return 0
        start, stop = self._cursor, self._cursor + k * n
        means = rec.read(self.ch, start, stop).reshape(k, n).mean(axis=1)
        for i in range(k):
            w0 = start + i * n
            if not rec.flags(w0, w0 + n).valid_for(self.ch):
                means[i] = np.nan
        t = np.atleast_1d(rec.time_of(start + (np.arange(k) + 0.5) * n))
        self._t.extend(t.tolist())
        self._v.extend(means.tolist())
        if self.tach_ch is not None and self.tach_ch in rec.channels:
            edges = rec.edges(self.tach_ch, start, stop)
            if edges.size:
                self._marks.extend(np.atleast_1d(rec.time_of(edges)).tolist())
        self._cursor = stop
        return k
