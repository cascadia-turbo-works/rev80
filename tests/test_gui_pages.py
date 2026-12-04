"""Page grids and summary panes (gui_pages, gui_charts).

Pure split and reflow rules first, then the summary pane on a collector:
each card in its channel's record unit, equal to the record result, one
transform shared with a spectrum of the same settings.
"""

import dearpygui.dearpygui as dpg
import pytest

from rev80 import charts, gui_pages, splits
from rev80.charts import ChartSet, ChartSpec, PageSpec
from rev80.gui_charts import CARD_W, ChartsView
from rev80.gui_pages import PLACEHOLDER_ROW_H, ROW_GAP, SizeWatch, columns_for, split_heights
from rev80.util import UI_Elements as ui

from test_gui_charts import _bearing_collector, _collector, _Host


# ---------------------------------------------------------------------------
# split_heights
# ---------------------------------------------------------------------------

def test_the_last_row_takes_the_rest():
    assert split_heights(1000, [1, 2, 1])[-1] == -1


def test_rows_share_the_measured_height_less_the_gaps():
    usable = 1000 - 2 * ROW_GAP
    assert split_heights(1000, [1, 2, 1]) == [int(usable / 4), int(usable / 2), -1]


def test_one_row_fills_the_host():
    assert split_heights(700, [1]) == [-1]


def test_an_unmeasured_host_gives_placeholders():
    assert split_heights(0, [1, 1]) == [PLACEHOLDER_ROW_H, -1]


def test_no_row_gives_no_height():
    assert split_heights(500, []) == []


# ---------------------------------------------------------------------------
# columns_for
# ---------------------------------------------------------------------------

def test_a_narrow_pane_has_one_column():
    assert columns_for(CARD_W - 1, CARD_W, 4) == 1


def test_two_card_widths_give_two_columns():
    assert columns_for(2 * CARD_W + 10, CARD_W, 4) == 2


def test_a_wide_pane_puts_all_cards_in_one_row():
    assert columns_for(20 * CARD_W, CARD_W, 4) == 4


def test_no_card_still_gives_one_column():
    assert columns_for(1000, CARD_W, 0) == 1


# ---------------------------------------------------------------------------
# SizeWatch
# ---------------------------------------------------------------------------

class _Clock:
    t = 0.0

    def __call__(self):
        return self.t


def test_a_size_is_reported_once_it_is_still():
    clock = _Clock()
    w = SizeWatch(0.3, clock)
    assert w.poll('h', (800, 600)) is None          # new
    clock.t = 0.2
    assert w.poll('h', (800, 600)) is None          # not still long enough
    clock.t = 0.31
    assert w.poll('h', (800, 600)) == (800, 600)
    clock.t = 1.0
    assert w.poll('h', (800, 600)) is None          # reported already


def test_a_drag_reports_only_the_final_size():
    clock = _Clock()
    w = SizeWatch(0.3, clock)
    for i, t in enumerate((0.0, 0.1, 0.2, 0.3)):
        clock.t = t
        assert w.poll('h', (800 + i, 600)) is None
    clock.t = 0.7
    assert w.poll('h', (803, 600)) == (803, 600)


def test_a_zero_size_is_ignored():
    clock = _Clock()
    w = SizeWatch(0.3, clock)
    assert w.poll('h', (0, 0)) is None
    clock.t = 1.0
    assert w.poll('h', (0, 0)) is None


# ---------------------------------------------------------------------------
# The grid in a dearpygui context (no viewport)
# ---------------------------------------------------------------------------

@pytest.fixture
def ctx():
    dpg.create_context()
    yield
    dpg.destroy_context()


def test_build_grid_calls_each_frame_in_row_major_order(ctx):
    seen = []
    with dpg.window():
        host = dpg.add_child_window()
    grid = gui_pages.build_grid(host, charts.PRESET_TREES['2 over 1'], 800,
                                lambda i, cell: seen.append(i))
    assert seen == [0, 1, 2]
    (stack,) = grid.stacks
    assert stack.ratios == (1, 1) and stack.container == host
    heights = [dpg.get_item_configuration(r)['height'] for r in stack.rows]
    assert heights == split_heights(800, [1, 1])
    assert [c.path for c in grid.columns] == [(0,)]


