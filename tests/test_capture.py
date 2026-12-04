"""DataCollector.start_capture: stream until the cache is full, then keep no more frames."""

import numpy as np
import pytest

import rev80
from rev80.collector import CAPTURE_SETTLING_FRAMES as SETTLE


class _Stream:
    """A stream the test drives: start() and stop() only change `active`."""

    def __init__(self):
        self.active = False

    def start(self):
        self.active = True

    def stop(self):
        self.active = False

    def close(self):
        pass


def _collector(depth=5):
    cfg = rev80.AcquisitionSettings()
    cfg.enabled_channels = [0]
    cfg.cache_frames = depth
    dc = rev80.DataCollector(config=cfg)
    dc.reset_data_store(cache_depth=depth)
    dc.sensor = object()     # is_streaming needs a sensor and an active stream
    dc.stream = _Stream()
    return dc


def _block(dc, k, bs=2048, fs=25591.8):
    dc.receive_data({'data': np.full((bs, 1), float(k)), 'channels': [0],
                     'samplerate': fs, 'rel_time': k * bs / fs,
                     'timestamp': None, 'status': 'OKAY'})


def test_capture_keeps_exactly_the_cache_depth():
    dc = _collector(depth=5)
    assert dc.start_capture()
    assert dc.capture_target == 5
    for k in range(SETTLE + 8):  # the stream runs on until the render tick stops it
        _block(dc, k)
    assert dc.capture_done
    cache = dc.data['frame_cache']
    assert len(cache) == 5 and dc.data['frame_count'] == 5
    assert [f[0].data[0] for f in cache] == [float(SETTLE + k) for k in range(5)]
    assert dc.recording.head == 5 * 2048


def test_capture_discards_the_settling_frame():
    """The first frames of the stream read high: not cached, recorded or counted."""
    assert SETTLE >= 1
    dc = _collector(depth=5)
    dc.start_capture(2)
    for k in range(SETTLE):
        _block(dc, k)
    assert dc.data['frame_count'] == 0 and len(dc.data['frame_cache']) == 0
    assert dc.recording is None or dc.recording.head == 0
    for k in range(SETTLE, SETTLE + 3):
        _block(dc, k)
    assert [f[0].data[0] for f in dc.data['frame_cache']] == [float(SETTLE), float(SETTLE + 1)]


def test_a_plain_start_discards_nothing():
    dc = _collector()
    dc.start_stream()
    _block(dc, 0)
    assert dc.data['frame_count'] == 1


def test_capture_of_a_given_count():
    dc = _collector(depth=5)
    dc.start_capture(2)
    for k in range(SETTLE + 4):
        _block(dc, k)
    assert dc.data['frame_count'] == 2


def test_a_plain_start_ends_the_capture():
    dc = _collector()
    dc.start_capture(1)
    _block(dc, 0)
    dc.stop_stream()
    dc.start_stream()
    assert dc.capture_target is None and not dc.capture_done
    for k in range(3):
        _block(dc, k)
    assert dc.data['frame_count'] == 3


def test_capture_needs_one_frame():
    dc = _collector()
    with pytest.raises(ValueError):
        dc.start_capture(0)


def test_capture_without_a_stream_does_not_start():
    dc = _collector()
    dc.stream = None
    assert not dc.start_capture()
    assert dc.capture_target is None
