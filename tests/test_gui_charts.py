"""Main-window charts from the layout in effect (gui_charts.ChartsView).

One tab for each chart; the selected chart stays selected over a rebuild;
a chart not on screen is not drawn, but the cards of every spectrum chart
update; each series is in its channel's record unit and mode; two units
are two subplots or two y axes; a channel of a third unit has an empty
series and the reason in its legend. The tests make a dearpygui context, never a
viewport.
"""

import math
from datetime import datetime

import dearpygui.dearpygui as dpg
import numpy as np
import pytest

import rev80
from rev80 import charts
from rev80 import gui_charts
from rev80 import simulation as sim
from rev80 import splits
from rev80.charts import ChartSet, ChartSpec
from rev80.gui_charts import ChartsView, envelope_scale, page_id_of_tab
from rev80.scope_sensor import ScopeSensor
from rev80.util import UI_Elements as ui
from pipeline_helpers import tick

TONE_HZ = 160.3


class _Host:
    """The parts of the GUI that ChartsView uses."""

    def __init__(self, collector):
        self.collector = collector
        self._channel_themes = []
        self._sect_theme = None
        self._channel_colors = [(255, 0, 0, 255), (0, 255, 0, 255)]
        self.redraws = 0
        self._autoscale_pending = False
        self.live = False

    @staticmethod
    def _tooltip(target, text, wrap=320):
        with dpg.tooltip(parent=target):
            dpg.add_text(text, wrap=wrap)

    @staticmethod
    def _band_suffix():
        return ''

    def _redraw(self):
        self.redraws += 1

    def _live_data_on_screen(self):
        # False: a test must never write the user's charts.yaml.
        return self.live


def _layout(*extra):
    return ChartSet((
        ChartSpec('c1', 'waveform', 'Waveform', channels=(0, 1)),
        ChartSpec('c2', 'spectrum', 'Spectrum', channels=(0, 1)),
        ChartSpec('c3', 'trend', 'Trend', channels=(0,)),
        ChartSpec('s1', 'summary', 'Summary', channels=(0, 1)),
    ) + tuple(extra))


class _LiveStream:
    active = True

    def stop(self):
        self.active = False

    def close(self):
        pass


def _collector(frames=2):
    """A live collector: channel 0 has a g sensor, channel 1 has none."""
    cfg = rev80.AcquisitionSettings()
    cfg.maxfreq = 1000.0
    cfg.binsize = 2.0
    cfg.enabled_channels = [0, 1]
    dc = rev80.DataCollector(config=cfg)
    dc.set_scope_sensor(0, ScopeSensor(name='acc', engineering_units='g',
                                       sensitivity=100.0))
    dc.init_trend_channels()
    dc.sensor = object()
    dc.stream = _LiveStream()
    dc.chart_set = _layout()
    view = sim._RawRateView(cfg)
    for i in range(frames):
        tone = sim.GenerateTone(view, ampl=100.0, freq=TONE_HZ, phase=0.7)
        dc.receive_data({
            'data': np.column_stack([tone, 0.5 * tone]), 'channels': [0, 1],
            'status': 'OKAY', 'timestamp': datetime(2026, 10, 19),
            'rel_time': float(i), 'samplerate': cfg.raw_samplerate,
            'overflow_mask': 0, 'degraded': False,
        })
        tick(dc)
    return dc


@pytest.fixture
def view():
    dpg.create_context()
    with dpg.window():
        dpg.add_tab_bar(tag=ui.MAIN_CHART_TAB_BAR)
    v = ChartsView(_Host(_collector()))
    v.rebuild()
    yield v
    dpg.destroy_context()


def _tab_ids():
    """The page ids of the tabs, in order."""
    tabs = [t for t in dpg.get_item_children(ui.MAIN_CHART_TAB_BAR, 1)
            if dpg.get_item_type(t) == 'mvAppItemType::mvTab']
    return [page_id_of_tab(dpg.get_item_alias(t)) for t in tabs]


def _tab_panes(view):
    """The pane ids of each tab's page, in order. A layout with no pages
    has one page for each pane."""
    return [[c for c in p.frames if c] for p in view._pages]


def _xs(tag):
    return list(dpg.get_value(tag)[0])


# ---------------------------------------------------------------------------
# Tabs and cards from the layout
# ---------------------------------------------------------------------------

def test_a_layout_with_no_pages_has_one_tab_for_each_pane(view):
    assert _tab_ids() == ['p1', 'p2', 'p3', 'p4']
    assert _tab_panes(view) == [['c1'], ['c2'], ['c3'], ['s1']]


def test_cards_only_on_a_summary_pane(view):
    assert dpg.does_item_exist(ui.card('s1', 0))
    assert dpg.does_item_exist(ui.card('s1', 1))
    assert not dpg.does_item_exist(ui.card('c2', 0))


def _paged(view, frames, preset='2x2'):
    cs = _layout()
    view.collector.chart_set = ChartSet(cs.charts, (charts.PageSpec('p1', 'Main', preset, frames),))
    view.rebuild()


def test_one_tab_for_each_page_with_its_panes_in_frames(view):
    _paged(view, ('c2', 's1', None, 'c1'))
    assert _tab_ids() == ['p1']
    for cid in ('c2', 's1', 'c1'):
        assert dpg.does_item_exist(ui.pane(cid))
    assert dpg.does_item_exist(ui.chart_plot('c2'))


def test_a_pane_on_no_page_is_not_built_or_drawn(view, monkeypatch):
    _paged(view, ('c2', None, None, None))
    assert not dpg.does_item_exist(ui.chart_plot('c1'))
    assert not dpg.does_item_exist(ui.card('s1', 0))
    calls = []
    monkeypatch.setattr(view, 'on_screen', lambda cid: calls.append(cid) or True)
    view.render(view.collector.snapshot())
    assert calls == ['c2']


def test_an_empty_frame_says_how_to_fill_it(view):
    from rev80.gui_pages import EMPTY_FRAME_TEXT
    _paged(view, ('c2', None, None, None))
    host = ui.page_host('p1')
    texts = [dpg.get_value(i) for i in _descendants(host)
             if dpg.get_item_type(i) == 'mvAppItemType::mvText']
    assert texts.count(EMPTY_FRAME_TEXT) == 3


def _descendants(item):
    out = []
    for slot in (0, 1, 2, 3):
        for child in dpg.get_item_children(item, slot) or []:
            out.append(child)
            out += _descendants(child)
    return out