def test_a_stack_inside_a_column_is_built_and_numbered_depth_first(ctx):
    seen = []
    tree = splits.Split(splits.H, (1, 3), (None, splits.Split(splits.V, (1, 1), (None, None))))
    with dpg.window():
        host = dpg.add_child_window()
    grid = gui_pages.build_grid(host, tree, 800, lambda i, cell: seen.append(i))
    assert seen == [0, 1, 2]
    (stack,) = grid.stacks
    assert stack.path == (1,)
    assert stack.container == grid.columns[0].cells[1]


def test_fit_splits_each_stack_once_its_container_is_still(ctx, monkeypatch):
    with dpg.window():
        host = dpg.add_child_window()
    grid = gui_pages.build_grid(host, charts.PRESET_TREES['3 stacked 1:2:1'], 0,
                                lambda i, cell: None)
    clock = iter([0.0, 1.0])
    watch = gui_pages.SizeWatch(0.3, lambda: next(clock))
    monkeypatch.setattr(dpg, 'get_item_rect_size', lambda item: [600, 1000])
    gui_pages.fit(grid, watch, 'p1')
    gui_pages.fit(grid, watch, 'p1')
    heights = [dpg.get_item_configuration(r)['height'] for r in grid.stacks[0].rows]
    assert heights == split_heights(1000, [1, 2, 1])


def test_a_dragged_row_gives_its_measured_ratios(ctx, monkeypatch):
    with dpg.window():
        host = dpg.add_child_window()
    grid = gui_pages.build_grid(host, charts.PRESET_TREES['2 stacked'], 804,
                                lambda i, cell: None)
    rows = grid.stacks[0].rows
    sizes = {rows[0]: [600, 300], rows[1]: [600, 500]}
    monkeypatch.setattr(dpg, 'get_item_rect_size', lambda item: sizes.get(item, [600, 400]))
    assert gui_pages.dragged(grid) == [((), (300.0, 500.0))]
    assert gui_pages.dragged(grid) == []      # the new heights are the heights set


def test_a_row_resized_with_its_container_is_not_a_drag(ctx, monkeypatch):
    with dpg.window():
        host = dpg.add_child_window()
    grid = gui_pages.build_grid(host, charts.PRESET_TREES['2 stacked'], 804,
                                lambda i, cell: None)
    rows = grid.stacks[0].rows
    sizes = {rows[0]: [600, 400], rows[1]: [600, 900]}   # the last row took the growth
    monkeypatch.setattr(dpg, 'get_item_rect_size', lambda item: sizes.get(item, [600, 400]))
    assert gui_pages.dragged(grid) == []


def test_a_dragged_column_gives_its_measured_ratios(ctx, monkeypatch):
    with dpg.window():
        host = dpg.add_child_window()
    grid = gui_pages.build_grid(host, charts.PRESET_TREES['2 side by side'], 800,
                                lambda i, cell: None)
    cells = grid.columns[0].cells
    widths = {cells[0]: [700, 400], cells[1]: [300, 400]}
    monkeypatch.setattr(dpg, 'get_item_rect_size', lambda item: widths[item])
    assert gui_pages.dragged(grid) == [((), (700.0, 300.0))]


def test_cell_padding_within_the_tolerance_is_not_a_drag(ctx, monkeypatch):
    with dpg.window():
        host = dpg.add_child_window()
    grid = gui_pages.build_grid(host, charts.PRESET_TREES['main + side 3:1'], 800,
                                lambda i, cell: None)
    cells = grid.columns[0].cells
    widths = {cells[0]: [742, 400], cells[1]: [242, 400]}   # 750:250 less 8 px padding
    monkeypatch.setattr(dpg, 'get_item_rect_size', lambda item: widths[item])
    assert gui_pages.dragged(grid) == []


# ---------------------------------------------------------------------------
# Summary pane
# ---------------------------------------------------------------------------

def _view(dc, charts_, frames, preset='2x2'):
    dpg.create_context()
    with dpg.window():
        dpg.add_tab_bar(tag=ui.MAIN_CHART_TAB_BAR)
    dc.chart_set = ChartSet(charts_, (PageSpec('p1', 'Main', preset, frames),))
    v = ChartsView(_Host(dc))
    v.rebuild()
    return v


