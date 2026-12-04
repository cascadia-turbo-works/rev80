"""rev80.recording: the continuous recording of a stream."""

import threading

import numpy as np
import pytest

from rev80.recording import Recording

FS = 25591.8  # the achieved rate of a 4824A, not a round number


def _blocks(n_blocks: int, bs: int, n_ch: int = 2) -> np.ndarray:
    """(n_blocks * bs, n_ch) samples, unique and exact in float32."""
    x = np.arange(n_blocks * bs * n_ch, dtype=np.float64).reshape(-1, n_ch)
    return x % 100000.0


def _fill(rec: Recording, x: np.ndarray, bs: int, **kw) -> None:
    for k in range(x.shape[0] // bs):
        rec.append(x[k * bs:(k + 1) * bs], rel_time=k * bs / rec.samplerate, **kw)


def test_read_across_the_ring_wrap_equals_the_source():
    rec = Recording([0, 3], FS, window_s=1.0)
    bs = 3000
    x = _blocks(20, bs)
    _fill(rec, x, bs)
    assert rec.head == x.shape[0]
    assert rec.tail == x.shape[0] - rec.capacity
    start, stop = rec.tail + 17, rec.head - 5
    np.testing.assert_array_equal(rec.read(3, start, stop), x[start:stop, 1])
    np.testing.assert_array_equal(rec.read(0, start, stop), x[start:stop, 0])


def test_read_outside_the_window_raises():
    rec = Recording([0], FS, window_s=0.5)
    _fill(rec, _blocks(10, 2000, 1), 2000)
    with pytest.raises(ValueError):
        rec.read(0, rec.tail - 1, rec.tail + 10)
    with pytest.raises(ValueError):
        rec.read(0, rec.head - 10, rec.head + 1)


def test_block_larger_than_the_window_raises():
    rec = Recording([0], 1000.0, window_s=0.5)
    with pytest.raises(ValueError):
        rec.append(np.zeros((600, 1)), rel_time=0.0)


def test_flags_mark_the_ranges_they_touch():
    rec = Recording([0, 1], FS)
    bs = 1000
    rec.append(np.zeros((bs, 2)), rel_time=0.0)
    rec.append(np.zeros((bs, 2)), rel_time=0.04, overflow_mask=0b10)
    rec.append(np.zeros((bs, 2)), rel_time=0.08, degraded=True)
    assert rec.flags(0, bs).valid_for(0)
    over = rec.flags(bs - 10, bs + 10)
    assert over.valid_for(0) and not over.valid_for(1)
    assert not rec.flags(2 * bs + 5, 2 * bs + 6).valid_for(0)


def test_a_gap_is_a_discontinuity_and_maps_time():
    rec = Recording([0], 1000.0)
    rec.append(np.zeros((500, 1)), rel_time=1.0)
    rec.append(np.zeros((500, 1)), rel_time=10.0, gap=True)
    assert rec.flags(400, 600).discontinuous
    assert not rec.flags(500, 900).discontinuous   # a range may start at the gap
    assert not rec.flags(0, 500).discontinuous
    assert rec.time_of(250) == pytest.approx(1.25)
    np.testing.assert_allclose(rec.time_of(np.array([499, 500, 750])),
                               [1.499, 10.0, 10.25])


def test_time_map_survives_the_tail_passing_the_break():
    rec = Recording([0], 1000.0, window_s=1.0)
    for k in range(5):
        rec.append(np.zeros((500, 1)), rel_time=2.0 + k * 0.5)
    assert rec.time_of(rec.tail) == pytest.approx(2.0 + rec.tail / 1000.0)


def test_edges_are_absolute_and_pruned():
    rec = Recording([0, 1], 1000.0, window_s=1.0)
    for k in range(4):
        rec.append(np.zeros((500, 2)), rel_time=k * 0.5,
                   edge_times_s={1: np.array([0.1, 0.35])})
    edges = rec.edges(1, 0, rec.head)
    np.testing.assert_allclose(edges, [1100, 1350, 1600, 1850])
    assert rec.edges(0, 0, rec.head).size == 0


def test_a_reader_while_the_writer_runs_reads_the_source():
    """Every range read while blocks arrive equals the source signal."""
    rec = Recording([0], FS, window_s=0.5)
    bs = 1024
    x = _blocks(400, bs, 1)
    errors = []
    done = threading.Event()

    def reader():
        rng = np.random.default_rng(0)
        while not done.is_set():
            head, tail = rec.head, rec.tail
            if head - tail < 2000:
                continue
            start = int(rng.integers(tail, head - 1000))
            try:
                got = rec.read(0, start, start + 1000)
            except ValueError:
                continue    # the tail passed `start` between the calls
            if not np.array_equal(got, x[start:start + 1000, 0]):
                errors.append(start)

    t = threading.Thread(target=reader)
    t.start()
    _fill(rec, x, bs)
    done.set()
    t.join()
    assert not errors


def test_collector_records_each_block_in_stream_order():
    """receive_data appends every block, so the recording equals the block sequence."""
    import rev80 as vc

    cfg = vc.AcquisitionSettings()
    cfg.enabled_channels = [0, 1]
    dc = vc.DataCollector(config=cfg)
    bs = 2048
    x = np.random.default_rng(3).standard_normal((bs * 5, 2)) * 100.0
    for k in range(5):
        dc.receive_data({'data': x[k * bs:(k + 1) * bs], 'channels': [0, 1],
                         'samplerate': FS, 'rel_time': k * bs / FS,
                         'timestamp': None, 'status': 'OKAY'})
    rec = dc.recording
    assert rec is not None and rec.head == x.shape[0]
    np.testing.assert_allclose(rec.read(1, 0, rec.head), x[:, 1], rtol=1e-6)