def test_the_selected_page_stays_selected_over_a_rebuild(view):
    dpg.set_value(ui.MAIN_CHART_TAB_BAR, ui.page_tab('p2'))
    assert view.selected_page_id() == 'p2'
    view.collector.chart_set = _layout(
        ChartSpec('c4', 'spectrum', 'Second', channels=(0,)))
    view.rebuild()
    assert _tab_ids() == ['p1', 'p2', 'p3', 'p4', 'p5']
    assert view.selected_page_id() == 'p2'


def test_a_removed_selected_page_selects_the_first(view):
    cs = _layout()
    pages = (charts.PageSpec('p1', 'A', 'single plot', ('c1',)), charts.PageSpec('p2', 'B', 'single plot', ('c2',)))
    view.collector.chart_set = ChartSet(cs.charts, pages)
    view.rebuild()
    dpg.set_value(ui.MAIN_CHART_TAB_BAR, ui.page_tab('p2'))
    view.collector.chart_set = view.collector.chart_set.without_page('p2')
    view.rebuild()
    assert view.selected_page_id() == 'p1'


def test_a_rebuild_does_not_duplicate_cards(view):
    view.collector.chart_set = _layout(ChartSpec('c4', 'trend', 'T2', channels=(0,)))
    view.rebuild()
    cards = [i for i in _descendants(ui.summary_grid('s1'))
             if dpg.get_item_alias(i) in (ui.card('s1', 0), ui.card('s1', 1))]
    assert len(cards) == 2


# ---------------------------------------------------------------------------
# Only the chart on screen is drawn; the cards always update
# ---------------------------------------------------------------------------

def test_a_chart_not_on_screen_is_not_drawn(view, monkeypatch):
    monkeypatch.setattr(view, 'on_screen', lambda cid: cid == 'c3')
    view.render(view.collector.snapshot())
    assert _xs(ui.chart_series('c1', 0)) == []
    assert _xs(ui.chart_series('c2', 0)) == []
    assert len(_xs(ui.chart_series('c3', 0))) == 2       # two trend points


def test_a_summary_not_on_screen_is_not_computed(view, monkeypatch):
    monkeypatch.setattr(view, 'on_screen', lambda cid: cid != 's1')
    view.render(view.collector.snapshot())
    assert dpg.get_value(ui.card('s1', 0, 'overall')) == '--'


def test_a_summary_on_screen_shows_the_record_result(view, monkeypatch):
    monkeypatch.setattr(view, 'on_screen', lambda cid: cid == 's1')
    snap = view.collector.snapshot()
    view.render(snap)
    r = view.collector.results_for(snap)[0]
    assert dpg.get_value(ui.card('s1', 0, 'overall')) == f'{r.overall:.4f}'


def test_force_draws_the_new_tab_at_once(view, monkeypatch):
    monkeypatch.setattr(view, 'on_screen', lambda cid: False)
    snap = view.collector.snapshot()
    view.render(snap, force='p1')
    r = view.collector.result_view(snap, 0, 'g', None, peaks=False)
    assert _xs(ui.chart_series('c1', 0)) == pytest.approx((r.time_vec * 1000.0).tolist())


def _set_record(dc, ch, unit, mode):
    dc.config.channel_target_units[ch] = unit
    dc.config.channel_amplitude_modes[ch] = mode


def test_series_are_in_the_channel_record_unit_and_mode(view, monkeypatch):
    dc = view.collector
    _set_record(dc, 0, 'in/s', 'RMS')
    view.rebuild()
    monkeypatch.setattr(view, 'on_screen', lambda cid: True)
    snap = dc.snapshot()
    view.render(snap)
    r = dc.result_view(snap, 0, 'in/s', 'RMS', peaks=True)
    assert list(dpg.get_value(ui.chart_series('c2', 0))[1]) == pytest.approx(r.spectrum.tolist())
    times, values = dc.get_trend_for_display('in/s', 'RMS', [0])[0]
    assert list(dpg.get_value(ui.chart_series('c3', 0))[1]) == pytest.approx(values)
    assert dpg.get_item_label(ui.chart_axis('c2', 'y')) == 'Amplitude, in/s RMS'


def test_a_record_unit_change_builds_again(view):
    before = _plot_id('c2')
    _set_record(view.collector, 0, 'in/s', 'RMS')
    view.rebuild()
    assert _plot_id('c2') != before


# ---------------------------------------------------------------------------
# Two units on a chart; a third is not shown
# ---------------------------------------------------------------------------

def _parent_plot(series):
    """The plot of a series: series -> y axis -> plot."""
    return dpg.get_item_parent(dpg.get_item_parent(series))


def test_two_units_are_two_subplots_of_one_x_range(view, monkeypatch):
    """ch0 has a g sensor, ch1 none (mV): each gets its own subplot, with data."""
    layout = view.collector.chart_set
    view.collector.chart_set = layout.replace_chart(
        layout.chart('c2').evolve(unit_axes='subplots'))
    view.rebuild()
    monkeypatch.setattr(view, 'on_screen', lambda cid: True)
    snap = view.collector.snapshot()
    view.render(snap)
    assert _parent_plot(ui.chart_series('c2', 0)) == _plot_id('c2')
    assert _parent_plot(ui.chart_series('c2', 1)) == dpg.get_alias_id(ui.chart_plot('c2', 1))
    assert dpg.get_item_label(ui.chart_axis('c2', 'y')) == 'Amplitude, g 0-P'
    assert dpg.get_item_label(ui.chart_axis('c2', 'yb')) == 'Amplitude, mV 0-P'
    r1 = view.collector.result_view(snap, 1, None, None, peaks=False)
    assert r1.unit == 'mV'
    assert list(dpg.get_value(ui.chart_series('c2', 1))[1]) == pytest.approx(r1.spectrum.tolist())
    subplots = dpg.get_item_parent(_plot_id('c2'))
    conf = dpg.get_item_configuration(subplots)
    assert conf['link_all_x'] is True
    assert list(conf['row_ratios']) == [1.0, 1.0]
    assert dpg.get_item_configuration(ui.chart_note('c2'))['show'] is False


def test_two_units_on_a_second_y_axis_are_one_plot_by_default(view):
    assert not dpg.does_item_exist(ui.chart_plot('c2', 1))
    assert _parent_plot(ui.chart_series('c2', 0)) == _plot_id('c2')
    assert _parent_plot(ui.chart_series('c2', 1)) == _plot_id('c2')
    assert dpg.get_item_parent(ui.chart_series('c2', 1)) == dpg.get_alias_id(
        ui.chart_axis('c2', 'yb'))


