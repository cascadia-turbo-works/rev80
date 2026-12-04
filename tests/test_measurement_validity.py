"""Accuracy of the measurement chain under input that a real machine produces.

Tones are off-bin where a test checks leakage, and start at a non-zero phase.
A bin-centred tone makes the FFT wrap error zero and hides integration defects.
Put new amplitude assertions in this file, not in test_sample.py.
"""

from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

import rev80 as vc
from rev80.scope_sensor import ScopeSensor
from pipeline_helpers import tick, view_of


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_collector(eu: str = 'mm/s2', target_unit: str = 'mm/s',
                   amp_mode: str = 'RMS', maxfreq: float = 10000,
                   binsize: float = 2.0, highpass_enabled: bool = False,
                   highpass_fc: float = 10.0, sensitivity: float = 1.0):
    """A DataCollector wired to a unit-sensitivity sensor, with no hardware."""
    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = maxfreq
    cfg.binsize = binsize
    cfg.highpass_enabled = highpass_enabled
    cfg.highpass_fc = highpass_fc
    cfg.channel_target_units[0] = target_unit
    cfg.channel_amplitude_modes[0] = amp_mode
    dc = vc.DataCollector(None, cfg)
    dc.set_scope_sensor(0, ScopeSensor(name='test', engineering_units=eu,
                                       sensitivity=sensitivity))
    return dc


def make_sample(dc, data: np.ndarray, overflow: bool = False,
                degraded: bool = False, rel_time: float = 0.0,
                timestamp: datetime | None = None) -> vc.VibeSample:
    """Wrap a raw mV array in a VibeSample at the collector's sample rate."""
    return vc.VibeSample(
        status='OVERFLOW' if overflow else 'OKAY',
        _timestamp=timestamp or datetime.now(),
        samplerate=dc.config.samplerate,
        unit='mV',
        overflow=overflow,
        degraded=degraded,
        data=np.ascontiguousarray(data, dtype=np.float64),
        rel_time=rel_time,
    )


# Default start phase of generated tones, in radians. Not 0: at phase 0, x[0]
# equals the DC level, which hides a high-pass seeded from x[0]. On AWG
# loopback (447.3 Hz), x[0] was 36 to 305 mV; the block mean was -0.06 to -0.21 mV.
DEFAULT_PHASE = 0.7


def tone(dc, freq: float, amp: float = 1.0, offset: float = 0.0,
         n: int | None = None, start_sample: int = 0,
         phase: float = DEFAULT_PHASE) -> np.ndarray:
    """A sine of `amp` (0-peak) at `freq`, sampled at config.samplerate.

    `phase` is in radians. The analytic results do not depend on phase.
    """
    fs = dc.config.samplerate
    n = n if n is not None else dc.config.blocksize
    t = (np.arange(n) + start_sample) / fs
    return amp * np.sin(2 * np.pi * freq * t + phase) + offset


def true_rms(amp: float, freq: float, n_integrations: int) -> float:
    """Analytic RMS of a sine after `n_integrations` integrations.

    A sine of 0-peak amplitude A at f0 has RMS A/sqrt(2); each integration
    divides the amplitude by (2*pi*f0).
    """
    return (amp / np.sqrt(2)) / (2 * np.pi * freq) ** n_integrations


def rel_err(actual: float, expected: float) -> float:
    return (actual - expected) / expected


def as_streaming(dc):
    """Make dc.is_streaming report True without any hardware."""
    dc.sensor = SimpleNamespace(name='fake')
    dc.stream = SimpleNamespace(active=True)
    return dc


# Fractional bin offsets. 0.0 (on-bin) is not included: it hides wrap error.
OFFBIN_FRACTIONS = [0.37, 0.5, 0.13, 0.71]


# ===========================================================================
# Integration is accurate for off-bin tones
# (CONTRIBUTING.md, "E9. Tapers for integration")
# ===========================================================================

@pytest.mark.parametrize('frac', OFFBIN_FRACTIONS)
def test_integrated_velocity_overall_accurate_off_bin(frac):
    """Off-bin tone, acceleration to velocity: the overall equals the analytic RMS."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s')
    df = dc.config.samplerate / dc.config.blocksize
    freq = 61 * df + frac * df          # deliberately not a bin centre
    amp = 1.0

    result = view_of(dc, 0, make_sample(dc, tone(dc, freq, amp)))
    assert result is not None

    expected = true_rms(amp, freq, 1)
    err = rel_err(result.overall, expected)
    assert abs(err) < 0.02, (
        f'velocity overall at {freq:.3f} Hz ({frac} bins off-centre): '
        f'expected {expected:.6e}, got {result.overall:.6e} ({err:+.2%})'
    )


@pytest.mark.parametrize('frac', OFFBIN_FRACTIONS)
def test_integrated_displacement_overall_accurate_off_bin(frac):
    """Off-bin tone, acceleration to displacement: the overall equals the analytic RMS.

    Double integration amplifies wrap leakage by 1/w^2.
    """
    dc = make_collector(eu='mm/s2', target_unit='mm')
    df = dc.config.samplerate / dc.config.blocksize
    freq = 61 * df + frac * df
    amp = 1.0

    result = view_of(dc, 0, make_sample(dc, tone(dc, freq, amp)))
    assert result is not None

    expected = true_rms(amp, freq, 2)
    err = rel_err(result.overall, expected)
    assert abs(err) < 0.02, (
        f'displacement overall at {freq:.3f} Hz: expected {expected:.6e}, '
        f'got {result.overall:.6e} ({err:+.2%})'
    )


@pytest.mark.parametrize('freq_hz', [61.0, 120.7, 501.0])
def test_displacement_overall_accurate_at_specific_off_bin_frequencies(freq_hz):
    """The displacement overall is accurate at 61.0, 120.7 and 501.0 Hz (off-bin)."""
    dc = make_collector(eu='mm/s2', target_unit='mm')
    result = view_of(dc, 0, make_sample(dc, tone(dc, freq_hz, 1.0)))
    assert result is not None
    expected = true_rms(1.0, freq_hz, 2)
    err = rel_err(result.overall, expected)
    assert abs(err) < 0.02, (
        f'{freq_hz} Hz displacement overall: expected {expected:.6e}, '
        f'got {result.overall:.6e} ({err:+.2%})'
    )


@pytest.mark.parametrize('frac', [0.37, 0.5])
def test_integrated_velocity_waveform_peak_accurate_off_bin(frac):
    """The displayed velocity trace has no leakage ramp.

    Its peak equals the analytic 0-peak velocity amplitude.
    """
    dc = make_collector(eu='mm/s2', target_unit='mm/s')
    df = dc.config.samplerate / dc.config.blocksize
    freq = 61 * df + frac * df
    amp = 1.0

    result = view_of(dc, 0, make_sample(dc, tone(dc, freq, amp)))
    assert result is not None
    assert len(result.time_data) == len(result.time_vec), \
        'time_data and time_vec must stay the same length'

    expected_peak = amp / (2 * np.pi * freq)
    actual_peak = float(np.max(np.abs(result.time_data)))
    err = rel_err(actual_peak, expected_peak)
    assert abs(err) < 0.05, (
        f'velocity waveform peak at {freq:.3f} Hz: expected {expected_peak:.6e}, '
        f'got {actual_peak:.6e} ({err:+.2%})'
    )


@pytest.mark.parametrize('frac', [0.37, 0.5])
def test_integrated_displacement_waveform_peak_accurate_off_bin(frac):
    """The displayed displacement trace has no leakage ramp (1/w^2 makes one dominate)."""
    dc = make_collector(eu='mm/s2', target_unit='mm')
    df = dc.config.samplerate / dc.config.blocksize
    freq = 61 * df + frac * df
    amp = 1.0

    result = view_of(dc, 0, make_sample(dc, tone(dc, freq, amp)))
    assert result is not None
    assert len(result.time_data) == len(result.time_vec)

    expected_peak = amp / (2 * np.pi * freq) ** 2
    actual_peak = float(np.max(np.abs(result.time_data)))
    err = rel_err(actual_peak, expected_peak)
    assert abs(err) < 0.05, (
        f'displacement waveform peak at {freq:.3f} Hz: expected {expected_peak:.6e}, '
        f'got {actual_peak:.6e} ({err:+.2%})'
    )


def test_integration_still_exact_for_bin_centred_tones():
    """A bin-centred tone (500 Hz) still integrates to the analytic RMS."""
    dc = make_collector(eu='mm/s2', target_unit='mm')
    result = view_of(dc, 0, make_sample(dc, tone(dc, 500.0, 1.0)))
    assert result is not None
    expected = true_rms(1.0, 500.0, 2)
    assert abs(rel_err(result.overall, expected)) < 0.02


def test_passthrough_overall_recovers_the_tone_rms_off_bin():
    """Order 0 reports the tone RMS A/sqrt(2), not the RMS of the record.

    Order 0 uses the same Hann-tapered, band-masked path as the other four
    orders. An off-bin record holds a non-integer number of cycles, so its own
    RMS has a partial-cycle bias (+0.097 % here). An untapered mask was rejected:
    a 30 Hz tone below a 100 Hz band edge leaked in at -22 dB (+2.7 % on the
    overall), against -84 dB with Hann. See CONTRIBUTING.md, "E9. Tapers for
    integration".
    """
    dc = make_collector(eu='mm/s2', target_unit='mm/s2')
    data = tone(dc, 120.7, 1.0)
    result = view_of(dc, 0, make_sample(dc, data))
    assert result is not None

    assert abs(rel_err(result.overall, true_rms(1.0, 120.7, 0))) < 1e-9

    # The record's own RMS is the biased quantity, and is measurably further off.
    record_rms = float(np.sqrt(np.mean(data ** 2)))
    assert abs(rel_err(record_rms, true_rms(1.0, 120.7, 0))) > 1e-4


@pytest.mark.parametrize('frac', [0.37, 0.5])
def test_integrated_velocity_overall_accurate_off_bin_with_highpass(frac):
    """Off-bin integration is accurate through the high-pass path (edge 10 Hz)."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s',
                        highpass_enabled=True, highpass_fc=10.0)
    df = dc.config.samplerate / dc.config.blocksize
    freq = 61 * df + frac * df
    amp = 1.0

    result = view_of(dc, 0, make_sample(dc, tone(dc, freq, amp)))
    assert result is not None
    expected = true_rms(amp, freq, 1)
    err = rel_err(result.overall, expected)
    assert abs(err) < 0.03, (
        f'velocity overall (HP on) at {freq:.3f} Hz: expected {expected:.6e}, '
        f'got {result.overall:.6e} ({err:+.2%})'
    )


