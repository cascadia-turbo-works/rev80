"""Waterfall chart: which frames it shows and how high each row is.

Pure functions, no dearpygui: the widgets are in `gui_waterfall.py`.

A waterfall row is one frame's spectrum drawn at the frame time: the row
baseline is the time `t`, and the line is at `t + k * amplitude`. `k`
(seconds for each amplitude unit) is set so that the largest amplitude of
the rows on screen is `ROW_HEIGHT_PERIODS` frame periods high. A row is
filled down to its baseline in the plot background colour, and the rows
are drawn from the latest (back) to the earliest (front), so a row hides
the rows behind it.

The rows come from the frame cache, in a region of interest (ROI) of
frame times. An overflow or degraded frame is a row with no fill and a
grey line: it is shown, but it does not set the scale.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

#: The largest amplitude of the rows on screen, in frame periods of height.
ROW_HEIGHT_PERIODS = 3.0
#: The most rows that one waterfall draws. A larger ROI shows every n-th
#: frame. The dearpygui series are made once at build, two for each row.
MAX_ROWS = 64
#: A waterfall pane must draw in this fraction of the frame period, or the
#: render loop falls behind the stream. The ROI is limited to the frames
#: that fit (`max_roi_frames`).
DRAW_BUDGET_FRACTION = 0.25
#: Draw time of one row of one channel before the first measurement. The
#: worst measured is 1.6 ms, 8 channels of 2001 bins (CONTRIBUTING E23).
SEED_ROW_COST_S = 2.5e-3
#: A new measured limit replaces the limit in use only when it differs by
#: more than this fraction, so a followed ROI does not change its width on
#: each frame.
LIMIT_HYSTERESIS = 0.2
#: The limit grows at most by this factor in one draw. Each new frame in
#: the ROI needs its spectrum, about 4 ms for each channel at 2001 bins: a
#: jump from 25 to 64 frames on 4 channels blocked one draw for 1 s.
LIMIT_MAX_GROWTH = 1.5


@dataclass(frozen=True)
class Row:
    """One frame of a waterfall: its time, and its position in the cache."""
    rel_time: float
    index: int          # position in the cache (FrameSnapshot.frames)
    flagged: bool       # overflow or degraded: no fill, grey, not in the scale


def cache_window(times: Sequence[float]) -> tuple[float, float] | None:
    """(first, last) frame time of the cache, or None for an empty cache.

    One frame gives a window of 1 s around it, so the axes have a span.
    """
    finite = [float(t) for t in times if math.isfinite(t)]
    if not finite:
        return None
    lo, hi = min(finite), max(finite)
    if hi <= lo:
        return lo - 0.5, hi + 0.5
    return lo, hi


def clamp_roi(roi: tuple[float, float] | None,
              window: tuple[float, float] | None) -> tuple[float, float] | None:
    """The ROI inside `window`; None (the full window) when no part of it is inside.

    None in is None out: an ROI that was never set follows the cache.
    """
    if roi is None or window is None:
        return None
    lo, hi = sorted(roi)
    lo, hi = max(lo, window[0]), min(hi, window[1])
    if hi <= lo:
        return None
    return lo, hi


def roi_of_drag(value: Sequence[float], window: tuple[float, float] | None,
                tolerance: float = 1e-9) -> tuple[float, float] | None:
    """The ROI from a drag rectangle (x_min, y_min, x_max, y_max).

    None when the rectangle covers the whole window: the ROI then follows
    the cache while it streams.
    """
    roi = clamp_roi((float(value[0]), float(value[2])), window)
    if roi is None or window is None:
        return None
    span = window[1] - window[0]
    if roi[0] <= window[0] + tolerance * span and roi[1] >= window[1] - tolerance * span:
        return None
    return roi


def max_roi_frames(period_s: float, row_cost_s: float, n_channels: int,
                   n_rows: int) -> int:
    """The most frames in the ROI: the rows of all channels that draw in the budget.

    `row_cost_s` is the draw time of one row of one channel. At least 1,
    at most `n_rows` (the row pool).
    """
    n_rows = max(1, int(n_rows))
    if not (period_s > 0.0 and row_cost_s > 0.0) or not math.isfinite(row_cost_s):
        return n_rows
    budget = DRAW_BUDGET_FRACTION * period_s
    n = math.floor(budget / (row_cost_s * max(1, int(n_channels))))
    return max(1, min(n, n_rows))


def next_limit(current: int | None, measured: int) -> int:
    """The limit to use: `measured`, unless it is within `LIMIT_HYSTERESIS` of `current`.

    A larger limit grows at most by `LIMIT_MAX_GROWTH` from `current`.
    """
    if current is None:
        return measured
    if abs(measured - current) <= LIMIT_HYSTERESIS * current:
        return current
    return min(measured, max(current + 1, math.floor(LIMIT_MAX_GROWTH * current)))


def limit_roi(times: Sequence[float], roi: tuple[float, float] | None, max_frames: int,
              keep: str = 'hi') -> tuple[float, float] | None:
    """`roi` with at most `max_frames` frames of `times` in it.

    `times`: the frame times of the cache, ascending (NaN for no data).
    `keep` is the edge that stays: 'hi' (the user moved the start) or 'lo'
    (the user moved the end). `roi` None is the whole cache: it gives None
    when the cache fits, else the latest `max_frames` frames.
    """
    finite = [float(t) for t in times if math.isfinite(t)]
    max_frames = max(1, int(max_frames))
    if roi is None:
        if len(finite) <= max_frames:
            return None
        return finite[-max_frames], finite[-1]
    lo, hi = roi
    inside = [t for t in finite if lo <= t <= hi]
    if len(inside) <= max_frames:
        return roi
    if keep == 'lo':
        return lo, inside[max_frames - 1]
    return inside[-max_frames], hi


def select_rows(frames: Iterable[tuple[float, bool]], roi: tuple[float, float] | None,
                max_rows: int = MAX_ROWS) -> list[Row]:
    """The rows of a waterfall, oldest first.

    `frames`: (rel_time, flagged) of each cache frame, in cache order; a
    frame with no data for the channel has a NaN time. `roi` None is every
    frame. More than `max_rows` frames: every n-th, with the latest frame
    always kept.
    """
    rows = [Row(float(t), i, bool(flag)) for i, (t, flag) in enumerate(frames)
            if math.isfinite(t) and (roi is None or roi[0] <= t <= roi[1])]
    max_rows = max(1, int(max_rows))
    if len(rows) <= max_rows:
        return rows
    step = math.ceil(len(rows) / max_rows)
    # Count back from the latest frame, so the newest row is always there.
    return rows[::-1][::step][::-1]


def row_period(times: Sequence[float], fallback: float) -> float:
    """The median time between rows; `fallback` with fewer than two rows."""
    deltas = sorted(b - a for a, b in zip(times, times[1:]) if b > a)
    if not deltas:
        return fallback if fallback > 0 else 1.0
    return deltas[len(deltas) // 2]


def row_scale(peak_amplitude: float, period: float) -> float:
    """k, seconds for each amplitude unit: the peak is `ROW_HEIGHT_PERIODS` periods high.

    0.0 for no signal: every row is then flat on its baseline.
    """
    if not (peak_amplitude > 0.0 and math.isfinite(peak_amplitude)):
        return 0.0
    return ROW_HEIGHT_PERIODS * period / peak_amplitude


def scale_bar_amplitude(peak_amplitude: float) -> float:
    """A round amplitude (1, 2 or 5 x 10^n) at or below the peak, for the scale bar.

    0.0 for no signal.
    """
    if not (peak_amplitude > 0.0 and math.isfinite(peak_amplitude)):
        return 0.0
    decade = 10.0 ** math.floor(math.log10(peak_amplitude))
    for m in (5.0, 2.0, 1.0):
        if m * decade <= peak_amplitude * (1 + 1e-12):
            return m * decade
    return decade


# ---------------------------------------------------------------------------
# Jet colour by amplitude
# ---------------------------------------------------------------------------

#: Colour levels of a row: one segment series for each. dearpygui draws one
#: colour for each series, so a row is split into segments by level.
N_COLOUR_LEVELS = 12


def jet_rgb(t: float) -> tuple[float, float, float]:
    """The jet colour map at t in [0, 1]: dark blue, blue, cyan, yellow, red, dark red."""
    t = min(1.0, max(0.0, float(t)))

    def ramp(centre: float) -> float:
        return min(1.0, max(0.0, 1.5 - abs(4.0 * t - centre)))
    return ramp(3.0), ramp(2.0), ramp(1.0)


def level_colours(n_levels: int = N_COLOUR_LEVELS) -> list[tuple[int, int, int, int]]:
    """RGBA 0-255 of each level: the jet colour at the centre of the level."""
    out = []
    for level in range(n_levels):
        r, g, b = jet_rgb((level + 0.5) / n_levels)
        out.append((round(255 * r), round(255 * g), round(255 * b), 255))
    return out


def segment_levels(amplitude: np.ndarray, peak: float,
                   n_levels: int = N_COLOUR_LEVELS) -> np.ndarray:
    """The colour level of each segment (point i to i + 1) of a row.

    The level is that of the larger end of the segment, relative to `peak`
    (the colour scale is 0 to the peak of the region): a line shows in the
    colour of its top. No peak: every segment is level 0.
    """
    a = np.asarray(amplitude, dtype=float)
    if len(a) < 2:
        return np.zeros(0, dtype=int)
    top = np.maximum(a[:-1], a[1:])
    if not (peak > 0.0 and math.isfinite(peak)):
        return np.zeros(len(top), dtype=int)
    levels = np.floor(top / peak * n_levels).astype(int)
    return np.clip(levels, 0, n_levels - 1)


def segments_by_level(x: np.ndarray, y: np.ndarray, levels: np.ndarray,
                      n_levels: int = N_COLOUR_LEVELS) -> list[tuple[np.ndarray, np.ndarray]]:
    """[(xs, ys), ...] for each level: its segments as point pairs, for a segment series.

    One stable sort for all levels, so the segments of a level stay in
    frequency order.
    """
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    order = np.argsort(levels, kind='stable')
    px = np.column_stack((x[:-1], x[1:]))[order]
    py = np.column_stack((y[:-1], y[1:]))[order]
    ends = np.cumsum(np.bincount(levels, minlength=n_levels)[:n_levels])
    starts = np.concatenate(([0], ends[:-1]))
    return [(px[a:b].ravel(), py[a:b].ravel()) for a, b in zip(starts, ends)]
