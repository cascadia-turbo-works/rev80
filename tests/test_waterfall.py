"""Waterfall rows, region of interest and scale (rev80.waterfall): pure functions."""

import math

import pytest

from rev80 import waterfall as wf


def _frames(times, flagged=()):
    return [(t, i in flagged) for i, t in enumerate(times)]


def test_rows_are_the_frames_in_the_roi_oldest_first():
    rows = wf.select_rows(_frames([0.0, 1.0, 2.0, 3.0, 4.0]), (1.0, 3.0))
    assert [r.rel_time for r in rows] == [1.0, 2.0, 3.0]
    assert [r.index for r in rows] == [1, 2, 3]


def test_no_roi_is_every_frame():
    assert len(wf.select_rows(_frames([0.0, 1.0, 2.0]), None)) == 3


def test_a_frame_with_no_data_is_not_a_row():
    rows = wf.select_rows(_frames([0.0, math.nan, 2.0]), None)
    assert [r.index for r in rows] == [0, 2]


def test_a_flagged_frame_is_a_row_with_its_flag():
    rows = wf.select_rows(_frames([0.0, 1.0, 2.0], flagged={1}), None)
    assert [r.flagged for r in rows] == [False, True, False]


def test_more_frames_than_rows_keeps_every_nth_and_the_latest():
    rows = wf.select_rows(_frames([float(i) for i in range(10)]), None, max_rows=4)
    assert len(rows) <= 4
    assert rows[-1].rel_time == 9.0
    assert [r.rel_time for r in rows] == [0.0, 3.0, 6.0, 9.0]


def test_the_cache_window_is_first_to_last_and_has_a_span_for_one_frame():
    assert wf.cache_window([2.0, 5.0, 3.0]) == (2.0, 5.0)
    assert wf.cache_window([4.0]) == (3.5, 4.5)
    assert wf.cache_window([]) is None
    assert wf.cache_window([math.nan]) is None


def test_an_roi_is_clamped_to_the_window_and_dropped_when_outside():
    assert wf.clamp_roi((1.0, 9.0), (2.0, 5.0)) == (2.0, 5.0)
    assert wf.clamp_roi((4.0, 3.0), (2.0, 5.0)) == (3.0, 4.0)
    assert wf.clamp_roi((0.0, 1.0), (2.0, 5.0)) is None
    assert wf.clamp_roi(None, (2.0, 5.0)) is None


def test_a_drag_over_the_whole_window_is_the_full_window():
    window = (0.0, 10.0)
    assert wf.roi_of_drag((0.0, 0.0, 10.0, 1.0), window) is None
    assert wf.roi_of_drag((-1.0, 0.0, 11.0, 1.0), window) is None
    assert wf.roi_of_drag((2.0, 0.0, 6.0, 1.0), window) == (2.0, 6.0)


def test_the_peak_is_row_height_periods_high():
    k = wf.row_scale(peak_amplitude=0.25, period=2.0)
    assert k * 0.25 == pytest.approx(wf.ROW_HEIGHT_PERIODS * 2.0)
    assert wf.row_scale(0.0, 2.0) == 0.0
    assert wf.row_scale(math.nan, 2.0) == 0.0


def test_the_row_period_is_the_median_spacing():
    assert wf.row_period([0.0, 1.0, 2.0, 5.0], fallback=9.0) == 1.0
    assert wf.row_period([3.0], fallback=0.8) == 0.8


@pytest.mark.parametrize('peak, bar', [
    (0.97, 0.5), (1.0, 1.0), (3.4, 2.0), (7.0, 5.0), (0.012, 0.01), (250.0, 200.0),
])
def test_the_scale_bar_is_a_round_value_at_or_below_the_peak(peak, bar):
    assert wf.scale_bar_amplitude(peak) == pytest.approx(bar)


def test_no_signal_has_no_scale_bar():
    assert wf.scale_bar_amplitude(0.0) == 0.0


def test_jet_runs_from_dark_blue_through_cyan_and_yellow_to_dark_red():
    assert wf.jet_rgb(0.0) == pytest.approx((0.0, 0.0, 0.5))
    assert wf.jet_rgb(0.5) == pytest.approx((0.5, 1.0, 0.5))
    assert wf.jet_rgb(1.0) == pytest.approx((0.5, 0.0, 0.0))
    assert wf.jet_rgb(0.25)[2] == pytest.approx(1.0) and wf.jet_rgb(0.75)[0] == pytest.approx(1.0)


def test_a_segment_takes_the_level_of_its_larger_end():
    import numpy as np
    levels = wf.segment_levels(np.array([0.0, 0.0, 1.0, 0.5, 0.0]), peak=1.0, n_levels=4)
    assert levels.tolist() == [0, 3, 3, 2]
    assert wf.segment_levels(np.array([1.0, 2.0]), peak=0.0).tolist() == [0]


def test_the_segments_of_each_level_are_point_pairs_in_frequency_order():
    import numpy as np
    x = np.array([0.0, 1.0, 2.0, 3.0])
    y = np.array([5.0, 6.0, 7.0, 8.0])
    parts = wf.segments_by_level(x, y, np.array([1, 0, 1]), n_levels=3)
    assert [p[0].tolist() for p in parts] == [[1.0, 2.0], [0.0, 1.0, 2.0, 3.0], []]
    assert parts[1][1].tolist() == [5.0, 6.0, 7.0, 8.0]


# ---------------------------------------------------------------------------
# Frame limit: the ROI holds the frames that draw in the budget
# ---------------------------------------------------------------------------

def test_the_frame_limit_is_the_rows_of_all_channels_that_draw_in_the_budget():
    # 1 s frames: a 250 ms budget; 8 channels at 2.5 ms a row: 12 frames.
    assert wf.max_roi_frames(1.0, 2.5e-3, 8, 64) == 12
    assert wf.max_roi_frames(1.0, 2.5e-3, 1, 64) == 64            # the row pool
    assert wf.max_roi_frames(0.01, 1.0, 8, 64) == 1               # at least one
    assert wf.max_roi_frames(1.0, 0.0, 8, 64) == 64               # no cost yet


def test_a_small_change_of_the_measured_limit_keeps_the_limit_in_use():
    assert wf.next_limit(None, 12) == 12
    assert wf.next_limit(15, 17) == 15                            # within 20 %
    assert wf.next_limit(15, 10) == 10                            # shrinks at once
    assert wf.next_limit(20, 64) == 30                            # grows 1.5x a draw
    assert wf.next_limit(1, 64) == 2


def test_the_whole_cache_gives_the_latest_frames_when_it_does_not_fit():
    times = [0.0, 1.0, 2.0, 3.0, 4.0]
    assert wf.limit_roi(times, None, 5) is None
    assert wf.limit_roi(times, None, 2) == (3.0, 4.0)
    assert wf.limit_roi([0.0, math.nan, 2.0, 3.0], None, 2) == (2.0, 3.0)


def test_a_cut_roi_keeps_the_edge_that_did_not_move():
    times = [float(i) for i in range(10)]
    assert wf.limit_roi(times, (2.0, 8.0), 3, keep='hi') == (6.0, 8.0)
    assert wf.limit_roi(times, (2.0, 8.0), 3, keep='lo') == (2.0, 4.0)
    assert wf.limit_roi(times, (2.5, 4.5), 3) == (2.5, 4.5)       # fits: unchanged