def test_a_unit_change_to_a_third_unit_builds_again_and_excludes_the_channel(view):
    """g, g and mm: two units. ch1 to in/s: ch2 (mm) is then a third unit."""
    dc = view.collector
    dc.config.enabled_channels = [0, 1, 2]
    dc.set_scope_sensor(1, ScopeSensor(name='acc', engineering_units='g', sensitivity=100.0))
    dc.set_scope_sensor(2, ScopeSensor(name='prox', engineering_units='mm', sensitivity=8.0))
    dc.chart_set = ChartSet((ChartSpec('c1', 'spectrum', 'S', channels=(0, 1, 2)),))
    view.rebuild()
    assert 'third unit' not in dpg.get_item_label(ui.chart_series('c1', 2))
    _set_record(dc, 1, 'in/s', '0-P')
    view.rebuild()
    assert 'a third unit (mm 0-P)' in dpg.get_item_label(ui.chart_series('c1', 2))


def test_a_channel_of_a_third_unit_has_an_empty_series_and_the_reason(view, monkeypatch):
    dc = view.collector
    dc.config.enabled_channels = [0, 1, 2]
    dc.set_scope_sensor(2, ScopeSensor(name='prox', engineering_units='mm', sensitivity=8.0))
    dc.chart_set = ChartSet((ChartSpec('c1', 'spectrum', 'S', channels=(0, 1, 2)),))
    view.rebuild()
    monkeypatch.setattr(view, 'on_screen', lambda cid: True)
    view.render(dc.snapshot())
    label = dpg.get_item_label(ui.chart_series('c1', 2))
    assert 'a third unit (mm 0-P)' in label
    assert _xs(ui.chart_series('c1', 2)) == []
    assert 'ch2: a third unit' in dpg.get_value(ui.chart_note('c1'))


def test_an_absent_channel_stays_on_the_chart_and_says_so(view):
    view.collector.chart_set = _layout(
        ChartSpec('c4', 'spectrum', 'Absent', channels=(0, 3)))
    view.rebuild()
    assert dpg.get_item_label(ui.chart_series('c4', 3)).endswith('not present')
    assert 'ch3: not present' in dpg.get_value(ui.chart_note('c4'))
    assert dpg.get_item_configuration(ui.chart_note('c4'))['show'] is True


def test_a_chart_with_no_problem_hides_its_note(view):
    assert dpg.get_item_configuration(ui.chart_note('c3'))['show'] is False


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def test_page_id_of_tab_inverts_page_tab():
    assert page_id_of_tab(ui.page_tab('p12')) == 'p12'
    assert page_id_of_tab('PLT_FREQ') is None
    assert page_id_of_tab('') is None


def test_envelope_scale_is_the_si_scale_and_the_mode():
    assert envelope_scale('g', 'g', '0-P') == 1.0
    assert envelope_scale('g', 'mm/s2', '0-P') == pytest.approx(9806.65)
    assert envelope_scale('g', 'g', 'RMS') == pytest.approx(1 / math.sqrt(2))
    assert envelope_scale('g', 'g', 'P-P') == pytest.approx(2.0)


def test_envelope_search_fmax_is_reexported_from_gui():
    from rev80.gui import envelope_search_fmax
    assert envelope_search_fmax is gui_charts.envelope_search_fmax


def test_the_arm_pattern_leaves_out_a_gui_charts_import():
    """tests/conftest.py must leave out a test module that imports gui_charts."""
    from conftest import _GUI_IMPORT
    for line in ('from rev80.gui_charts import ChartsView',
                 'from rev80.gui_charts_tab import ChartsTab',
                 'import rev80.gui_charts',
                 'from rev80 import gui_charts',
                 'from rev80.gui import GUI'):
        assert _GUI_IMPORT.search(line), line
    for line in ('from rev80.charts import ChartSet', 'import rev80'):
        assert not _GUI_IMPORT.search(line), line


# ---------------------------------------------------------------------------
# The main window
# ---------------------------------------------------------------------------

def test_the_main_window_shows_the_charts_of_the_collector(monkeypatch, tmp_path):
    """Build the window, swap in a live collector, display one frame."""
    from rev80 import config as cfg_mod
    from rev80.gui import GUI
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'cfg'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setattr(cfg_mod.sys, 'platform', 'linux')
    dpg.create_context()
    try:
        app = GUI()
        app._create_gui()
        dc = _collector(3)
        dc.chart_set = None                     # the default layout
        dc.sensor = rev80.VibeSensor.simulated()
        app.collector = dc
        app._on_data_source_changed()
        # No viewport: nothing reports visible. Draw the page as a tab change does.
        monkeypatch.setattr(app._charts, 'on_screen', lambda cid: True)
        app._display_frame_inner()
        assert _tab_ids() == ['p1']
        assert [c for c in app._charts._pages[0].frames] == ['c1', 'c2', 'c3']
        snap = dc.snapshot()
        r = dc.result_view(snap, 0, *dc.default_view_of(0), peaks=False)
        assert list(dpg.get_value(ui.chart_series('c2', 0))[1]) == pytest.approx(
            r.spectrum.tolist())
        times, values = dc.get_trend_for_display(None, None, [0])[0]
        assert list(dpg.get_value(ui.chart_series('c3', 0))[1]) == pytest.approx(values)
        assert values[-1] == pytest.approx(1.0, rel=1e-3)   # 100 mV at 100 mV/g
    finally:
        dpg.destroy_context()


class _RecordingMonitor:
    is_recording = True

    def __init__(self):
        self.calls = 0

    def on_results(self, results, history) -> None:
        self.calls += 1


def test_a_recording_keeps_its_frames_while_the_layout_is_edited(monkeypatch, tmp_path):
    """The layout changes the display only: a recording does not lock the editor,
    and each frame still goes to the monitor in edit mode and after an edit."""
    from rev80 import config as cfg_mod
    from rev80 import icons
    from rev80.gui import GUI
    monkeypatch.setattr(icons, '_font_tag', None)      # the font of an earlier context
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'cfg'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setattr(cfg_mod.sys, 'platform', 'linux')
    dpg.create_context()
    try:
        app = GUI()
        app._create_gui()
        dc = _collector(2)
        dc.sensor = rev80.VibeSensor.simulated()
        app.collector = dc
        app._on_data_source_changed()
        monitor = _RecordingMonitor()
        app._monitor = monitor
        app._set_recording_lock(True)
        editor = app._charts.editor

        editor.toggle_editing()
        assert editor.editing
        assert dpg.get_item_configuration(ui.EDIT_LAYOUT_BUTTON)['show']
        app._display_frame_inner()
        page = dc.chart_layout().effective_pages()[0]
        editor.split(page.page_id, 0, splits.H)
        app._display_frame_inner()
        editor.toggle_editing()
        app._display_frame_inner()

        assert not editor.editing
        assert dc.chart_layout().page(page.page_id).frames == (
            page.frames[0], None) + page.frames[1:]
        assert monitor.calls == 3
    finally:
        dpg.destroy_context()


