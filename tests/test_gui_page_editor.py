"""The page editor of the main window (rev80.gui_page_editor).

In a dearpygui context with no viewport: the callbacks are called directly.
"""

import inspect

import dearpygui.dearpygui as dpg
import pytest

from rev80 import charts, gui_pages, splits
from rev80.charts import ChartSet, PageSpec
from rev80.gui_charts import ChartsView, page_id_of_tab
from rev80.gui_page_editor import NEW_PANE_PREFIX
from rev80.util import UI_Elements as ui
from test_gui_charts import _collector, _Host, _layout


def _paged_layout():
    cs = _layout()
    return ChartSet(cs.charts, (PageSpec('p1', 'Main', '2 stacked', ('c1', 'c2')),
                                PageSpec('p2', 'Second', 'single plot', ('c3',))))


@pytest.fixture
def view(tmp_path, monkeypatch):
    monkeypatch.setattr('rev80.config.charts_config_path', lambda: tmp_path / 'charts.yaml')
    dpg.create_context()
    with dpg.window():
        dpg.add_tab_bar(tag=ui.MAIN_CHART_TAB_BAR)
    dc = _collector()
    dc.chart_set = _paged_layout()
    v = ChartsView(_Host(dc))
    v.rebuild()
    yield v
    dpg.destroy_context()


def _page(view, pid):
    return view.collector.chart_layout().page(pid)


def _tab_labels():
    return [dpg.get_item_label(t) for t in dpg.get_item_children(ui.MAIN_CHART_TAB_BAR, 1)
            if dpg.get_item_type(t) == 'mvAppItemType::mvTab']


# -- the "+" tab ----------------------------------------------------------------

def test_the_new_page_button_is_a_trailing_tab_and_not_a_page(view):
    assert dpg.get_item_type(ui.NEW_PAGE_BUTTON) == 'mvAppItemType::mvTabButton'
    assert dpg.get_item_configuration(ui.NEW_PAGE_BUTTON)['trailing']
    assert page_id_of_tab(ui.NEW_PAGE_BUTTON) is None


def test_the_new_page_button_adds_an_empty_single_page_view_and_selects_it(view):
    view.editor.add_page()
    page = view.collector.chart_layout().pages[-1]
    assert (page.name, page.preset, page.frames) == ('View 1', 'single plot', (None,))
    assert _tab_labels() == ['Main', 'Second', 'View 1']
    assert view.selected_page_id() == page.page_id
    view.editor.add_page()
    assert view.collector.chart_layout().pages[-1].name == 'View 2'


def test_a_layout_with_no_pages_gets_its_shown_pages_before_an_edit(view):
    view.collector.chart_set = _layout()       # no pages: one tab for each pane
    view.rebuild()
    view.editor.add_page()
    assert [p.page_id for p in view.collector.chart_layout().pages] == [
        'p1', 'p2', 'p3', 'p4', 'p5']


# -- the settings row ---------------------------------------------------------

def test_each_page_has_a_settings_row_with_its_name_and_layout(view):
    assert dpg.get_value(ui.page_field('p1', 'name')) == 'Main'
    assert dpg.get_value(ui.page_field('p1', 'preset')) == '2 stacked'
    assert dpg.get_value(ui.page_field('p2', 'preset')) == 'single plot'


def test_a_rename_changes_the_tab_label_and_keeps_the_plots(view):
    plot = dpg.get_alias_id(ui.chart_plot('c1'))
    view.editor.rename_page('p1', '  Pump  ')
    assert _page(view, 'p1').name == 'Pump'
    assert dpg.get_item_label(ui.page_tab('p1')) == 'Pump'
    assert dpg.get_alias_id(ui.chart_plot('c1')) == plot      # no rebuild: zoom kept


def test_a_blank_name_keeps_the_old_name(view):
    view.editor.rename_page('p1', '   ')
    assert _page(view, 'p1').name == 'Main'


def test_a_layout_with_fewer_frames_sends_the_others_to_no_page(view):
    view.editor.set_preset('p1', 'single plot')
    assert _page(view, 'p1').frames == ('c1',)
    assert 'Spectrum' in dpg.get_value(ui.page_field('p1', 'note'))


