"""The Capture button (GUI._toggle_capture): stream until the cache is full, then stop.

No dearpygui context: widget lookups report no item.
"""

import dearpygui.dearpygui as dpg
import numpy as np
import pytest

import rev80
from rev80.gui import GUI
from rev80.collector import CAPTURE_SETTLING_FRAMES as SETTLE


class _Stream:
    def __init__(self):
        self.active = False

    def start(self):
        self.active = True

    def stop(self):
        self.active = False

    def close(self):
        pass


class _Charts:
    def __getattr__(self, name):
        return lambda *a, **k: None


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(dpg, 'does_item_exist', lambda tag: False)
    a = GUI.__new__(GUI)
    a._monitor = None
    a._charts = _Charts()
    a._status_deadline = None
    for name in ('_set_stream_status', '_update_browse_label', '_update_monitor_card'):
        monkeypatch.setattr(a, name, lambda *args, **kw: None)
    cfg = rev80.AcquisitionSettings()
    cfg.enabled_channels = [0]
    dc = rev80.DataCollector(config=cfg)
    dc.reset_data_store(cache_depth=4)
    dc.sensor = object()
    dc.stream = _Stream()
    a.collector = dc
    return a


def _block(dc, k, bs=2048):
    dc.receive_data({'data': np.full((bs, 1), float(k)), 'channels': [0],
                     'samplerate': 25591.8, 'rel_time': k * 0.08,
                     'timestamp': None, 'status': 'OKAY'})


def test_capture_stops_the_stream_when_the_cache_is_full(app):
    app._toggle_capture()
    dc = app.collector
    assert dc.is_streaming and dc.capture_target == 4
    for k in range(SETTLE + 3):                # the settling frames, then 3
        _block(dc, k)
    app._check_capture()
    assert dc.is_streaming                     # 3 of 4: still running
    _block(dc, SETTLE + 3)
    _block(dc, SETTLE + 4)                     # arrives before the render tick
    app._check_capture()
    assert not dc.is_streaming and dc.capture_target is None
    assert len(dc.data['frame_cache']) == 4


def test_a_second_click_stops_early_and_keeps_the_frames(app):
    app._toggle_capture()
    for k in range(SETTLE + 1):                # the settling frames, then 1
        _block(app.collector, k)
    app._toggle_capture()
    assert not app.collector.is_streaming
    assert app.collector.capture_target is None
    assert len(app.collector.data['frame_cache']) == 1


def test_capture_is_refused_during_a_monitor_recording(app, monkeypatch):
    monkeypatch.setattr(app, '_refuse_while_recording', lambda action: True)
    app._toggle_capture()
    assert not app.collector.is_streaming
    assert app.collector.capture_target is None
