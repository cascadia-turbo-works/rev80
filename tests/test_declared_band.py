"""The overall is measured over a declared band (band_fmin to band_fmax).

Content outside the band does not reach the overall, and the overall does not
change with F_max at a fixed band, so trends stay comparable. The tones are
off-bin; the helpers come from test_measurement_validity.py.
"""

import numpy as np
import pytest

import rev80 as vc

from test_measurement_validity import (
    OFFBIN_FRACTIONS,
    make_collector,
    make_sample,
    rel_err,
    tone,
    true_rms,
)
from pipeline_helpers import view_of


def offbin(dc, nominal: float, frac: float) -> float:
    """Nudge a nominal frequency off the bin grid by `frac` of a bin."""
    return nominal + frac * dc.config.binsize_actual


def feed(dc, block: np.ndarray) -> None:
    """Push one block through the ingestion path, as the hardware stream does."""
    from datetime import datetime
    dc.receive_data({
        'status': 'OKAY', 'overflow_mask': 0, 'rel_time': 0.0,
        'timestamp': datetime.now(), 'unit': ['mV'], 'channels': [0],
        'data': block[:, np.newaxis], 'samplerate': dc.config.samplerate,
        'degraded': False,
    })


# ===========================================================================
# The band is declared, defaulted and persisted
# ===========================================================================

def test_band_defaults_to_highpass_fc_and_maxfreq():
    """Unset band edges resolve to the high-pass band edge and F_max.

    Not fs/2: the guard band between F_max and fs/2 is where the anti-alias
    filter has not reached full attenuation, so content there is not a
    measurement and must not reach the overall.
    """
    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = 1000.0
    cfg.highpass_enabled = True
    cfg.highpass_fc = 10.0
    assert cfg.band_fmin is None and cfg.band_fmax is None
    assert cfg.band_fmin_resolved == pytest.approx(10.0)
    assert cfg.band_fmax_resolved == pytest.approx(1000.0)


def test_band_default_upper_edge_is_maxfreq_not_nyquist():
    """The default upper band edge is F_max, not fs/2 = 1.28 x F_max."""
    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = 1000.0
    # A guard band exists above F_max: fs/2 is 1.28 x F_max.
    assert cfg.samplerate / 2 == pytest.approx(1.28 * cfg.maxfreq)
    assert cfg.band_fmax_resolved == pytest.approx(cfg.maxfreq)


def test_band_with_highpass_disabled_starts_at_zero():
    """With no high-pass there is no lower edge to inherit."""
    cfg = vc.AcquisitionSettings()
    cfg.highpass_enabled = False
    cfg.highpass_fc = 10.0
    assert cfg.band_fmin_resolved == pytest.approx(0.0)


def test_explicit_band_overrides_the_defaults():
    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = 5000.0
    cfg.band_fmin = 10.0
    cfg.band_fmax = 1000.0
    assert cfg.band_fmin_resolved == pytest.approx(10.0)
    assert cfg.band_fmax_resolved == pytest.approx(1000.0)


def test_band_upper_edge_is_clamped_to_maxfreq():
    """A stored band wider than the current F_max cannot reintroduce guard band."""
    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = 1000.0
    cfg.band_fmax = 20000.0
    assert cfg.band_fmax_resolved == pytest.approx(1000.0)


def test_iso_20816_band_is_available_as_a_preset():
    assert (10.0, 1000.0) in [tuple(b) for b in vc.ISO_BAND_PRESETS.values()]


def test_band_round_trips_through_config_dict():
    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = 5000.0
    cfg.band_fmin = 10.0
    cfg.band_fmax = 1000.0
    back = vc.AcquisitionSettings.from_dict(cfg.to_dict())
    assert back.band_fmin == pytest.approx(10.0)
    assert back.band_fmax == pytest.approx(1000.0)


def test_unset_band_round_trips_as_unset():
    """None must survive; coercing it to a number would freeze today's F_max in."""
    cfg = vc.AcquisitionSettings()
    back = vc.AcquisitionSettings.from_dict(cfg.to_dict())
    assert back.band_fmin is None
    assert back.band_fmax is None


def test_copy_carries_the_band():
    """AcquisitionSettings.copy() carries the band and highpass_fc."""
    cfg = vc.AcquisitionSettings()
    cfg.maxfreq = 5000.0
    cfg.band_fmin = 10.0
    cfg.band_fmax = 1000.0
    cfg.highpass_fc = 4.0
    c = vc.AcquisitionSettings.copy(cfg)
    assert c.band_fmin == pytest.approx(10.0)
    assert c.band_fmax == pytest.approx(1000.0)
    assert c.highpass_fc == pytest.approx(4.0)


# ===========================================================================
# The band is carried on the result
# ===========================================================================