def test_custom_cannot_be_selected_as_a_preset(view):
    before = view.collector.chart_layout()
    view.editor.set_preset('p1', charts.CUSTOM_PRESET)
    assert view.collector.chart_layout() == before


def test_remove_page_keeps_its_panes_and_the_last_page_stays(view):
    view.editor.remove_page('p2')
    cs = view.collector.chart_layout()
    assert [p.page_id for p in cs.pages] == ['p1']
    assert 'c3' in [c.chart_id for c in cs.unplaced()]
    assert not dpg.get_item_configuration(ui.page_field('p1', 'remove'))['enabled']
    view.editor.remove_page('p1')
    assert [p.page_id for p in view.collector.chart_layout().pages] == ['p1']


# -- the frame headers --------------------------------------------------------

def test_each_frame_has_a_selector_with_its_pane(view):
    labels = charts.pane_labels(view.collector.chart_layout())
    assert dpg.get_value(ui.frame_control('p1', 0, 'select')) == labels['c1']
    assert dpg.get_value(ui.frame_control('p1', 1, 'select')) == labels['c2']
    for what in ('split_h', 'split_v', 'close'):
        assert dpg.does_item_exist(ui.frame_control('p1', 0, what))


def test_a_pane_selected_from_another_page_moves_here(view):
    labels = charts.pane_labels(view.collector.chart_layout())
    view.editor.set_frame('p1', 1, labels['c3'])
    cs = view.collector.chart_layout()
    assert cs.page('p1').frames == ('c1', 'c3')
    assert cs.page('p2').frames == (None,)
    note = dpg.get_value(ui.page_field('p1', 'note'))
    assert 'moved from page "Second"' in note and 'not on a page now' in note


def test_a_new_pane_item_makes_a_pane_in_the_frame(view):
    view.editor.set_frame('p1', 1, f'{NEW_PANE_PREFIX}Summary')
    cs = view.collector.chart_layout()
    new = cs.chart(cs.page('p1').frames[1])
    assert new.chart_type == 'summary' and new.chart_id not in ('c1', 'c2', 'c3', 's1')
    assert dpg.does_item_exist(ui.pane(new.chart_id))


def test_empty_clears_the_frame(view):
    view.editor.set_frame('p1', 0, gui_pages.EMPTY_LABEL)
    assert _page(view, 'p1').frames == (None, 'c2')
    assert not dpg.does_item_exist(ui.pane('c1'))


def test_split_horizontal_adds_an_empty_frame_to_the_right(view):
    view.editor.split('p2', 0, splits.H)
    page = _page(view, 'p2')
    assert page.preset == '2 side by side' and page.frames == ('c3', None)
    assert dpg.get_value(ui.page_field('p2', 'preset')) == '2 side by side'
    assert dpg.does_item_exist(ui.frame_control('p2', 1, 'select'))


def test_split_vertical_inside_a_row_makes_a_custom_layout(view):
    view.editor.split('p1', 1, splits.H)
    view.editor.split('p1', 2, splits.V)
    page = _page(view, 'p1')
    assert page.preset == charts.CUSTOM_PRESET
    assert page.frames == ('c1', 'c2', None, None)
    assert dpg.get_value(ui.page_field('p1', 'preset')) == charts.CUSTOM_PRESET


def test_close_sends_the_pane_to_no_page_and_the_last_frame_stays(view):
    view.editor.close('p1', 0)
    assert _page(view, 'p1').frames == ('c2',)
    assert not dpg.get_item_configuration(ui.frame_control('p1', 0, 'close'))['enabled']
    view.editor.close('p1', 0)
    assert _page(view, 'p1').frames == ('c2',)


# -- mouse drags ----------------------------------------------------------------

def _drag_first_row(view, monkeypatch):
    rows = view._grids['p1'].stacks[0].rows
    sizes = {rows[0]: [600, 150], rows[1]: [600, 450]}
    monkeypatch.setattr(dpg, 'get_item_rect_size', lambda item: sizes.get(item, [0, 0]))
    monkeypatch.setattr(dpg, 'is_mouse_button_released', lambda button: True)
    view.editor.check_drags('p1')