# ---------------------------------------------------------------------------
# Peaks-table widget pool
# ---------------------------------------------------------------------------

_COLS = ['Frequency (Hz)', 'Amp., g 0-P']


def _shown_rows(cid, ch):
    out = []
    i = 0
    while dpg.does_item_exist(ui.card_peak_row(cid, ch, i)):
        if dpg.get_item_configuration(ui.card_peak_row(cid, ch, i))['show']:
            out.append(tuple(dpg.get_value(ui.card_peak_cell(cid, ch, i, c)) for c in range(2)))
        i += 1
    return out


def test_the_table_shows_exactly_the_new_rows(view):
    view._update_peaks_table('s1', 0, _COLS, [(1.0, 0.5), (2.0, 0.25), (3.0, 0.1)])
    view._update_peaks_table('s1', 0, _COLS, [(4.0, 0.9)])
    assert _shown_rows('s1', 0) == [('4.0', '0.9')]
    view._update_peaks_table('s1', 0, _COLS, [(4.0, 0.9), (5.0, 0.8)])
    assert _shown_rows('s1', 0) == [('4.0', '0.9'), ('5.0', '0.8')]


def test_after_a_clear_a_shorter_table_hides_the_old_rows(view):
    view._update_peaks_table('s1', 0, _COLS, [(1.0, 0.5), (2.0, 0.25), (3.0, 0.1)])
    view.clear()
    view._update_peaks_table('s1', 0, _COLS, [(1.0, 0.5)])
    assert _shown_rows('s1', 0) == [('1.0', '0.5')]


def test_after_a_clear_a_longer_table_shows_the_hidden_rows(view):
    view._update_peaks_table('s1', 0, _COLS, [(1.0, 0.5), (2.0, 0.25), (3.0, 0.1)])
    view._update_peaks_table('s1', 0, _COLS, [(1.0, 0.5)])
    view.clear()
    view._update_peaks_table('s1', 0, _COLS, [(1.0, 0.5), (2.0, 0.25)])
    assert _shown_rows('s1', 0) == [('1.0', '0.5'), ('2.0', '0.25')]


# ---------------------------------------------------------------------------
# Review findings
# ---------------------------------------------------------------------------

def test_a_rebuild_requests_a_redraw(view):
    before = view.host.redraws
    view.rebuild()
    assert view.host.redraws == before + 1


def test_clear_empties_every_part_of_a_card(view, monkeypatch):
    monkeypatch.setattr(view, 'on_screen', lambda cid: True)
    view.render(view.collector.snapshot())
    assert _shown_rows('s1', 0)
    view.clear()
    assert dpg.get_value(ui.card('s1', 0, 'overall')) == '--'
    assert dpg.get_value(ui.card('s1', 0, 'scalars')) == 'Crest -   Kurt -'
    assert dpg.get_value(ui.card('s1', 0, 'found')) == ''
    assert dpg.get_value(ui.card('s1', 0, 'avg')) == ''
    assert _shown_rows('s1', 0) == []


def _tach_on_1(view):
    cfg = view.collector.config
    cfg.channel_roles = {1: 'tachometer'}


def test_orbit_never_draws_a_tachometer_channel(view, monkeypatch):
    _tach_on_1(view)
    view.collector.set_scope_sensor(0, None)         # both channels reach mV
    view.collector.chart_set = _layout(
        ChartSpec('c4', 'orbit', 'Orbit', channels=(0, 1)))
    view.rebuild()
    monkeypatch.setattr(view, 'on_screen', lambda cid: True)
    view.render(view.collector.snapshot())
    tag = ui.chart_series('c4', 1)
    assert not dpg.does_item_exist(tag) or _xs(tag) == []


def test_a_disabled_tachometer_is_still_not_a_vibration_series(view):
    cfg = view.collector.config
    cfg.channel_roles = {3: 'tachometer'}          # not enabled
    view.collector.chart_set = _layout(
        ChartSpec('c4', 'spectrum', 'S', channels=(0, 3)))
    view.rebuild()
    assert not dpg.does_item_exist(ui.chart_series('c4', 3))


def test_orbit_pairs_samples_of_the_same_time():
    """Two traces with different windows pair by time, not by index."""
    from rev80.gui_charts import same_time_indices
    period = 1 / 5120.0
    t_x = np.arange(100, 740) * period
    t_y = np.arange(64, 704) * period
    ix, iy = same_time_indices(t_x, t_y)
    assert np.array_equal(t_x[ix], t_y[iy])
    assert len(ix) == 704 - 100


def test_orbit_draws_y_against_x_of_one_frame(view, monkeypatch):
    dc = view.collector
    dc.set_scope_sensor(1, ScopeSensor(name='acc', engineering_units='g', sensitivity=100.0))
    dc.chart_set = _layout(ChartSpec('c4', 'orbit', 'Orbit', channels=(0, 1)))
    view.rebuild()
    monkeypatch.setattr(view, 'on_screen', lambda cid: True)
    snap = dc.snapshot()
    view.render(snap)
    rx = dc.result_view(snap, 0, 'g', None, peaks=False)
    ry = dc.result_view(snap, 1, 'g', None, peaks=False)
    xs, ys = dpg.get_value(ui.chart_series('c4', 1))[:2]
    assert list(xs) == pytest.approx(rx.time_data.tolist())
    assert list(ys) == pytest.approx(ry.time_data.tolist())


def test_the_gui_rebuilds_the_charts_on_acquisition_apply():
    import inspect
    from rev80.gui import GUI
    assert '_charts.rebuild()' in inspect.getsource(GUI._on_acq_apply)


def test_a_swap_drops_the_snapshot_of_the_old_collector():
    import inspect
    from rev80.gui import GUI
    assert 'self._last_snapshot = None' in inspect.getsource(GUI._on_data_source_changed)


# ---------------------------------------------------------------------------
# Envelope chart: the SI scale and the mode of the sensor-EU result
# ---------------------------------------------------------------------------

