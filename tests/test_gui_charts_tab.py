"""The Charts tab of the configuration dialog (gui_charts_tab.ChartsTab).

Rows from the working copy; add, remove and Orbit swap; the units of the
checked channels and the two-unit choice; a channel of a third unit is
disabled; an absent channel stays checked; with live
data Close saves charts.yaml, with a file on screen it does not. The tests
make a dearpygui context, never a viewport.
"""

import dearpygui.dearpygui as dpg
import pytest

import rev80
from rev80 import charts
from rev80 import config as cfg_mod
from rev80.charts import ChartSet, ChartSpec
from rev80.gui_charts_tab import ChartsTab
from rev80.scope_sensor import ScopeSensor
from rev80.util import UI_Elements as ui


class _Host:
    def __init__(self, collector):
        self.collector = collector
        self._channel_colors = [(255, 0, 0, 255), (0, 255, 0, 255)]
        self.live = True

    @staticmethod
    def _tooltip(target, text, wrap=320):
        with dpg.tooltip(parent=target):
            dpg.add_text(text, wrap=wrap)

    def _live_data_on_screen(self):
        return self.live


def _layout():
    return ChartSet((
        ChartSpec('c1', 'waveform', 'Waveform', channels=(0, 1)),
        ChartSpec('c2', 'spectrum', 'Spectrum', channels=(0,)),
        ChartSpec('c3', 'orbit', 'Orbit', channels=(0, 1)),
    ))


def _collector():
    """Channel 0 has a g sensor, channel 1 has none, channel 2 is a tachometer."""
    cfg = rev80.AcquisitionSettings()
    cfg.enabled_channels = [0, 1, 2]
    cfg.channel_roles = {2: 'tachometer'}
    cfg.cache_frames = 15
    dc = rev80.DataCollector(config=cfg)
    dc.set_scope_sensor(0, ScopeSensor(name='acc', engineering_units='g', sensitivity=100.0))
    dc.chart_set = _layout()
    return dc


@pytest.fixture
def cfg_home(monkeypatch, tmp_path):
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'cfg'))
    monkeypatch.setattr(cfg_mod.sys, 'platform', 'linux')
    return cfg_mod.charts_config_path()


@pytest.fixture
def tab(cfg_home):
    dpg.create_context()
    with dpg.window():
        t = ChartsTab(_Host(_collector()))
        t.build()
    t.populate()
    yield t
    dpg.destroy_context()


def _row_ids(t):
    return [cid for cid in (c.chart_id for c in t.working.charts)
            if dpg.does_item_exist(ui.charts_row(cid, 'row'))]


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------

def _units_text(cid):
    return [dpg.get_value(t) for t in dpg.get_item_children(ui.charts_row(cid, 'unit'), 1)]


def test_one_row_for_each_chart_with_the_units_of_its_channels(tab):
    assert _row_ids(tab) == ['c1', 'c2', 'c3']
    assert _units_text('c2') == ['g 0-P']
    assert _units_text('c1') == ['g', 'mV']                     # a waveform has no mode
    assert dpg.get_value(ui.charts_row('c1', 'axes')) == 'Second y axis'
    assert not dpg.does_item_exist(ui.charts_row('c3', 'axes'))  # an orbit: one per axis


def test_a_tachometer_is_never_a_channel_checkbox(tab):
    assert not dpg.does_item_exist(ui.charts_row_ch('c1', 2))
    assert dpg.does_item_exist(ui.charts_row_ch('c1', 0))


def test_a_channel_of_a_third_unit_is_disabled(tab):
    dc = tab.collector
    dc.config.enabled_channels = [0, 1, 2, 3]
    dc.set_scope_sensor(3, ScopeSensor(name='prox', engineering_units='mm', sensitivity=8.0))
    tab.refresh()
    # c1 shows g (ch0) and mV (ch1); mm would be a third unit.
    tag = ui.charts_row_ch('c1', 3)
    assert dpg.get_item_configuration(tag)['enabled'] is False
    assert dpg.get_value(tag) is False
    # c2 has one unit: mm is the second, so ch3 can be checked.
    assert dpg.get_item_configuration(ui.charts_row_ch('c2', 3))['enabled'] is True
    # Checked channels stay enabled, so they can be unchecked.
    assert dpg.get_item_configuration(ui.charts_row_ch('c1', 1))['enabled'] is True