def test_a_drag_outside_edit_mode_is_stored_too(view, monkeypatch):
    assert not view.editor.editing
    assert _resizable(view)
    _drag_first_row(view, monkeypatch)
    assert _page(view, 'p1').preset == charts.CUSTOM_PRESET


def test_a_drag_during_a_recording_is_not_stored(view, monkeypatch):
    view.editor.set_locked(True)
    _drag_first_row(view, monkeypatch)
    assert _page(view, 'p1').preset == '2 stacked'


def test_a_dragged_row_edge_is_stored_without_a_rebuild(view, monkeypatch):
    view.editor.set_editing(True)
    dpg.set_value(ui.MAIN_CHART_TAB_BAR, ui.page_tab('p1'))
    plot = dpg.get_alias_id(ui.chart_plot('c1'))
    rows = view._grids['p1'].stacks[0].rows
    sizes = {rows[0]: [600, 150], rows[1]: [600, 450]}
    monkeypatch.setattr(dpg, 'get_item_rect_size', lambda item: sizes.get(item, [0, 0]))
    monkeypatch.setattr(dpg, 'is_mouse_button_released', lambda button: True)
    view.editor.check_drags('p1')
    page = _page(view, 'p1')
    assert page.preset == charts.CUSTOM_PRESET
    assert splits.matches(page.split, splits.Split(splits.V, (1, 3), (None, None)))
    assert dpg.get_value(ui.page_field('p1', 'preset')) == charts.CUSTOM_PRESET
    assert dpg.get_alias_id(ui.chart_plot('c1')) == plot


def test_no_drag_is_read_without_a_mouse_release(view, monkeypatch):
    monkeypatch.setattr(dpg, 'is_mouse_button_released', lambda button: False)
    monkeypatch.setattr(dpg, 'get_item_rect_size', lambda item: pytest.fail('measured'))
    view.editor.check_drags('p1')


# -- save and lock ----------------------------------------------------------------

def test_an_edit_with_live_data_saves_charts_yaml(view, tmp_path):
    view.host.live = True
    view.editor.split('p2', 0, splits.V)
    cs, found = charts.load_chart_set(tmp_path / 'charts.yaml', lambda: ChartSet(()))
    assert found and cs.page('p2').frames == ('c3', None)


def test_an_edit_with_a_file_on_screen_does_not_write_charts_yaml(view, tmp_path):
    view.editor.split('p2', 0, splits.V)
    assert not (tmp_path / 'charts.yaml').exists()
    assert _page(view, 'p2').frames == ('c3', None)


def test_a_recording_locks_every_edit(view):
    view.editor.set_locked(True)
    before = view.collector.chart_layout()
    view.editor.add_page()
    view.editor.split('p1', 0, splits.H)
    view.editor.close('p1', 0)
    view.editor.rename_page('p1', 'X')
    view.editor.set_frame('p1', 0, gui_pages.EMPTY_LABEL)
    assert view.collector.chart_layout() == before
    assert not dpg.get_item_configuration(ui.NEW_PAGE_BUTTON)['show']
    assert not dpg.get_item_configuration(ui.EDIT_LAYOUT_BUTTON)['show']
    assert not dpg.get_item_configuration(ui.frame_control('p1', 0, 'split_h'))['enabled']
    assert not dpg.get_item_configuration(ui.page_field('p1', 'name'))['enabled']


def test_controls_built_during_a_recording_are_locked_and_unlock_after(view):
    view.editor.set_locked(True)
    view.collector.chart_set = _paged_layout().renamed_page('p1', 'Rebuilt')
    view.rebuild()
    assert not dpg.get_item_configuration(ui.frame_control('p1', 0, 'select'))['enabled']
    view.editor.set_locked(False)
    assert dpg.get_item_configuration(ui.frame_control('p1', 0, 'select'))['enabled']
    assert dpg.get_item_configuration(ui.EDIT_LAYOUT_BUTTON)['show']
    assert not dpg.get_item_configuration(ui.frame_control('p2', 0, 'close'))['enabled']


# -- the callbacks as dearpygui calls them ------------------------------------------