def _bearing_collector():
    """Channel 0: a g sensor on a bearing signal with a 4 kHz resonance."""
    cfg = rev80.AcquisitionSettings()
    cfg.maxfreq, cfg.binsize = 1000.0, 2.0
    cfg.enabled_channels = [0]
    dc = rev80.DataCollector(config=cfg)
    dc.set_scope_sensor(0, ScopeSensor(name='acc', engineering_units='g', sensitivity=100.0))
    dc.init_trend_channels()
    dc.sensor = object()
    dc.stream = _LiveStream()
    block = sim.GenerateBearingVibration(sim._RawRateView(cfg), seed=11)
    dc.receive_data({
        'data': (block * 100.0)[:, None], 'channels': [0], 'status': 'OKAY',
        'timestamp': datetime(2026, 10, 20), 'rel_time': 0.0,
        'samplerate': cfg.raw_samplerate, 'overflow_mask': 0, 'degraded': False,
    })
    tick(dc)
    return dc


@pytest.mark.parametrize('target_unit, mode, factor', [
    ('', '0-P', 1.0),
    ('in/s', 'RMS', 1 / math.sqrt(2)),
    ('mm/s2', 'P-P', 2.0),
])
def test_the_envelope_chart_is_the_sensor_eu_in_the_channel_mode(view, target_unit, mode,
                                                                factor, monkeypatch):
    """The sensor quantity, whatever the record unit; the record mode."""
    from rev80 import envelope as rev80_env
    view.host.collector = dc = _bearing_collector()
    _set_record(dc, 0, target_unit, mode)
    dc.chart_set = ChartSet((ChartSpec('c1', 'envelope', 'E', channels=(0,)),))
    view.rebuild()
    dpg.set_value(ui.chart_env('c1', 'lo'), 3000.0)
    dpg.set_value(ui.chart_env('c1', 'hi'), 5000.0)
    monkeypatch.setattr(view, 'on_screen', lambda cid: True)
    snap = dc.snapshot()
    view.render(snap)
    signal, fs, eu = dc.eu_scaled_raw(0, snap.frame[0])
    assert eu == 'g'
    freq, amp = rev80_env.envelope_spectrum(signal, fs, band=(3000.0, 5000.0))
    xs, ys = dpg.get_value(ui.chart_series('c1', 0))[:2]
    assert list(xs) == pytest.approx(freq.tolist())
    assert list(ys) == pytest.approx((amp * factor).tolist(), rel=1e-9)
    assert max(ys) > 0
    assert dpg.get_item_label(ui.chart_axis('c1', 'y')) == f'Envelope, g {mode}'


def test_an_envelope_chart_not_on_screen_is_not_drawn(view, monkeypatch):
    view.host.collector = dc = _bearing_collector()
    dc.chart_set = ChartSet((ChartSpec('c1', 'envelope', 'E', channels=(0,)),
                             ChartSpec('c2', 'waveform', 'W', channels=(0,))))
    view.rebuild()
    calls = []
    monkeypatch.setattr(view, 'envelope_series', lambda *a: calls.append(a))
    monkeypatch.setattr(view, 'on_screen', lambda cid: cid == 'c2')
    view.render(dc.snapshot())
    assert calls == []
    assert _xs(ui.chart_series('c1', 0)) == []


# ---------------------------------------------------------------------------
# Trend: shaft speed on y2
# ---------------------------------------------------------------------------

def _trend_with_rpm(view, unit='in/s', mode='RMS'):
    _tach_on_1(view)
    dc = view.collector
    _set_record(dc, 0, unit, mode)
    nan = float('nan')
    dc.tach_trend[1] = {'rel_times': [0.0, 0.5, 1.0, 1.5],
                        'rpm': [1800.0, nan, 1806.0, 1803.0],
                        'rpm_p10': [nan, nan, 1790.0, nan],
                        'rpm_p90': [nan, nan, 1830.0, nan],
                        'quality': ['ok', 'ok', 'unsteady', 'ok']}
    dc.chart_set = ChartSet((ChartSpec('c1', 'trend', 'T', channels=(0,), show_rpm=True, tach_channel=1),))
    view.rebuild()
    view.render(dc.snapshot(), force='p1')
    return dpg.get_value(ui.chart_rpm('c1'))[:2]


def test_shaft_speed_on_y2_skips_a_missing_reading(view):
    xs, ys = _trend_with_rpm(view)
    assert list(xs) == [0.0, 1.0, 1.5]
    assert list(ys) == pytest.approx([1800.0, 1806.0, 1803.0])
    assert dpg.get_item_parent(ui.chart_rpm('c1')) == dpg.get_alias_id(
        ui.chart_axis('c1', 'y2'))


def test_a_flagged_shaft_speed_has_a_marker_and_a_10_90_bar(view):
    """The line goes through every point; only the unsteady one is marked."""
    xs, _ = _trend_with_rpm(view)
    assert list(xs) == [0.0, 1.0, 1.5], 'the line is continuous through the flag'
    mx, my = dpg.get_value(ui.chart_rpm_flag('c1', 'marker'))[:2]
    assert list(mx) == [1.0] and list(my) == pytest.approx([1806.0])
    bx, by, below, above = dpg.get_value(ui.chart_rpm_flag('c1', 'bar'))[:4]
    assert list(bx) == [1.0]
    assert list(below) == pytest.approx([16.0]) and list(above) == pytest.approx([24.0])
    y2 = dpg.get_alias_id(ui.chart_axis('c1', 'y2'))
    for part in ('marker', 'bar'):
        assert dpg.get_item_parent(ui.chart_rpm_flag('c1', part)) == y2


def test_the_flag_bar_is_in_the_rotation_unit(view):
    view.collector.config.rotation_unit = 'Hz'
    _trend_with_rpm(view)
    _, by, below, above = dpg.get_value(ui.chart_rpm_flag('c1', 'bar'))[:4]
    assert list(by) == pytest.approx([30.1])
    assert list(below) == pytest.approx([16.0 / 60]) and list(above) == pytest.approx([24.0 / 60])


def test_shaft_speed_has_no_unit_scaling(view):
    """The record unit never scales a shaft speed; only the rotation unit does."""
    _, in_s = _trend_with_rpm(view, 'in/s', 'RMS')
    _, g = _trend_with_rpm(view, 'g', 'P-P')
    assert list(in_s) == list(g)
    view.collector.config.rotation_unit = 'Hz'
    _, hz = _trend_with_rpm(view)
    assert list(hz) == pytest.approx([30.0, 30.1, 30.05])