@pytest.fixture
def mixed():
    """Channel 0: g sensor, record in/s RMS. Channel 1: no sensor, record mV."""
    dc = _collector()
    dc.config.channel_target_units = {0: 'in/s'}
    dc.config.channel_amplitude_modes = {0: 'RMS'}
    v = _view(dc, (
        ChartSpec('c1', 'spectrum', 'Spectrum', channels=(0,)),
        ChartSpec('s1', 'summary', 'Summary', channels=(0, 1)),
    ), ('c1', 's1', None, None))
    yield v
    dpg.destroy_context()


def test_each_card_is_in_its_channels_record_unit(mixed):
    assert dpg.get_item_label(ui.card('s1', 0, 'overall')).startswith('Overall, in/s RMS')
    assert dpg.get_item_label(ui.card('s1', 1, 'overall')).startswith('Overall, mV 0-P')


def test_the_cards_equal_the_record_results(mixed, monkeypatch):
    """Equality, not tolerance: a card is the record result of the frame."""
    monkeypatch.setattr(mixed, 'on_screen', lambda cid: True)
    snap = mixed.collector.snapshot()
    mixed.render(snap)
    for r in mixed.collector.results_for(snap):
        assert dpg.get_value(ui.card('s1', r.channel, 'overall')) == f'{r.overall:.4f}'
        assert dpg.get_value(ui.card('s1', r.channel, 'scalars')) == (
            f'Crest {r.crest_factor:.2f}   Kurt {r.kurtosis:.2f}')


def test_a_spectrum_and_a_summary_with_the_same_view_share_one_transform(mixed, monkeypatch):
    monkeypatch.setattr(mixed, 'on_screen', lambda cid: True)
    dc = mixed.collector
    calls = []
    real = dc._view_of_sample
    monkeypatch.setattr(dc, '_view_of_sample',
                        lambda ch, *a, **k: calls.append(ch) or real(ch, *a, **k))
    mixed.render(dc.snapshot())
    assert calls.count(0) == 1          # the summary (peaks) serves the spectrum (no peaks)


def test_a_width_that_keeps_the_column_count_does_not_rebuild(mixed):
    assert mixed.reflow_summary('s1', 2 * CARD_W + 5) is True
    grid = dpg.get_alias_id(ui.summary_grid('s1'))
    assert mixed.reflow_summary('s1', 2 * CARD_W + 50) is False
    assert dpg.get_alias_id(ui.summary_grid('s1')) == grid


def test_a_reflow_puts_the_cards_in_rows_of_the_column_count(mixed):
    def rows():
        return len(dpg.get_item_children(ui.summary_grid('s1'), 1))
    assert rows() == 2                         # one column, two cards
    mixed.reflow_summary('s1', 2 * CARD_W)
    assert rows() == 1
    assert dpg.does_item_exist(ui.card('s1', 0)) and dpg.does_item_exist(ui.card('s1', 1))


def test_a_reflow_requests_a_redraw_so_the_values_return(mixed):
    before = mixed.host.redraws
    mixed.reflow_summary('s1', 2 * CARD_W)
    assert mixed.host.redraws == before + 1


def test_a_bearing_signal_gives_the_record_crest_and_kurtosis():
    """Crest factor and kurtosis on an impulsive signal, not a pure tone (kurtosis 1.5)."""
    dc = _bearing_collector()
    v = _view(dc, (ChartSpec('s1', 'summary', 'Summary', channels=(0,), averaging=True, n_averages=4),),
              ('s1',), preset='single plot')
    try:
        v.on_screen = lambda cid: True
        snap = dc.snapshot()
        v.render(snap)
        (r,) = dc.results_for(snap)
        assert r.kurtosis != pytest.approx(1.5, abs=0.1)     # not a pure tone
        assert dpg.get_value(ui.card('s1', 0, 'scalars')) == (
            f'Crest {r.crest_factor:.2f}   Kurt {r.kurtosis:.2f}')
    finally:
        dpg.destroy_context()