def test_highpass_removes_dc_offset_before_integration():
    """The high-pass removes a 1000 mV DC offset, so integration makes no ramp."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s',
                        highpass_enabled=True, highpass_fc=10.0)
    df = dc.config.samplerate / dc.config.blocksize
    freq = 61 * df + 0.37 * df
    amp = 1.0

    data = tone(dc, freq, amp, offset=1000.0)
    result = view_of(dc, 0, make_sample(dc, data))
    assert result is not None
    expected = true_rms(amp, freq, 1)
    err = rel_err(result.overall, expected)
    assert abs(err) < 0.05, (
        f'velocity overall (HP on, 1000 mV DC offset): expected {expected:.6e}, '
        f'got {result.overall:.6e} ({err:+.2%})'
    )


# ===========================================================================
# High-pass state: carried while streaming, seeded from the block mean on replay
# (CONTRIBUTING.md, "E8.1. Stateful filter" and "E8.2. Seed from the block mean")
# ===========================================================================

def test_highpass_state_persists_across_streaming_blocks():
    """The blocks of one continuous stream share the filter state.

    After block 0, each block reads the true peak. A reset in each block would
    put a start-up transient into every frame.
    """
    dc = as_streaming(make_collector(eu='mm/s2', target_unit='mm/s2',
                                     maxfreq=2000, binsize=2.0,
                                     highpass_enabled=True, highpass_fc=10.0))
    N = dc.config.blocksize
    freq, amp = 200.0, 1.0

    peaks = []
    for i in range(4):
        block = tone(dc, freq, amp, n=N, start_sample=i * N)
        dc.receive_data({
            'status': 'OKAY', 'overflow_mask': 0, 'rel_time': i * 1.0,
            'timestamp': datetime.now(), 'unit': ['mV'], 'channels': [0],
            'data': block[:, np.newaxis], 'samplerate': dc.config.samplerate,
            'degraded': False,
        })
        sample = dc.data['frame_cache'][-1][0]
        result = view_of(dc, 0, sample)
        peaks.append(float(np.max(np.abs(result.time_data))))

    # The transient shows up most clearly in the waveform peak: a filter that
    # restarts from zero overshoots the true 0-peak amplitude at every block
    # start.  Blocks 1.. are mid-stream, so no transient is physically present.
    for i, pk in enumerate(peaks[1:], start=1):
        err = rel_err(pk, amp)
        assert abs(err) < 0.01, (
            f'block {i} waveform peak={pk:.6f}, expected {amp:.6f} ({err:+.2%}) '
            f'— filter state not carried across blocks'
        )


def test_highpass_state_persists_across_blocks_with_dc_offset():
    """With a 1000 mV DC offset, blocks after block 0 read the true RMS within 1 %."""
    dc = as_streaming(make_collector(eu='mm/s2', target_unit='mm/s2',
                                     maxfreq=2000, binsize=2.0,
                                     highpass_enabled=True, highpass_fc=10.0))
    N = dc.config.blocksize
    freq, amp, offset = 200.0, 1.0, 1000.0

    overalls = []
    for i in range(4):
        block = tone(dc, freq, amp, offset=offset, n=N, start_sample=i * N)
        dc.receive_data({
            'status': 'OKAY', 'overflow_mask': 0, 'rel_time': i * 1.0,
            'timestamp': datetime.now(), 'unit': ['mV'], 'channels': [0],
            'data': block[:, np.newaxis], 'samplerate': dc.config.samplerate,
            'degraded': False,
        })
        sample = dc.data['frame_cache'][-1][0]
        overalls.append(view_of(dc, 0, sample).overall)

    expected = amp / np.sqrt(2)
    for i, ov in enumerate(overalls[1:], start=1):
        err = rel_err(ov, expected)
        assert abs(err) < 0.01, (
            f'block {i} with {offset} mV DC offset: overall={ov:.6f}, '
            f'expected {expected:.6f} ({err:+.2%})'
        )


def _stream_block(dc, block, rel_time, gap=False):
    dc.receive_data({
        'status': 'OKAY', 'overflow_mask': 0, 'rel_time': rel_time,
        'timestamp': datetime.now(), 'unit': ['mV'], 'channels': [0],
        'data': block[:, np.newaxis], 'samplerate': dc.config.samplerate,
        'degraded': gap, 'gap': gap,
    })
    return dc.data['frame_cache'][-1][0]


def test_block_after_a_device_gap_starts_a_new_filter_state():
    """After the scope is lost and comes back, the first block is a new signal.

    The filter state from before the gap must not reach it: the block filters
    exactly as the first block of a new stream. It is flagged degraded and not
    trended. The block after it reads the true RMS (the state carries again).
    """
    def collector():
        dc = as_streaming(make_collector(eu='mm/s2', target_unit='mm/s2',
                                         maxfreq=2000, binsize=2.0,
                                         highpass_enabled=True, highpass_fc=10.0))
        dc.init_trend_channels()
        return dc

    dc = collector()
    N = dc.config.blocksize
    freq = 203.37                       # off-bin
    for i in range(3):
        _stream_block(dc, tone(dc, freq, 1.0, offset=1000.0, n=N, start_sample=i * N), i)
        tick(dc)

    # New stream after the gap: a different phase and DC level.
    after = tone(dc, freq, 1.0, offset=-400.0, n=N, phase=2.1)
    gap_sample = _stream_block(dc, after, 10.0, gap=True)
    tick(dc)

    fresh = collector()
    reference = _stream_block(fresh, after, 0.0)
    assert np.array_equal(gap_sample.filtered_mv, reference.filtered_mv)
    assert gap_sample.degraded is True
    assert 10.0 not in list(dc.trend[0]['rel_times'])

    nxt = _stream_block(dc, tone(dc, freq, 1.0, offset=-400.0, n=N, start_sample=N,
                                 phase=2.1), 11.0)
    overall = view_of(dc, 0, nxt).overall
    assert abs(rel_err(overall, 1.0 / np.sqrt(2))) < 0.01


@pytest.mark.parametrize('fc, binsize, expected', [
    (10.0, 2.0, 1),     # 0.5 s frames; settles in 0.2 s
    (2.0, 2.0, 2),      # 0.5 s frames; settles in 1 s
    (2.0, 1.0, 1),      # 1 s frames
    (1.0, 2.0, 4),
])
def test_frames_flagged_after_a_gap_cover_the_highpass_settling(fc, binsize, expected):
    """The frames after a gap stay flagged until the high-pass has settled.

    At fc 2 Hz and 0.5 s frames, the second frame still reads 1.3 % off
    (DataCollector, simulation), so one flagged frame is not enough.
    """
    dc = as_streaming(make_collector(maxfreq=2000, binsize=binsize,
                                     highpass_enabled=True, highpass_fc=fc))
    assert dc.gap_settle_frames() == expected
    N = dc.config.blocksize
    flags = [_stream_block(dc, tone(dc, 1.25 * fc, 1.0, n=N, start_sample=i * N),
                           i, gap=(i == 0)).degraded
             for i in range(expected + 2)]
    assert flags == [True] * expected + [False, False]


def test_replay_processing_is_order_independent():
    """Replay gives the same result for a stored frame in any processing order.

    Browse mode processes cached frames out of order, so streaming filter
    state must not leak into replay.
    """
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', maxfreq=2000,
                        binsize=2.0, highpass_enabled=True, highpass_fc=10.0)
    N = dc.config.blocksize
    frames = [make_sample(dc, tone(dc, 200.0, 1.0 + i, n=N, start_sample=i * N))
              for i in range(3)]

    forward = [view_of(dc, 0, f).overall for f in frames]
    # Re-process in reverse; each frame must reproduce its own value exactly.
    reverse = {}
    for i in reversed(range(3)):
        reverse[i] = view_of(dc, 0, frames[i]).overall

    for i in range(3):
        assert reverse[i] == pytest.approx(forward[i], rel=1e-12), (
            f'frame {i} replayed out of order gave {reverse[i]:.9f}, '
            f'first pass gave {forward[i]:.9f} — replay is not deterministic'
        )


@pytest.mark.parametrize('phase', [0.0, np.pi / 2, np.pi, 2.4, -np.pi / 2])
@pytest.mark.parametrize('target', ['mm/s2', 'mm/s'])
def test_highpass_seed_correct_regardless_of_start_phase(phase, target):
    """An isolated block filters correctly at any start phase.

    A seed of sosfilt_zi * x[0] treats the first sample as the DC level. That
    is true only at a zero crossing: at phase pi/2 the filter decays a step
    that is not in the signal. The seed comes from the block mean.
    """
    dc = make_collector(eu='mm/s2', target_unit=target, maxfreq=2000,
                        binsize=2.0, highpass_enabled=True, highpass_fc=10.0)
    freq, amp = 200.0, 1.0
    n_int = 0 if target == 'mm/s2' else 1

    data = tone(dc, freq, amp, phase=phase)
    result = view_of(dc, 0, make_sample(dc, data))
    assert result is not None

    expected = true_rms(amp, freq, n_int)
    err = rel_err(result.overall, expected)
    assert abs(err) < 0.01, (
        f'{target} overall at start phase {phase:.3f} rad (x[0]={data[0]:+.4f}, '
        f'mean={data.mean():+.4f}): expected {expected:.6e}, got '
        f'{result.overall:.6e} ({err:+.2%}) -- filter seeded from x[0], not the '
        f'block DC level'
    )


@pytest.mark.parametrize('phase', [np.pi / 2, -np.pi / 2])
def test_highpass_seed_correct_with_phase_and_dc_offset(phase):
    """With a phase offset and a 1000 mV DC offset, the seed follows the DC level.

    The seed must not follow the waveform excursion on top of the DC level.
    """
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', maxfreq=2000,
                        binsize=2.0, highpass_enabled=True, highpass_fc=10.0)
    freq, amp, offset = 200.0, 1.0, 1000.0

    data = tone(dc, freq, amp, offset=offset, phase=phase)
    result = view_of(dc, 0, make_sample(dc, data))
    assert result is not None

    expected = amp / np.sqrt(2)
    err = rel_err(result.overall, expected)
    # Tight: a seed from x[0] gives +1.017 % here; a seed from the mean, -0.000 %.
    assert abs(err) < 0.005, (
        f'overall at phase {phase:.3f} with {offset} mV DC offset '
        f'(x[0]={data[0]:.3f}, mean={data.mean():.3f}): expected '
        f'{expected:.6f}, got {result.overall:.6f} ({err:+.2%})'
    )


def test_first_streaming_block_highpass_seeded_from_dc_not_first_sample():
    """Block 0 of a live stream is seeded from the DC level, not from x[0]."""
    dc = as_streaming(make_collector(eu='mm/s2', target_unit='mm/s2',
                                     maxfreq=2000, binsize=2.0,
                                     highpass_enabled=True, highpass_fc=10.0))
    N = dc.config.blocksize
    # Start at the positive peak: worst case for x[0]-based seeding.
    block = tone(dc, 200.0, 1.0, n=N, phase=np.pi / 2)
    dc.receive_data({
        'status': 'OKAY', 'overflow_mask': 0, 'rel_time': 0.0,
        'timestamp': datetime.now(), 'unit': ['mV'], 'channels': [0],
        'data': block[:, np.newaxis], 'samplerate': dc.config.samplerate,
        'degraded': False,
    })
    result = view_of(dc, 0, dc.data['frame_cache'][-1][0])
    expected = 1.0 / np.sqrt(2)
    err = rel_err(result.overall, expected)
    assert abs(err) < 0.01, (
        f'first streaming block starting at the peak: overall={result.overall:.6f}, '
        f'expected {expected:.6f} ({err:+.2%})'
    )


def test_replayed_frame_has_no_highpass_startup_transient():
    """An isolated stored frame with a DC offset filters without a step transient."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', maxfreq=2000,
                        binsize=2.0, highpass_enabled=True, highpass_fc=10.0)
    data = tone(dc, 200.0, 1.0, offset=1000.0)
    result = view_of(dc, 0, make_sample(dc, data))
    expected = 1.0 / np.sqrt(2)
    err = rel_err(result.overall, expected)
    assert abs(err) < 0.02, (
        f'isolated replay frame with DC offset: overall={result.overall:.6f}, '
        f'expected {expected:.6f} ({err:+.2%})'
    )


