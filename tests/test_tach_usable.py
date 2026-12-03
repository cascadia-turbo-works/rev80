"""An unusable tach reading counts as no reading for the speed gate.

'inconsistent' and 'unsteady' readings have an rpm, but the spectrum of the
frame is not comparable. The speed gate must fail closed on them, as on a
missing reading. The RPM trend records them with their quality, so that a
startup or a coastdown shows. The frame is still displayed and stored, and
ChannelResult.rpm still shows the value.
"""

import dataclasses
from datetime import datetime

import numpy as np
import pytest

import rev80 as vc
from rev80 import simulation as sim
from rev80 import tach
from pipeline_helpers import tick

RUNNING_RATE = 29.37
RPM = RUNNING_RATE * 60.0


class _LiveStream:
    active = True


def _streaming_collector():
    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = 1000.0
    cfg.binsize = 0.5
    cfg.enabled_channels = [0, 1]
    cfg.channel_roles = {1: 'tachometer'}
    cfg.speed_gate_enabled = True
    cfg.speed_gate_rpm = RPM
    cfg.speed_gate_tolerance_pct = 3.0
    dc = vc.DataCollector(config=cfg)
    dc.init_trend_channels()
    dc.sensor = object()
    dc.stream = _LiveStream()
    return dc


def _feed(dc, quality=None):
    """Push one frame; optionally force the quality of its tach reading."""
    cfg = dc.config
    blocks = sim.GenerateMachineWithTach(
        sim._RawRateView(cfg), running_rate=RUNNING_RATE, severity=1.0,
        vib_channel=0, tach_channel=1, seed=5)
    dc.receive_data({
        'data': np.column_stack([blocks[0], blocks[1]]), 'channels': [0, 1],
        'status': 'OKAY', 'timestamp': datetime(2026, 9, 1), 'rel_time': 0.0,
        'samplerate': cfg.raw_samplerate, 'overflow_mask': 0, 'degraded': False,
    })
    frame = dc.data['frame_cache'][-1]
    if quality is not None:
        # Keep the cache key, so tach_for returns this reading unchanged.
        frame[1].tach = dataclasses.replace(frame[1].tach, quality=quality)
    return frame


def test_good_reading_passes_the_gate_and_is_trended():
    dc = _streaming_collector()
    frame = _feed(dc)
    assert frame[1].tach.quality == tach.QUALITY_OK
    res = tick(dc)[0]
    assert res.speed_ok is True
    assert dc.tach_trend[1]['rpm'].size == 1
    assert dc.tach_trend[1]['rpm'][0] == pytest.approx(RPM, rel=3e-3)


@pytest.mark.parametrize('quality',
                         [tach.QUALITY_UNSTEADY, tach.QUALITY_INCONSISTENT])
def test_unusable_reading_fails_the_gate_and_is_trended_with_its_flag(quality):
    dc = _streaming_collector()
    _feed(dc, quality=quality)
    res = tick(dc)[0]
    assert res.speed_ok is False, 'an unusable reading must fail closed'
    trend = dc.get_rpm_trend()[1]
    assert trend.rpm == [pytest.approx(RPM, rel=3e-3)]
    assert trend.quality == [quality]
    assert trend.rpm_p10[0] <= trend.rpm_p90[0]
    # The frame is still displayed with its rpm.
    assert res.rpm == pytest.approx(RPM, rel=3e-3)


def test_good_reading_is_trended_as_ok():
    dc = _streaming_collector()
    _feed(dc)
    tick(dc)
    assert dc.get_rpm_trend()[1].quality == [tach.QUALITY_OK]


def test_a_reading_below_the_slowest_speed_is_not_trended():
    """Below slowest_rpm_for() a frame has enough edges only at some phases."""
    dc = _streaming_collector()
    floor = tach.slowest_rpm_for(dc.config.acquisition_period, 1)
    frame = _feed(dc, quality=tach.QUALITY_UNSTEADY)
    frame[1].tach = dataclasses.replace(frame[1].tach, rpm=0.9 * floor)
    tick(dc)
    assert dc.get_rpm_trend()[1].rpm == []


def test_trend_arrays_are_trimmed_together():
    dc = _streaming_collector()
    dc.config.trend_max_points = 3
    for i in range(5):
        q = tach.QUALITY_UNSTEADY if i % 2 else tach.QUALITY_OK
        dc._update_tach_trend(1, float(i), 1800.0 + i, q, (1790.0 + i, 1810.0 + i))
    trend = dc.get_rpm_trend()[1]
    assert trend.rel_times == [2.0, 3.0, 4.0]
    assert trend.rpm == [1802.0, 1803.0, 1804.0]
    assert trend.rpm_p10 == [1792.0, 1793.0, 1794.0]
    assert trend.rpm_p90 == [1812.0, 1813.0, 1814.0]
    assert trend.quality == ['ok', 'unsteady', 'ok']


def test_unusable_reading_does_not_latch_the_reference():
    dc = _streaming_collector()
    dc.config.speed_gate_rpm = None
    _feed(dc, quality=tach.QUALITY_UNSTEADY)
    assert tick(dc)[0].speed_ok is False
    assert dc._speed_ref_rpm is None