def test_channel_result_reports_the_band_it_was_measured_over():
    """Without this, a stored overall cannot be compared with any other."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s', maxfreq=1000, binsize=2.0)
    dc.config.band_fmin = 10.0
    dc.config.band_fmax = 500.0
    r = view_of(dc, 0, make_sample(dc, tone(dc, 100.0)))
    assert r.band_fmin == pytest.approx(10.0)
    assert r.band_fmax == pytest.approx(500.0)


# ===========================================================================
# Out-of-band content is excluded from the overall
# ===========================================================================

@pytest.mark.parametrize('frac', OFFBIN_FRACTIONS)
def test_out_of_band_tone_does_not_reach_the_overall(frac):
    """A tone above F_max, inside the guard band, does not reach the overall.

    1100 Hz is above F_max = 1000 Hz and below fs/2 = 1280 Hz. It passes the
    decimation filter at -0.7 dB, so only the band mask can remove it. A tone
    above fs/2 would be removed by the decimation filter, and prove nothing.
    """
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', amp_mode='RMS',
                        maxfreq=1000, binsize=2.0)
    f_in  = offbin(dc, 300.0, frac)
    f_out = offbin(dc, 1100.0, frac)          # above F_max, below fs/2
    assert f_out < dc.config.samplerate / 2

    data = tone(dc, f_in, amp=1.0) + tone(dc, f_out, amp=2.0)
    r = view_of(dc, 0, make_sample(dc, data))

    assert abs(rel_err(r.overall, true_rms(1.0, f_in, 0))) < 0.02


@pytest.mark.parametrize('frac', OFFBIN_FRACTIONS)
def test_out_of_band_tone_excluded_from_integrated_overall(frac):
    """The same, through the acceleration-to-velocity integration path."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s', amp_mode='RMS',
                        maxfreq=1000, binsize=2.0)
    f_in  = offbin(dc, 300.0, frac)
    f_out = offbin(dc, 1100.0, frac)      # above F_max, below fs/2 -- see above
    data = tone(dc, f_in, amp=1.0) + tone(dc, f_out, amp=2.0)
    r = view_of(dc, 0, make_sample(dc, data))
    assert abs(rel_err(r.overall, true_rms(1.0, f_in, 1))) < 0.03


@pytest.mark.parametrize('frac', OFFBIN_FRACTIONS)
def test_below_band_tone_does_not_reach_the_overall(frac):
    """The lower band edge excludes content too (sub-synchronous content, drift)."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', amp_mode='RMS',
                        maxfreq=1000, binsize=2.0)
    dc.config.band_fmin = 100.0
    f_in  = offbin(dc, 300.0, frac)
    f_low = offbin(dc, 30.0, frac)
    data = tone(dc, f_in, amp=1.0) + tone(dc, f_low, amp=3.0)
    r = view_of(dc, 0, make_sample(dc, data))
    assert abs(rel_err(r.overall, true_rms(1.0, f_in, 0))) < 0.02


# ===========================================================================
# The band, not the preset, decides the number -- what makes trending valid
# ===========================================================================

@pytest.mark.parametrize('maxfreq', [1000.0, 2000.0, 5000.0])
def test_overall_is_invariant_to_maxfreq_at_a_fixed_band(maxfreq):
    """At a fixed declared band, the overall does not change with F_max.

    This keeps a trend comparable when the operator changes F_max.
    """
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', amp_mode='RMS',
                        maxfreq=maxfreq, binsize=2.0)
    dc.config.band_fmin = 10.0
    dc.config.band_fmax = 800.0
    data = tone(dc, 317.3, amp=1.0) + tone(dc, 123.7, amp=0.5)
    r = view_of(dc, 0, make_sample(dc, data))
    expected = np.sqrt(true_rms(1.0, 317.3, 0) ** 2 + true_rms(0.5, 123.7, 0) ** 2)
    assert abs(rel_err(r.overall, expected)) < 0.02


@pytest.mark.parametrize('frac', OFFBIN_FRACTIONS)
def test_in_band_passthrough_overall_still_exact(frac):
    """Order 0 through the band mask is exact within 0.5 % for an in-band tone.

    Over a band that holds all of the signal, the masked rFFT (Parseval) must
    agree with the time-domain RMS.
    """
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', amp_mode='RMS',
                        maxfreq=1000, binsize=2.0)
    f = offbin(dc, 300.0, frac)
    r = view_of(dc, 0, make_sample(dc, tone(dc, f, amp=1.0)))
    assert abs(rel_err(r.overall, true_rms(1.0, f, 0))) < 0.005


def test_all_integration_orders_share_one_band():
    """All integration orders exclude the same out-of-band content.

    Each order's overall matches the value for the in-band tone alone.
    """
    for target, n_int in (('mm/s2', 0), ('mm/s', 1), ('mm', 2)):
        dc = make_collector(eu='mm/s2', target_unit=target, amp_mode='RMS',
                            maxfreq=1000, binsize=2.0)
        f_in, f_out = 317.3, 1517.3
        data = tone(dc, f_in, amp=1.0) + tone(dc, f_out, amp=2.0)
        r = view_of(dc, 0, make_sample(dc, data))
        err = abs(rel_err(r.overall, true_rms(1.0, f_in, n_int)))
        assert err < 0.03, f'{target}: {err:+.2%}'


def test_waveform_and_overall_describe_the_same_band():
    """The displayed trace must not contain content the overall excluded."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', amp_mode='0-P',
                        maxfreq=1000, binsize=2.0)
    f_in, f_out = 317.3, 1517.3
    data = tone(dc, f_in, amp=1.0) + tone(dc, f_out, amp=2.0)
    r = view_of(dc, 0, make_sample(dc, data))
    # The out-of-band tone is twice the in-band one; if it survived into the
    # trace the peak would be ~3.0 rather than ~1.0.
    assert np.abs(r.time_data).max() < 1.35