# ===========================================================================
# The reported sample rate is the achieved rate
# (CONTRIBUTING.md, "E5. Report the achieved rate")
# ===========================================================================

def test_reported_samplerate_matches_actual_hardware_rate():
    """PicoScopeStream reports the achieved raw rate / OSR, not the requested rate.

    The driver quantises the streaming interval and writes back the value it
    used. This test models a whole-microsecond interval, so that the two rates
    differ by more than 1 %. The requested rate would scale every frequency.
    """
    from rev80.picoscope import STREAMING_CEILING_HZ, OSR_TARGET

    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = 2000
    cfg.binsize = 2.0
    fs = cfg.samplerate                      # 5120 Hz
    osr = max(1, int(min(OSR_TARGET, STREAMING_CEILING_HZ / fs)))
    raw_req = fs * osr
    interval_us = max(1, int(1e6 / raw_req))
    actual_raw_fs = round(1e6 / interval_us)
    expected_reported = actual_raw_fs / osr

    # The truncation must actually bite for this preset, else the test is vacuous.
    assert actual_raw_fs != raw_req, 'preset chosen does not exercise us truncation'

    assert abs(expected_reported - fs) / fs > 0.01, (
        'expected a >1% discrepancy between requested and achieved rate'
    )

    stream = _make_bare_stream(cfg)
    stream._effective_osr = osr
    _simulate_run_streaming(stream, interval_us)

    assert stream._actual_samplerate == pytest.approx(expected_reported, rel=1e-9), (
        f'reported samplerate {stream._actual_samplerate} != actual '
        f'{expected_reported:.2f} Hz (requested {fs})'
    )