def _click(tag):
    """Call the callback of `tag` as dearpygui does: it counts the parameters
    and passes (sender, app_data, user_data), None for each one more."""
    cb = dpg.get_item_callback(tag)
    n = len(inspect.signature(cb).parameters)
    args = (tag, dpg.get_value(tag), dpg.get_item_user_data(tag))
    cb(*(args + (None,) * max(0, n - 3))[:n])


@pytest.mark.parametrize('what', ['split_h', 'split_v'])
def test_the_split_buttons_split_their_frame(view, what):
    _click(ui.frame_control('p2', 0, what))
    assert _page(view, 'p2').frames == ('c3', None)


def test_the_close_button_closes_its_frame(view):
    _click(ui.frame_control('p1', 1, 'close'))
    assert _page(view, 'p1').frames == ('c1',)


def test_every_editor_callback_takes_at_most_three_parameters(view):
    for tag in view.editor._controls:
        cb = dpg.get_item_callback(tag)
        if cb is not None:
            assert len(inspect.signature(cb).parameters) <= 3, tag


# -- edit mode ---------------------------------------------------------------------

def _shown(tag):
    """True when `tag` and every parent up to the tab are shown."""
    item = dpg.get_alias_id(tag) if isinstance(tag, str) else tag
    while item and dpg.get_item_type(item) != 'mvAppItemType::mvTab':
        if not dpg.get_item_configuration(item)['show']:
            return False
        item = dpg.get_item_parent(item)
    return True


def _resizable(view):
    stack = view._grids['p1'].stacks[0]
    return dpg.get_item_configuration(stack.rows[0])['resizable_y']


def test_the_edit_controls_are_hidden_until_edit_layout_is_clicked(view):
    from rev80.gui_page_editor import DONE_LABEL, EDIT_LABEL
    assert dpg.get_item_label(ui.EDIT_LAYOUT_BUTTON) == EDIT_LABEL
    assert not _shown(ui.page_field('p1', 'name'))
    assert not _shown(ui.frame_control('p1', 0, 'select'))
    assert not dpg.get_item_configuration(ui.NEW_PAGE_BUTTON)['show']
    _click(ui.EDIT_LAYOUT_BUTTON)
    assert view.editor.editing
    assert dpg.get_item_label(ui.EDIT_LAYOUT_BUTTON) == DONE_LABEL
    assert dpg.get_item_theme(ui.EDIT_LAYOUT_BUTTON) == dpg.get_alias_id(ui.EDIT_LAYOUT_THEME)
    assert _shown(ui.page_field('p1', 'name'))
    assert _shown(ui.frame_control('p1', 0, 'select'))
    assert dpg.get_item_configuration(ui.NEW_PAGE_BUTTON)['show']
    assert _resizable(view)
    view.editor.toggle_editing()
    assert _resizable(view)                     # the edges stay draggable


def test_done_editing_hides_the_controls_again_without_a_rebuild(view):
    plot = dpg.get_alias_id(ui.chart_plot('c1'))
    view.editor.toggle_editing()
    view.editor.toggle_editing()
    assert dpg.get_item_label(ui.EDIT_LAYOUT_BUTTON) == 'Edit layout'
    assert not dpg.get_item_theme(ui.EDIT_LAYOUT_BUTTON)
    assert not _shown(ui.frame_control('p1', 0, 'select'))
    assert dpg.get_alias_id(ui.chart_plot('c1')) == plot


def test_edit_mode_stays_over_the_rebuild_of_an_edit(view):
    view.editor.set_editing(True)
    view.editor.split('p2', 0, splits.H)
    assert _shown(ui.frame_control('p2', 1, 'select'))
    assert dpg.get_item_label(ui.EDIT_LAYOUT_BUTTON) == 'Done editing'


def test_a_recording_ends_edit_mode(view):
    view.editor.set_editing(True)
    view.editor.set_locked(True)
    assert not view.editor.editing
    assert not _shown(ui.frame_control('p1', 0, 'select'))
    view.editor.toggle_editing()
    assert not view.editor.editing