def test_an_absent_channel_stays_checked(tab):
    tab.working = tab.working.replace_chart(
        tab.working.chart('c1').evolve(channels=(0, 5)))
    tab.refresh()
    tag = ui.charts_row_ch('c1', 5)
    assert dpg.get_value(tag) is True
    assert 'not present' in dpg.get_item_configuration(tag)['label']
    assert tab.working.chart('c1').channels == (0, 5)


# ---------------------------------------------------------------------------
# Edits
# ---------------------------------------------------------------------------

def test_add_and_remove(tab):
    tab.add_chart('trend')
    new = tab.working.charts[-1]
    assert new.chart_type == 'trend' and new.chart_id not in {'c1', 'c2', 'c3'}
    assert (new.show_rpm, new.tach_channel) == (True, 2)
    assert dpg.does_item_exist(ui.charts_row(new.chart_id, 'row'))
    tab.remove_chart('c1')
    assert _row_ids(tab) == ['c2', 'c3', new.chart_id]
    assert not dpg.does_item_exist(ui.charts_row('c1', 'row'))
    assert tab.edited


def test_orbit_swap(tab):
    tab.swap_orbit('c3')
    assert tab.working.chart('c3').channels == (1, 0)
    assert dpg.get_value(ui.charts_row('c3', 'orbit0')) == tab.collector.config.name_for(1)


def test_channel_toggle_and_the_two_unit_choice(tab):
    tab.set_channel('c2', 0, False)
    assert tab.working.chart('c2').channels == ()
    tab.set_unit_axes('c1', 'Subplots')
    assert tab.working.chart('c1').unit_axes == 'subplots'
    assert tab.edited


def test_n_averages_is_clamped_to_the_cache(tab):
    tab.set_averaging('c2', True)
    tab.set_n_averages('c2', 99)
    assert tab.working.chart('c2').n_averages == 15
    period = tab.collector.config.acquisition_period
    assert dpg.get_value(ui.charts_row('c2', 'window')) == f'{15 * period:.1f} s'


def test_a_name_edit_does_not_rebuild_the_table(tab):
    field = dpg.get_alias_id(ui.charts_row('c1', 'name'))
    tab.set_name('c1', 'Shaft')
    assert tab.working.chart('c1').name == 'Shaft'
    assert dpg.get_alias_id(ui.charts_row('c1', 'name')) == field
    tab.set_name('c1', '   ')
    assert tab.working.chart('c1').name == 'Shaft'      # an empty name is not taken


# ---------------------------------------------------------------------------
# Apply (the dialog's Close)
# ---------------------------------------------------------------------------

def test_close_with_live_data_saves_charts_yaml(tab, cfg_home):
    tab.remove_chart('c3')
    assert tab.apply() is True
    assert tab.collector.chart_set == tab.working
    assert charts.load_chart_set(cfg_home, lambda: ChartSet(()))[0] == tab.working


def test_close_with_a_file_changes_the_layout_in_effect_only(tab, cfg_home):
    tab.host.live = False
    tab.refresh()
    assert dpg.is_item_shown(ui.CHARTS_TAB_USE_LIVE)
    tab.remove_chart('c3')
    assert tab.apply() is True
    assert tab.collector.chart_set == tab.working
    assert not cfg_home.exists()
    tab.use_for_live_data()
    assert charts.load_chart_set(cfg_home, lambda: ChartSet(()))[0] == tab.working


def test_use_for_live_data_is_hidden_with_live_data(tab):
    assert not dpg.is_item_shown(ui.CHARTS_TAB_USE_LIVE)


def test_an_unedited_close_changes_nothing(tab, cfg_home):
    before = tab.collector.chart_set
    assert tab.apply() is False
    assert tab.collector.chart_set is before
    assert not cfg_home.exists()


def test_populate_starts_from_the_layout_in_effect(tab):
    tab.remove_chart('c1')
    tab.populate()
    assert _row_ids(tab) == ['c1', 'c2', 'c3']
    assert not tab.edited


def test_a_new_data_source_drops_the_edits(tab, cfg_home):
    """A connect while the dialog is open: the old layout reaches nothing."""
    tab.host.live = False
    tab.remove_chart('c3')
    file_layout = tab.working
    tab.host.collector = _collector()           # the new live collector
    tab.host.live = True
    assert tab.apply() is False
    assert tab.collector.chart_set != file_layout
    assert not cfg_home.exists()


