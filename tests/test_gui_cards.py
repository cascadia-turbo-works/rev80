"""Card style of the configuration editors: alternating backgrounds, and
one card for each channel on the Channels tab."""

from types import SimpleNamespace

import dearpygui.dearpygui as dpg
import pytest

from rev80 import gui_cards
from rev80.util import UI_Elements as ui


def _bg(theme):
    (component,) = dpg.get_item_children(theme, 1)
    for item in dpg.get_item_children(component, 1):
        if dpg.get_item_type(item) == 'mvAppItemType::mvThemeColor':
            return tuple(dpg.get_value(item))
    raise AssertionError('no colour in the card theme')


@pytest.fixture
def ctx():
    dpg.create_context()
    yield
    dpg.destroy_context()


def test_card_backgrounds_alternate(ctx):
    themes = [gui_cards.card_theme(i) for i in range(4)]
    assert themes[0] == themes[2] and themes[1] == themes[3]
    assert _bg(themes[0]) != _bg(themes[1])


def test_card_themes_are_made_again_in_a_new_context(ctx):
    gui_cards.card_theme(0)
    dpg.destroy_context()
    dpg.create_context()
    assert dpg.does_item_exist(gui_cards.card_theme(0))


@pytest.fixture
def app(monkeypatch, tmp_path):
    from rev80 import config as cfg_mod
    from rev80 import icons
    from rev80.gui import GUI
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'cfg'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setattr(cfg_mod.sys, 'platform', 'linux')
    monkeypatch.setattr(icons, '_font_tag', None)      # the font of an earlier context
    gui = GUI()
    gui._create_gui()
    gui.collector.sensor = SimpleNamespace(device_id='sim')
    gui._num_channels = 4
    gui.collector.config.enabled_channels = [0, 1, 2]
    gui.collector.config.channel_roles = {2: 'tachometer'}
    gui._rebuild_device_channel_rows()
    yield gui
    gui.collector.sensor = None
    dpg.destroy_context()


def test_each_channel_is_a_card_with_alternating_backgrounds(app):
    cards = [ui.scope_ch_header(ch) for ch in range(4)]
    assert all(dpg.get_item_type(c) == 'mvAppItemType::mvChildWindow' for c in cards)
    themes = [dpg.get_item_alias(dpg.get_item_theme(c)) for c in cards]
    assert themes[0] == themes[2] != themes[1] == themes[3]


def test_a_channel_card_has_its_fields_in_panes(app):
    for tag in (ui.scope_ch_name(0), ui.scope_ch_coupling(0), ui.scope_ch_range(0),
                ui.scope_ch_sensor(0), ui.scope_ch_target_unit(0),
                ui.scope_ch_amplitude_mode(0)):
        item = dpg.get_alias_id(tag)
        while dpg.get_item_type(item) != 'mvAppItemType::mvTable':
            item = dpg.get_item_parent(item)
        assert dpg.get_item_parent(item) == dpg.get_alias_id(ui.scope_ch_header(0))


def test_a_tachometer_card_has_no_fields(app):
    assert dpg.does_item_exist(ui.scope_ch_header(2))
    assert not dpg.does_item_exist(ui.scope_ch_sensor(2))
    assert dpg.get_item_configuration(ui.scope_ch_enabled(2))['enabled'] is False


def test_the_name_is_grey_when_the_channel_is_disabled(app, monkeypatch):
    monkeypatch.setattr(app, '_save_channel_assignments', lambda: None)
    monkeypatch.setattr(app.collector, 'reconnect_stream', lambda: None)
    monkeypatch.setattr(app, '_update_connection_summary', lambda: None)
    on = dpg.get_item_configuration(ui.scope_ch_name_text(0))['color']
    dpg.set_value(ui.scope_ch_enabled(0), False)
    app._on_channel_enable_change(0)
    off = dpg.get_item_configuration(ui.scope_ch_name_text(0))['color']
    assert on != off
