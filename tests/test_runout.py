"""rev80.runout: slow-roll runout trend on the continuous recording."""

import numpy as np
import pytest

from rev80.recording import Recording
from rev80.runout import (MAX_RUNOUT_POINTS, RunoutTrend, displacement_unit)
from rev80.scope_sensor import ScopeSensor

FS = 25591.8   # achieved rate of a 4824A: windows do not divide a block evenly


def _gap_signal(n: int, fs: float = FS) -> np.ndarray:
    """-10 V gap with 40 mV peak-to-peak runout at 0.5 Hz (a slow roll)."""
    t = np.arange(n) / fs
    return -10000.0 + 20.0 * np.sin(2 * np.pi * 0.5 * t + 0.4)


def _append(rec, x, bs, t0=0.0, **kw):
    for k in range(x.shape[0] // bs):
        rec.append(x[k * bs:(k + 1) * bs], rel_time=t0 + k * bs / rec.samplerate, **kw)


def test_points_are_window_means_across_block_edges():
    """Windows of round(10 ms * fs) samples cross block edges; each point is its mean."""
    rec = Recording([0], FS)
    bs = 3200
    x = _gap_signal(bs * 16)[:, None]
    trend = RunoutTrend(0, 0.010)
    _append(rec, x[:bs * 8], bs)
    trend.update(rec)
    _append(rec, x[bs * 8:], bs)
    trend.update(rec)
    n = int(round(0.010 * FS))
    k = x.shape[0] // n
    expected = x[:k * n, 0].reshape(k, n).mean(axis=1)
    np.testing.assert_allclose(trend.values_mv, expected, rtol=0, atol=1e-3)
    np.testing.assert_allclose(trend.times, (np.arange(k) + 0.5) * n / FS)


def test_range_is_the_peak_to_peak_of_the_runout():
    rec = Recording([0], FS)
    _append(rec, _gap_signal(int(FS) * 4)[:, None], 2560)
    trend = RunoutTrend(0, 0.010)
    trend.update(rec)
    s = trend.stats()
    # A 10 ms mean of a 0.5 Hz sine keeps 99.996 % of its amplitude.
    assert s.range_mv == pytest.approx(40.0, abs=0.05)
    assert s.min_mv == pytest.approx(-10020.0, abs=0.05)


def test_begin_ignores_samples_before_the_start():
    rec = Recording([0], 1000.0)
    rec.append(np.full((1000, 1), 5.0), rel_time=0.0)
    trend = RunoutTrend(0, 0.010)
    trend.begin(rec)
    trend.update(rec)
    assert trend.values_mv.size == 0
    rec.append(np.full((1000, 1), -7.0), rel_time=1.0)
    trend.update(rec)
    np.testing.assert_allclose(trend.values_mv, -7.0)


def test_flagged_windows_break_the_line_and_leave_the_range():
    rec = Recording([0, 1], 1000.0)
    trend = RunoutTrend(0, 0.100)
    rec.append(np.full((500, 2), 1.0), rel_time=0.0)
    rec.append(np.full((500, 2), 900.0), rel_time=0.5, overflow_mask=0b01)
    rec.append(np.full((500, 2), 2.0), rel_time=1.0)
    trend.update(rec)
    v = trend.values_mv
    assert np.isnan(v[5:10]).all()
    s = trend.stats()
    assert (s.min_mv, s.max_mv) == (1.0, 2.0)


def test_overflow_on_another_channel_does_not_break_the_line():
    rec = Recording([0, 1], 1000.0)
    trend = RunoutTrend(0, 0.100)
    rec.append(np.ones((1000, 2)), rel_time=0.0, overflow_mask=0b10)
    trend.update(rec)
    assert np.isfinite(trend.values_mv).all()


def test_a_gap_breaks_the_line():
    rec = Recording([0], 1000.0)
    trend = RunoutTrend(0, 0.100)
    rec.append(np.ones((450, 1)), rel_time=0.0)
    rec.append(np.ones((550, 1)), rel_time=30.0, gap=True)
    trend.update(rec)
    v = trend.values_mv
    assert np.isnan(v[4])           # the window [400, 500) crosses the gap
    assert trend.times[5] == pytest.approx(30.0 + 0.1)


def test_tachometer_edges_are_the_1x_marks():
    rec = Recording([0, 2], 1000.0)
    trend = RunoutTrend(0, 0.010, tach_ch=2)
    rec.append(np.zeros((1000, 2)), rel_time=5.0,
               edge_times_s={2: np.array([0.25, 0.9])})
    trend.update(rec)
    np.testing.assert_allclose(trend.marks, [5.25, 5.9])


def test_begin_with_no_recording_reads_the_next_recording_whole():
    """Start restarts the stream: the first block may arrive before the first update."""
    trend = RunoutTrend(0, 0.100)
    trend.begin(None)
    rec = Recording([0], 1000.0)
    rec.append(np.full((1000, 1), 4.0), rel_time=0.0)
    trend.update(rec)
    np.testing.assert_allclose(trend.values_mv, np.full(10, 4.0))


def test_a_new_recording_continues_after_a_break():
    rec1 = Recording([0], 1000.0)
    trend = RunoutTrend(0, 0.100)
    rec1.append(np.ones((1000, 1)), rel_time=0.0)
    trend.update(rec1)
    rec2 = Recording([0], 1000.0)
    rec2.append(np.full((1000, 1), 3.0), rel_time=1.0)
    trend.update(rec2)
    v = trend.values_mv
    assert v.size == 21 and np.isnan(v[10])
    assert v[-1] == 3.0


def test_points_are_capped():
    rec = Recording([0], 1000.0, window_s=10.0)
    trend = RunoutTrend(0, 0.001)
    for k in range(MAX_RUNOUT_POINTS // 5000 + 2):
        rec.append(np.full((5000, 1), float(k)), rel_time=k * 5.0)
        trend.update(rec)
    assert trend.full and trend.values_mv.size == MAX_RUNOUT_POINTS
    assert trend.values_mv[-1] == float(k)


def test_interval_out_of_bounds_raises():
    with pytest.raises(ValueError):
        RunoutTrend(0, 0.0)
    with pytest.raises(ValueError):
        RunoutTrend(0, 2.0)


def test_displacement_unit_only_for_a_displacement_sensor():
    prox = ScopeSensor(name='prox', engineering_units='mil', sensitivity=200.0)
    accel = ScopeSensor(name='acc', engineering_units='g', sensitivity=100.0)
    assert displacement_unit(prox) == ('mil', 200.0)
    assert displacement_unit(accel) is None
    assert displacement_unit(None) is None