def test_a_trend_cursor_is_on_each_subplot(view, monkeypatch):
    """ch0 in g, ch1 in mV: two subplots, a browse cursor on each."""
    dc = view.collector
    dc.chart_set = ChartSet((ChartSpec('c1', 'trend', 'T', channels=(0, 1),
                                       unit_axes='subplots'),))
    view.rebuild()
    monkeypatch.setattr(type(dc), 'is_streaming', property(lambda s: False))
    view.update_cursors(dc.snapshot())
    for sub, axis in ((0, 'y'), (1, 'yb')):
        assert dpg.get_item_parent(ui.chart_cursor('c1', sub)) == dpg.get_alias_id(
            ui.chart_axis('c1', axis))
    view.set_burst_lines([0.5])
    assert dpg.does_item_exist(ui.chart_bursts('c1', 1))


def test_subplots_to_a_second_axis_drops_the_second_plot_and_its_cursor(view, monkeypatch):
    dc = view.collector
    spec = ChartSpec('c1', 'trend', 'T', channels=(0, 1), unit_axes='subplots')
    dc.chart_set = ChartSet((spec,))
    view.rebuild()
    monkeypatch.setattr(type(dc), 'is_streaming', property(lambda s: False))
    view.update_cursors(dc.snapshot())
    assert dpg.does_item_exist(ui.chart_cursor('c1', 1))
    dc.chart_set = ChartSet((spec.evolve(unit_axes='second axis'),))
    view.rebuild()
    view.update_cursors(dc.snapshot())
    assert not dpg.does_item_exist(ui.chart_plot('c1', 1))
    assert not dpg.does_item_exist(ui.chart_cursor('c1', 1))


def test_a_trend_in_two_units_with_shaft_speed_has_three_y_axes_each_scaled(view):
    """Second axis: g and mV on y and yb, shaft speed on y2; each unit to its own peak."""
    dc = view.collector
    dc.config.enabled_channels = [0, 1, 2]
    dc.config.channel_roles = {2: 'tachometer'}
    dc.chart_set = ChartSet((ChartSpec('c1', 'trend', 'T', channels=(0, 1),
                                       show_rpm=True, tach_channel=2),))
    view.rebuild()
    plot = _plot_id('c1')
    for axis in ('y', 'yb', 'y2'):
        assert dpg.get_item_parent(ui.chart_axis('c1', axis)) == plot
    locked = view.autoscale(0.0, 100.0)
    assert {ui.chart_axis('c1', 'y'), ui.chart_axis('c1', 'yb')} <= set(locked)


def test_a_trend_without_shaft_speed_has_no_y2(view):
    view.collector.chart_set = _layout()
    view.rebuild()
    assert not dpg.does_item_exist(ui.chart_axis('c3', 'y2'))


# ---------------------------------------------------------------------------
# Orbit: two traces of one frame, each in its record unit
# ---------------------------------------------------------------------------

def test_orbit_in_mixed_units_has_no_equal_aspects(view):
    """ch0 in g, ch1 (no sensor) in mV: each axis says its unit."""
    view.collector.chart_set = _layout(ChartSpec('c4', 'orbit', 'Orbit', channels=(0, 1)))
    view.rebuild()
    assert dpg.get_item_configuration(ui.chart_plot('c4'))['equal_aspects'] is False
    assert dpg.get_item_label(ui.chart_axis('c4', 'x')).endswith(', g')
    assert dpg.get_item_label(ui.chart_axis('c4', 'y')).endswith(', mV')


def test_orbit_in_an_integrated_unit_has_the_same_span_and_equal_axes(view, monkeypatch):
    dc = view.collector
    dc.set_scope_sensor(1, ScopeSensor(name='acc', engineering_units='g', sensitivity=100.0))
    _set_record(dc, 0, 'in/s', '')
    _set_record(dc, 1, 'in/s', '')
    dc.chart_set = _layout(ChartSpec('c4', 'orbit', 'Orbit', channels=(0, 1)))
    view.rebuild()
    monkeypatch.setattr(view, 'on_screen', lambda cid: cid == 'c4')
    snap = dc.snapshot()
    view.render(snap)
    rx = dc.result_view(snap, 0, 'in/s', None, peaks=False)
    ry = dc.result_view(snap, 1, 'in/s', None, peaks=False)
    assert rx.unit == ry.unit == 'in/s'
    assert np.array_equal(rx.time_vec, ry.time_vec)            # the same span
    xs, ys = dpg.get_value(ui.chart_series('c4', 1))[:2]
    assert list(xs) == pytest.approx(rx.time_data.tolist())
    assert list(ys) == pytest.approx(ry.time_data.tolist())
    assert dpg.get_item_configuration(ui.chart_plot('c4'))['equal_aspects'] is True
    assert dpg.get_item_label(ui.chart_axis('c4', 'x')).endswith(', in/s')
    assert dpg.get_item_label(ui.chart_axis('c4', 'y')).endswith(', in/s')


# ---------------------------------------------------------------------------
# Axes over a rebuild: keep an unchanged chart, autoscale a new build
# ---------------------------------------------------------------------------

def _plot_id(cid):
    return dpg.get_alias_id(ui.chart_plot(cid))


def test_a_rebuild_with_no_change_keeps_the_plots_and_their_axes(view):
    before = _plot_id('c1')
    view.host._autoscale_pending = False
    view.rebuild()
    assert _plot_id('c1') == before
    assert view.host._autoscale_pending is False


def test_a_rebuild_with_no_change_still_redraws(view):
    before = view.host.redraws
    view.rebuild()
    assert view.host.redraws == before + 1


def test_a_layout_change_builds_again_and_autoscales(view):
    before = _plot_id('c1')
    view.host._autoscale_pending = False
    view.collector.chart_set = _layout(
        ChartSpec('c4', 'spectrum', 'Second', channels=(0,)))
    view.rebuild()
    assert _plot_id('c1') != before
    assert view.host._autoscale_pending is True


def test_a_channel_name_change_builds_again(view):
    before = _plot_id('c1')
    view.collector.config.channel_names = {0: 'Motor DE'}
    view.rebuild()
    assert _plot_id('c1') != before
    assert dpg.get_item_label(ui.chart_series('c1', 0)) == 'Motor DE'


def test_a_sensor_unit_change_builds_again(view):
    before = _plot_id('c1')
    view.collector.set_scope_sensor(1, ScopeSensor(name='acc2', engineering_units='g',
                                                   sensitivity=100.0))
    view.rebuild()
    assert _plot_id('c1') != before


def test_a_band_change_builds_again(view, monkeypatch):
    before = _plot_id('c3')
    monkeypatch.setattr(view.host, '_band_suffix', lambda: '  10-1000 Hz')
    view.rebuild()
    assert _plot_id('c3') != before


def test_a_new_collector_builds_again(view):
    before = _plot_id('c1')
    view.host.collector = _collector(frames=1)
    view.rebuild()
    assert _plot_id('c1') != before