def test_ctrl_l_toggles_layout_editing():
    from rev80.gui import GUI
    src = inspect.getsource(GUI._on_key_press)
    assert 'dpg.mvKey_L' in src and 'self._charts.editor.toggle_editing()' in src


# -- chart cards in place of the panes ------------------------------------------------

def _card(cid, part):
    return f'FRAME_CARD_{cid}_{part.upper()}'


def test_edit_mode_shows_the_chart_card_in_place_of_the_pane(view):
    view.editor.set_editing(True)
    assert not _shown(ui.pane('c1'))
    assert _shown(ui.frame_card('c1'))
    assert dpg.get_value(_card('c1', 'name')) == 'Waveform'
    assert dpg.does_item_exist('FRAME_CARD_c1_CH0')
    # The dialog's card tags stay free: the dialog can build its own cards.
    assert not dpg.does_alias_exist(ui.charts_row('c1', 'name'))


def test_done_editing_shows_the_panes_and_deletes_the_cards(view):
    view.editor.set_editing(True)
    view.editor.set_editing(False)
    assert _shown(ui.pane('c1'))
    assert not _shown(ui.frame_card('c1'))
    assert not dpg.does_alias_exist(_card('c1', 'name'))


def test_a_card_edit_changes_the_layout_at_once_and_rebuilds_at_done(view):
    view.editor.set_editing(True)
    plot = dpg.get_alias_id(ui.chart_plot('c1'))
    dpg.set_value('FRAME_CARD_c1_CH1', False)
    _click('FRAME_CARD_c1_CH1')
    assert view.collector.chart_layout().chart('c1').channels == (0,)
    assert dpg.get_value('FRAME_CARD_c1_CH1') is False        # the card was built again
    assert dpg.get_alias_id(ui.chart_plot('c1')) == plot       # the plots were not
    view.editor.set_editing(False)
    assert dpg.get_alias_id(ui.chart_plot('c1')) != plot
    assert _shown(ui.pane('c1'))


def test_done_editing_with_no_card_edit_keeps_the_plots(view):
    plot = dpg.get_alias_id(ui.chart_plot('c1'))
    view.editor.set_editing(True)
    view.editor.split('p2', 0, splits.H)          # rebuilds: the plots are new
    plot = dpg.get_alias_id(ui.chart_plot('c1'))
    view.editor.set_editing(False)
    assert dpg.get_alias_id(ui.chart_plot('c1')) == plot


def test_a_card_name_edit_is_saved_with_live_data(view, tmp_path):
    view.host.live = True
    view.editor.set_editing(True)
    view.editor.cards.set_name('c2', 'Pump spectrum')
    cs, _ = charts.load_chart_set(tmp_path / 'charts.yaml', lambda: ChartSet(()))
    assert cs.chart('c2').name == 'Pump spectrum'


def test_the_card_remove_button_deletes_the_pane_and_empties_its_frame(view):
    view.editor.set_editing(True)
    _click(_card('c2', 'remove'))
    cs = view.collector.chart_layout()
    assert cs.chart('c2') is None and cs.page('p1').frames == ('c1', None)
    assert view.editor.editing and _shown(ui.frame_card('c1'))


def test_a_card_edit_during_a_recording_is_refused(view):
    view.editor.set_editing(True)
    view.editor.locked = True          # the lock arrived; the card is still built
    before = view.collector.chart_layout()
    view.editor.cards.set_name('c2', 'X')
    assert view.collector.chart_layout() == before


def test_every_card_callback_takes_at_most_three_parameters(view):
    view.editor.set_editing(True)
    for item in _descendants(ui.frame_card('c1')) + _descendants(ui.frame_card('c2')):
        cb = dpg.get_item_callback(item)
        if cb is not None:
            assert len(inspect.signature(cb).parameters) <= 3, dpg.get_item_alias(item)


def _descendants(item):
    out = []
    for slot in (0, 1, 2, 3):
        for child in dpg.get_item_children(item, slot) or []:
            out.append(child)
            out += _descendants(child)
    return out


def test_a_card_in_a_frame_fills_the_frame(view):
    view.editor.set_editing(True)
    conf = dpg.get_item_configuration(_card('c1', 'row'))
    assert conf['height'] == -1 and not conf['auto_resize_y']
