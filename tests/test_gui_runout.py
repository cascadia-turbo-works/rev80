"""The Runout tab (gui_runout.RunoutTab): coupling held and given back, the trend drawn.

The tests make a dearpygui context, never a viewport.
"""

import dearpygui.dearpygui as dpg
import numpy as np
import pytest

import rev80
from rev80.gui_runout import RunoutTab
from rev80.scope_sensor import ScopeSensor
from rev80.util import UI_Elements as ui


class _Stream:
    def close(self):
        pass


class _Sensor:
    def connect(self, config, callback, siggen_config=None):
        self.couplings = dict(config.channel_couplings)
        return _Stream()


class _Host:
    def __init__(self, collector):
        self.collector = collector
        self.recording = False
        self.calls = []

    @staticmethod
    def _tooltip(target, text, wrap=320):
        with dpg.tooltip(parent=target):
            dpg.add_text(text, wrap=wrap)

    def _refuse_while_recording(self, action):
        return self.recording

    def _start_stream(self):
        self.calls.append('start')

    def _stop_stream(self):
        self.calls.append('stop')


@pytest.fixture
def tab():
    cfg = rev80.AcquisitionSettings()
    cfg.enabled_channels = [0, 1]
    cfg.channel_couplings = {0: 'AC', 1: 'AC'}
    dc = rev80.DataCollector(config=cfg)
    dc.sensor = _Sensor()
    dpg.create_context()
    with dpg.window():
        for ch in (0, 1):
            dpg.add_combo(items=['AC', 'DC'], default_value='AC',
                          tag=ui.scope_ch_coupling(ch))
        t = RunoutTab(_Host(dc))
        t.build()
    t.populate()
    dpg.set_value(ui.RUNOUT_CHANNEL, 'B: Ch B')
    yield t
    dpg.destroy_context()


def test_start_holds_the_channel_in_dc_and_starts_the_stream(tab):
    assert tab.start()
    cfg = tab.collector.config
    assert cfg.coupling_for(1) == 'DC' and cfg.coupling_for(0) == 'AC'
    assert tab.collector.sensor.couplings[1] == 'DC'          # the new stream has it
    assert dpg.get_value(ui.scope_ch_coupling(1)) == 'DC'
    assert dpg.get_item_configuration(ui.scope_ch_coupling(1))['enabled'] is False
    assert tab.host.calls == ['start']
    assert tab.trend is not None and tab.trend.ch == 1


def test_stop_gives_back_the_coupling_and_keeps_the_trend(tab):
    tab.start()
    trend = tab.trend
    tab.stop()
    assert tab.collector.config.coupling_for(1) == 'AC'
    assert tab.collector.sensor.couplings[1] == 'AC'
    assert dpg.get_value(ui.scope_ch_coupling(1)) == 'AC'
    assert dpg.get_item_configuration(ui.scope_ch_coupling(1))['enabled'] is True
    assert tab.trend is trend and not tab.running


def test_a_dialog_close_gives_back_the_coupling(tab):
    tab.start()
    tab.on_dialog_close()
    assert tab.collector.config.coupling_for(1) == 'AC'
    assert not tab.running


def test_a_dc_channel_stays_dc_after_stop(tab):
    tab.collector.config.channel_couplings[1] = 'DC'
    tab.start()
    tab.stop()
    assert tab.collector.config.coupling_for(1) == 'DC'


def test_start_is_refused_during_a_monitor_recording(tab):
    tab.host.recording = True
    assert not tab.start()
    assert tab.collector.config.coupling_for(1) == 'AC'
    assert tab.host.calls == []


def test_update_draws_the_trend_in_the_probe_unit(tab):
    dc = tab.collector
    dc.set_scope_sensor(1, ScopeSensor(name='prox', engineering_units='mil',
                                       sensitivity=200.0))
    tab.start()
    fs = 25591.8
    x = np.full((25600, 2), -10000.0)
    x[:12800, 1] = -10040.0           # 40 mV step: 0.2 mil of runout
    dc.receive_data({'data': x, 'channels': [0, 1], 'samplerate': fs,
                     'rel_time': 0.0, 'timestamp': None, 'status': 'OKAY'})
    tab.update()
    xs, ys = dpg.get_value(ui.RUNOUT_SERIES)[:2]
    assert len(xs) == int(25600 // round(0.010 * fs))
    assert min(ys) == pytest.approx(-50.2) and max(ys) == pytest.approx(-50.0)
    assert dpg.get_item_configuration(ui.RUNOUT_PLOT_Y)['label'] == 'mil'
    assert dpg.get_value(ui.RUNOUT_READOUT).startswith('Range 0.200 mil (40.0 mV)')