def _make_bare_stream(cfg):
    """A PicoScopeStream instance without touching the driver."""
    from rev80.picoscope import PicoScopeStream
    return PicoScopeStream(cfg, lambda samp: None)


def _simulate_run_streaming(stream, interval_us: int):
    """Reproduce the post-RunStreaming rate write-back that _start_streaming does."""
    actual_raw_fs = round(1e6 / interval_us)
    stream._actual_raw_samplerate = actual_raw_fs
    stream._actual_samplerate = stream._report_samplerate(actual_raw_fs)


@pytest.mark.parametrize('maxfreq', [200, 500, 1000, 2000, 5000, 10000])
def test_reported_samplerate_consistent_across_all_presets(maxfreq):
    """At every preset, the reported rate equals the achieved raw rate / OSR."""
    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = maxfreq
    cfg.binsize = 2.0
    stream = _make_bare_stream(cfg)
    osr = stream._effective_osr
    raw_req = cfg.samplerate * osr
    interval_us = max(1, int(1e6 / raw_req))
    actual_raw_fs = round(1e6 / interval_us)

    _simulate_run_streaming(stream, interval_us)
    assert stream._actual_samplerate == pytest.approx(actual_raw_fs / osr, rel=1e-9)


# ===========================================================================
# Every F_max preset gets anti-alias filtering below the streaming ceiling
# (CONTRIBUTING.md, "E1. Streaming ceiling and the raw rate", "E6. Oversampling ratio")
# ===========================================================================

@pytest.mark.parametrize('maxfreq', vc.MAXFREQ_PRESETS)
def test_every_maxfreq_preset_has_antialias_headroom(maxfreq):
    """Every F_max preset gets an OSR of 2 or more, below the streaming ceiling.

    antialias_decimate() does nothing at factor 1, so an OSR of 1 means that
    there is no anti-alias filter.
    """
    from rev80.picoscope import STREAMING_CEILING_HZ

    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = maxfreq
    cfg.binsize = 2.0
    stream = _make_bare_stream(cfg)

    assert stream._effective_osr >= 2, (
        f'F_max={maxfreq:.0f} Hz (fs={cfg.samplerate}) gets osr='
        f'{stream._effective_osr} → antialias_decimate is a no-op, '
        f'so there is NO anti-alias filter'
    )
    raw = cfg.samplerate * stream._effective_osr
    assert raw <= STREAMING_CEILING_HZ, (
        f'F_max={maxfreq:.0f} Hz needs {raw} Hz raw streaming, above the '
        f'measured {STREAMING_CEILING_HZ} Hz safe ceiling — the driver '
        f'silently drops samples with status=OKAY'
    )


def test_presets_are_gated_against_streaming_ceiling():
    """No MAXFREQ_PRESETS entry needs more than the streaming ceiling at 2x oversampling."""
    from rev80.picoscope import STREAMING_CEILING_HZ

    for maxfreq in vc.MAXFREQ_PRESETS:
        cfg = vc.AcquisitionSettings()
        cfg.maxfreq = maxfreq
        assert cfg.samplerate * 2 <= STREAMING_CEILING_HZ, (
            f'preset F_max={maxfreq:.0f} Hz cannot support even 2x oversampling '
            f'({cfg.samplerate * 2} Hz > {STREAMING_CEILING_HZ} Hz)'
        )


# ===========================================================================
# Overflow and degraded frames: shown and stored, not trended or alarmed on
# ===========================================================================

def test_overflow_and_degraded_flags_survive_hdf5_round_trip(tmp_path):
    """The overflow and degraded flags are written to HDF5 and read back."""
    dc = as_streaming(make_collector(eu='mm/s2', target_unit='mm/s2',
                                     maxfreq=2000, binsize=2.0))
    N = dc.config.blocksize
    flags = [(False, False), (True, False), (False, True), (True, True)]
    for i, (ovf, deg) in enumerate(flags):
        dc.data['frame_cache'].append(
            {0: make_sample(dc, tone(dc, 200.0, 1.0, n=N), overflow=ovf,
                            degraded=deg, rel_time=float(i))}
        )

    target = tmp_path / 'flags.h5'
    dc.save_data(target)

    dc2 = make_collector(eu='mm/s2', target_unit='mm/s2', maxfreq=2000, binsize=2.0)
    dc2.load_data(target)

    assert len(dc2.data['frame_cache']) == len(flags)
    for i, (ovf, deg) in enumerate(flags):
        s = dc2.data['frame_cache'][i][0]
        assert s.overflow is ovf, f'frame {i}: overflow read back as {s.overflow}, expected {ovf}'
        assert s.degraded is deg, f'frame {i}: degraded read back as {s.degraded}, expected {deg}'


