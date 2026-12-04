"""The continuous recording of a stream.

`Recording` keeps the last `window_s` seconds of every enabled channel in one
ring buffer, in mV, after the anti-alias filter and before the high-pass. An
analysis reads any range of absolute sample indices from it. A range read with
a margin of history lets a stateless filter run exact inside the range.

Threads: one writer (the acquisition thread, `append`) and any number of
readers. One lock covers each copy in and each copy out; a reader never holds
a view into the ring.

Time: the sample index is absolute from the start of the recording and has no
holes. A gap in the stream (a lost scope that came back) adds a discontinuity:
the index goes on, and `time_of` maps each index through the `rel_time` of the
first block after the gap. The time of a block's first sample is the block's
`rel_time`, as the frame cache uses it.

No dearpygui. CONTRIBUTING.md, "4.10 The recording".
"""

from __future__ import annotations

import bisect
import threading
from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np

# Seconds kept. 8 channels at 25600 Hz in float32: 0.82 MB/s, 98 MB.
# float32 has 6e-8 relative error, against 1.5e-5 for one 16-bit ADC step.
RECORDING_WINDOW_S: float = 120.0
_DTYPE = np.float32


@dataclass(frozen=True)
class RangeFlags:
    """What a range of the recording touches."""

    overflow_mask: int = 0      # bit n set: channel n clipped in the range
    degraded: bool = False      # a degraded block (sub-rate, settling)
    discontinuous: bool = False  # a gap starts inside the range

    def valid_for(self, ch: int) -> bool:
        """True if channel `ch` can be measured over the range."""
        return not (self.degraded or self.discontinuous
                    or self.overflow_mask & (1 << ch))


class Recording:
    """A ring buffer of the last `window_s` seconds of a stream."""

    def __init__(self, channels: Sequence[int], samplerate: float,
                 window_s: float = RECORDING_WINDOW_S):
        if samplerate <= 0 or window_s <= 0:
            raise ValueError(f'invalid recording: {samplerate} Hz, {window_s} s')
        self.channels: tuple[int, ...] = tuple(int(c) for c in channels)
        self.samplerate = float(samplerate)
        self.capacity = int(round(window_s * self.samplerate))
        self._col = {ch: i for i, ch in enumerate(self.channels)}
        self._ring = np.zeros((self.capacity, len(self.channels)), dtype=_DTYPE)
        self._head = 0
        self._lock = threading.Lock()
        # (start, stop, overflow_mask, degraded) for each block that is not clean.
        self._flags: list[tuple[int, int, int, bool]] = []
        # Discontinuities: index and rel_time of the first block of each segment.
        self._break_idx: list[int] = []
        self._break_time: list[float] = []
        # Tachometer edges: absolute fractional sample index, for each channel.
        self._edges: dict[int, list[float]] = {}

    # -- writer ---------------------------------------------------------

    def append(self, block: np.ndarray, *, rel_time: float, overflow_mask: int = 0,
               degraded: bool = False, gap: bool = False,
               edge_times_s: 'Mapping[int, np.ndarray] | None' = None) -> int:
        """Add one (n, channels) block in mV. Return the index of its first sample.

        `edge_times_s` gives the tachometer edges of the block for each
        channel, in seconds from the first sample of the block.
        """
        block = np.asarray(block)
        if block.ndim != 2 or block.shape[1] != len(self.channels):
            raise ValueError(f'block shape {block.shape} does not match '
                             f'{len(self.channels)} channels')
        n = block.shape[0]
        if n > self.capacity:
            raise ValueError(f'block of {n} samples exceeds the window of {self.capacity}')
        with self._lock:
            start = self._head
            if start == 0 or gap:
                self._break_idx.append(start)
                self._break_time.append(float(rel_time))
            pos = start % self.capacity
            first = min(n, self.capacity - pos)
            self._ring[pos:pos + first] = block[:first]
            self._ring[:n - first] = block[first:]
            if overflow_mask or degraded:
                self._flags.append((start, start + n, int(overflow_mask), bool(degraded)))
            for ch, times in (edge_times_s or {}).items():
                idx = start + np.asarray(times, dtype=np.float64) * self.samplerate
                self._edges.setdefault(ch, []).extend(idx.tolist())
            self._head = start + n
            self._prune()
        return start

    def _prune(self) -> None:
        """Drop flags and edges older than the tail. Keep the break that maps the tail."""
        tail = self._head - self.capacity
        if tail <= 0:
            return
        self._flags = [f for f in self._flags if f[1] > tail]
        keep = max(0, bisect.bisect_right(self._break_idx, tail) - 1)
        del self._break_idx[:keep], self._break_time[:keep]
        for ch, edges in self._edges.items():
            cut = bisect.bisect_left(edges, tail)
            if cut:
                del edges[:cut]

    # -- readers --------------------------------------------------------

    @property
    def head(self) -> int:
        """The index after the newest sample."""
        with self._lock:
            return self._head

    @property
    def tail(self) -> int:
        """The index of the oldest sample still held."""
        with self._lock:
            return max(0, self._head - self.capacity)

    def read(self, ch: int, start: int, stop: int) -> np.ndarray:
        """A float64 copy of channel `ch`, samples [start, stop)."""
        col = self._col[ch]
        with self._lock:
            tail = max(0, self._head - self.capacity)
            if not tail <= start <= stop <= self._head:
                raise ValueError(f'range [{start}, {stop}) is outside the recording '
                                 f'[{tail}, {self._head})')
            pos = start % self.capacity
            n = stop - start
            first = min(n, self.capacity - pos)
            out = np.empty(n, dtype=np.float64)
            out[:first] = self._ring[pos:pos + first, col]
            out[first:] = self._ring[:n - first, col]
        return out

    def flags(self, start: int, stop: int) -> RangeFlags:
        """The flags of every block that overlaps [start, stop)."""
        with self._lock:
            mask, degraded = 0, False
            for f_start, f_stop, f_mask, f_deg in self._flags:
                if f_start < stop and f_stop > start:
                    mask |= f_mask
                    degraded |= f_deg
            discontinuous = any(start < b < stop for b in self._break_idx)
        return RangeFlags(mask, degraded, discontinuous)

    def edges(self, ch: int, start: int, stop: int) -> np.ndarray:
        """Tachometer edges of channel `ch` in [start, stop), as fractional indices."""
        with self._lock:
            edges = self._edges.get(ch, [])
            lo = bisect.bisect_left(edges, start)
            hi = bisect.bisect_left(edges, stop)
            return np.asarray(edges[lo:hi], dtype=np.float64)

    def time_of(self, index: 'float | np.ndarray') -> 'float | np.ndarray':
        """Seconds from the stream start of each index (the block `rel_time` base)."""
        with self._lock:
            b_idx = np.asarray(self._break_idx, dtype=np.float64)
            b_time = np.asarray(self._break_time, dtype=np.float64)
        if b_idx.size == 0:
            raise ValueError('the recording is empty')
        idx = np.asarray(index, dtype=np.float64)
        seg = np.clip(np.searchsorted(b_idx, idx, side='right') - 1, 0, None)
        t = b_time[seg] + (idx - b_idx[seg]) / self.samplerate
        return float(t) if t.ndim == 0 else t
