"""One peak threshold and one peak count, in the acquisition settings.

The GUI cards, the monitor writer and headless read the same two values
from `AcquisitionSettings`. The spectrum chart draws no peak markers: a
marker series has no legend entry, so hiding a trace from the legend left
its peaks on the plot.
"""

import json
from datetime import datetime
from types import SimpleNamespace

import dearpygui.dearpygui as dpg
import numpy as np
import pytest

import rev80
from rev80 import gui as gui_module
from rev80 import simulation as sim
from rev80.charts import ChartSet, ChartSpec
from rev80.gui_charts import ChartsView
from rev80.monitor.writer import _compute_overall_peaks
from rev80.peaks import DEFAULT_PEAK_COUNT, DEFAULT_THRESHOLD_DB
from rev80.util import UI_Elements as ui
from pipeline_helpers import tick

TONES_HZ = (100.3, 237.1, 411.7)


# ---------------------------------------------------------------------------
# The setting
# ---------------------------------------------------------------------------

def test_peak_count_default():
    assert rev80.AcquisitionSettings().peak_count == DEFAULT_PEAK_COUNT


def test_peak_settings_round_trip_through_the_dict_and_a_copy():
    cfg = rev80.AcquisitionSettings()
    cfg.peak_count = 7
    cfg.peak_threshold_db = 12.5
    back = rev80.AcquisitionSettings.from_dict(cfg.to_dict())
    copied = rev80.AcquisitionSettings.copy(cfg)
    assert (back.peak_count, back.peak_threshold_db) == (7, 12.5)
    assert (copied.peak_count, copied.peak_threshold_db) == (7, 12.5)


def test_a_peak_count_below_one_reads_as_one():
    assert rev80.AcquisitionSettings.from_dict({'peak_count': 0}).peak_count == 1


def test_an_old_dict_without_peak_count_gets_the_default():
    assert rev80.AcquisitionSettings.from_dict({}).peak_count == DEFAULT_PEAK_COUNT


# ---------------------------------------------------------------------------
# The monitor writer stores peak_count peaks
# ---------------------------------------------------------------------------

def _result_with_peaks(n):
    freq = np.arange(200, dtype=float)
    return SimpleNamespace(
        channel=0, overall=1.0, band=None, band_fmin=None, band_fmax=None,
        crest_factor=1.4, kurtosis=1.5, freq=freq, spectrum=freq * 0.01,
        peaks=np.arange(n))


def test_the_writer_stores_peak_count_peaks():
    _, peaks_json, _, _ = _compute_overall_peaks([_result_with_peaks(60)], 3)
    assert len(json.loads(peaks_json)['0']) == 3


def test_the_writer_default_is_the_default_peak_count():
    _, peaks_json, _, _ = _compute_overall_peaks([_result_with_peaks(60)])
    assert len(json.loads(peaks_json)['0']) == DEFAULT_PEAK_COUNT


def test_a_session_snapshot_carries_the_peak_count():
    cfg = rev80.AcquisitionSettings()
    cfg.peak_count = 4
    assert cfg.to_dict()['peak_count'] == 4      # MonitorSession.acq_snapshot


# ---------------------------------------------------------------------------
# GUI: cards use the setting; the spectrum has no markers
# ---------------------------------------------------------------------------

class _Host:
    def __init__(self, collector):
        self.collector = collector
        self._channel_themes = []
        self._sect_theme = None
        self._channel_colors = [(255, 0, 0, 255)]
        self._autoscale_pending = False

    @staticmethod
    def _tooltip(target, text, wrap=320):
        pass

    @staticmethod
    def _band_suffix():
        return ''

    def _redraw(self):
        pass


def _three_tone_collector():
    cfg = rev80.AcquisitionSettings()
    cfg.maxfreq = 1000.0
    cfg.binsize = 2.0
    cfg.enabled_channels = [0]
    dc = rev80.DataCollector(config=cfg)
    dc.init_trend_channels()
    dc.chart_set = ChartSet((ChartSpec('c1', 'spectrum', 'Spectrum', channels=(0,),
                                       unit='mV', amplitude_mode='0-P'),
                             ChartSpec('s1', 'summary', 'Summary', channels=(0,),
                                       unit='', amplitude_mode='')))
    view = sim._RawRateView(cfg)
    data = sum(sim.GenerateTone(view, ampl=100.0, freq=f, phase=0.7) for f in TONES_HZ)
    dc.receive_data({
        'data': np.column_stack([data]), 'channels': [0], 'status': 'OKAY',
        'timestamp': datetime(2026, 12, 2), 'rel_time': 0.0,
        'samplerate': cfg.raw_samplerate, 'overflow_mask': 0, 'degraded': False,
    })
    tick(dc)
    return dc