def test_overflow_and_degraded_frames_excluded_from_trend():
    """A clipped or degraded frame does not become a trend point."""
    dc = as_streaming(make_collector(eu='mm/s2', target_unit='mm/s2',
                                     maxfreq=2000, binsize=2.0))
    dc.init_trend_channels()
    N = dc.config.blocksize

    def push(ovf, deg, rel):
        dc.data['frame_cache'].append(
            {0: make_sample(dc, tone(dc, 200.0, 1.0, n=N), overflow=ovf,
                            degraded=deg, rel_time=rel)}
        )
        tick(dc)

    push(False, False, 0.0)
    push(True, False, 1.0)      # clipped — must be skipped
    push(False, True, 2.0)      # degraded — must be skipped
    push(False, False, 3.0)

    rel_times = list(dc.trend[0]['rel_times'])
    assert rel_times == [0.0, 3.0], (
        f'trend recorded {rel_times}; clipped/degraded frames must be excluded'
    )


def test_anomaly_hook_ignores_overflow_and_degraded_frames():
    """A clipped or degraded frame does not fire the RMS hook.

    A clipped frame reads high, with harmonic distortion.
    """
    from rev80.monitor.anomaly import RmsThresholdHook

    hook = RmsThresholdHook(rms_threshold_pct=10.0, consecutive_n=1,
                            min_baseline_samples=2)

    def result(overall, overflow=False, degraded=False):
        return vc.ChannelResult(
            channel=0, unit='mm/s2', overflow=overflow, degraded=degraded,
            time_data=np.zeros(4), time_vec=np.zeros(4), samplerate=8192,
            freq=np.zeros(4), spectrum=np.zeros(4), peaks=np.array([], dtype=int),
            overall=overall, timestamp=datetime.now(), rel_time=0.0, status='OKAY',
        )

    # Warm the baseline up on clean frames.
    for _ in range(10):
        hook.on_results([result(1.0)], None)

    # A clipped frame reading 10x high must not fire.
    event = hook.on_results([result(10.0, overflow=True)], None)
    assert event is None, 'anomaly hook fired on an overflowed (clipped) frame'

    event = hook.on_results([result(10.0, degraded=True)], None)
    assert event is None, 'anomaly hook fired on a degraded frame'


def test_overflow_frames_do_not_poison_anomaly_baseline():
    """A clipped frame does not move the EWMA baseline."""
    from rev80.monitor.anomaly import RmsThresholdHook

    hook = RmsThresholdHook(rms_threshold_pct=10.0, consecutive_n=1,
                            min_baseline_samples=2)

    def result(overall, overflow=False):
        return vc.ChannelResult(
            channel=0, unit='mm/s2', overflow=overflow, degraded=False,
            time_data=np.zeros(4), time_vec=np.zeros(4), samplerate=8192,
            freq=np.zeros(4), spectrum=np.zeros(4), peaks=np.array([], dtype=int),
            overall=overall, timestamp=datetime.now(), rel_time=0.0, status='OKAY',
        )

    for _ in range(10):
        hook.on_results([result(1.0)], None)
    before = hook.baseline_snapshot()[0]
    hook.on_results([result(1000.0, overflow=True)], None)
    after = hook.baseline_snapshot()[0]
    assert after == pytest.approx(before), (
        f'baseline moved from {before:.6f} to {after:.6f} on a clipped frame'
    )


def test_monitor_writer_stores_overflow_and_degraded_flags(tmp_path):
    """monitor.writer._write_channel_group stores the overflow and degraded flags."""
    import h5py
    from rev80.monitor.writer import _write_channel_group

    dc = make_collector(maxfreq=2000, binsize=2.0)
    sample = make_sample(dc, tone(dc, 200.0, 1.0), overflow=True, degraded=True)

    path = tmp_path / 'w.h5'
    with h5py.File(path, 'w') as f:
        _write_channel_group(f, 0, sample)
    with h5py.File(path, 'r') as f:
        attrs = f['0'].attrs
        assert bool(attrs['overflow']) is True, 'monitor writer lost the overflow flag'
        assert bool(attrs['degraded']) is True, 'monitor writer lost the degraded flag'