# ===========================================================================
# A band change invalidates the PSD cache
# ===========================================================================

def test_changing_the_band_invalidates_the_cached_overall():
    """A narrower band recomputes the overall; the cache key includes the band."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s2', amp_mode='RMS',
                        maxfreq=1000, binsize=2.0)
    data = tone(dc, 317.3, amp=1.0) + tone(dc, 717.3, amp=1.0)
    sample = make_sample(dc, data)

    dc.config.band_fmax = 1000.0
    wide = view_of(dc, 0, sample).overall
    dc.config.band_fmax = 500.0
    narrow = view_of(dc, 0, sample).overall

    assert narrow < 0.8 * wide, (
        f'narrowing the band left the overall unchanged ({wide:.6g} -> '
        f'{narrow:.6g}) -- the cache key is missing the band'
    )


# ===========================================================================
# High-pass: highpass_fc is the band edge, not the -3 dB knee
# (CONTRIBUTING.md, "E8.3. Knee below the band edge")
# ===========================================================================

def test_highpass_knee_sits_below_the_declared_edge():
    """The knee is 0.7572 x the band edge (7.572 Hz for a 10 Hz edge).

    A 4th-order Butterworth with its knee at 10 Hz is -3 dB at 10 Hz, inside
    the band that ISO 2954 requires flat.
    """
    dc = make_collector(highpass_enabled=True, highpass_fc=10.0,
                        maxfreq=1000, binsize=2.0)
    knee = dc.highpass_knee_hz(dc.config.samplerate)
    assert knee < 10.0
    assert knee == pytest.approx(10.0 * 0.7572, rel=1e-3)


@pytest.mark.parametrize('fc', [2.0, 5.0, 10.0, 20.0])
def test_highpass_response_at_the_declared_edge_is_within_tolerance(fc):
    """The response at the band edge is 0.95 (-0.45 dB), not -3 dB.

    ISO 2954 allows -10 % over the whole chain; the high-pass takes half.
    """
    import scipy.signal

    dc = make_collector(highpass_enabled=True, highpass_fc=fc,
                        maxfreq=1000, binsize=2.0)
    fs = dc.config.samplerate
    sos = dc._highpass_sos(fs)
    w, h = scipy.signal.sosfreqz(sos, worN=[fc], fs=fs)
    mag = float(np.abs(h[0]))
    assert 0.9 <= mag <= 1.0, f'{fc} Hz edge magnitude {mag:.4f}'
    assert mag == pytest.approx(0.95, abs=0.005)


def test_highpass_still_rejects_well_below_the_edge():
    """The high-pass still attenuates 1 Hz to less than 1 % (edge 10 Hz)."""
    import scipy.signal

    dc = make_collector(highpass_enabled=True, highpass_fc=10.0,
                        maxfreq=1000, binsize=2.0)
    fs = dc.config.samplerate
    sos = dc._highpass_sos(fs)
    _, h = scipy.signal.sosfreqz(sos, worN=[1.0], fs=fs)
    assert float(np.abs(h[0])) < 0.01


# ===========================================================================
# Anti-alias stopband against an absolute dB limit
# (CONTRIBUTING.md, "E2. Anti-alias kernel")
# ===========================================================================

def test_antialias_stopband_meets_80_db():
    """The worst stopband rejection of antialias_decimate is -80 dB or better.

    The test sweeps 40 tones across the stopband and measures the residual
    after decimation. scipy's default Hamming kernel measured -55.5 dB worst case.
    """
    from rev80.picoscope import antialias_decimate

    fs_raw, factor = 32768.0, 4
    fs_out = fs_raw / factor
    n = 1 << 15
    t = np.arange(n) / fs_raw

    worst_db = 0.0
    worst_f = None
    # Stopband: above the decimated Nyquist, up to the raw Nyquist.
    for f in np.linspace(0.62 * fs_out, 0.5 * fs_raw, 40):
        x = np.sin(2 * np.pi * f * t + 0.7).reshape(-1, 1)
        y = antialias_decimate(x, factor)[:, 0]
        # Ignore filter start-up at both ends.
        edge = len(y) // 8
        resid = np.sqrt(np.mean(y[edge:-edge] ** 2)) / (1 / np.sqrt(2))
        db = 20 * np.log10(max(resid, 1e-12))
        if db > worst_db or worst_f is None:
            worst_db, worst_f = db, f

    assert worst_db <= -80.0, (
        f'worst stopband rejection {worst_db:.1f} dB at {worst_f:.1f} Hz'
    )


def test_antialias_passband_is_not_attenuated():
    """The passband amplitude stays within 2 % up to 0.39 x the output rate."""
    from rev80.picoscope import antialias_decimate

    fs_raw, factor = 32768.0, 4
    fs_out = fs_raw / factor
    n = 1 << 15
    t = np.arange(n) / fs_raw

    for f in (0.05 * fs_out, 0.2 * fs_out, 0.39 * fs_out):
        x = np.sin(2 * np.pi * f * t + 0.7).reshape(-1, 1)
        y = antialias_decimate(x, factor)[:, 0]
        edge = len(y) // 8
        amp = np.sqrt(np.mean(y[edge:-edge] ** 2)) * np.sqrt(2)
        assert abs(amp - 1.0) < 0.02, f'{f:.1f} Hz passband amplitude {amp:.4f}'


# ===========================================================================
# The band travels with the data
# ===========================================================================

def test_band_survives_the_hdf5_round_trip(tmp_path):
    """The declared band is saved to HDF5 and read back with the frames."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s', maxfreq=1000, binsize=2.0)
    dc.config.band_fmin = 10.0
    dc.config.band_fmax = 500.0
    feed(dc, tone(dc, 137.3))

    target = tmp_path / 'band.h5'
    dc.save_data(target)

    dc2 = make_collector(eu='mm/s2', target_unit='mm/s', maxfreq=1000, binsize=2.0)
    dc2.load_data(target)
    assert dc2.config.band_fmin == pytest.approx(10.0)
    assert dc2.config.band_fmax == pytest.approx(500.0)