def test_the_main_window_has_two_resizable_panes_at_1_to_4(monkeypatch, tmp_path):
    """Controls and charts only: the results cards are in the controls pane."""
    from rev80 import config as cfg_mod
    from rev80 import icons
    from rev80.gui import GUI
    monkeypatch.setattr(icons, '_font_tag', None)      # the font of an earlier context
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'cfg'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setattr(cfg_mod.sys, 'platform', 'linux')
    dpg.create_context()
    try:
        GUI()._create_gui()
        table = ui.MAIN_PANES
        assert dpg.get_item_configuration(table)['resizable'] is True
        cols = dpg.get_item_children(table, 0)
        weights = [dpg.get_item_configuration(c)['init_width_or_weight'] for c in cols]
        assert weights == [1.0, 4.0]
        (row,) = dpg.get_item_children(table, 1)
        controls, charts_pane = dpg.get_item_children(row, 1)

        def inside(item, ancestor):
            while item:
                if item == ancestor:
                    return True
                item = dpg.get_item_parent(item)
            return False
        for tag in (ui.FRAME_INFO_SECTION, ui.CH_WARNINGS_SECTION, ui.ch_result_section(0)):
            assert inside(dpg.get_alias_id(tag), controls), tag
        assert inside(dpg.get_alias_id(ui.MAIN_CHART_TAB_BAR), charts_pane)
    finally:
        dpg.destroy_context()


def test_the_device_refresh_button_is_icon_wide(monkeypatch, tmp_path):
    from rev80 import config as cfg_mod
    from rev80 import icons
    from rev80.gui import GUI
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'cfg'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setattr(cfg_mod.sys, 'platform', 'linux')
    monkeypatch.setattr(icons, '_font_tag', None)
    try:
        GUI()._create_gui()
        assert dpg.get_item_configuration(ui.DEVSETUP_REFRESH)['width'] == icons.ICON_BUTTON_W
    finally:
        dpg.destroy_context()


# ---------------------------------------------------------------------------
# Waterfall chart: trend, region of interest, one waterfall for each channel
# ---------------------------------------------------------------------------

def _waterfall_view(view, monkeypatch, frames=5, channels=(0, 1)):
    from rev80.gui_waterfall import n_rows_for
    dc = _collector(frames=frames)
    view.host.collector = dc
    dc.chart_set = _layout(ChartSpec('w', 'waterfall', 'Waterfall', channels=channels))
    view.rebuild()
    monkeypatch.setattr(view, 'on_screen', lambda cid: True)
    return dc, n_rows_for(dc.config.cache_frames)


def _row(cid, ch, row):
    """((xs, ys), fill) of a row: the points of its jet segments, or of its
    grey line for a flagged row, in frequency order."""
    from rev80.waterfall import N_COLOUR_LEVELS
    points = {}
    for level in range(N_COLOUR_LEVELS):
        xs, ys = dpg.get_value(ui.chart_wf(cid, f'seg{level}', ch, row))[:2]
        points.update(zip(xs, ys))
    xs, ys = dpg.get_value(ui.chart_wf(cid, 'line', ch, row))[:2]
    points.update(zip(xs, ys))
    keys = sorted(points)
    return ((keys, [points[x] for x in keys]),
            dpg.get_value(ui.chart_wf(cid, 'fill', ch, row))[:3])


def _segments(cid, ch, row, level):
    return dpg.get_value(ui.chart_wf(cid, f'seg{level}', ch, row))[:2]


def test_a_waterfall_has_a_trend_a_strip_and_a_plot_for_each_channel(view, monkeypatch):
    _waterfall_view(view, monkeypatch)
    assert dpg.does_item_exist(ui.chart_series('w', 0))       # the trend
    assert dpg.does_item_exist(ui.chart_wf('w', 'roi'))
    for ch in (0, 1):
        assert dpg.does_item_exist(ui.chart_wf('w', 'plot', ch))


def test_waterfall_rows_are_the_record_spectra_latest_at_the_back(view, monkeypatch):
    """Row 0 (drawn first, at the back) is the latest frame. Each row is its
    frame's record spectrum, at its frame time, all scaled by one k."""
    dc, n_rows = _waterfall_view(view, monkeypatch)
    snap = dc.snapshot()
    view.render(snap)
    frames = snap.frames
    for ch in (0, 1):
        spectra = [dc.record_view_of_sample(ch, f[ch]) for f in frames]
        peak = max(float(np.max(r.spectrum)) for r in spectra)
        k = 3.0 * 1.0 / peak                           # ROW_HEIGHT_PERIODS, 1 s frames
        for row in range(len(frames)):
            (xs, ys), (_, _, base) = _row('w', ch, row)
            sample = frames[len(frames) - 1 - row][ch]
            r = spectra[len(frames) - 1 - row]
            assert list(xs) == pytest.approx(r.freq.tolist())
            assert list(ys) == pytest.approx((sample.rel_time + k * r.spectrum).tolist())
            assert list(base) == pytest.approx([sample.rel_time] * len(xs))
        (xs, _), _ = _row('w', ch, len(frames))
        assert list(xs) == []                          # an unused row is empty


def test_a_flagged_frame_is_a_grey_row_with_no_fill(view, monkeypatch):
    dc, _ = _waterfall_view(view, monkeypatch)
    snap = dc.snapshot()
    snap.frames[1][0].overflow = True                  # row 3 of 5
    view.render(snap)
    (xs, _), (fx, _, _) = _row('w', 0, 3)
    assert len(xs) > 0 and list(fx) == []
    assert len(dpg.get_value(ui.chart_wf('w', 'line', 0, 3))[0]) == len(xs)   # grey
    assert all(list(_segments('w', 0, 3, lv)[0]) == [] for lv in range(12))
    assert list(dpg.get_value(ui.chart_wf('w', 'line', 0, 2))[0]) == []     # jet
    assert '1 overload or degraded' in dpg.get_value(ui.chart_wf('w', 'info'))


def test_the_roi_selects_rows_and_latest_frames_follows_the_cache(view, monkeypatch):
    dc, _ = _waterfall_view(view, monkeypatch)
    view.render(dc.snapshot())
    assert dpg.get_value(ui.chart_wf('w', 'roi'))[::2] == [0.0, 4.0]
    dpg.set_value(ui.chart_wf('w', 'roi'), [0.5, 0.0, 2.5, 1.0])
    view._waterfall._on_roi_drag('w')
    view.render(dc.snapshot())
    (xs, _), _ = _row('w', 0, 1)
    assert len(xs) > 0
    (xs, _), _ = _row('w', 0, 2)
    assert list(xs) == []                              # frames 1 and 2 only
    assert dpg.get_value(ui.chart_wf('w', 'roi_lines'))[0] == [0.5, 2.5]
    view._waterfall.reset_roi('w')
    view.render(dc.snapshot())
    assert view._waterfall.roi['w'] is None
    (xs, _), _ = _row('w', 0, 4)
    assert len(xs) > 0