def test_a_refresh_after_a_new_data_source_starts_again(tab):
    tab.remove_chart('c3')
    tab.host.collector = _collector()
    tab.refresh()
    assert _row_ids(tab) == ['c1', 'c2', 'c3'] and not tab.edited


def test_the_last_chart_cannot_be_removed(tab):
    tab.remove_chart('c1')
    tab.remove_chart('c2')
    assert dpg.get_item_configuration(ui.charts_row('c3', 'remove'))['enabled'] is False
    tab.remove_chart('c3')
    assert _row_ids(tab) == ['c3']


def test_orbit_labels_are_unique_when_names_repeat(tab):
    cfg = tab.collector.config
    cfg.channel_names = {0: 'Motor', 1: 'Motor'}
    tab.refresh()
    items = dpg.get_item_configuration(ui.charts_row('c3', 'orbit0'))['items']
    assert items == ['Motor (ch0)', 'Motor (ch1)']
    assert dpg.get_value(ui.charts_row('c3', 'orbit1')) == 'Motor (ch1)'


def test_populate_clears_the_status(tab):
    tab.use_for_live_data()
    assert dpg.get_value(ui.CHARTS_TAB_STATUS)
    tab.populate()
    assert dpg.get_value(ui.CHARTS_TAB_STATUS) == ''


# ---------------------------------------------------------------------------
# Pages sub-tab
# ---------------------------------------------------------------------------

def _paged_tab(t, pages):
    t.collector.chart_set = ChartSet(_layout().charts, pages)
    t.populate()


def _frame_values(n):
    return [dpg.get_value(ui.pages_frame(i)) for i in range(n)]


def test_a_layout_with_no_pages_gets_one_page_for_each_pane_and_is_not_edited(tab):
    assert [p.frames for p in tab.working.pages] == [('c1',), ('c2',), ('c3',)]
    assert not tab.edited


def test_one_combo_for_each_frame_of_the_selected_page(tab):
    _paged_tab(tab, (charts.PageSpec('p1', 'Main', '2x2', ('c2', None, 'c1', None)),))
    assert _frame_values(4) == ['Spectrum (Spectrum)', '(empty)', 'Waveform (Time waveform)',
                                '(empty)']
    assert not dpg.does_item_exist(ui.pages_frame(4))


def test_rule_1_a_placed_pane_moves_and_the_status_says_so(tab):
    _paged_tab(tab, (charts.PageSpec('p1', 'Main', '2x2', ('c2', None, None, None)),))
    tab.set_frame(3, 'c2')
    assert tab.working.page('p1').frames == (None, None, None, 'c2')
    assert _frame_values(4)[0] == '(empty)'
    status = dpg.get_value(ui.CHARTS_TAB_STATUS)
    assert 'Spectrum moved from page "Main", frame 1' in status
    assert tab.edited


def test_a_pane_put_over_another_sends_that_one_to_no_page(tab):
    _paged_tab(tab, (charts.PageSpec('p1', 'Main', '2 stacked', ('c1', 'c2')),))
    tab.set_frame(0, 'c3')
    assert [c.chart_id for c in tab.working.unplaced()] == ['c1']
    assert 'Waveform is not on a page now' in dpg.get_value(ui.CHARTS_TAB_STATUS)
    assert 'Waveform' in dpg.get_value(ui.PAGES_UNPLACED)


def test_a_smaller_preset_sends_panes_to_not_on_a_page(tab):
    _paged_tab(tab, (charts.PageSpec('p1', 'Main', '2x2', ('c1', 'c2', 'c3', None)),))
    tab.set_preset('2 stacked')
    assert tab.working.page('p1').frames == ('c1', 'c2')
    assert len(tab.working.charts) == 3
    assert dpg.get_value(ui.CHARTS_TAB_STATUS) == 'Not on a page now: Orbit'
    assert dpg.get_value(ui.PAGES_UNPLACED) == 'Not on a page: Orbit'
    assert not dpg.does_item_exist(ui.pages_frame(2))