def test_underived_band_survives_the_hdf5_round_trip_as_unset(tmp_path):
    """An unset band (None) is read back as None, not as the F_max at save time."""
    dc = make_collector(eu='mm/s2', target_unit='mm/s', maxfreq=1000, binsize=2.0)
    assert dc.config.band_fmin is None
    feed(dc, tone(dc, 137.3))
    target = tmp_path / 'noband.h5'
    dc.save_data(target)

    dc2 = make_collector(maxfreq=5000, binsize=2.0)
    dc2.load_data(target)
    assert dc2.config.band_fmin is None
    assert dc2.config.band_fmax is None


def test_monitor_writer_records_the_band_beside_the_overall():
    from rev80.monitor.writer import _compute_overall_peaks

    dc = make_collector(eu='mm/s2', target_unit='mm/s2', maxfreq=1000, binsize=2.0)
    dc.config.band_fmin = 10.0
    dc.config.band_fmax = 500.0
    r = view_of(dc, 0, make_sample(dc, tone(dc, 137.3)))

    _, _, band_json, _ = _compute_overall_peaks([r])
    import json
    assert json.loads(band_json)['0'] == [10.0, 500.0]


def test_band_json_is_empty_when_results_carry_no_band():
    """For a result with no band, the monitor writer records an empty band_json."""
    import json
    from datetime import datetime

    from rev80.monitor.writer import _compute_overall_peaks

    r = vc.ChannelResult(
        channel=0, unit='mm/s', overflow=False, degraded=False,
        time_data=np.zeros(4), time_vec=np.zeros(4), samplerate=1000.0,
        freq=np.zeros(4), spectrum=np.zeros(4), peaks=np.array([], dtype=int),
        overall=1.0, timestamp=datetime.now(), rel_time=0.0, status='OKAY',
    )
    assert r.band is None
    _, _, band_json, _ = _compute_overall_peaks([r])
    assert json.loads(band_json) == {}


def test_shipped_default_config_declares_no_band():
    """A fresh install must derive the band, not pin it to today's F_max."""
    import rev80.config as cfg
    acq = cfg._BUILTIN_ACQ['acquisition']
    assert acq['band_fmin'] is None
    assert acq['band_fmax'] is None


def test_default_config_round_trips_the_unset_band():
    import rev80.config as cfg
    settings = vc.AcquisitionSettings.from_dict(cfg._BUILTIN_ACQ['acquisition'])
    assert settings.band_fmin is None
    assert settings.band_fmax is None
    assert settings.to_dict()['band_fmin'] is None