def _force_limit(view, dc, monkeypatch, limit, n_channels=2):
    """A fixed row cost that gives `limit` frames in the draw budget."""
    from rev80 import waterfall as wf
    budget = wf.DRAW_BUDGET_FRACTION * dc.config.acquisition_period
    view._waterfall._row_cost['w'] = budget / (n_channels * (limit + 0.5))
    view._waterfall._limit.pop('w', None)
    monkeypatch.setattr(view._waterfall, '_measure', lambda *a: None)


def test_the_latest_frames_that_draw_in_the_budget_are_shown(view, monkeypatch):
    dc, _ = _waterfall_view(view, monkeypatch)
    view.render(dc.snapshot())
    (xs, _), _ = _row('w', 0, 4)
    assert len(xs) > 0                                 # 5 frames fit
    _force_limit(view, dc, monkeypatch, 2)
    view.render(dc.snapshot())
    assert view._waterfall._limit['w'] == 2
    for row in (0, 1):
        assert len(_row('w', 0, row)[0][0]) > 0
    for row in (2, 3, 4):                              # emptied when the region shrank
        (xs, _), (fx, _, _) = _row('w', 0, row)
        assert list(xs) == [] and list(fx) == []
    assert dpg.get_value(ui.chart_wf('w', 'roi'))[::2] == [3.0, 4.0]
    assert view._waterfall.roi['w'] is None            # still follows the cache
    info = dpg.get_value(ui.chart_wf('w', 'info'))
    assert info.startswith('latest 3.0 to 4.0 s: 2 frames') and 'limit 2 frames' in info


def test_a_dragged_roi_is_cut_to_the_limit_from_the_edge_that_moved(view, monkeypatch):
    dc, _ = _waterfall_view(view, monkeypatch)
    _force_limit(view, dc, monkeypatch, 2)
    view.render(dc.snapshot())                         # shows 3.0 to 4.0
    dpg.set_value(ui.chart_wf('w', 'roi'), [0.5, 0.0, 4.0, 1.0])   # start moved
    view._waterfall._on_roi_drag('w')
    view.render(dc.snapshot())
    assert view._waterfall.roi['w'] == (3.0, 4.0)
    dpg.set_value(ui.chart_wf('w', 'roi'), [1.0, 0.0, 2.0, 1.0])
    view._waterfall._on_roi_drag('w')
    dpg.set_value(ui.chart_wf('w', 'roi'), [1.0, 0.0, 3.5, 1.0])   # end moved
    view._waterfall._on_roi_drag('w')
    view.render(dc.snapshot())
    assert view._waterfall.roi['w'] == (1.0, 2.0)


def test_the_row_cost_is_measured_without_the_new_spectra(view, monkeypatch):
    dc, _ = _waterfall_view(view, monkeypatch)
    real = dc.record_view_of_sample

    def slow(ch, s):
        import time
        time.sleep(0.01)
        return real(ch, s)
    monkeypatch.setattr(dc, 'record_view_of_sample', slow)
    view.render(dc.snapshot())                         # 10 new spectra, 0.1 s
    assert view._waterfall._row_cost['w'] < 0.01


def test_a_cached_frame_is_transformed_once(view, monkeypatch):
    dc, _ = _waterfall_view(view, monkeypatch, channels=(0,))
    calls = []
    real = dc.record_view_of_sample
    monkeypatch.setattr(dc, 'record_view_of_sample',
                        lambda ch, s: calls.append(ch) or real(ch, s))
    view.render(dc.snapshot())
    assert len(calls) == 5
    view.render(dc.snapshot())
    assert len(calls) == 5


def test_a_settings_change_transforms_the_cached_frames_again(view, monkeypatch):
    dc, _ = _waterfall_view(view, monkeypatch, channels=(0,))
    view.render(dc.snapshot())
    before = _row('w', 0, 0)[0][0]
    dc.config.maxfreq = 500.0
    view.render(dc.snapshot())
    assert max(_row('w', 0, 0)[0][0]) < max(before)


def test_the_scale_bar_reads_a_round_value_in_the_record_unit(view, monkeypatch):
    dc, _ = _waterfall_view(view, monkeypatch)
    view.render(dc.snapshot())
    label = dpg.get_item_label(ui.chart_wf('w', 'bar_label', 0))
    assert label.split(';')[0].endswith(' g 0-P')
    xs, ys = dpg.get_value(ui.chart_wf('w', 'bar', 0))[:2]
    amp = float(label.split()[0])
    k = 3.0 / max(float(np.max(dc.record_view_of_sample(0, f[0]).spectrum))
                  for f in dc.snapshot().frames)
    assert ys[1] - ys[0] == pytest.approx(k * amp)


def test_clear_empties_the_waterfall(view, monkeypatch):
    dc, _ = _waterfall_view(view, monkeypatch)
    view.render(dc.snapshot())
    view.clear()
    (xs, _), _ = _row('w', 0, 0)
    assert list(xs) == []


def test_a_waterfall_row_is_coloured_by_amplitude_on_a_jet_scale(view, monkeypatch):
    """Each segment is in the level of its larger end, 0 to the region peak:
    the tone at the peak is the top level (red), the noise floor level 0."""
    from rev80 import waterfall as wf
    dc, _ = _waterfall_view(view, monkeypatch, channels=(0,))
    snap = dc.snapshot()
    view.render(snap)
    frames = snap.frames
    peak = max(float(np.max(dc.record_view_of_sample(0, f[0]).spectrum)) for f in frames)
    r = dc.record_view_of_sample(0, frames[-1][0])           # row 0
    levels = wf.segment_levels(r.spectrum, peak)
    for level in range(wf.N_COLOUR_LEVELS):
        xs, _ = _segments('w', 0, 0, level)
        assert len(xs) == 2 * int(np.sum(levels == level))
    i_tone = int(np.argmax(r.spectrum))
    top = max(levels[max(0, i_tone - 1)], levels[min(len(levels) - 1, i_tone)])
    assert top >= wf.N_COLOUR_LEVELS - 1 - 1                 # the tone is red
    assert np.sum(levels == 0) > len(levels) // 2           # the floor is dark blue