def test_add_rename_reorder_and_remove_pages(tab):
    tab.add_page()
    pid = tab.page_id
    assert pid == 'p4' and tab.working.page(pid).frames == (None,)
    tab.rename_page('Bearings')
    assert dpg.get_item_label(ui.pages_item(pid)) == '4. Bearings'
    tab.move_page(-1)
    assert [p.page_id for p in tab.working.pages] == ['p1', 'p2', 'p4', 'p3']
    tab.select_page('p2')
    tab.remove_page()
    assert [p.page_id for p in tab.working.pages] == ['p1', 'p4', 'p3']
    assert [c.chart_id for c in tab.working.unplaced()] == ['c2']
    assert 'Not on a page now: Spectrum' == dpg.get_value(ui.CHARTS_TAB_STATUS)
    assert tab.page_id == 'p1'


def test_the_last_page_cannot_be_removed(tab):
    _paged_tab(tab, (charts.PageSpec('p1', 'Main', 'single plot', ('c1',)),))
    assert dpg.get_item_configuration(ui.PAGES_REMOVE)['enabled'] is False
    tab.remove_page()
    assert len(tab.working.pages) == 1


def test_a_new_pane_goes_to_the_selected_page_and_the_status_says_where(tab):
    _paged_tab(tab, (charts.PageSpec('p1', 'A', 'single plot', ('c1',)),
                     charts.PageSpec('p2', 'B', '2 stacked', ('c2', None))))
    tab.select_page('p2')
    tab.add_chart('summary')
    new = tab.working.charts[-1]
    assert tab.working.location(new.chart_id) == ('p2', 1)
    assert dpg.get_value(ui.CHARTS_TAB_STATUS) == 'Summary added: page "B", frame 2'


def test_a_new_pane_with_no_empty_frame_is_on_no_page(tab):
    _paged_tab(tab, (charts.PageSpec('p1', 'A', 'single plot', ('c1',)),))
    tab.add_chart('trend')
    assert dpg.get_value(ui.CHARTS_TAB_STATUS).endswith(': not on a page')


def test_a_summary_row_has_no_unit_combo_and_has_averaging(tab):
    tab.add_chart('summary')
    cid = tab.working.charts[-1].chart_id
    assert dpg.get_item_type(ui.charts_row(cid, 'unit')) == 'mvAppItemType::mvText'
    assert dpg.does_item_exist(ui.charts_row(cid, 'avg'))
    # Every vibration channel can be checked, whatever its unit.
    assert dpg.get_item_configuration(ui.charts_row_ch(cid, 1))['enabled'] is True


def test_close_with_live_data_saves_the_pages(tab, cfg_home):
    _paged_tab(tab, (charts.PageSpec('p1', 'Main', '2x2', ('c1', None, None, None)),))
    tab.set_frame(1, 'c2')
    assert tab.apply()
    saved, ok = charts.load_chart_set(cfg_home, lambda: ChartSet(()))
    assert ok and saved.page('p1').frames == ('c1', 'c2', None, None)


def test_close_with_a_file_does_not_save_the_pages(tab, cfg_home):
    tab.host.live = False
    tab.set_frame(0, 'c2')
    assert tab.apply()
    assert not cfg_home.exists()


def test_the_page_copy_is_split_again_once_measured(tab, monkeypatch):
    _paged_tab(tab, (charts.PageSpec('p1', 'Main', '3 stacked 1:2:1', ('c1', 'c2', 'c3')),))
    from rev80 import gui_pages
    clock = iter([0.0, 1.0])
    tab._watch = gui_pages.SizeWatch(0.3, lambda: next(clock))
    monkeypatch.setattr(dpg, 'get_item_rect_size', lambda item: [600, 500])
    tab.watch_sizes()
    tab.watch_sizes()
    heights = [dpg.get_item_configuration(r)['height'] for r in tab._preview.stacks[0].rows]
    assert heights == gui_pages.split_heights(500, [1, 2, 1])


# ---------------------------------------------------------------------------
# Pane cards and the page controls
# ---------------------------------------------------------------------------

def test_the_two_unit_combo_offers_both_choices(tab):
    items = dpg.get_item_configuration(ui.charts_row('c2', 'axes'))['items']
    assert items == list(charts.UNIT_AXES_LABELS.values())