@pytest.fixture
def view():
    dpg.create_context()
    with dpg.window():
        dpg.add_tab_bar(tag=ui.MAIN_CHART_TAB_BAR)
    v = ChartsView(_Host(_three_tone_collector()))
    v.rebuild()
    yield v
    dpg.destroy_context()


def _shown_rows(cid, ch):
    i, n = 0, 0
    while dpg.does_item_exist(ui.card_peak_row(cid, ch, i)):
        n += bool(dpg.get_item_configuration(ui.card_peak_row(cid, ch, i))['show'])
        i += 1
    return n


def test_the_cards_show_at_most_peak_count_peaks(view, monkeypatch):
    monkeypatch.setattr(view, 'on_screen', lambda cid: True)
    snap = view.collector.snapshot()
    n_found = len(view.collector.result_view(snap, 0, 'mV', '0-P', peaks=True).peaks)
    assert n_found >= 3                       # the three tones
    view.collector.config.peak_count = 2
    view.render(snap)
    assert _shown_rows('s1', 0) == 2
    assert dpg.get_value(ui.card('s1', 0, 'found')) == f'{n_found} peaks, showing 2'


def test_the_spectrum_chart_has_no_peak_markers(view):
    axis = ui.chart_axis('c1', 'y')
    kinds = {dpg.get_item_type(s) for s in dpg.get_item_children(axis, 1)}
    assert 'mvAppItemType::mvScatterSeries' not in kinds
    assert 'mvAppItemType::mvLineSeries' in kinds


# ---------------------------------------------------------------------------
# GUI: the Acquisition tab holds both settings
# ---------------------------------------------------------------------------

@pytest.fixture
def acq_widgets():
    """The Acquisition-tab widgets that populate and apply read."""
    dpg.create_context()
    with dpg.window():
        dpg.add_combo(gui_module._MAXFREQ_LABELS, tag=ui.ACQ_DLG_MAXFREQ,
                      default_value=gui_module._MAXFREQ_LABELS[2])
        dpg.add_combo(gui_module._BINSIZE_LABELS, tag=ui.ACQ_DLG_BINSIZE,
                      default_value=gui_module._BINSIZE_LABELS[0])
        dpg.add_input_float(tag=ui.ACQ_DLG_PEAK_THRESHOLD_DB, default_value=DEFAULT_THRESHOLD_DB)
        dpg.add_input_int(tag=ui.ACQ_DLG_PEAK_COUNT, default_value=DEFAULT_PEAK_COUNT)
    host = SimpleNamespace(collector=rev80.DataCollector(config=rev80.AcquisitionSettings()),
                           _update_acq_derived=lambda: None)
    yield host
    dpg.destroy_context()


def test_the_acquisition_tab_shows_the_peak_settings(acq_widgets):
    cfg = acq_widgets.collector.config
    cfg.peak_threshold_db, cfg.peak_count = 12.0, 9
    gui_module.GUI._populate_acq_tab(acq_widgets)
    assert dpg.get_value(ui.ACQ_DLG_PEAK_THRESHOLD_DB) == pytest.approx(12.0)
    assert dpg.get_value(ui.ACQ_DLG_PEAK_COUNT) == 9


def test_the_acquisition_tab_applies_the_peak_settings(acq_widgets):
    dpg.set_value(ui.ACQ_DLG_PEAK_THRESHOLD_DB, 6.5)
    dpg.set_value(ui.ACQ_DLG_PEAK_COUNT, 0)
    gui_module.GUI._apply_acq_settings_from_widgets(acq_widgets)
    cfg = acq_widgets.collector.config
    assert cfg.peak_threshold_db == pytest.approx(6.5)
    assert cfg.peak_count == 1               # never below one