def test_overflow_mask_latched_across_block_accumulation():
    """An overflow in a callback that does not complete a block is kept (latched)."""
    import ctypes
    from rev80.picoscope import PicoScopeStream

    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = 200
    cfg.binsize = 2.0
    cfg.enabled_channels = [0]

    received = []
    stream = PicoScopeStream(cfg, lambda samp: received.append(samp))
    stream._maxADC = ctypes.c_int16(32767)
    stream._stream_start = 0.0

    raw_bs = cfg.blocksize * stream._effective_osr
    chunk = max(1, raw_bs // 4)

    # Fill the driver buffer with a constant 1000 counts.
    for ch in stream._driver_buffers:
        stream._driver_buffers[ch][:] = 1000

    # First callback carries the overflow bit but does not complete a block.
    stream._streaming_callback(None, chunk, 0, 1, 0, 0, 0, None)
    assert not received, 'block completed too early; adjust chunk size'
    # Subsequent callbacks are clean but do complete the block.
    while not received:
        stream._streaming_callback(None, chunk, 0, 0, 0, 0, 0, None)

    assert received[0]['overflow_mask'] & 1, (
        'overflow raised mid-accumulation was lost — the mask must be latched '
        'with |= across the accumulation window'
    )


def test_overflow_warns_once_per_channel_per_stream(caplog):
    """Sustained clipping logs one warning per channel, not one per callback.

    The warning is armed again when the channel stops clipping, so a new
    overflow event logs again. A warning in each callback would fill the
    rotating log during the event that the operator must diagnose.
    """
    import ctypes
    import logging
    from rev80.picoscope import PicoScopeStream

    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = 200
    cfg.binsize = 2.0
    cfg.enabled_channels = [0, 1]

    stream = PicoScopeStream(cfg, lambda samp: None)
    stream._maxADC = ctypes.c_int16(32767)
    stream._stream_start = 0.0
    for ch in stream._driver_buffers:
        stream._driver_buffers[ch][:] = 1000

    def warnings_for(ch: int) -> int:
        needle = f'ADC overflow on Channel {chr(65 + ch)}'
        return sum(1 for r in caplog.records if needle in r.getMessage())

    with caplog.at_level(logging.WARNING):
        # Sustained clipping on channel 0 across many callbacks.
        for _ in range(20):
            stream._streaming_callback(None, 8, 0, 0b01, 0, 0, 0, None)
        assert warnings_for(0) == 1, (
            f'sustained clipping logged {warnings_for(0)} warnings; expected 1 '
            f'per channel per stream'
        )
        assert warnings_for(1) == 0

        # Channel 0 stops clipping: the inhibit must clear.
        for _ in range(5):
            stream._streaming_callback(None, 8, 0, 0b00, 0, 0, 0, None)
        assert warnings_for(0) == 1

        # A NEW overflow event on the same channel must warn again.
        for _ in range(5):
            stream._streaming_callback(None, 8, 0, 0b01, 0, 0, 0, None)
        assert warnings_for(0) == 2, (
            'a channel that stopped clipping and then clipped again must warn '
            'a second time; the inhibit never cleared'
        )

        # And a different channel warns independently.
        for _ in range(5):
            stream._streaming_callback(None, 8, 0, 0b10, 0, 0, 0, None)
        assert warnings_for(1) == 1


# ===========================================================================
# The Acquisition dialog preview uses the AcquisitionSettings formulas
# ===========================================================================

@pytest.mark.parametrize('maxfreq', [200, 500, 1000, 2000, 5000, 10000])
@pytest.mark.parametrize('binsize', [0.5, 2.0, 10.0])
def test_acquisition_dialog_preview_matches_settings(maxfreq, binsize):
    """derive_acquisition_preview gives the same values as AcquisitionSettings."""
    pytest.importorskip("dearpygui")
    from rev80.gui import derive_acquisition_preview

    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = maxfreq
    cfg.binsize = binsize
    preview = derive_acquisition_preview(maxfreq, binsize)

    assert preview['samplerate'] == cfg.samplerate, (
        f'dialog previews {preview["samplerate"]} S/s, instrument runs at '
        f'{cfg.samplerate} S/s'
    )
    assert preview['blocksize'] == cfg.blocksize
    assert preview['n_fft_bins'] == cfg.n_fft_bins
    assert preview['acq_time'] == pytest.approx(cfg.acquisition_period)
    assert preview['mem_bytes'] == cfg.memory_bytes


# ===========================================================================
# The PSD cache key includes the bin size and the sample rate
# ===========================================================================

def test_psd_cache_invalidates_on_binsize_change():
    """A bin size change from 0.5 Hz to 8 Hz recomputes the spectrum.

    The test makes the bins coarser, because a stored block cannot give bins
    finer than its length allows.
    """
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', maxfreq=2000, binsize=0.5)
    sample = make_sample(dc, tone(dc, 200.0, 1.0, n=dc.config.blocksize))

    first = view_of(dc, 0, sample)
    n_first = len(first.freq)
    df_first = float(first.freq[1] - first.freq[0])
    assert df_first == pytest.approx(0.5)

    dc.config.binsize = 8.0
    second = view_of(dc, 0, sample)
    df_second = float(second.freq[1] - second.freq[0])

    assert df_second > df_first, (
        f'binsize 0.5 → 8.0 left the resolution at {df_second} Hz/bin '
        f'(was {df_first}); the PSD cache key ignores binsize'
    )
    assert len(second.freq) != n_first


def test_resolution_never_claimed_finer_than_the_record_supports():
    """A stored block is not re-binned finer than its own length allows."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', maxfreq=2000, binsize=2.0)
    sample = make_sample(dc, tone(dc, 200.0, 1.0, n=dc.config.blocksize))
    captured_df = dc.config.samplerate / sample.blocksize

    dc.config.binsize = 0.25          # ask for 8x finer than the record allows
    result = view_of(dc, 0, sample)
    df = float(result.freq[1] - result.freq[0])

    assert df == pytest.approx(captured_df), (
        f're-binning a {sample.blocksize}-sample record reported {df} Hz/bin; '
        f'the record only supports {captured_df} Hz/bin'
    )


def test_psd_cache_invalidates_on_samplerate_change():
    """A sample with a different sample rate does not use a cached PSD."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', maxfreq=2000, binsize=2.0)
    sample = make_sample(dc, tone(dc, 200.0, 1.0, n=dc.config.blocksize))
    first = view_of(dc, 0, sample)

    df_first = float(first.freq[1] - first.freq[0])

    # Same VibeSample object, re-tagged with a different capture rate. The bin
    # width scales with fs for a fixed segment length, so it is the observable
    # here — freq[-1] is not, since both spectra are now capped at maxfreq.
    sample.samplerate = dc.config.samplerate * 2
    second = view_of(dc, 0, sample)
    df_second = float(second.freq[1] - second.freq[0])

    assert df_second == pytest.approx(df_first * 2), (
        f'sample rate doubled but bin width went {df_first} -> {df_second}; '
        f'the PSD cache key omits samplerate'
    )


# ===========================================================================
# The stated line count and bin width match the computed spectrum
# (CONTRIBUTING.md, "E11. Display rate, block size and line count")
# ===========================================================================

@pytest.mark.parametrize('maxfreq', [200, 500, 1000, 2000])
@pytest.mark.parametrize('binsize', [0.5, 2.0, 5.0, 20.0, 100.0])
def test_line_count_matches_computed_spectrum(maxfreq, binsize):
    """config.n_fft_bins equals the number of lines that Welch returns."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s2',
                        maxfreq=maxfreq, binsize=binsize)
    result = view_of(dc, 0, make_sample(dc, tone(dc, maxfreq / 4, 1.0)))
    assert result is not None
    assert len(result.freq) == dc.config.n_fft_bins, (
        f'F_max={maxfreq} df={binsize}: UI states {dc.config.n_fft_bins} lines, '
        f'spectrum has {len(result.freq)}'
    )


@pytest.mark.parametrize('maxfreq', [200, 500, 1000, 2000])
@pytest.mark.parametrize('binsize', [0.5, 2.0, 5.0, 20.0, 100.0])
def test_actual_bin_width_is_at_least_as_fine_as_requested(maxfreq, binsize):
    """The delivered bin width is not coarser than requested; binsize_actual states it."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s2',
                        maxfreq=maxfreq, binsize=binsize)
    result = view_of(dc, 0, make_sample(dc, tone(dc, maxfreq / 4, 1.0)))
    assert result is not None
    df_actual = float(result.freq[1] - result.freq[0])
    assert df_actual <= binsize * 1.0001, (
        f'F_max={maxfreq} requested {binsize} Hz/bin, got {df_actual:.4f} Hz/bin '
        f'({(df_actual - binsize) / binsize:+.2%})'
    )
    assert df_actual == pytest.approx(dc.config.binsize_actual, rel=1e-9), (
        'config.binsize_actual must report the resolution actually delivered'
    )


# ===========================================================================
# The spectrum and the peaks stop at F_max
# ===========================================================================

@pytest.mark.parametrize('maxfreq', [200, 1000, 2000])
def test_spectrum_truncated_at_maxfreq(maxfreq):
    """The guard band between F_max and fs/2 is not displayed.

    In the guard band the anti-alias filter is not at full attenuation.
    """
    dc = make_collector(eu='mm/s2', target_unit='mm/s2',
                        maxfreq=maxfreq, binsize=2.0)
    result = view_of(dc, 0, make_sample(dc, tone(dc, maxfreq / 4, 1.0)))
    assert result is not None

    assert float(result.freq[-1]) <= maxfreq * 1.0001, (
        f'spectrum extends to {result.freq[-1]:.1f} Hz, past F_max={maxfreq} Hz '
        f'into the guard band (fs/2 = {dc.config.samplerate / 2:.0f} Hz)'
    )
    assert len(result.spectrum) == len(result.freq)