def test_the_pane_type_is_in_the_card_header(tab):
    card = dpg.get_alias_id(ui.charts_row('c3', 'row'))
    header = dpg.get_item_children(card, 1)[0]
    texts = [dpg.get_value(i) for i in dpg.get_item_children(header, 1)
             if dpg.get_item_type(i) == 'mvAppItemType::mvText']
    assert texts == ['Orbit']


def test_the_four_page_buttons_are_icon_wide_and_use_glyphs(tab):
    from rev80 import icons
    tags = (ui.PAGES_ADD, ui.PAGES_REMOVE, ui.PAGES_UP, ui.PAGES_DOWN)
    assert [dpg.get_item_configuration(t)['width'] for t in tags] == [38] * 4   # 4 x 0.6 x 16 px
    assert [dpg.get_item_label(t) for t in tags] == [
        icons.IC['add'], icons.IC['remove'], icons.IC['arrow_up'], icons.IC['arrow_down']]


def test_the_page_buttons_act(tab):
    n = len(tab.working.pages)
    cb = dpg.get_item_callback(ui.PAGES_ADD)
    cb(ui.PAGES_ADD, None, dpg.get_item_user_data(ui.PAGES_ADD))
    assert len(tab.working.pages) == n + 1


def test_the_presets_offered(tab):
    items = dpg.get_item_configuration(ui.PAGES_PRESET)['items']
    assert items[0] == 'single plot'
    assert '3 side by side' not in items and '1' not in items


def test_the_pane_card_backgrounds_alternate(tab):
    cards = [ui.charts_row(s.chart_id, 'row') for s in tab.working.charts]
    themes = [dpg.get_item_alias(dpg.get_item_theme(c)) for c in cards]
    assert len(cards) >= 3
    assert themes[0] == themes[2] != themes[1]


def test_one_add_button_for_each_chart_type(tab):
    from rev80 import icons
    for chart_type, label in charts.CHART_TYPE_LABELS.items():
        assert dpg.get_item_label(ui.charts_add(chart_type)) == f"{icons.IC['add']} {label}"


def test_an_add_button_adds_its_type(tab):
    n = len(tab.working.charts)
    tag = ui.charts_add('envelope')
    dpg.get_item_callback(tag)(tag, None, dpg.get_item_user_data(tag))
    assert len(tab.working.charts) == n + 1
    assert tab.working.charts[-1].chart_type == 'envelope'


def _chips(tab, n):
    cfg = tab.collector.config
    cfg.enabled_channels = list(range(n))
    cfg.channel_roles = {}
    tab.refresh()
    return [dpg.get_alias_id(ui.charts_row_ch('c1', ch)) for ch in range(n)]


def _cell(chip):
    """(row, column) of a chip in its table."""
    row = dpg.get_item_parent(chip)
    table = dpg.get_item_parent(row)
    return dpg.get_item_children(table, 1).index(row), dpg.get_item_children(row, 1).index(chip)


def test_eight_channel_chips_are_two_columns_of_four_top_to_bottom(tab):
    chips = _chips(tab, 8)
    assert {dpg.get_item_type(c) for c in chips} == {'mvAppItemType::mvSelectable'}
    assert [_cell(c) for c in chips] == [(0, 0), (1, 0), (2, 0), (3, 0),
                                         (0, 1), (1, 1), (2, 1), (3, 1)]
    table = dpg.get_item_parent(dpg.get_item_parent(chips[0]))
    assert dpg.get_item_configuration(table)['policy'] == dpg.mvTable_SizingStretchSame


def test_four_channel_chips_are_one_column(tab):
    assert [_cell(c) for c in _chips(tab, 4)] == [(0, 0), (1, 0), (2, 0), (3, 0)]


def test_channel_chips_are_1_5_lines_high_with_a_gap_and_the_channel_colour(tab):
    from rev80 import icons
    from rev80.gui_charts_tab import CHIP_H
    chips = _chips(tab, 5)
    assert CHIP_H == round(1.5 * icons.FONT_SIZE)
    assert {dpg.get_item_configuration(c)['height'] for c in chips} == {CHIP_H}
    table = dpg.get_item_parent(dpg.get_item_parent(chips[0]))
    assert dpg.get_item_theme(table) == dpg.get_alias_id('CHIP_TABLE_THEME')
    # Selected, the chip fills in its channel colour.
    assert dpg.get_item_theme(chips[0]) == tab._check_theme(0)