def test_peaks_exclude_the_guard_band():
    """No peak is reported in the guard band, also for a 5x stronger tone there."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', maxfreq=2000, binsize=2.0)
    fs = dc.config.samplerate
    # Real tone in-band plus a strong tone inside the guard band (F_max..fs/2).
    guard_freq = (2000 + fs / 2) / 2
    data = tone(dc, 500.0, 1.0) + tone(dc, guard_freq, 5.0)
    result = view_of(dc, 0, make_sample(dc, data))
    assert result is not None

    if len(result.peaks):
        peak_freqs = result.freq[result.peaks]
        assert float(np.max(peak_freqs)) <= 2000 * 1.0001, (
            f'peak reported at {np.max(peak_freqs):.1f} Hz, inside the guard band'
        )


# ===========================================================================
# Views in other units of one snapshot (result_view)
# ===========================================================================

G0 = 9.80665          # m/s^2 per g
IN = 0.0254           # m per in


def _accel_snapshot(freq, amp_g=2.0):
    """One frame of an off-bin acceleration tone, 100 mV/g, in the cache."""
    dc = make_collector(eu='g', target_unit='g', amp_mode='0-P', maxfreq=1000,
                        binsize=2.0, sensitivity=100.0)
    dc.data['frame_cache'].append({0: make_sample(dc, tone(dc, freq, amp_g * 100.0))})
    return dc, dc.snapshot()


@pytest.mark.parametrize('frac', OFFBIN_FRACTIONS)
def test_velocity_view_equals_the_acceleration_view_over_omega(frac):
    """v = a / (2 pi f), bin by bin, on one snapshot; overall to the analytic RMS."""
    freq = (100 + frac) * 2.0
    dc, snap = _accel_snapshot(freq)
    acc = dc.result_view(snap, 0, 'g', '0-P')
    vel = dc.result_view(snap, 0, 'in/s', '0-P')
    np.testing.assert_array_equal(acc.freq, vel.freq)
    f = acc.freq[2:]                     # integration zeroes bins 0 and 1
    expected = acc.spectrum[2:] * G0 / (2 * np.pi * f) / IN
    np.testing.assert_allclose(vel.spectrum[2:], expected, rtol=1e-9)
    assert vel.unit == 'in/s' and acc.unit == 'g'
    true_vel_rms = 2.0 * G0 / (2 * np.pi * freq) / IN / np.sqrt(2)
    assert abs(rel_err(vel.overall * 1 / np.sqrt(2), true_vel_rms)) < 0.01


@pytest.mark.parametrize('unit', ['g', 'in/s', 'mil'])
def test_amplitude_modes_agree_through_amplitude_scale(unit):
    from rev80.util import amplitude_scale
    dc, snap = _accel_snapshot((150 + 0.37) * 2.0)
    views = {m: dc.result_view(snap, 0, unit, m) for m in ('RMS', '0-P', 'P-P')}
    for m, v in views.items():
        ratio = amplitude_scale(m) / amplitude_scale('0-P')
        np.testing.assert_allclose(v.spectrum, views['0-P'].spectrum * ratio, rtol=1e-12)
        assert v.overall == pytest.approx(views['0-P'].overall * ratio, rel=1e-12)


# ===========================================================================
# The band mask does not depend on the clock error of the achieved rate
# (CONTRIBUTING.md, "E10. Band RMS")
# ===========================================================================

#: A 4824A achieves 25591.8 Hz, -320 ppm (CONTRIBUTING.md, "E4. Sample-clock grid").
ACHIEVED_RAW_HZ = 25591.8


def _edge_tone_overall_db(raw_hz: float, tone_hz: float) -> float:
    """Record-view overall of a 1 Vpp tone, dB against its true RMS, band 10-1000 Hz."""
    dc = make_collector(eu='mV', target_unit='mV', maxfreq=1000, binsize=1.0,
                        highpass_enabled=True, highpass_fc=10.0)
    t = np.arange(dc.config.raw_blocksize) / raw_hz
    sample = vc.VibeSample(
        status='OKAY', _timestamp=datetime.now(), samplerate=raw_hz, unit='mV',
        overflow=False, degraded=False,
        data=500.0 * np.sin(2 * np.pi * tone_hz * t + DEFAULT_PHASE), rel_time=0.0)
    overall = view_of(dc, 0, sample).overall
    return 20.0 * np.log10(overall / (500.0 / np.sqrt(2.0)))


def test_lower_band_edge_tone_reads_the_same_at_the_achieved_rate():
    """A tone on the lower band edge reads the same at 25591.8 Hz as at 25600 Hz.

    At the achieved rate the 10 Hz bin is at 9.9968 Hz. A plain freq >= 10
    mask dropped it: -8.6 dB (4824A, AWG loopback: -8.73 dB). What is left
    is the high-pass at the edge (-0.45 dB); the guard bin keeps the Hann
    lobe below the edge.
    """
    nominal = _edge_tone_overall_db(25600.0, 10.0)
    achieved = _edge_tone_overall_db(ACHIEVED_RAW_HZ, 10.0)
    assert achieved == pytest.approx(nominal, abs=0.05)
    assert achieved == pytest.approx(-0.45, abs=0.05)


@pytest.mark.parametrize('fmin, fmax, n, fs', [
    (10.0, 1000.0, 2560, 2560.0),
    (2.0, 2000.0, 5120, 5120.0),
    (10.0, 1000.0, 10240, 2560.0),     # 0.25 Hz bins
])
def test_band_mask_is_the_band_plus_one_guard_bin_at_each_edge(fmin, fmax, n, fs):
    """At the nominal rate the mask is [fmin - df, fmax + df], and never the DC bin."""
    from rev80 import _dsp
    freq = np.fft.rfftfreq(n, d=1.0 / fs)
    df = freq[1]
    expected = (freq >= fmin - df) & (freq <= fmax + df) & (freq > 0)
    np.testing.assert_array_equal(_dsp.band_mask(freq, fmin, fmax), expected)


def test_band_mask_from_zero_keeps_the_dc_bin():
    from rev80 import _dsp
    freq = np.fft.rfftfreq(2560, d=1.0 / 2560.0)
    assert _dsp.band_mask(freq, 0.0, 1000.0)[0]


def _mask_loss_db(raw_hz: float, tone_hz: float) -> float:
    """Overall of a tone through the record view, dB against its true RMS.

    Band 10-1000 Hz comes from the high-pass edge, so the high-pass is on;
    its response at the tone is divided out. What is left is the band mask
    and the display-rate anti-alias filter.
    """
    import scipy.signal
    dc = make_collector(eu='mV', target_unit='mV', maxfreq=1000, binsize=1.0,
                        highpass_enabled=True, highpass_fc=10.0)
    t = np.arange(dc.config.raw_blocksize) / raw_hz
    sample = vc.VibeSample(
        status='OKAY', _timestamp=datetime.now(), samplerate=raw_hz, unit='mV',
        overflow=False, degraded=False,
        data=500.0 * np.sin(2 * np.pi * tone_hz * t + DEFAULT_PHASE), rel_time=0.0)
    overall = view_of(dc, 0, sample).overall
    fs = dc.config.samplerate
    _, h = scipy.signal.sosfreqz(dc._highpass_sos(fs), worN=[tone_hz], fs=fs)
    return 20.0 * np.log10(overall / (500.0 / np.sqrt(2.0)) / abs(h[0]))


@pytest.mark.parametrize('raw_hz', [25600.0, ACHIEVED_RAW_HZ])
@pytest.mark.parametrize('tone_hz', [10.0, 10.3, 999.7, 1000.0])
def test_a_tone_on_a_band_edge_loses_nothing_at_the_mask(raw_hz, tone_hz):
    """The guard bin keeps the Hann lobe of an edge tone: mask loss within 0.05 dB.

    Without the guard a 1000 Hz tone read -2.05 dB on a 4824A, and a 10 Hz
    tone -0.79 dB of mask loss at the nominal rate, -7.7 dB at the achieved
    rate before the half-bin rule. At the top edge the display-rate
    anti-alias filter adds about -0.1 dB (-0.07 dB at 990 Hz), so the
    tolerance there is 0.15 dB.
    """
    tol = 0.05 if tone_hz < 100.0 else 0.15
    assert _mask_loss_db(raw_hz, tone_hz) == pytest.approx(0.0, abs=tol)


@pytest.mark.parametrize('raw_hz', [25600.0, ACHIEVED_RAW_HZ])
@pytest.mark.parametrize('tone_hz', [6.5, 7.0, 1003.0, 1003.5])
def test_a_tone_well_outside_the_band_is_still_rejected(raw_hz, tone_hz):
    """3 or more bins outside an edge, a tone is below -30 dB at the mask.

    The bound is the Hann sidelobe (-31.5 dB worst), which leaks in at any
    position off a bin centre, with or without the guard bin. On a bin
    centre 3 bins out it is about -44 dB.
    """
    assert _mask_loss_db(raw_hz, tone_hz) < -30.0


# ---------------------------------------------------------------------------
# Anti-alias continuity across blocks
# ---------------------------------------------------------------------------
# A per-block anti-alias filter reads zeros outside the block: about 29
# samples at each block edge were wrong, 3.5 V on a -10 V DC input.
# CONTRIBUTING.md, "E24. Anti-alias continuity across blocks".

def _aa_reference(x: np.ndarray, factor: int) -> np.ndarray:
    """One continuous anti-alias run over the whole signal."""
    import scipy.signal
    from rev80.picoscope import _antialias_taps
    return scipy.signal.resample_poly(x, 1, factor, axis=0,
                                      window=_antialias_taps(factor))


def _aa_test_signals(n: int, fs: float) -> np.ndarray:
    """(n, 3): an off-bin tone with phase, -10 V DC, a bearing-like signal."""
    rng = np.random.default_rng(7)
    t = np.arange(n) / fs
    tone = 1000.0 * np.sin(2 * np.pi * 303.7 * t + 0.7)
    dc = np.full(n, -10000.0)
    impacts = np.zeros(n)
    impacts[(np.arange(0.0, t[-1], 1 / 107.3) * fs).astype(int)] = 1.0
    ring_t = np.arange(400) / fs
    ring = np.exp(-ring_t * 1500.0) * np.sin(2 * np.pi * 3500.0 * ring_t)
    bearing = (400.0 * np.sin(2 * np.pi * 29.5 * t + 0.3)
               + 60.0 * rng.standard_normal(n)
               + 1500.0 * np.convolve(impacts, ring)[:n])
    return np.stack([tone, dc, bearing], axis=1)


@pytest.mark.parametrize('factor', [2, 3, 8])
def test_stream_decimator_equals_one_continuous_run(factor):
    """Stitched blocks equal one continuous filter run, delayed by `delay`."""
    from rev80.picoscope import StreamDecimator, _antialias_taps
    bs, n_blocks = 800, 6
    x = _aa_test_signals(bs * factor * n_blocks, 25600.0 * factor)
    dec = StreamDecimator(factor)
    out = np.concatenate([dec.process(x[k * bs * factor:(k + 1) * bs * factor])
                          for k in range(n_blocks)])
    ref = _aa_reference(x, factor)
    # Compare where the reference has its whole support inside the signal.
    edge = -(-((_antialias_taps(factor).size - 1) // 2) // factor)
    k = np.arange(edge, ref.shape[0] - edge - dec.delay)
    np.testing.assert_allclose(out[k + dec.delay], ref[k], rtol=0, atol=1e-9)


def _stream_with_identity_adc(monkeypatch, n_channels: int = 1):
    import ctypes
    import rev80.picoscope as pm
    monkeypatch.setattr(pm, '_adc_to_mv',
                        lambda buf, rng, max_adc: np.asarray(buf, dtype=np.float64))
    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = 1000
    cfg.binsize = 8.0
    cfg.enabled_channels = list(range(n_channels))
    received = []
    stream = pm.PicoScopeStream(cfg, received.append)
    stream._maxADC = ctypes.c_int16(32767)
    return stream, received


def _feed(stream, x: np.ndarray) -> None:
    """Send (n, channels) samples through _streaming_callback in driver-sized chunks."""
    import rev80.picoscope as pm
    chunk = pm._DRIVER_BUFFER_SAMPLES // 2
    for i in range(0, x.shape[0], chunk):
        part = np.round(x[i:i + chunk]).astype(np.int16)
        for col, ch in enumerate(stream._enabled_channels):
            stream._driver_buffers[ch][:part.shape[0]] = part[:, col]
        stream._streaming_callback(0, part.shape[0], 0, 0, 0, 0, 0, None)


def test_stream_dc_input_is_exact_at_every_block_edge(monkeypatch):
    """-10 V DC through the real stream callback: every output sample is -10 V.

    The per-block filter gave -6.5 V at sample 0 of each block (OSR 3).
    """
    stream, received = _stream_with_identity_adc(monkeypatch)
    raw_bs = stream.config.raw_blocksize * stream._effective_osr
    _feed(stream, np.full((raw_bs * 4, 1), -10000.0))
    assert len(received) == 4
    out = np.concatenate([s['data'][:, 0] for s in received])
    np.testing.assert_allclose(out, -10000.0, rtol=0, atol=1e-6)


def test_stream_output_is_continuous_across_blocks(monkeypatch):
    """Tone and bearing signal on two channels: the stream equals one continuous run."""
    stream, received = _stream_with_identity_adc(monkeypatch, n_channels=2)
    osr = stream._effective_osr
    raw_bs = stream.config.raw_blocksize * osr
    x = _aa_test_signals(raw_bs * 4, 25600.0 * osr)[:, [0, 2]]
    _feed(stream, x)
    out = np.concatenate([s['data'] for s in received])
    ref = _aa_reference(np.round(x), osr)
    delay = stream._decimator.delay
    k = np.arange(64, ref.shape[0] - 64 - delay)
    np.testing.assert_allclose(out[k + delay], ref[k], rtol=0, atol=1e-9)


def test_stream_decimator_reset_starts_a_new_signal():
    """After reset() the history is the new block's first sample, not the old signal."""
    from rev80.picoscope import StreamDecimator
    dec = StreamDecimator(3)
    dec.process(np.zeros((2400, 1)))
    dec.reset()
    out = dec.process(np.full((2400, 1), -10000.0))
    np.testing.assert_allclose(out, -10000.0, rtol=0, atol=1e-6)


def test_block_edge_samples_have_the_interior_rms():
    """Noise through the stream decimator: sample 0 of each block has the interior RMS.

    The per-block filter gave 0.79 of the interior RMS at sample 0 on noise,
    and the stored hardware frames show 0.70 (low-frequency signals).
    """
    from rev80.picoscope import StreamDecimator
    rng = np.random.default_rng(1)
    factor, bs, n_blocks = 3, 512, 600
    dec = StreamDecimator(factor)
    sq = np.zeros(bs)
    for _ in range(n_blocks):
        sq += dec.process(rng.standard_normal((bs * factor, 1)))[:, 0] ** 2
    rms = np.sqrt(sq / n_blocks)
    interior = np.median(rms[64:-64])
    assert rms[0] / interior == pytest.approx(1.0, abs=0.1)
    assert rms[-1] / interior == pytest.approx(1.0, abs=0.1)
