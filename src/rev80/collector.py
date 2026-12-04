# Data Collector

import dataclasses
import threading
import time
from collections import deque
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Dict, NamedTuple, Union

import h5py
import numpy as np
import scipy.signal

import rev80
from rev80 import _dsp
from rev80 import _profile
from rev80 import peaks as rev80_peaks
from rev80._paths import data_dir
from rev80.picoscope import _AA_STOPBAND_DB
from rev80.recording import Recording
from rev80.scope_sensor import ScopeSensor
from rev80.tach import QUALITY_OK, TachSettings, slowest_rpm_for, tach_result
from rev80.util import CHANNEL_ROLES, DEFAULT_CHANNEL_ROLE

log = rev80.get_logger("collector")

#: Denominator caps tried, coarsest first, for the raw-to-display resample
#: ratio. The first cap within _RESAMPLE_RATE_TOL wins, else the closest.
#: At the cap of 256 the FIR has 5121 taps (about 1 ms for each 12800-sample
#: block); an unbounded ratio gave 512821 taps and 73.6 ms.
#: Evidence: CONTRIBUTING.md, "E7. Resample ratio bound".
_RESAMPLE_DENOM_LADDER = (4, 8, 16, 32, 64, 128, 256)

#: Relative rate error accepted for a cheaper ratio. It is larger than the
#: -320 ppm clock offset of a 4824A, so every shipped preset gets its exact
#: integer factor. It does not add to the clock error: the returned rate is
#: exact for the ratio used, and the frequency axis uses it.
_RESAMPLE_RATE_TOL = 1e-3

# The high-pass settles in about this many periods of its band edge after a
# reset: at 2 Hz with 0.5 s frames, the second frame still reads 1.3 % off.
# Evidence: CONTRIBUTING.md, "E21. Device loss".
_HP_SETTLE_PERIODS = 2.0

#: Frames a capture discards at the start of its stream (owner: 2, one more
#: than measured). Frame 0 read +2 to +4 % high in velocity, frame 1 within
#: 1 % (4824A, 500 mV/g sensor). CONTRIBUTING.md, "E25. Capture settling frame".
CAPTURE_SETTLING_FRAMES = 2


def decimate_to_rate(block: np.ndarray, raw_rate: float, target_rate: float) -> 'tuple[np.ndarray, float]':
    """Anti-alias filter and resample a raw-rate block toward `target_rate`.

    `resample_poly`, Kaiser window at `_AA_STOPBAND_DB`, ratio bounded by
    `_RESAMPLE_DENOM_LADDER`. Returns ``(resampled, raw_rate * up / down)``.
    Consumers must use that achieved rate, not `config.samplerate`. Returns
    the block unchanged if target >= raw.
    Evidence: CONTRIBUTING.md, "E7. Resample ratio bound".
    """
    if target_rate >= raw_rate:
        return block, raw_rate

    exact = Fraction(target_rate) / Fraction(raw_rate)
    ratio = None
    for cap in _RESAMPLE_DENOM_LADDER:
        candidate = exact.limit_denominator(cap)
        if candidate.numerator < 1:
            continue                    # cap too coarse to represent the ratio
        if ratio is None or abs(float(candidate) / float(exact) - 1.0) < \
                            abs(float(ratio) / float(exact) - 1.0):
            ratio = candidate
        if abs(float(candidate) / float(exact) - 1.0) <= _RESAMPLE_RATE_TOL:
            break
    if ratio is None:
        return block, raw_rate

    up, down = ratio.numerator, ratio.denominator
    if down <= 1:
        return block, raw_rate
    beta = scipy.signal.kaiser_beta(_AA_STOPBAND_DB)
    resampled = scipy.signal.resample_poly(block, up, down, axis=0, window=('kaiser', beta))
    return resampled, raw_rate * up / down


def role_of_sample(sample) -> str:
    """'tachometer' when this sample carries a tach reading, else 'vibration'.

    For writers that have samples but no `AcquisitionSettings`, such as the
    monitor writer thread. `receive_data` sets `sample.tach` only on
    tachometer channels. `save_data` uses `config.role_for` instead.
    """
    return 'tachometer' if getattr(sample, 'tach', None) is not None else 'vibration'


def _read_stored_orders(cg) -> tuple:
    """(orders_mv (5,), orders_key tuple) of a channel group, or (None, None)."""
    orders = cg.attrs.get("orders_mv", None)
    key = cg.attrs.get("orders_key", None)
    if orders is None or key is None or np.shape(orders) != (5,):
        return None, None
    return (np.asarray(orders, dtype=np.float64),
            tuple(float(v) for v in np.asarray(key, dtype=np.float64)))


def _stored_waveforms(h5_grp):
    """Yield (ch, data) for each channel group in h5_grp that has a waveform.

    A tachometer channel group has no 'data' dataset, so this skips it.
    """
    for ch_str in [k for k in h5_grp.keys() if k.isdigit()]:
        if "data" not in h5_grp[ch_str]:
            continue
        yield int(ch_str), np.asarray(h5_grp[ch_str]["data"][()], dtype=np.float64)


def _write_channel_group(h5_grp, ch: int, sample: 'rev80.VibeSample',
                         compression: str | None = None,
                         compression_opts: int | None = None,
                         role: str = 'vibration') -> None:
    """Write one channel's data for one frame into an h5py group.

    The one channel writer for measurement files and monitor sessions. Do not
    add a second copy. A tachometer channel stores `edge_times`, `pulse_widths`
    and a summary, but no `data` dataset, so readers must test for 'data'.
    Callers must pass `role`: the default is 'vibration'.
    """
    cg = h5_grp.create_group(str(ch))
    kw = {}
    if compression is not None:
        kw['compression'] = compression
        if compression_opts is not None:
            kw['compression_opts'] = compression_opts
    if role == 'tachometer':
        res = sample.tach
        edges = np.asarray(getattr(res, 'edge_times_s', []), dtype=np.float64)
        cg.create_dataset('edge_times', data=edges, **kw)
        # Widths of complete pulses, for the duty cycle. This about doubles
        # the size of the edge data, which is still small: at 30 edges/s a
        # 25600 Hz waveform is about 850 times larger.
        cg.create_dataset(
            'pulse_widths',
            data=np.asarray(getattr(res, 'pulse_widths_s', []), dtype=np.float64),
            **kw)
        cg.attrs['duty_cycle'] = float(getattr(res, 'duty_cycle', 0.0))
        cg.attrs['rpm'] = float('nan') if res is None or res.rpm is None else float(res.rpm)
        cg.attrs['quality'] = str(getattr(res, 'quality', 'no_signal'))
        cg.attrs['n_edges'] = int(getattr(res, 'n_edges', 0))
        cg.attrs['interval_spread'] = float(getattr(res, 'interval_spread', 0.0))
        cg.attrs['speed_drift_pct'] = float(getattr(res, 'speed_drift_pct', 0.0))
        cg.attrs['pulses_per_rev'] = int(getattr(res, 'pulses_per_rev', 1))
    else:
        cg.create_dataset('data', data=np.asarray(sample.data, dtype=np.float64), **kw)
        # The overalls that the live display showed, from the stateful
        # high-pass, with the settings that computed them. A replay of the
        # waveform filters each block alone and differs near a low band edge.
        # A loaded frame keeps its stored overalls on a save. A frame with
        # none: a reader calculates them from `data`.
        if sample._orders_from_stream and sample._orders_key is not None:
            orders, key = sample.overall_ampl_by_integration_order, sample._orders_key
        else:
            orders, key = sample.stored_orders_mv, sample.stored_orders_key
        if orders is not None and key is not None:
            cg.attrs['orders_mv'] = np.asarray(orders, dtype=np.float64)
            cg.attrs['orders_key'] = np.asarray(key, dtype=np.float64)
    cg.attrs['timestamp']  = sample.timestamp
    cg.attrs['rel_time']   = float(sample.rel_time)
    cg.attrs['samplerate'] = float(sample.samplerate)
    cg.attrs['status']     = str(sample.status)
    cg.attrs['overflow']   = bool(sample.overflow)
    cg.attrs['degraded']   = bool(sample.degraded)


def write_layout_attrs(meta_grp, layout: dict) -> None:
    """Store the chart layout and the writing Rev80 version in a /metadata group.

    `layout` is `ChartSet.to_dict()`, the same dict as charts.yaml. Both
    file types use this one writer.
    """
    import json as _json
    meta_grp.attrs['chart_layout_json'] = _json.dumps(layout)
    meta_grp.attrs['rev80_version'] = str(rev80.__version__)


def read_layout_attr(meta_grp, name: str):
    """The ChartSet stored in a /metadata group, or None with a warning.

    None for a missing attribute, invalid JSON, or a layout with no valid
    chart. The caller then uses the default layout.
    """
    import json as _json
    from rev80 import charts
    raw = meta_grp.attrs.get('chart_layout_json', None)
    if raw is None:
        log.warning('%s: no chart layout stored; the default chart layout is used', name)
        return None
    try:
        cs = charts.ChartSet.from_dict(_json.loads(raw))
    except (TypeError, ValueError) as exc:
        log.warning('%s: the stored chart layout is not valid (%s); '
                    'the default chart layout is used', name, exc)
        return None
    if not cs.charts:
        log.warning('%s: the stored chart layout has no valid chart; '
                    'the default chart layout is used', name)
        return None
    return cs


def _session_file_version() -> int:
    """The newest monitor-session file version this build writes.

    Imported at call time: monitor.writer imports this module, so a
    module-level import here would be circular.
    """
    from rev80.monitor.writer import _FILE_VERSION
    return _FILE_VERSION


class FileVersionError(ValueError):
    """A data file that this build does not read. The message says what to do."""


#: The newest version of each file type that Rev80 0.x wrote, and the 0.x
#: versions that `rev80 convert-0x` converts.
_LAST_0X_VERSION = {'measurement': 5, 'session': 6}
_CONVERTIBLE_0X = {'measurement': (4, 5), 'session': (6,)}


def check_file_version(f: 'h5py.File', kind: str) -> int:
    """Return the version of an open data file, or raise FileVersionError.

    `kind` is 'measurement' or 'session'. Each type is read at exactly the
    version this build writes: there is no reader for older or newer
    layouts, and a newer file can hold a chart type or channel role that
    this build would draw wrongly. Call it before any state is changed.
    """
    name = Path(f.filename).name
    expected = (DataCollector._FILE_VERSION if kind == 'measurement'
                else _session_file_version())
    is_session = 'monitor' in f
    if is_session != (kind == 'session'):
        other = 'a monitor session' if is_session else 'a measurement file'
        raise FileVersionError(
            f'{name} is {other}, not a {kind} file. Open it from the '
            f"{'session browser' if is_session else 'File menu'}.")
    meta = f.get('metadata')
    if meta is None:
        raise FileVersionError(f'{name} has no /metadata group: not a Rev80 data file.')
    version = int(meta.attrs.get('version', meta.attrs.get('file_version', 3)))
    if version == expected:
        return version
    writer = meta.attrs.get('rev80_version', None)
    if isinstance(writer, bytes):
        writer = writer.decode()
    this = f'Rev80 {rev80.__version__} reads {kind} files of version {expected} only.'
    if version > expected:
        by = f'Rev80 {writer}' if writer else 'a newer Rev80'
        raise FileVersionError(
            f'{name}: data file version {version} was written by {by}. {this} '
            'Update Rev80 to open it.')
    by = f'Rev80 {writer}' if writer else 'Rev80 0.x'
    action = 'Open it with Rev80 0.1.5'
    if version in _CONVERTIBLE_0X[kind]:
        action += ', or convert a copy with `rev80 convert-0x`'
    elif version <= _LAST_0X_VERSION[kind] and kind == 'measurement':
        action += ' and save it again, then convert the copy with `rev80 convert-0x`'
    raise FileVersionError(
        f'{name}: data file version {version} was written by {by}. {this} {action}.')


@dataclasses.dataclass(frozen=True)
class FrameSnapshot:
    """The frames of one render tick, and which one is displayed.

    Take one with `DataCollector.snapshot()` for each new frame, and pass it
    to every view of that tick: the acquisition thread appends to the cache
    between calls, so a view that reads the cache again can see another
    frame. The history for averaging comes from `frames`.
    """
    frames: tuple       # tuple(cache) at the time of the snapshot
    index: int          # position of the displayed frame in `frames`; -1 if empty
    is_live: bool       # streaming (newest frame) or browsing (cursor)

    @property
    def frame(self) -> dict:
        """The displayed frame {ch: VibeSample}, or {} if the cache was empty."""
        return self.frames[self.index] if self.frames else {}

    @property
    def history(self) -> tuple:
        """The frames up to and including the displayed frame.

        Give it to `MonitorController.on_results()` in place of the live
        cache: a frame that arrives after the snapshot is then not stored
        with the results of this one.
        """
        return self.frames[:self.index + 1]


class FrameViews:
    """The `monitor.anomaly.ResultViews` of one snapshot, for the hooks and the writer.

    `record` is `results_for(snapshot)`: each channel's record unit and
    mode, never averaged. `results(unit, mode)` is the view in `unit` and
    `mode` (empty: the record one), memoised by the collector for the tick.
    The hooks apply `valid_results()`; this class does not filter.
    """

    def __init__(self, collector: 'DataCollector', snapshot: FrameSnapshot,
                 record: 'list | None' = None):
        self._collector = collector
        self._snapshot = snapshot
        self._record = list(record) if record is not None else None

    @property
    def record(self) -> list:
        if self._record is None:
            self._record = self._collector.results_for(self._snapshot)
        return self._record

    def results(self, unit: 'str | None', mode: 'str | None') -> list:
        if not unit and not mode:
            return self.record
        return self._collector.results_for(self._snapshot, unit or None, mode or None)


class RpmTrend(NamedTuple):
    """The RPM trend of one tachometer channel; parallel sequences.

    `quality` is the TachResult quality of each point. A point that is not
    'ok' is on the trend but not in the speed gate, a baseline or an alarm.
    `rpm_p10` and `rpm_p90` are its `TachResult.rpm_spread`, NaN when unknown.
    """
    rel_times: list
    rpm: list
    rpm_p10: list
    rpm_p90: list
    quality: list


#: The arrays of one channel in `DataCollector.tach_trend`, trimmed together.
_TACH_TREND_KEYS = ('rel_times', 'rpm', 'rpm_p10', 'rpm_p90', 'quality')


class DataCollector:
    """Collect, filter, cache, process and save multi-channel vibration data.

    The stream thread calls `receive_data` once for each frame: one mV
    `VibeSample` per channel, appended to `data["frame_cache"]`, then
    `new_frame_event` is set. For each new frame the main thread takes one
    `snapshot()`, calls `advance_frame()` once, and reads its views with
    `result_view()` / `results_for()`, which convert mV to engineering units.
    """

    def __init__(
        self,
        sensor: Union[rev80.VibeSensor, None] = None,
        config: Union[rev80.AcquisitionSettings, None] = None,
    ):

        # Per-channel highpass filter state, carried across consecutive blocks
        # of one continuous stream (see filter_block). Keyed by channel; reset
        # on stream start and whenever the filter config changes.
        self._hp_zi: Dict[int, np.ndarray] = {}
        self._hp_zi_key: tuple | None = None
        self._hp_sos_cache: Dict[tuple, np.ndarray] = {}

        self.sensor: Union[rev80.VibeSensor, None] = None
        self.stream = None
        self.start_error: str | None = None   # the last start_stream() failure
        # Frames still to flag degraded after a device gap (see gap_settle_frames).
        self._settle_frames_left = 0
        self.datadir: Path = data_dir()
        self.data: Dict = {}
        self.config = config if config else rev80.AcquisitionSettings()
        self.scope_sensors: dict[int, ScopeSensor] = {}
        # The chart layout in effect (rev80.charts.ChartSet). None: the
        # default layout of this configuration (chart_layout()).
        self.chart_set = None
        # A loaded file had no valid layout: _post_load() sets the default.
        self._default_layout_pending = False
        # Per-channel tachometer calibration, keyed like scope_sensors. A
        # channel with role 'tachometer' and no entry uses TachSettings()
        # defaults.
        self.tach_settings: dict[int, TachSettings] = {}
        # RPM trend, separate from self.trend because shaft speed must never
        # be run through UNIT_TO_SI, amplitude_scale or integration_steps --
        # the same reason crest factor and kurtosis sit beside `orders` rather
        # than as columns of it.
        self.tach_trend: dict[int, dict[str, np.ndarray]] = {}
        # Latched speed-gate reference, used when config.speed_gate_rpm is None.
        self._speed_ref_rpm: float | None = None
        self._cache_cursor: int = 0
        # Memo of result_view() for one snapshot (one render tick), keyed by
        # sample identity, unit, mode, N and peaks; cleared on a new snapshot.
        self._memo: dict = {}
        self._memo_snapshot: 'FrameSnapshot | None' = None
        # The last frame advance_frame() trended, so a redisplay adds no point.
        self._advanced_frame: dict | None = None
        self._unreachable_logged: set = set()
        self.siggen_config: dict | None = None
        self._last_frame_t: float | None = None  # arrival time of previous frame
        self._lag_warn_t: float = 0.0  # wall time of last lag warning
        self.notes: str = ""
        self._loaded_channel_sensor_configs: dict[int, dict] = {}
        self._loaded_scope_sensors: dict[str, dict] = {}  # {sensor_id: ScopeSensor.to_dict()}

        # Event-based GUI signaling: set when a new frame is ready for display.
        # The GUI render loop polls this each tick and grabs frame_cache[-1].
        self.new_frame_event = threading.Event()

        # Frames a capture keeps (start_capture); None streams without an end.
        self.capture_target: 'int | None' = None
        # Blocks a capture discards at the start of its stream (settling).
        self._capture_skip_left = 0
        self._capture_skip_next = 0
        if sensor is not None:
            self.connect_sensor(sensor)

        self.reset_data_store()

    # ------------------------------------------------------------------
    # Sensor assignment
    # ------------------------------------------------------------------

    def set_scope_sensor(self, channel: int, sensor: ScopeSensor | None) -> None:
        """Assign or clear a ScopeSensor on a channel for mV→EU conversion."""
        if sensor is None:
            self.scope_sensors.pop(channel, None)
        else:
            self.scope_sensors[channel] = sensor

    def set_tach_settings(self, channel: int, settings: 'TachSettings | None') -> None:
        """Assign or clear tachometer calibration on a channel."""
        if settings is None:
            self.tach_settings.pop(channel, None)
        else:
            self.tach_settings[channel] = settings

    def tach_settings_for(self, ch: int) -> TachSettings:
        return self.tach_settings.get(ch) or TachSettings()

    def get_active_eu(self, ch: int = 0) -> str:
        """Return the display/target unit for a channel.

        Returns 'mV' when no ScopeSensor is assigned — without a sensitivity
        value any unit conversion would be nonsensical.
        Priority when a sensor is present: channel_target_units > sensor.engineering_units.
        """
        scope_sensor = self.scope_sensors.get(ch)
        if scope_sensor is None:
            return "mV"
        ch_tu = self.config.channel_target_units.get(ch, "")
        if ch_tu:
            return ch_tu
        return scope_sensor.engineering_units

    # ------------------------------------------------------------------
    # Stream state
    # ------------------------------------------------------------------

    @property
    def is_streaming(self):
        try:
            return self.sensor and self.stream and self.stream.active
        except Exception:
            log.error("Device connection may be interrupted")
            return False

    @property
    def stream_fault(self) -> str | None:
        """Why the stream stopped by itself (device lost), else None."""
        return getattr(self.stream, 'fault', None)

    @property
    def device_lost_for_s(self) -> float | None:
        """Seconds since the scope was lost while the stream waits for it, else None."""
        since = getattr(self.stream, 'lost_since', None)
        return None if since is None else time.monotonic() - since

    @property
    def stream_degraded(self):
        """True when the underlying stream has flagged sustained sub-rate throughput.

        Safe default False for streams with no concept of this (e.g. SimulatedSensor).
        """
        return getattr(self.stream, 'degraded', False)

    # ------------------------------------------------------------------
    # Data store
    # ------------------------------------------------------------------

    def reset_data_store(self, cache_depth: 'int | None' = None):
        """Empty the frame cache and the trends.

        `cache_depth` None gives `config.cache_frames`; pass the current
        depth to keep a cache that `resize_frame_cache()` enlarged.
        """
        depth = self.config.cache_frames if cache_depth is None else int(cache_depth)
        self.data = {
            "frame_cache": deque(maxlen=depth),  # dict[int, VibeSample]
            "frame_count": 0,
        }
        self.trend: dict[int, dict[str, np.ndarray]] = {}
        self.tach_trend = {}
        self._cache_cursor = 0
        self._advanced_frame = None
        self._last_frame_t = None
        # The continuous recording of the stream (CONTRIBUTING 4.10). The
        # acquisition thread makes a new one on its next block.
        self.recording: 'Recording | None' = None
        self.init_trend_channels()
        log.info("Reset data store.")

    def resize_frame_cache(self, n: int) -> None:
        """Rebuild frame_cache with a new maxlen, preserving the most recent frames."""
        existing = list(self.data["frame_cache"])
        self.data["frame_cache"] = deque(existing[-n:], maxlen=n)

    def reset_channel_config(self, num_channels: int) -> None:
        """Prune all per-channel state to match a new device's channel count.

        Removes scope_sensors, voltage range, and coupling entries for
        channels >= num_channels, then resets the data store so no stale
        multi-channel frames or trend data carry over to the new device.
        Enabled channels are clamped to the valid range; if none survive,
        channel 0 is re-enabled as a safe default.
        """
        valid = set(range(num_channels))

        # Prune scope_sensors, tach calibration and channel roles. Without
        # the last two, moving from a 4-channel scope to a 2-channel one
        # leaves channel 3's tachometer role attached to an index the new
        # device uses for vibration.
        for ch in list(self.scope_sensors):
            if ch not in valid:
                self.scope_sensors.pop(ch)
        for ch in list(self.tach_settings):
            if ch not in valid:
                self.tach_settings.pop(ch)
        for ch in list(self.config.channel_roles):
            if ch not in valid:
                del self.config.channel_roles[ch]

        # Prune per-channel acquisition settings
        for ch in list(self.config.channel_voltage_ranges):
            if ch not in valid:
                del self.config.channel_voltage_ranges[ch]
        for ch in list(self.config.channel_couplings):
            if ch not in valid:
                del self.config.channel_couplings[ch]

        # Clamp enabled_channels
        self.config.enabled_channels = sorted(ch for ch in self.config.enabled_channels if ch in valid)
        if not self.config.enabled_channels:
            self.config.enabled_channels = [0]

        self.reset_data_store()
        log.info(f"Channel config reset for {num_channels}-channel device.")

    def init_trend_channels(self):
        """(Re-)initialise trend store keyed by current enabled_channels.

        Channels already in the store are preserved; new channels get empty
        arrays; channels no longer enabled are dropped.
        """
        # Amplitude trends belong to vibration channels only: a tachometer
        # has no engineering unit, so integration_steps('mV','mV') is 0 and it
        # would be plotted as raw mV beside in/s -- a trend line tracking LED
        # brightness.
        self.trend = {
            ch: self.trend.get(ch, self._empty_trend())
            for ch in self.config.vibration_channels
        }
        self.tach_trend = {
            ch: self.tach_trend.get(ch, self._empty_tach_trend())
            for ch in self.config.tach_channels
        }

    @staticmethod
    def _empty_tach_trend() -> dict:
        return {'rel_times': np.empty(0), 'rpm': np.empty(0),
                'rpm_p10': np.empty(0), 'rpm_p90': np.empty(0),
                'quality': np.empty(0, dtype=object)}

    def _update_tach_trend(self, ch: int, rel_time: float, rpm: float,
                           quality: str = QUALITY_OK,
                           spread: 'tuple[float, float] | None' = None) -> None:
        if ch not in self.tach_trend:
            self.tach_trend[ch] = self._empty_tach_trend()
        td = self.tach_trend[ch]
        p10, p90 = spread if spread is not None else (np.nan, np.nan)
        point = {'rel_times': rel_time, 'rpm': rpm, 'rpm_p10': p10,
                 'rpm_p90': p90, 'quality': quality}
        keep = self.config.trend_max_points
        for key in _TACH_TREND_KEYS:
            td[key] = np.append(td[key], np.asarray([point[key]], dtype=td[key].dtype))[-keep:]

    def trends_reading(self, res) -> bool:
        """Does this TachResult get an RPM trend point?

        Every reading with an rpm at or above the slowest speed that a frame
        can read, whatever its quality: a startup or a coastdown is
        'unsteady'. A slower reading has enough edges only at some start
        phases; it would come and go. The speed gate does not use this.
        """
        if res.rpm is None or not np.isfinite(res.rpm):
            return False
        floor = slowest_rpm_for(self.config.acquisition_period, res.pulses_per_rev)
        return res.rpm >= floor

    def _add_tach_point(self, ch: int, res) -> None:
        if self.trends_reading(res):
            self._update_tach_trend(ch, res.rel_time, res.rpm, res.quality, res.rpm_spread)

    def get_rpm_trend(self) -> 'dict[int, RpmTrend]':
        """{ch: RpmTrend} for every tachometer channel.

        Deliberately not folded into get_trend_for_display(): that applies
        sensitivity, SI and amplitude-mode scaling, none of which mean
        anything for a shaft speed.
        """
        return {ch: RpmTrend(*(list(td[k]) for k in _TACH_TREND_KEYS))
                for ch, td in self.tach_trend.items()}

    # ------------------------------------------------------------------
    # Highpass filtering
    # ------------------------------------------------------------------

    def gap_settle_frames(self) -> int:
        """Frames to flag degraded after a device gap, while the high-pass settles."""
        if not self.config.highpass_enabled:
            return 1
        settle_s = _HP_SETTLE_PERIODS / max(float(self.config.highpass_fc), 1e-9)
        return max(1, int(np.ceil(settle_s / self.config.acquisition_period - 1e-9)))

    def reset_filter_state(self) -> None:
        """Drop carried highpass state (stream start / reconnect / config change)."""
        self._hp_zi.clear()

    def _filter_key(self, samplerate: float) -> tuple:
        """Identity of the filter that would be applied at this rate."""
        return (bool(self.config.highpass_enabled), float(self.config.highpass_fc),
                int(self.config._BUTTER_ORDER), float(samplerate))

    def highpass_knee_hz(self, samplerate: float) -> float:
        """The -3 dB knee of the high-pass, below the band edge `highpass_fc`.

        Evidence: CONTRIBUTING.md, "E8.3. Knee below the band edge".
        """
        return _dsp.butter_knee_for_edge(
            float(self.config.highpass_fc), int(self.config._BUTTER_ORDER)
        )

    def _highpass_sos(self, samplerate: float) -> 'np.ndarray | None':
        """Butterworth SOS for the current config, recomputed only when it changes."""
        key = self._filter_key(samplerate)
        if not self.config.highpass_enabled or self.config.highpass_fc >= samplerate / 2.0:
            return None
        cached = self._hp_sos_cache.get(key)
        if cached is None:
            knee = self.highpass_knee_hz(samplerate)
            if not (0.0 < knee < samplerate / 2.0):
                return None
            cached = scipy.signal.butter(
                self.config._BUTTER_ORDER, knee,
                btype='highpass', fs=samplerate, output='sos',
            )
            self._hp_sos_cache.clear()      # only ever one live config
            self._hp_sos_cache[key] = cached
        return cached

    def filter_block(self, ch: int, data: np.ndarray, samplerate: float,
                     stateful: bool) -> np.ndarray:
        """High-pass one block of mV data with a causal Butterworth filter.

        ``stateful=True``: one live stream. Each block's final state seeds the
        next. Only `receive_data` may use it, once for each frame, in order.
        ``stateful=False``: replay, or a filter-config change after capture.
        No state is carried, so replay in any order gives the same result.
        Evidence: CONTRIBUTING.md, "E8.1. Stateful filter".
        """
        sos = self._highpass_sos(samplerate)
        if sos is None:
            return np.asarray(data, dtype=np.float64).copy()

        x = np.ascontiguousarray(data, dtype=np.float64)
        if stateful:
            key = self._filter_key(samplerate)
            zi = self._hp_zi.get(ch)
            if zi is None or self._hp_zi_key != key:
                if self._hp_zi_key != key:
                    self._hp_zi.clear()
                self._hp_zi_key = key
                zi = self._seed_zi(sos, x)
            y, self._hp_zi[ch] = scipy.signal.sosfilt(sos, x, zi=zi)
            return y

        y, _ = scipy.signal.sosfilt(sos, x, zi=self._seed_zi(sos, x))
        return y

    @staticmethod
    def _seed_zi(sos: np.ndarray, x: np.ndarray) -> np.ndarray:
        """Initial filter state for a block with no history: seeded from the mean.

        Not scipy's ``sosfilt_zi(sos) * x[0]``: on a 4424A capture that gave
        +4297 % displacement error, against -2.22 % from the mean.
        Evidence: CONTRIBUTING.md, "E8.2. Seed from the block mean".
        """
        return scipy.signal.sosfilt_zi(sos) * float(np.mean(x))

    def filtered_data_for(self, ch: int, sample: 'rev80.VibeSample') -> np.ndarray:
        """Highpassed mV for a sample, using the ingestion-time result if valid.

        Reuses the result of `receive_data` if the filter config is the same.
        Do not filter a streaming frame again here: its carried state has
        moved on. Otherwise filters with ``stateful=False``.
        """
        key = self._filter_key(sample.samplerate)
        if sample.filtered_mv is not None and sample._filter_config_key == key:
            return sample.filtered_mv
        filtered = self.filter_block(ch, sample.data, sample.samplerate, stateful=False)
        sample.filtered_mv        = filtered
        sample._filter_config_key = key
        sample._filter_from_stream = False
        return filtered

    @staticmethod
    def _empty_trend() -> dict:
        return {"rel_times": np.empty(0), "orders": np.empty((0, 5)),
                "crest_factor": np.empty(0), "kurtosis": np.empty(0)}

    def update_trend(self, ch: int, rel_time: float, orders: np.ndarray,
                     crest_factor: float = np.nan,
                     kurtosis: float = np.nan) -> None:
        """Append one timestamped trend point for a channel.

        `orders` is the 5-order overall vector in mV RMS, orders -2 to +2.
        Crest factor and kurtosis are dimensionless, so they are stored beside
        `orders` and `get_trend_for_display` does not convert them.
        """
        if ch not in self.trend:
            self.trend[ch] = self._empty_trend()
        td = self.trend[ch]
        # Tolerate a trend dict built before these keys existed (loaded files).
        for key in ("crest_factor", "kurtosis"):
            if key not in td:
                td[key] = np.full(len(td["rel_times"]), np.nan)
        td["rel_times"]    = np.append(td["rel_times"], rel_time)
        td["orders"]       = np.vstack([td["orders"], orders.reshape(1, 5)])
        td["crest_factor"] = np.append(td["crest_factor"], crest_factor)
        td["kurtosis"]     = np.append(td["kurtosis"], kurtosis)
        cap = self.config.trend_max_points
        if len(td["rel_times"]) > cap:
            for key in ("rel_times", "orders", "crest_factor", "kurtosis"):
                td[key] = td[key][-cap:]

    def clear_trend(self) -> None:
        """Wipe all accumulated trend data."""
        for ch in self.trend:
            self.trend[ch] = self._empty_trend()
        for ch in self.tach_trend:
            self.tach_trend[ch] = self._empty_tach_trend()
        log.debug("Trend data cleared.")

    def get_trend_for_display(self, unit: 'str | None' = None,
                              amplitude_mode: 'str | None' = None,
                              channels: 'list[int] | None' = None,
                              ) -> dict[int, tuple[list[float], list[float]]]:
        """Return {ch: (rel_times, values)} in `unit` and `amplitude_mode`.

        None for `unit` or `amplitude_mode` is each channel's record view
        (`default_view_of`); `channels` None is every vibration channel. A
        channel that cannot reach `unit` gives ([], []). All unit conversion
        is here, so the GUI imports no unit-conversion utilities.
        """
        from rev80.util import UNIT_TO_SI, amplitude_scale, integration_steps
        out: dict[int, tuple[list[float], list[float]]] = {}
        # Vibration channels only -- a tachometer has no engineering unit and
        # nothing here (sensitivity, SI, amplitude mode, integration) applies
        # to a shaft speed. RPM is trended by get_rpm_trend().
        vib = self.config.vibration_channels
        for ch in (vib if channels is None else [c for c in channels if c in vib]):
            td        = self.trend.get(ch, {})
            rel_times = td.get("rel_times", np.empty(0))
            orders    = td.get("orders",    np.empty((0, 5)))
            rec_unit, rec_mode = self.default_view_of(ch)
            target_unit = unit or rec_unit
            amp_mode    = amplitude_mode or rec_mode
            if len(rel_times) == 0 or not self._reachable(ch, target_unit):
                out[ch] = ([], [])
                continue

            scope_sensor   = self.scope_sensors.get(ch)
            sensor_eu      = scope_sensor.engineering_units if scope_sensor else 'mV'
            sensitivity_mv = scope_sensor.sensitivity       if scope_sensor else 1.0

            n_steps    = integration_steps(sensor_eu, target_unit)
            amp_factor = amplitude_scale(amp_mode)
            src_si     = UNIT_TO_SI.get(sensor_eu, 1.0)
            tgt_si     = UNIT_TO_SI.get(target_unit, 1.0)
            scale      = src_si / tgt_si / sensitivity_mv

            col       = max(0, min(4, n_steps + 2))   # −2→0, −1→1, 0→2, +1→3, +2→4
            displayed = list(orders[:, col] * scale * amp_factor)
            out[ch]   = (list(rel_times), displayed)
        return out

    # ------------------------------------------------------------------
    # Frame cache navigation
    # ------------------------------------------------------------------

    def reprocess_last_block(self) -> None:
        """Signal the GUI to redisplay the current cached frame.

        Use after display settings change (units, sensor, freq window) while
        the stream is stopped to refresh plots without new hardware data.
        Does not append a duplicate frame or reset the browse cursor.
        """
        cache = self.data["frame_cache"]
        if not cache:
            return
        self.new_frame_event.set()

    def browse_frame(self, delta: int) -> None:
        """Move the cache cursor by delta and redisplay.

        Positive delta goes older; negative goes newer.
        Only meaningful when the stream is stopped.
        """
        cache = self.data["frame_cache"]
        if not cache:
            return
        self._cache_cursor = max(0, min(self._cache_cursor + delta, len(cache) - 1))
        self.reprocess_last_block()

    def seek_frame(self, number: int) -> int:
        """Go to frame `number` and redisplay; return the frame number shown.

        Frames are numbered as the browse label shows them: 1 is the oldest
        frame in the cache, len(cache) the newest. A number out of range goes
        to the nearest end. A seek to the frame already shown does nothing.
        """
        cache = self.data["frame_cache"]
        n = len(cache)
        if not n:
            return 0
        number = max(1, min(int(number), n))
        cursor = n - number
        if cursor != self._cache_cursor:
            self._cache_cursor = cursor
            self.reprocess_last_block()
        return number

    # ------------------------------------------------------------------
    # Sensor connection
    # ------------------------------------------------------------------

    def connect_sensor(self, sensor: rev80.VibeSensor, siggen_config: dict | None = None):
        """Connect to a device and initialise its stream."""
        if not isinstance(sensor, rev80.VibeSensor):
            raise TypeError(f"Attempted to select invalid sensor of {type(sensor)}")

        if self.stream is not None or self.sensor is not None:
            self.disconnect_sensor()

        if self.config is None:
            log.error("Attempted to connect sensor but no configuration set")
            return

        self.sensor = sensor
        self.stream = self.sensor.connect(self.config, self.receive_data, siggen_config=siggen_config)
        log.debug(f"Connected sensor {self.sensor}")

    def disconnect_sensor(self):
        if self.is_streaming:
            self.stop_stream()

        if self.stream is not None:
            self.stream.close()
            self.stream = None

        if self.sensor:
            log.debug(f"Disconnecting sensor {self.sensor}")
            self.sensor = None

    # ------------------------------------------------------------------
    # Stream control
    # ------------------------------------------------------------------

    def start_stream(self):
        """Initiate sensor stream."""
        if self.is_streaming:
            log.warning("Attempted Start Stream: Already Running")
            return
        if not self.stream:
            return
        # A new stream is a new continuous signal — drop any filter state
        # carried over from the previous one.
        self.reset_filter_state()
        # A new stream also has a new rel_time zero. Frames and trend points
        # of the previous stream are on another time base: they would plot as
        # a step back in time and the browse cursor would cross two streams.
        # Clear before the stream starts: the acquisition thread then appends.
        # Keep the depth: Monitor Mode enlarges it for the pre-trigger frames.
        self.reset_data_store(cache_depth=self.data["frame_cache"].maxlen)
        # A plain start streams without an end; start_capture() sets a target.
        self.capture_target = None
        self._capture_skip_left = self._capture_skip_next
        self._capture_skip_next = 0
        self.start_error = None
        try:
            self.stream.start()
        except Exception as e:
            # Log first: the teardown below must not hide the cause.
            self.start_error = str(e)
            log.error(f"Error starting stream: {e}")
            self.disconnect_sensor()
            return
        log.debug("Stream started")

    def stop_stream(self):
        """Terminate sensor stream."""
        if not self.stream or not self.is_streaming:
            log.warning("Attempted Stop Stream: No stream running")
            return
        self.stream.stop()
        log.debug("Stream stopped")

    def reconnect_stream(self):
        """Close and recreate the stream with current config.

        Call this after modifying config.enabled_channels so hardware
        (e.g. PicoScopeStream) picks up the new channel list.
        """
        if self.sensor is None:
            return
        sensor = self.sensor
        was_streaming = self.is_streaming
        if was_streaming:
            self.stop_stream()
        if self.stream is not None:
            self.stream.close()
            self.stream = None
        self.stream = sensor.connect(self.config, self.receive_data, siggen_config=self.siggen_config)
        if was_streaming:
            self.start_stream()

    # ------------------------------------------------------------------
    # Capture: stream until the cache is full
    # ------------------------------------------------------------------

    def start_capture(self, n_frames: 'int | None' = None) -> bool:
        """Start a stream that keeps `n_frames` frames, then no more.

        Default: the cache depth, so the capture fills the frame cache. The
        first `CAPTURE_SETTLING_FRAMES` blocks of the stream are discarded
        before the count starts: frame 0 reads high while the analog chain
        settles. The acquisition thread drops every block after the last
        frame, so the cache and the recording hold exactly the frames of the
        capture. The caller
        stops the stream when `capture_done` is True: the acquisition thread
        cannot stop its own stream. Return False if the stream did not start.
        """
        n = self.data["frame_cache"].maxlen if n_frames is None else int(n_frames)
        if n < 1:
            raise ValueError(f'a capture needs at least 1 frame, got {n}')
        if self.is_streaming:
            self.stop_stream()
        # Before the start: the first block can arrive before start_stream()
        # returns. start_stream() moves it to the live count.
        self._capture_skip_next = CAPTURE_SETTLING_FRAMES
        self.start_stream()
        if not self.is_streaming:
            return False
        # Set after the start: start_stream() clears it. The settling blocks
        # are not counted, so no frame of the capture arrived before this.
        self.capture_target = n
        return True

    @property
    def capture_done(self) -> bool:
        """True when a capture has all its frames."""
        return (self.capture_target is not None
                and self.data["frame_count"] >= self.capture_target)

    # ------------------------------------------------------------------
    # Single-shot capture (tests and scripts; the GUI uses start_capture)
    # ------------------------------------------------------------------

    def collect_sample(self) -> dict:
        """Collect one block from each enabled channel.

        Returns dict[int, VibeSample].  The captured frame is stored in
        frame_cache and signalled via new_frame_event, consistent with the
        normal streaming path.
        """
        if self.is_streaming:
            self.stop_stream()

        self.new_frame_event.clear()
        self.start_stream()
        timed_out = not self.new_frame_event.wait(timeout=self.config.acquisition_period * 3)
        self.stop_stream()

        if timed_out:
            log.warning("collect_sample timed out waiting for a frame")
            return {}

        cache = self.data["frame_cache"]
        return dict(cache[-1]) if cache else {}

    # ------------------------------------------------------------------
    # Data pipeline
    # ------------------------------------------------------------------

    def receive_data(self, samp: dict):
        """Make one `VibeSample` in mV for each channel of one raw-rate frame.

        Runs on the stream thread, once for each frame, in order. High-passes
        vibration channels (stateful); detects edges on tachometer channels
        (no high-pass). Does not convert to engineering units. Then calls
        `_data_callback`.
        """
        with _profile.timed(_profile.INGEST_RECV):
            self._receive_data(samp)

    def _receive_data(self, samp: dict):
        if self.capture_done:
            # A capture has its frames; the stream stops on the render tick.
            return
        if self._capture_skip_left > 0:
            # The settling block of a capture: not recorded, cached or counted.
            self._capture_skip_left -= 1
            return
        data_arr = np.asarray(samp["data"])
        channels = samp.get("channels", [0])

        # Ensure 2-D (blocksize, N_channels)
        if data_arr.ndim == 1:
            data_arr = data_arr[:, np.newaxis]

        overflow_mask: int = samp.get("overflow_mask", 0)
        degraded: bool = samp.get("degraded", False)
        if samp.get("gap", False):
            # First block after a lost scope came back: a new signal. Reset
            # the high-pass and flag the frames while it settles.
            self.reset_filter_state()
            self._settle_frames_left = self.gap_settle_frames()
        if self._settle_frames_left > 0:
            self._settle_frames_left -= 1
            degraded = True
        samples: dict[int, rev80.VibeSample] = {}

        # The fallback is the raw rate, not the display rate: `samp` is a
        # raw-rate block. Both stream classes always set the key.
        samplerate = float(samp.get("samplerate", self.config.raw_samplerate))
        for i, ch in enumerate(channels):
            col  = min(i, data_arr.shape[1] - 1)
            data = np.ascontiguousarray(data_arr[:, col], dtype=np.float64)
            # Filter here: this is the one place that sees each block once,
            # in stream order. The views run many times on one frame and
            # in any order when browsing, so it must not advance the state.
            if self.config.role_for(ch) == 'tachometer':
                # No high-pass: its overshoot re-crosses the threshold, and an
                # 1800 RPM shaft reads 6270 RPM. Evidence: CONTRIBUTING.md,
                # "E14.1. No high-pass on a tachometer channel".
                filtered = None
                settings = self.tach_settings_for(ch)
                tach_res = tach_result(data, samplerate, ch=ch,
                                       rel_time=samp["rel_time"],
                                       settings=settings)
                tach_key = self._tach_key(samplerate, settings)
            else:
                filtered = self.filter_block(ch, data, samplerate, stateful=True)
                tach_res, tach_key = None, None
            samples[ch] = rev80.VibeSample(
                status=samp["status"],
                _timestamp=samp["timestamp"],
                samplerate=samplerate,
                unit="mV",
                overflow=bool(overflow_mask & (1 << ch)),
                degraded=degraded,
                data=data,
                rel_time=samp["rel_time"],
                label=f"Ch{chr(65 + ch)}",
                filtered_mv=filtered,
                _filter_config_key=self._filter_key(samplerate),
                _filter_from_stream=True,
                tach=tach_res,
                _tach_config_key=tach_key,
            )

        self._record_block(channels, samplerate, samp, overflow_mask, degraded,
                           samples)
        self._data_callback(samples)

    def _record_block(self, channels: list, samplerate: float, samp: dict,
                      overflow_mask: int, degraded: bool, samples: dict) -> None:
        """Append one block to the recording, in stream order (acquisition thread).

        A new recording starts when there is none or the channels or the rate
        changed. The block's flags and tachometer edges go with it.
        """
        rec = self.recording
        if (rec is None or rec.channels != tuple(channels)
                or rec.samplerate != samplerate):
            rec = Recording(channels, samplerate)
            self.recording = rec
        edges = {ch: s.tach.edge_times_s for ch, s in samples.items()
                 if s.tach is not None}
        block = np.column_stack([samples[ch].data for ch in channels])
        rec.append(block, rel_time=float(samp["rel_time"]),
                   overflow_mask=overflow_mask, degraded=degraded,
                   gap=bool(samp.get("gap", False)), edge_times_s=edges)

    def _data_callback(self, samples: dict):
        """Store raw frame and signal that new data is available.

        Appends the frame to frame_cache, then sets new_frame_event so
        the GUI render loop can pick up the latest frame on its next tick.
        All consumers — GUI, collect_sample, tests — read from frame_cache
        via new_frame_event rather than receiving samples directly.
        """
        if samples:
            self.data["frame_cache"].append(samples)
            self.data["frame_count"] += 1
            self._cache_cursor = 0

        self.new_frame_event.set()

    # ------------------------------------------------------------------
    # Sample processing
    # ------------------------------------------------------------------

    def _decimated_for(self, sample: 'rev80.VibeSample', filtered_mv: np.ndarray) -> 'tuple[np.ndarray, float]':
        """filtered_mv digitally decimated from the raw acquisition rate down
        to the maxfreq-driven display rate, for Spectrum-tab Welch input.

        Cached on the sample the same way psd_mv is: decimate_to_rate is real
        compute (FIR filter + polyphase resample) and the views can be
        computed many times on one frame (browsing, unit changes).
        """
        target_rate = self.config.samplerate
        key = (sample.samplerate, target_rate, sample._filter_config_key)
        if sample.decimated_mv is not None and sample._decimation_config_key == key:
            return sample.decimated_mv, sample.decimated_samplerate
        with _profile.timed(_profile.PROC_DECIMATE):
            decimated, actual_rate = decimate_to_rate(filtered_mv, sample.samplerate, target_rate)
        sample.decimated_mv          = decimated
        sample.decimated_samplerate  = actual_rate
        sample._decimation_config_key = key
        return decimated, actual_rate

    def _psd_and_overalls_for(self, ch: int, sample: 'rev80.VibeSample'):
        """Welch PSD (mV²) and the 5-order mV RMS overalls for one frame.

        Both are cached on the sample under `_psd_config_key`, so repeated
        renders of the same frame -- a unit change, a re-draw, stepping the
        browse cursor back and forth -- cost nothing. Returns (freq, psd), or
        (None, None) if the frame is too short to transform.
        """
        config = self.config
        if sample.blocksize <= 1:
            return None, None

        filtered_mv = self.filtered_data_for(ch, sample)
        # sample.samplerate is the raw acquisition rate (RAW_SAMPLERATE_HZ);
        # decimate to the maxfreq-driven display rate before transforming, so
        # the Spectrum tab keeps showing exactly the line count/bin width the
        # UI states regardless of what's actually acquired.
        decimated_mv, samplerate = self._decimated_for(sample, filtered_mv)
        band_fmin, band_fmax = config.band

        # The key holds everything that changes the transform or the cached
        # overalls: binsize, both rates (the resample ratio depends on the raw
        # and the display rate) and the declared band. A missing item returns
        # a stale spectrum or overall with no error.
        psd_key = (config.fft_window, config.welch_overlap,
                   config.highpass_enabled, config.highpass_fc,
                   config.binsize, sample.samplerate, samplerate,
                   band_fmin, band_fmax)
        if sample.psd_mv is not None and sample._psd_config_key == psd_key:
            return sample.freq_hz, sample.psd_mv

        with _profile.timed(_profile.PROC_PSD):
            # Segment = the whole block, so the computed spectrum matches the line
            # count and bin width the UI states. See config.nperseg.
            nperseg  = min(config.nperseg, len(decimated_mv))
            noverlap = min(nperseg - 1, int(nperseg * config.welch_overlap))
            freq_hz, psd_mv = scipy.signal.welch(
                decimated_mv, fs=float(samplerate),
                window=config.fft_window, nperseg=nperseg, noverlap=noverlap,
                nfft=nperseg, scaling='spectrum', detrend='linear', average='mean',
            )
            sample.psd_mv          = psd_mv
            sample.freq_hz         = freq_hz
            sample._psd_config_key = psd_key

            sample.overall_ampl_by_integration_order[:] = self._overall_orders_mv(
                decimated_mv, samplerate)
            sample._orders_from_stream = sample._filter_from_stream
            sample._orders_key = self.orders_key(sample)
            if self.stored_orders_valid(sample):
                # A loaded frame shows the overalls that the live display
                # showed, the same as its trend point. The spectrum is the
                # replay: it is not stored.
                sample.overall_ampl_by_integration_order[:] = sample.stored_orders_mv
            return freq_hz, psd_mv

    def orders_key(self, sample: 'rev80.VibeSample') -> tuple:
        """The settings that the 5-order overalls of `sample` depend on, as floats.

        High-pass on and edge, bin size, display and raw rate, declared band.
        Stored overalls are valid only while this key is the same.
        """
        cfg = self.config
        lo, hi = cfg.band
        return (float(bool(cfg.highpass_enabled)), float(cfg.highpass_fc),
                float(cfg.binsize), float(cfg.samplerate), float(sample.samplerate),
                float(lo), float(hi))

    def stored_orders_valid(self, sample: 'rev80.VibeSample') -> bool:
        """True if `sample` has stored overalls for the settings in effect now."""
        return (sample.stored_orders_mv is not None
                and sample.stored_orders_key == self.orders_key(sample))

    def _overall_orders_mv(self, decimated_mv: np.ndarray, samplerate: float) -> np.ndarray:
        """The 5-order mV RMS overalls (orders -2 to +2) of display-rate blocks.

        `decimated_mv` is one block (N,) or one block in each row (F, N); the
        result is (5,) or (F, 5).

        From the time domain, not from the Welch PSD (Hann leakage makes
        sqrt(sum(psd)) sqrt(3/2) high on a tone). All five orders, order 0
        included: Hann taper, band mask, inverse transform, RMS divided by the
        window power gain. The mask is a transform-domain multiply, so order 0
        needs the taper too. Not un-tapered Parseval: it passes a tone 30 Hz
        below a 100 Hz edge at -22 dB, against -84 dB here. Evidence:
        CONTRIBUTING.md, "E9. Tapers for integration" and "E10. Band RMS".
        """
        N = decimated_mv.shape[-1]
        freq_td = np.fft.rfftfreq(N, d=1.0 / samplerate)
        band_fmin, band_fmax = self.config.band
        hann_w, hann_gain = _dsp.hann_taper(N)
        masked_hann = np.where(_dsp.band_mask(freq_td, band_fmin, band_fmax),
                               np.fft.rfft(decimated_mv * hann_w, axis=-1), 0.0)
        orders = np.empty(decimated_mv.shape[:-1] + (5,))
        for i, n_ord in enumerate(range(-2, 3)):
            if n_ord == 0:
                time_ord = np.fft.irfft(masked_hann, n=N, axis=-1)
            else:
                time_ord = _dsp.integrate_rfft(masked_hann, freq_td, n_ord, N)
            orders[..., i] = np.sqrt(np.mean(np.square(time_ord), axis=-1)) / hann_gain
        return orders

    #: Frames processed together by `_stored_orders`. 16 was as fast as 64
    #: and 256 (3.0 s against 3.2 s and 3.3 s for 1440 captures, 4 channels)
    #: with the lowest peak memory. Evidence: CONTRIBUTING.md, "E22. Loaded
    #: trends from the stored frames".
    _STORED_ORDERS_CHUNK = 16

    def _stored_orders(self, samples: list) -> np.ndarray:
        """The 5-order mV overalls of loaded frames of one channel, (len, 5).

        A row is the stored live overalls (`stored_orders_mv`) when the file
        has them. Else it is calculated from the waveform, and NaN for a
        sample that is None or has no waveform. The calculation uses the same
        stateless filter (seeded from each block's mean) and decimation as
        `_psd_and_overalls_for`, on one 2-D array for each group of equal
        block length and rate, in chunks: one call for each frame cost about
        1 ms, mostly call overhead. Does not keep `filtered_mv` or
        `decimated_mv` on the samples, which would about double the memory
        of a large session.
        """
        out = np.full((len(samples), 5), np.nan)
        groups: dict[tuple, list[int]] = {}
        for i, sample in enumerate(samples):
            if sample is not None and self.stored_orders_valid(sample):
                out[i] = sample.stored_orders_mv          # the live overalls
            elif sample is not None and sample.blocksize > 1:
                groups.setdefault((sample.blocksize, float(sample.samplerate)), []).append(i)
        step = self._STORED_ORDERS_CHUNK
        for (_, rate), idx in groups.items():
            sos = self._highpass_sos(rate)
            for start in range(0, len(idx), step):
                rows = idx[start:start + step]
                x = np.stack([np.asarray(samples[i].data, dtype=np.float64) for i in rows])
                if sos is not None:
                    zi = (scipy.signal.sosfilt_zi(sos)[:, np.newaxis, :]
                          * np.mean(x, axis=1)[np.newaxis, :, np.newaxis])
                    x, _ = scipy.signal.sosfilt(sos, x, axis=1, zi=zi)
                decimated, drate = decimate_to_rate(x.T, rate, self.config.samplerate)
                if decimated.shape[0] > 1:
                    out[rows] = self._overall_orders_mv(np.ascontiguousarray(decimated.T), drate)
        return out

    def _rebuild_trends_from_frames(self, scalars: 'list[dict]') -> None:
        """Session and burst trends from the loaded frames.

        Evidence: CONTRIBUTING.md, "E22. Loaded trends from the stored frames".

        One point for each frame in the cache: the five live mV orders stored
        with the frame, else the five orders of its stored waveform, so every
        unit and integration order shows a value.
        A frame with no waveform for a channel gets NaN, never 0.0. Overflow
        and degraded frames are not trended, as for a live stream. Crest
        factor and kurtosis are read from the stored `scalars_json`
        (`scalars[i]`, record unit), NaN when absent. The shaft-speed trend
        holds every reading of the tachometer samples, with its quality, as
        for a live stream.
        """
        frames = list(self.data["frame_cache"])
        trend: dict[int, dict[str, np.ndarray]] = {}
        for ch in self.config.vibration_channels:
            rel, kept, crest, kurt = [], [], [], []
            for i, frame in enumerate(frames):
                sample = frame.get(ch)
                if sample is not None and (sample.overflow or sample.degraded):
                    continue
                if sample is None:
                    sample = next((v for k, v in frame.items() if isinstance(k, int)), None)
                    if sample is None:
                        continue
                    kept.append(None)
                else:
                    kept.append(sample)
                rel.append(float(sample.rel_time))
                sc = scalars[i].get(str(ch), {}) if i < len(scalars) else {}
                crest.append(float(sc.get('crest_factor', np.nan)))
                kurt.append(float(sc.get('kurtosis', np.nan)))
            trend[ch] = {
                "rel_times":    np.asarray(rel, dtype=np.float64),
                "orders":       self._stored_orders(kept),
                "crest_factor": np.asarray(crest, dtype=np.float64),
                "kurtosis":     np.asarray(kurt, dtype=np.float64),
            }
        self.trend = trend

        self.tach_trend = {}
        for ch in self.config.tach_channels:
            self.tach_trend[ch] = self._empty_tach_trend()
            for frame in frames:
                sample = frame.get(ch)
                if sample is not None:
                    self._add_tach_point(ch, self.tach_for(ch, sample))

    @staticmethod
    def _read_tach_trend(cg) -> dict:
        """One channel of `/tach_trend`.

        A file saved before the quality was stored held only 'ok' readings,
        so its points read as 'ok', with no spread.
        """
        rel = np.array(cg["rel_times"][()], dtype=np.float64)
        nan = np.full(rel.size, np.nan)
        return {
            "rel_times": rel,
            "rpm":     np.array(cg["rpm"][()], dtype=np.float64),
            "rpm_p10": np.array(cg["rpm_p10"][()], dtype=np.float64) if "rpm_p10" in cg else nan,
            "rpm_p90": np.array(cg["rpm_p90"][()], dtype=np.float64) if "rpm_p90" in cg else nan.copy(),
            "quality": (np.array(cg["quality"].asstr()[()], dtype=object) if "quality" in cg
                        else np.full(rel.size, QUALITY_OK, dtype=object)),
        }

    @staticmethod
    def _stored_scalars(grp) -> dict:
        """The `scalars_json` attribute of a capture group, {} if absent or bad."""
        import json as _json
        raw = grp.attrs.get("scalars_json", None)
        if raw is None:
            return {}
        try:
            out = _json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return out if isinstance(out, dict) else {}

    def _psd_for(self, ch: int, sample: 'rev80.VibeSample'):
        """Just the PSD of one frame, for the averaging accumulator."""
        _, psd = self._psd_and_overalls_for(ch, sample)
        return psd

    def _view_of_sample(self, ch: int, sample: 'rev80.VibeSample', unit: str,
                        amp_mode: str, history: 'list | tuple' = (),
                        n_averages: int = 1,
                        snapshot: 'FrameSnapshot | None' = None,
                        peaks: bool = True) -> 'rev80.ChannelResult | None':
        """Stage 2 for one sample: the view in `unit` and `amp_mode`.

        Stage 1 (filter, decimate, PSD, five mV overalls) is cached on the
        sample and does not depend on the unit. `history`: earlier valid
        frames of this channel, oldest first, for an average of up to
        `n_averages`. `snapshot` gives the shaft speed; None gives no
        reading. The caller checks that `unit` is reachable (`_reachable`).
        """
        from rev80.util import UNIT_TO_SI, amplitude_scale, integration_steps

        if sample.blocksize <= 1:
            return None

        scope_sensor   = self.scope_sensors.get(ch)
        sensor_eu      = scope_sensor.engineering_units if scope_sensor else 'mV'
        sensitivity_mv = scope_sensor.sensitivity       if scope_sensor else 1.0
        effective_tgt  = unit
        config         = self.config

        # ── 1. Butterworth filter ─────────────────────────────────────
        # Filtering happens in filter_block(); see there for why the filter is
        # causal-with-carried-state rather than zero-phase. Streaming frames
        # arrive pre-filtered from receive_data (state carried across blocks);
        # replayed frames are filtered here, statelessly.
        filtered_mv = self.filtered_data_for(ch, sample)

        # sample.samplerate is the raw acquisition rate (RAW_SAMPLERATE_HZ);
        # everything below -- spectrum AND the displayed time-domain trace --
        # is built from the maxfreq-driven display rate instead, so the two
        # stay consistent with each other and with what "Sample Rate" states.
        # Cached: _psd_and_overalls_for below decimates again for the same
        # (sample, filter-config) key and hits this exact cache.
        filtered_mv, samplerate = self._decimated_for(sample, filtered_mv)
        # sample.time_vec is built from the raw block -- not usable below;
        # this is the decimated equivalent (still true capture-relative time,
        # since raw_blocksize spans the same acquisition_period as blocksize).
        decimated_time_vec = np.arange(len(filtered_mv)) / samplerate

        # Integration and differentiation use a tapered block, because the wrap
        # step of an off-bin block is amplified by 1/omega**|n|.
        # Evidence: CONTRIBUTING.md, "E9. Tapers for integration".
        N       = len(filtered_mv)
        freq_td = np.fft.rfftfreq(N, d=1.0 / samplerate)

        # The declared band. The overall and the displayed waveform use only
        # this band, so they agree with the spectrum, which stops at F_max.
        band_fmin, band_fmax = config.band
        band = _dsp.band_mask(freq_td, band_fmin, band_fmax)

        # ── 2/3. Welch PSD + 5-order overalls, computed once per frame ──
        # The averaging step below gets earlier frames through this same
        # function. Do not add a second copy of this computation.
        freq_hz, psd_mv = self._psd_and_overalls_for(ch, sample)
        if psd_mv is None:
            return None

        # ── 3b. Linear power averaging over recent frames ────────────
        # Above the per-frame cache: a change of N does not invalidate any
        # cached psd_mv, so N is not in psd_key.
        # Average power, not magnitude: a magnitude average of noise is low
        # (Rayleigh mean sigma*sqrt(pi/2)). The overall is the RMS of the
        # per-frame RMS values, for the same reason.
        n_avg = 1
        overalls = sample.overall_ampl_by_integration_order
        if n_averages > 1:
            # Newest first. The displayed frame is in the average only if it
            # is valid (not overflow, not degraded). A flagged frame still
            # supplies the waveform, the scalars and the flag.
            candidates = []
            if not (sample.overflow or sample.degraded):
                candidates.append(sample)
            candidates.extend(reversed(history))

            psd_sum   = None
            order_sum = None
            count     = 0
            want      = int(n_averages)
            for frame_sample in candidates:
                if count >= want:
                    break
                frame_psd = self._psd_for(ch, frame_sample)
                if frame_psd is None or frame_psd.shape != psd_mv.shape:
                    # A settings change mid-cache gives a different transform;
                    # frames from before it are not the same measurement.
                    break
                orders = np.square(np.asarray(
                    frame_sample.overall_ampl_by_integration_order, dtype=np.float64))
                if psd_sum is None:
                    psd_sum, order_sum = np.array(frame_psd, dtype=np.float64), orders
                else:
                    psd_sum   = psd_sum + frame_psd
                    order_sum = order_sum + orders
                count += 1

            if count > 0:
                n_avg    = count
                psd_mv   = psd_sum / count
                overalls = np.sqrt(order_sum / count)
            # count == 0 means this frame is invalid and has no valid
            # predecessors. Show it as itself rather than nothing; it is
            # flagged, so nothing is being passed off as a measurement.

        # ── 4. Integrate / scale mV² PSD → target-unit² PSD ─────────
        n_steps = integration_steps(sensor_eu, effective_tgt)
        if abs(n_steps) > 2:
            log.error(
                f'_view_of_sample ch={ch}: integration steps {n_steps} out of range [-2, 2] '
                f'({sensor_eu!r} → {effective_tgt!r}); skipping frame'
            )
            return None
        if n_steps != 0:
            omega_factor       = np.zeros_like(psd_mv)
            pos                = freq_hz > 0
            omega_factor[pos]  = (2 * np.pi * freq_hz[pos]) ** (2 * n_steps)
            if n_steps < 0:
                omega_factor[1] = 0.0   # also zero bin 1, as _dsp.integrate_rfft does
            integrated_psd     = psd_mv * omega_factor
        else:
            integrated_psd = psd_mv.copy()

        # mV² → EU²: /sensitivity²;  EU² → target²: (SI[EU]/SI[target])²
        src_si = UNIT_TO_SI.get(sensor_eu, 1.0)
        tgt_si = UNIT_TO_SI.get(effective_tgt, 1.0)
        calibrated_psd = integrated_psd * (src_si / tgt_si / sensitivity_mv) ** 2

        # ── 5. Amplitude spectrum in target unit + amp mode ───────────
        amp_factor   = amplitude_scale(amp_mode)
        spectrum_amp = np.sqrt(np.maximum(calibrated_psd, 0.0)) * amp_factor

        # ── 6. Truncate at F_max, then find peaks ─────────────────────
        # Do not show the guard band between F_max and fs/2. There the
        # anti-alias filter is not at full attenuation: -21.8 dB at the
        # frequency that folds to F_max, about 0 dB at fs/2.
        keep_band    = freq_hz <= config.maxfreq
        freq_hz      = freq_hz[keep_band]
        spectrum_amp = spectrum_amp[keep_band]

        # Report each line that is config.peak_threshold_db above its own local
        # noise floor. See CONTRIBUTING.md, "E12.1. Method". n_segments feeds the
        # median-to-mean floor correction. It is 1 at every shipped preset,
        # but it is computed here, not assumed.
        seg_len    = min(config.nperseg, len(filtered_mv))
        seg_step   = max(1, seg_len - min(seg_len - 1, int(seg_len * config.welch_overlap)))
        n_segments = 1 + max(0, len(filtered_mv) - seg_len) // seg_step
        if peaks:
            with _profile.timed(_profile.PROC_PEAKS):
                peak_idx = rev80_peaks.select_peaks(
                    spectrum_amp,
                    window=config.fft_window,
                    threshold_db=config.peak_threshold_db,
                    n_segments=n_segments,
                )
        else:
            peak_idx = np.array([], dtype=int)

        # ── 7. Overall amplitude in target unit ───────────────────────
        # Reuse the IFFT-based mV RMS cached in step 3; apply unit scale + amp mode.
        col_idx = n_steps + 2
        overall = float(
            overalls[col_idx]
            * (src_si / tgt_si / sensitivity_mv)
            * amp_factor
        )

        # ── 8. Time-domain signal — inline FFT integration ───────────
        # Overlap-save with a Tukey window: return only the flat middle (50 %
        # of the block), where the window is 1.0. A Hann taper would show as an
        # envelope on the trace. time_vec is cut to match. The trace uses the
        # same band as the overall.
        # Evidence: CONTRIBUTING.md, "E9. Tapers for integration".
        eu_scale = src_si / tgt_si / sensitivity_mv
        keep        = _dsp.tukey_keep_slice(N)
        tukey_w     = _dsp.tukey_taper(N)
        rfft_tukey  = np.where(band, np.fft.rfft(filtered_mv * tukey_w), 0.0)
        if n_steps != 0:
            time_signal = _dsp.integrate_rfft(rfft_tukey, freq_td, n_steps, N)
            time_signal = time_signal[keep] * eu_scale
            time_vec    = decimated_time_vec[keep]
        elif band_fmin <= 0.0 and band_fmax >= samplerate / 2.0:
            # Full-band passthrough: no mask, so return the full record.
            time_signal = filtered_mv * eu_scale
            time_vec    = decimated_time_vec
        else:
            # Band-limited passthrough: the mask is a frequency-domain
            # multiply, so it needs the same overlap-save treatment.
            time_signal = np.fft.irfft(rfft_tukey, n=N)[keep] * eu_scale
            time_vec    = decimated_time_vec[keep]

        if snapshot is not None:
            rpm = self.current_rpm(snapshot)
            usable_rpm = self.current_rpm(snapshot, usable_only=True)
        else:
            rpm = usable_rpm = None
        return rev80.ChannelResult(
            channel=ch, unit=effective_tgt, amplitude_mode=amp_mode,
            overflow=sample.overflow,
            degraded=sample.degraded,
            time_data=time_signal, time_vec=time_vec, samplerate=samplerate,
            freq=freq_hz, spectrum=spectrum_amp, peaks=peak_idx, overall=overall,
            band_fmin=band_fmin, band_fmax=band_fmax,
            # From the returned trace, not from the Hann-tapered array. Never
            # averaged: these statistics must catch the one frame that is not
            # steady.
            crest_factor=_dsp.crest_factor(time_signal),
            kurtosis=_dsp.kurtosis(time_signal),
            n_averages=n_avg,
            timestamp=sample._timestamp, rel_time=sample.rel_time, status=sample.status,
            # Shaft speed for this frame, and whether it is comparable. The
            # gate is evaluated in exactly one place (self.speed_ok) and read
            # in exactly one other (monitor.anomaly.valid_results). The gate
            # gets only a usable reading: an 'unsteady' or 'inconsistent'
            # rpm is shown, but the gate treats it as no reading.
            rpm=rpm, speed_ok=self.speed_ok(usable_rpm),
        )

    def snapshot(self) -> FrameSnapshot:
        """The frame cache now, and the displayed frame: newest when streaming,
        the cursor when browsing. The one place the displayed frame is chosen.
        """
        frames = tuple(self.data["frame_cache"])
        live = bool(self.is_streaming)
        if not frames:
            return FrameSnapshot(frames=(), index=-1, is_live=live)
        if not live:
            # Clamp: the cache can shrink (a load, a resize).
            self._cache_cursor = min(self._cache_cursor, len(frames) - 1)
        index = len(frames) - 1 if live else len(frames) - 1 - self._cache_cursor
        return FrameSnapshot(frames=frames, index=index, is_live=live)

    def current_frame(self) -> dict:
        """The displayed frame {ch: VibeSample}, {} if the cache is empty.

        A new snapshot each call; inside one render tick use the tick's
        snapshot instead.
        """
        return self.snapshot().frame

    @staticmethod
    def _tach_key(samplerate: float, settings: TachSettings) -> tuple:
        """Cache key for a tach reading: everything that changes the number."""
        return (float(samplerate), tuple(sorted(settings.to_dict().items())))

    def tach_for(self, ch: int, sample: 'rev80.VibeSample'):
        """Return this frame's TachResult, recomputing if the settings changed.

        Streaming frames arrive with `tach` already populated by receive_data.
        A replayed frame, or one whose calibration was edited after capture,
        is recomputed here -- which is what makes RPM a *view* on stored data
        rather than a value baked in at capture time.
        """
        settings = self.tach_settings_for(ch)
        key = self._tach_key(sample.samplerate, settings)
        if sample.tach is not None and sample._tach_config_key == key:
            return sample.tach
        if sample.data.size <= 1 and sample.tach is not None:
            # Replayed frame: no waveform is stored, so the threshold cannot
            # change after capture. The stored edge times give the rate for
            # any pulses_per_rev.
            from rev80.tach import estimate_rpm
            res = estimate_rpm(
                np.asarray(sample.tach.edge_times_s) * sample.samplerate,
                sample.samplerate, ch=ch, rel_time=sample.rel_time,
                settings=settings, widths_s=sample.tach.pulse_widths_s)
        else:
            res = tach_result(sample.data, sample.samplerate, ch=ch,
                              rel_time=sample.rel_time, settings=settings)
        sample.tach = res
        sample._tach_config_key = key
        return res

    def speed_ok(self, rpm: 'float | None') -> bool:
        """Is this frame's shaft speed inside the declared window?

        The one place the speed gate is evaluated; `monitor.anomaly.valid_results`
        is the one place it is applied. Fails closed: `rpm` None gives False,
        so a failed tachometer cannot let load-driven changes raise alarms.
        With no fixed reference, the first reading becomes the reference.
        """
        if not self.config.speed_gate_enabled:
            return True
        if rpm is None:
            return False
        ref = self.config.speed_gate_rpm or self._speed_ref_rpm
        if ref is None:
            # Latch the reference from the first frame that actually has one.
            self._speed_ref_rpm = float(rpm)
            return True
        if ref <= 0:
            return False
        return abs(float(rpm) - ref) / ref * 100.0 <= self.config.speed_gate_tolerance_pct

    def current_rpm(self, snapshot: 'FrameSnapshot | None' = None,
                    usable_only: bool = False) -> float | None:
        """Shaft speed of the snapshot's displayed frame, or None.

        None means no reading: no tachometer channel, no signal, or too few
        edges. Never 0.0, because "no signal" is not "stopped". With
        `usable_only`, a reading that is not `TachResult.is_usable` also gives
        None; the speed gate uses this. `snapshot` None takes a new one.
        """
        tach_channels = self.config.tach_channels
        if not tach_channels:
            return None
        frame = (snapshot if snapshot is not None else self.snapshot()).frame
        for ch in tach_channels:
            sample = frame.get(ch)
            if sample is None:
                continue
            res = self.tach_for(ch, sample)
            if res.rpm is not None and (res.is_usable or not usable_only):
                return res.rpm
        return None

    def eu_scaled_raw(self, ch: int, sample: 'rev80.VibeSample') -> 'tuple[np.ndarray, float, str]':
        """High-passed signal in the sensor's own unit, at the raw rate.

        For the Envelope tab, which needs the raw-rate bandwidth, not the
        display rate. mV / sensitivity only: no target unit, no integration.
        Returns (signal, samplerate, unit). Raises ValueError on a
        tachometer channel.
        """
        if self.config.role_for(ch) == 'tachometer':
            # Refuse: with no ScopeSensor this would return raw mV with an
            # engineering-unit label.
            raise ValueError(
                f'channel {ch} is a tachometer: it has no engineering unit, '
                'and envelope/demodulation analysis does not apply to a pulse '
                'train')
        scope_sensor   = self.scope_sensors.get(ch)
        sensor_eu      = scope_sensor.engineering_units if scope_sensor else 'mV'
        sensitivity_mv = scope_sensor.sensitivity       if scope_sensor else 1.0
        filtered_mv = self.filtered_data_for(ch, sample)
        return filtered_mv / sensitivity_mv, sample.samplerate, sensor_eu

    #: Largest step of `rel_time`, in frame periods, between two frames that
    #: are averaged together. A session's captures are 600 s apart by default;
    #: an average of them is not a measurement of one machine state.
    _CONTIGUOUS_GAP_PERIODS = 1.5

    @staticmethod
    def _frame_timing(frame: dict) -> 'tuple[float, float] | None':
        """(rel_time, achieved frame period) of a frame, from a sample with data."""
        for k, smp in frame.items():
            if (isinstance(k, int) and smp is not None and smp.blocksize > 1
                    and smp.samplerate > 0):
                return float(smp.rel_time), smp.blocksize / float(smp.samplerate)
        return None

    def _frames_contiguous(self, older: dict, newer: dict) -> bool:
        """True when `newer` follows `older` in one stream, with no gap.

        0 < delta rel_time <= 1.5 x the achieved frame period
        (raw_blocksize / sample.samplerate), not config.acquisition_period. A
        negative delta is a new stream.
        """
        a, b = self._frame_timing(older), self._frame_timing(newer)
        if a is None or b is None:
            return False
        delta = b[0] - a[0]
        return 0.0 < delta <= self._CONTIGUOUS_GAP_PERIODS * b[1]

    def _contiguous_history(self, cache, stop: int, want: int) -> 'tuple[list, bool]':
        """Frames before `cache[stop]`, oldest first, for an average of `want`.

        The walk back stops at the first frame that is not contiguous with
        the next one. Returns (frames, gap): `gap` is True when a gap, not the
        start of the cache, stopped the walk.
        """
        frames: list = []
        newer = cache[stop]
        for j in range(stop - 1, max(-1, stop - want), -1):
            older = cache[j]
            if not self._frames_contiguous(older, newer):
                return frames[::-1], True
            frames.append(older)
            newer = older
        return frames[::-1], False

    # ------------------------------------------------------------------
    # Views of a snapshot
    # ------------------------------------------------------------------

    def n_averages_for(self, spec) -> int:
        """Frames that the spectrum chart `spec` averages: its N clamped to the cache, else 1.

        The count used for one frame is in ChannelResult.n_averages; early
        and excluded frames lower it.
        """
        if not spec.averaging:
            return 1
        return max(1, min(int(spec.n_averages), int(self.config.cache_frames)))

    def chart_layout(self):
        """The chart layout in effect: `chart_set`, else `default_chart_layout()`."""
        if self.chart_set is not None:
            return self.chart_set
        return self.default_chart_layout()

    def default_chart_layout(self):
        """A time waveform, a spectrum and a trend with every vibration
        channel (`charts.default_layout`)."""
        from rev80 import charts
        return charts.default_layout(self.config.vibration_channels)

    def record_views(self) -> 'dict[int, tuple[str, str]]':
        """{ch: (unit, mode)} of the record view of each enabled channel."""
        return {ch: self.default_view_of(ch) for ch in self.config.enabled_channels}

    def default_view_of(self, ch: int) -> 'tuple[str, str]':
        """(unit, amplitude mode) of a channel's record view.

        The channel's target unit, then the sensor EU ('mV' with no sensor);
        the channel's mode, then '0-P'.
        """
        from rev80 import charts
        sensor = self.scope_sensors.get(ch)
        return charts.record_view(sensor.engineering_units if sensor else None,
                                  self.config.target_unit_for(ch),
                                  self.config.amplitude_mode_for(ch))

    def _reachable(self, ch: int, unit: str) -> bool:
        """Can channel `ch` be shown in `unit`? Logs once for each (ch, unit) if not.

        The rule is `charts.unit_reachable()`, the same as the Charts tab:
        no sensor gives 'mV' only; a sensor gives its EU and the units within
        two integration steps of it.
        """
        from rev80.charts import unit_reachable, unreachable_reason
        sensor = self.scope_sensors.get(ch)
        eu = sensor.engineering_units if sensor is not None else None
        ok = unit_reachable(eu, unit)
        if not ok and (ch, unit) not in self._unreachable_logged:
            self._unreachable_logged.add((ch, unit))
            log.warning(f'ch={ch} cannot be shown in {unit!r}: {unreachable_reason(eu, unit)}')
        return ok

    def result_view(self, snapshot: FrameSnapshot, ch: int, unit: 'str | None' = None,
                    amplitude_mode: 'str | None' = None, n_averages: int = 1,
                    peaks: bool = True) -> 'rev80.ChannelResult | None':
        """One channel of the snapshot's displayed frame, in `unit` and `amplitude_mode`.

        None for `unit` or `amplitude_mode` is the record view
        (`default_view_of`). Averaging: power average over the contiguous
        valid frames among the `n_averages` most recent. Side effects: the
        stage-1 cache and the speed-gate latch (`speed_ok`). Memoised for
        the tick. None for a channel not in the frame or that cannot reach
        `unit`.
        """
        sample = snapshot.frame.get(ch)
        if sample is None or sample.blocksize <= 1:
            return None
        rec_unit, rec_mode = self.default_view_of(ch)
        unit = unit or rec_unit
        mode = amplitude_mode or rec_mode
        n = max(1, int(n_averages))
        if not self._reachable(ch, unit):
            return None

        if snapshot is not self._memo_snapshot:
            self._memo.clear()
            self._memo_snapshot = snapshot
        key = (id(sample), ch, unit, mode, n, bool(peaks))
        hit = self._memo.get(key)
        if hit is None and not peaks:
            # A result with peaks serves a request without: the same
            # transform, and the caller ignores `peaks`.
            hit = self._memo.get(key[:-1] + (True,))
        if hit is not None and hit[0] is sample:
            return hit[1]

        history: list = []
        gap = False
        if n > 1:
            frames, gap = self._contiguous_history(snapshot.frames, snapshot.index, n)
            # A clipped or degraded frame is not a measurement: keep it out
            # of the average. The displayed frame is always shown, flagged.
            history = [f[ch] for f in frames
                       if f.get(ch) is not None
                       and not (f[ch].overflow or f[ch].degraded)]
        result = self._view_of_sample(ch, sample, unit, mode, history=history,
                                      n_averages=n, snapshot=snapshot, peaks=peaks)
        if result is not None and gap:
            result = dataclasses.replace(result, averaging_gap=True)
        self._memo[key] = (sample, result)
        return result

    def record_view_of_sample(self, ch: int, sample: 'rev80.VibeSample') -> 'rev80.ChannelResult | None':
        """The record view of a sample that is not in a snapshot: no peaks, no
        shaft speed, never averaged (session reprocess, waterfall rows)."""
        unit, mode = self.default_view_of(ch)
        if not self._reachable(ch, unit):
            return None
        return self._view_of_sample(ch, sample, unit, mode, peaks=False)

    def results_for(self, snapshot: FrameSnapshot, unit: 'str | None' = None,
                    amplitude_mode: 'str | None' = None,
                    n_averages: int = 1) -> list['rev80.ChannelResult']:
        """One `ChannelResult` for each vibration channel of the snapshot (`result_view`).

        Tachometer channels get no ChannelResult: a pulse train gives
        kurtosis 15.94 through this path.
        """
        with _profile.timed(_profile.PROC_TOTAL):
            results = []
            for ch in self.config.vibration_channels:
                r = self.result_view(snapshot, ch, unit, amplitude_mode, n_averages)
                if r is not None:
                    results.append(r)
            return results

    def advance_frame(self, snapshot: FrameSnapshot) -> None:
        """The side effects of a new live frame: one trend point and one RPM point.

        Call once for each tick that shows a new frame. Does nothing for a
        browsed frame, or for a frame that was already advanced (a redisplay
        after a settings change). The trend holds the five mV orders of the
        record view, crest factor and kurtosis (never averaged). A clipped or
        degraded frame is not trended. Every shaft-speed reading is trended
        with its quality (`trends_reading`).
        """
        frame = snapshot.frame
        if not snapshot.is_live or not frame or frame is self._advanced_frame:
            return
        self._orders_of_skipped_frames(snapshot, self._advanced_frame)
        self._advanced_frame = frame
        for tch in self.config.tach_channels:
            tsample = frame.get(tch)
            if tsample is None:
                continue
            self._add_tach_point(tch, self.tach_for(tch, tsample))
        for ch in self.config.vibration_channels:
            sample = frame.get(ch)
            if sample is None or sample.blocksize <= 1:
                continue
            result = self.result_view(snapshot, ch)
            if result is None:
                continue
            if result.overflow or result.degraded:
                # The trend would show a step that did not occur on the
                # machine, and an alarm could follow.
                log.debug(
                    f'ch={ch} frame at rel_time={result.rel_time:.3f}s excluded '
                    f'from trend (overflow={result.overflow}, '
                    f'degraded={result.degraded})'
                )
                continue
            self.update_trend(ch, result.rel_time,
                              sample.overall_ampl_by_integration_order,
                              crest_factor=result.crest_factor,
                              kurtosis=result.kurtosis)

    def _orders_of_skipped_frames(self, snapshot: FrameSnapshot, previous) -> None:
        """The live overalls of frames that arrived since `previous` and were not shown.

        A render stall shows only the newest frame. The frames before it are
        still in the cache, and a burst can store them as pre-trigger frames.
        Their filtered data is still the stream result, so their overalls
        are the live values. Without this, they are stored with no overalls
        and a load calculates them with the replay filter.
        """
        for j in range(snapshot.index - 1, -1, -1):
            older = snapshot.frames[j]
            if older is previous:
                break
            for ch in self.config.vibration_channels:
                sample = older.get(ch)
                if (sample is not None and sample.blocksize > 1
                        and sample._filter_from_stream and not sample._orders_from_stream):
                    self._psd_and_overalls_for(ch, sample)

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    # Measurement-file version written by save_data, and the only version
    # load_data reads (check_file_version). Layout: README.md, "Data files".
    _FILE_VERSION = 6

    def save_data(self, target: Path):
        """Save the frame cache and trend history to an HDF5 measurement file.

        Writes version `_FILE_VERSION` (6). Frames are raw-rate and in mV.
        Only enabled channels are written. Layout: README.md, "Data files".
        """
        frames = list(self.data["frame_cache"])
        log.info(f"Writing {len(frames)} frames to {target}")
        try:
            f_handle = h5py.File(target, "w")
        except OSError as exc:
            log.error(f"save_data: failed to open {target} for writing: {exc}")
            raise
        with f_handle as f:
            # ── /metadata ──────────────────────────────────────────────
            meta_grp = f.create_group("metadata")
            meta_grp.attrs["version"] = self._FILE_VERSION
            meta_grp.attrs["notes"] = self.notes
            # The layout in effect at Save.
            write_layout_attrs(meta_grp, self.chart_layout().to_dict())

            # /metadata/acquisition — scalar acq settings only (channel dicts in /metadata/channels)
            acq_grp = meta_grp.create_group("acquisition")
            cfg_dict = self.config.to_dict()
            for k, v in cfg_dict.items():
                if k in ("channel_names", "channel_target_units", "channel_amplitude_modes"):
                    continue  # stored per-channel in /metadata/channels
                acq_grp.attrs[k] = "" if v is None else v

            # /metadata/scope_sensors — sensor library: one subgroup per unique sensor
            ss_grp = meta_grp.create_group("scope_sensors")
            seen_ids: set[str] = set()
            for scope_s in self.scope_sensors.values():
                if scope_s.id not in seen_ids:
                    seen_ids.add(scope_s.id)
                    sg = ss_grp.create_group(scope_s.id)
                    for k, v in scope_s.to_dict().items():
                        sg.attrs[k] = v

            # /metadata/channels — channel config (constant for entire dataset)
            # Determine the actual sample unit per channel from the first available frame
            ch_sample_units: dict[int, str] = {}
            for frame_s in frames:
                for fch, fsamp in ((k, v) for k, v in frame_s.items() if isinstance(k, int)):
                    if fch not in ch_sample_units:
                        ch_sample_units[fch] = fsamp.unit
            ch_meta_grp = meta_grp.create_group("channels")
            for ch in self.config.enabled_channels:
                scope_s = self.scope_sensors.get(ch)
                cg = ch_meta_grp.create_group(str(ch))
                cg.attrs["name"] = self.config.name_for(ch)
                cg.attrs["unit"] = ch_sample_units.get(ch, scope_s.engineering_units if scope_s else "mV")
                cg.attrs["coupling"] = self.config.coupling_for(ch)
                cg.attrs["voltage_range"] = self.config.voltage_range_for(ch)
                cg.attrs["scope_sensor_id"] = scope_s.id if scope_s else ""
                cg.attrs["target_unit"] = self.config.target_unit_for(ch)
                cg.attrs["amplitude_mode"] = self.config.amplitude_mode_for(ch)
                role = self.config.role_for(ch)
                cg.attrs["role"] = role
                if role == 'tachometer':
                    for k, v in self.tach_settings_for(ch).to_dict().items():
                        cg.attrs[f"tach_{k}"] = v

            # ── /frames ────────────────────────────────────────────────
            enabled = set(self.config.enabled_channels)
            frames_grp = f.create_group("frames")
            for i, frame_samples in enumerate(frames):
                fg = frames_grp.create_group(str(i))
                # Only save enabled channels — disabling a channel excludes it from the file
                ch_only = {k: v for k, v in frame_samples.items() if isinstance(k, int) and k in enabled}
                if not ch_only:
                    continue
                first = next(iter(ch_only.values()))
                fg.attrs["timestamp"] = first.timestamp
                fg.attrs["rel_time"] = first.rel_time
                fg.attrs["samplerate"] = first.samplerate
                fg.attrs["status"] = first.status
                for ch, sample in ch_only.items():
                    _write_channel_group(fg, ch, sample,
                                         role=self.config.role_for(ch))

            # ── /tach_trend ────────────────────────────────────────────
            # Separate from /trend: a shaft speed has no engineering unit and
            # must never be run through the unit/integration scaling that
            # /trend's `orders` matrix exists for.
            if self.tach_trend:
                tt_grp = f.create_group("tach_trend")
                for ch, td in self.tach_trend.items():
                    if ch in enabled and len(td["rel_times"]) > 0:
                        cg = tt_grp.create_group(str(ch))
                        cg.create_dataset("rel_times",
                                          data=np.asarray(td["rel_times"], dtype=np.float64))
                        for key in ("rpm", "rpm_p10", "rpm_p90"):
                            cg.create_dataset(key, data=np.asarray(td[key], dtype=np.float64))
                        cg.create_dataset("quality",
                                          data=np.asarray(td["quality"], dtype=object),
                                          dtype=h5py.string_dtype('ascii'))

            # ── /trend ─────────────────────────────────────────────────
            # Each channel has its own rel_times axis + (M,5) orders matrix.
            # Columns of orders = integration orders −2,−1,0,+1,+2 in mV RMS.
            trend_grp = f.create_group("trend")
            for ch, td in self.trend.items():
                if ch in enabled and len(td["rel_times"]) > 0:
                    cg = trend_grp.create_group(str(ch))
                    cg.create_dataset("rel_times", data=td["rel_times"].astype(np.float64))
                    cg.create_dataset("orders",    data=td["orders"].astype(np.float64))
                    # Dimensionless, so they sit beside `orders` rather than as
                    # extra columns of it -- they are not a sixth integration
                    # order and must never be unit-converted.
                    for key in ("crest_factor", "kurtosis"):
                        vals = td.get(key)
                        if vals is not None and len(vals) == len(td["rel_times"]):
                            cg.create_dataset(key, data=np.asarray(vals, dtype=np.float64))

        log.info(f"Saved {len(frames)} frames to {target}")

    def load_data(self, target: Path):
        """Load frame cache and trend from an HDF5 measurement file, then reprocess.

        Raises FileVersionError, before any state changes, for a file that is
        not a measurement file of `_FILE_VERSION`.
        """
        if not target.is_file():
            log.error(f"load_data: file does not exist: {target}")
            return
        with h5py.File(target, "r") as f:
            check_file_version(f, 'measurement')

        log.info(f"Reading snapshot {target.name}")
        self.data["frame_cache"].clear()
        self.trend = {}
        self._loaded_channel_sensor_configs = {}
        self._loaded_scope_sensors = {}

        with h5py.File(target, "r") as f:
            self._restore_metadata(f)

            # Frames, in mV
            if "frames" in f:
                keys = sorted(f["frames"].keys(), key=int)
                # Size the cache to the file before the append loop. The
                # deque still has the maxlen of the collector's construction
                # config, so a file longer than that kept only its last frames.
                self.resize_frame_cache(max(len(keys), 1))
                for idx in keys:
                    frame = self._read_frame_group(f["frames"][idx])
                    self.data["frame_cache"].append(frame)

            # Trend
            # Restored before /trend so init_trend_channels(), which preserves
            # entries that already exist, does not drop it on the rebuild.
            if "tach_trend" in f:
                for ch_str, cg in f["tach_trend"].items():
                    if not ch_str.isdigit():
                        continue
                    self.tach_trend[int(ch_str)] = self._read_tach_trend(cg)

            if "trend" in f:
                # Per-channel (M, 5) orders matrix, in mV
                for ch_str, cg in f["trend"].items():
                    if not ch_str.isdigit():
                        continue
                    rel_times = np.array(cg["rel_times"][()], dtype=np.float64)
                    td = {"rel_times": rel_times,
                          "orders":    np.array(cg["orders"][()], dtype=np.float64)}
                    # save_data() leaves a scalar out when its length does not
                    # match. NaN is "not recorded": a gap, not a zero.
                    for key in ("crest_factor", "kurtosis"):
                        td[key] = (np.array(cg[key][()], dtype=np.float64)
                                   if key in cg else np.full(len(rel_times), np.nan))
                    self.trend[int(ch_str)] = td

        self._post_load()
        log.info(f"Loaded {len(self.data['frame_cache'])} frames from {target.name}")

    def _restore_metadata(self, f: 'h5py.File') -> None:
        """Restore AcquisitionSettings and sensor config from /metadata in an open HDF5 file.

        Call `check_file_version()` first: this reads the layout of the
        current version only. Sets self.config, self.notes, self.chart_set,
        self._loaded_scope_sensors and self._loaded_channel_sensor_configs.
        """
        def decode(x):
            return x.decode() if isinstance(x, bytes) else str(x)

        meta_grp = f["metadata"]
        self.notes = decode(meta_grp.attrs.get("notes", ""))

        # Acquisition settings
        if "acquisition" in meta_grp:
            acq_dict = {k: (None if v == "" else v)
                        for k, v in meta_grp["acquisition"].attrs.items()}
            self.config = rev80.AcquisitionSettings.from_dict(acq_dict)

        # Scope sensor library — {sensor_id: dict}
        self._loaded_scope_sensors = {}
        if "scope_sensors" in meta_grp:
            for sid, sg in meta_grp["scope_sensors"].items():
                d: dict = {}
                for k, v in sg.attrs.items():
                    if isinstance(v, (bytes, np.bytes_)):
                        d[k] = v.decode()
                    elif isinstance(v, (np.integer,)):
                        d[k] = int(v)
                    elif isinstance(v, (np.floating,)):
                        d[k] = float(v)
                    else:
                        d[k] = v
                d["id"] = sid
                self._loaded_scope_sensors[sid] = d

        # Channel metadata — restore names, target units, and sensor configs
        self._loaded_channel_sensor_configs = {}
        if "channels" in meta_grp:
            for ch_str, cg in meta_grp["channels"].items():
                ch             = int(ch_str)
                name           = decode(cg.attrs.get("name", ""))
                target_unit    = decode(cg.attrs.get("target_unit", ""))
                sensor_id      = decode(cg.attrs.get("scope_sensor_id", ""))
                coupling       = decode(cg.attrs.get("coupling", "AC"))
                voltage_range  = int(cg.attrs.get("voltage_range", 7))
                amplitude_mode = decode(cg.attrs.get("amplitude_mode", ""))
                if name:
                    self.config.channel_names[ch] = name
                if target_unit:
                    self.config.channel_target_units[ch] = target_unit
                if amplitude_mode:
                    self.config.channel_amplitude_modes[ch] = amplitude_mode
                # Role, and the tach calibration that produced the stored
                # reading. Absent in v4 and earlier, which is correct: those
                # files contain no tachometer channels.
                role = decode(cg.attrs.get("role", DEFAULT_CHANNEL_ROLE))
                if role in CHANNEL_ROLES:
                    self.config.channel_roles[ch] = role
                if role == 'tachometer':
                    tach_d = {
                        k[len('tach_'):]: cg.attrs[k]
                        for k in cg.attrs if str(k).startswith('tach_')
                    }
                    self.tach_settings[ch] = TachSettings.from_dict(
                        {k: (v.decode() if isinstance(v, bytes) else v)
                         for k, v in tach_d.items()})
                self.config.channel_couplings[ch]    = coupling
                self.config.channel_voltage_ranges[ch] = voltage_range
                if sensor_id and sensor_id in self._loaded_scope_sensors:
                    self._loaded_channel_sensor_configs[ch] = dict(
                        self._loaded_scope_sensors[sensor_id]
                    )
                else:
                    self._loaded_channel_sensor_configs[ch] = {}

        # The stored layout; None gives the default layout in _post_load(),
        # when the loaded channels are known.
        self.chart_set = read_layout_attr(meta_grp, Path(f.filename).name)
        self._default_layout_pending = self.chart_set is None

    def _tach_sample_from_group(self, cg, ch: int, timestamp, samplerate: float,
                                status: str, rel_time: float) -> 'rev80.VibeSample':
        """Rebuild a tachometer VibeSample from stored edge times.

        `data` is empty, because a tachometer channel stores edge times, not
        the waveform. The TachResult comes from the edge times; `tach_for`
        uses the same edges again if the calibration changes after loading.
        """
        def decode(x):
            return x.decode() if isinstance(x, bytes) else str(x)

        edges = np.ascontiguousarray(cg["edge_times"][()], dtype=np.float64)
        widths = (np.ascontiguousarray(cg["pulse_widths"][()], dtype=np.float64)
                  if "pulse_widths" in cg else None)
        ch_rel = float(cg.attrs.get("rel_time", rel_time))
        settings = self.tach_settings_for(ch)
        res = rev80.tach.estimate_rpm(edges * float(samplerate), float(samplerate),
                                      ch=ch, rel_time=ch_rel, settings=settings,
                                      widths_s=widths)
        sample = rev80.VibeSample(
            status=decode(cg.attrs.get("status", status)),
            _timestamp=timestamp, samplerate=float(samplerate), unit="mV",
            overflow=bool(cg.attrs.get("overflow", False)),
            degraded=bool(cg.attrs.get("degraded", False)),
            data=np.empty(0, dtype=np.float64), rel_time=ch_rel,
            label=f"Ch{chr(65 + ch)}",
            tach=res, _tach_config_key=self._tach_key(samplerate, settings),
        )
        return sample

    def _read_frame_group(self, fg: 'h5py.Group') -> dict[int, 'rev80.VibeSample']:
        """Read one HDF5 frame group into a dict[int, VibeSample]."""
        def decode(x):
            return x.decode() if isinstance(x, bytes) else str(x)

        ts_str     = decode(fg.attrs["timestamp"])
        rel_time   = float(fg.attrs["rel_time"])
        samplerate = float(fg.attrs["samplerate"])
        status     = decode(fg.attrs["status"])
        try:
            timestamp = datetime.fromisoformat(ts_str)
        except (ValueError, TypeError):
            timestamp = datetime.now()

        frame_samples: dict[int, rev80.VibeSample] = {}
        for ch_str, cg in fg.items():
            if not ch_str.isdigit():
                continue
            ch   = int(ch_str)
            if "data" not in cg:
                # Tachometer channel: edge times, no waveform.
                # It is still a VibeSample, with empty data and a TachResult,
                # because every frame-cache consumer expects VibeSamples.
                if "edge_times" in cg:
                    frame_samples[ch] = self._tach_sample_from_group(
                        cg, ch, timestamp, samplerate, status, rel_time)
                continue
            data = np.ascontiguousarray(cg["data"][()], dtype=np.float64)
            # Read the validity flags back; files without them read as False.
            overflow = bool(cg.attrs.get("overflow", False))
            degraded = bool(cg.attrs.get("degraded", False))
            orders, orders_key = _read_stored_orders(cg)
            frame_samples[ch] = rev80.VibeSample(
                status=status, _timestamp=timestamp, samplerate=samplerate,
                unit="mV", overflow=overflow, degraded=degraded,
                data=data, rel_time=rel_time,
                stored_orders_mv=orders, stored_orders_key=orders_key,
            )
        return frame_samples

    def _post_load(self) -> None:
        """Sync config from frame data and signal GUI after any load operation."""
        n = len(self.data["frame_cache"])
        log.debug(f"Loaded {n} frames into frame cache")
        self._cache_cursor = 0  # always start at the most-recent frame

        if not n:
            return

        # Sync enabled_channels from frame data. Do not set maxfreq from the
        # frame samplerate: that is the raw rate, not the display rate.
        # _restore_metadata restores maxfreq from the file.
        all_channels: set[int] = set()
        for frame in self.data["frame_cache"]:
            for k in frame:
                if isinstance(k, int):
                    all_channels.add(k)

        if all_channels:
            self.config.enabled_channels = sorted(all_channels)

        if self._default_layout_pending:
            from rev80 import charts
            self.chart_set = charts.default_layout(self.config.vibration_channels)
            self._default_layout_pending = False

        self.init_trend_channels()
        self.reprocess_last_block()

    def load_monitor_session(self, session_h5: Path) -> None:
        """Load all interval frames from a monitor session into frame_cache.

        Reads /metadata/ for config restore, then all /monitor/{N}/ groups in order.
        The frame_cache is resized to hold all N captures so every frame is browsable.
        """
        if not session_h5.is_file():
            log.error(f"load_monitor_session: file does not exist: {session_h5}")
            return

        log.info(f"Reading monitor session {session_h5.name}")
        with h5py.File(session_h5, "r") as f:
            check_file_version(f, 'session')

        self.data["frame_cache"].clear()
        self.trend = {}
        self._loaded_channel_sensor_configs = {}
        self._loaded_scope_sensors = {}

        scalars: list[dict] = []

        with h5py.File(session_h5, "r") as f:
            self._restore_metadata(f)

            mon_grp = f.get("monitor")
            if mon_grp is None:
                log.error(f"load_monitor_session: no /monitor group in {session_h5}")
                return

            keys = sorted(mon_grp.keys(), key=int)
            self.resize_frame_cache(max(len(keys), 1))  # expand deque to hold all N captures
            for key in keys:
                grp = mon_grp[key]
                frame = self._read_frame_group(grp)
                self.data["frame_cache"].append(frame)
                scalars.append(self._stored_scalars(grp))

        n = len(self.data["frame_cache"])
        self._post_load()
        # The trend from the frames, not from overall_json: that holds one
        # value in the record unit, so every other unit read 0.0.
        self._rebuild_trends_from_frames(scalars)
        log.info(f"Loaded {n} captures from {session_h5.name}")

    def load_monitor_capture(self, session_h5: Path, capture_index: int) -> None:
        """Load a single interval capture frame into frame_cache and trigger display.

        Reads /metadata/ for config restore, then /monitor/{capture_index}/ for data.
        """
        if not session_h5.is_file():
            log.error(f"load_monitor_capture: file does not exist: {session_h5}")
            return

        log.info(f"Loading capture {capture_index} from {session_h5.name}")

        with h5py.File(session_h5, "r") as f:
            check_file_version(f, 'session')

        self.data["frame_cache"].clear()
        self.trend = {}
        self._loaded_channel_sensor_configs = {}
        self._loaded_scope_sensors = {}

        with h5py.File(session_h5, "r") as f:
            self._restore_metadata(f)

            mon_grp = f.get("monitor")
            if mon_grp is None:
                log.error(f"load_monitor_capture: no /monitor group in {session_h5}")
                return

            key = str(capture_index)
            if key not in mon_grp:
                log.error(
                    f"load_monitor_capture: capture {capture_index} not found in {session_h5}"
                )
                return

            frame = self._read_frame_group(mon_grp[key])
            self.data["frame_cache"].append(frame)

        log.debug(f"Loaded monitor capture {capture_index} from {session_h5}")
        self._post_load()

    def load_monitor_burst(self, session_h5: Path, burst_id: str) -> None:
        """Load all frames from a burst event into frame_cache and trigger display.

        Reads /metadata/ for config restore, then /burst/{burst_id}/{0..N-1}/ for data.
        """
        if not session_h5.is_file():
            log.error(f"load_monitor_burst: file does not exist: {session_h5}")
            return

        log.info(f"Loading burst {burst_id!r} from {session_h5.name}")

        with h5py.File(session_h5, "r") as f:
            check_file_version(f, 'session')

        self.data["frame_cache"].clear()
        self.trend = {}
        self._loaded_channel_sensor_configs = {}
        self._loaded_scope_sensors = {}

        scalars: list[dict] = []

        with h5py.File(session_h5, "r") as f:
            self._restore_metadata(f)

            burst_grp = f.get("burst")
            if burst_grp is None:
                log.error(f"load_monitor_burst: no /burst group in {session_h5}")
                return

            bid_grp = burst_grp.get(burst_id)
            if bid_grp is None:
                log.error(
                    f"load_monitor_burst: burst '{burst_id}' not found in {session_h5}"
                )
                return

            n_frames     = int(bid_grp.attrs.get("n_frames", len(bid_grp)))
            n_pretrigger = int(bid_grp.attrs.get("n_pretrigger_frames", 0))

            # Expand cache before the append loop so pre-trigger frames aren't
            # silently evicted when n_frames exceeds the current deque maxlen.
            self.resize_frame_cache(max(n_frames, 1))

            # Rebase rel_times so trigger frame = 0, pre-trigger = negative.
            # Use the trigger frame's own stored rel_time as origin (same time scale).
            import math as _math
            trigger_frame_grp = bid_grp.get(str(n_pretrigger))
            if trigger_frame_grp is not None:
                raw_trigger = float(trigger_frame_grp.attrs.get("rel_time", 0.0))
                trigger_rel = raw_trigger if _math.isfinite(raw_trigger) else 0.0
            else:
                trigger_rel = 0.0

            for fi in range(n_frames):
                fi_grp = bid_grp.get(str(fi))
                if fi_grp is None:
                    continue
                frame = self._read_frame_group(fi_grp)
                # Rebase each VibeSample's rel_time to trigger=0 so the browse
                # cursor (which reads v.rel_time) aligns with the rebased trend.
                raw_rel_t_f = float(fi_grp.attrs.get("rel_time", 0.0))
                raw_rel_t = raw_rel_t_f if _math.isfinite(raw_rel_t_f) else 0.0
                rel_t = raw_rel_t - trigger_rel
                for s in frame.values():
                    if hasattr(s, 'rel_time'):
                        s.rel_time = rel_t
                self.data["frame_cache"].append(frame)
                scalars.append(self._stored_scalars(fi_grp))

        n = len(self.data["frame_cache"])
        log.debug(f"Loaded {n} burst frames for '{burst_id}' from {session_h5}")
        self._post_load()
        # From the frames, as for a session (see load_monitor_session).
        self._rebuild_trends_from_frames(scalars)

    def reprocess_session_trend(self, session_h5: Path,
                                 progress_cb=None) -> int:
        """Re-derive overall_json for every /monitor/N/ using the current config.

        Reads stored raw-mV arrays, computes the record view with the currently
        wired sensor config, and overwrites the overall_json attr on each capture group.
        The overall comes from the stored live mV orders while their settings
        match (`stored_orders_valid`): a sensor or unit change acts after mV,
        so they stay valid.
        Call after saving new sensor/channel config to keep the trend consistent.
        Returns the number of captures processed.
        """
        import json as _json
        from rev80.sample import VibeSample
        from datetime import datetime as _dt, timezone as _tz

        log.info(f"Reprocessing session trend in {session_h5.name}")
        # Never write into a file of another version: raises FileVersionError.
        with h5py.File(session_h5, "r") as f:
            check_file_version(f, 'session')
        with h5py.File(session_h5, "a") as f:
            mon_grp = f.get("monitor")
            if mon_grp is None:
                log.error(f"reprocess_session_trend: no /monitor group in {session_h5}")
                return 0
            keys = sorted(mon_grp.keys(), key=int)
            n    = len(keys)
            for i, key in enumerate(keys):
                grp     = mon_grp[key]
                overall = {}
                for ch, data in _stored_waveforms(grp):
                    ts   = str(grp.attrs.get("timestamp", ""))
                    sr   = float(grp.attrs.get("samplerate", self.config.raw_samplerate))
                    try:
                        ts_dt = _dt.fromisoformat(ts)
                    except ValueError:
                        # utcnow() is deprecated. Naive-UTC is preserved
                        # deliberately: making this aware would change the
                        # stored isoformat string and could raise TypeError
                        # against the naive timestamps read alongside it.
                        ts_dt = _dt.now(_tz.utc).replace(tzinfo=None)
                    orders, orders_key = _read_stored_orders(grp[str(ch)])
                    sample = VibeSample(
                        status="OK", _timestamp=ts_dt,
                        samplerate=sr, unit="mV", overflow=False, data=data,
                        stored_orders_mv=orders, stored_orders_key=orders_key,
                    )
                    try:
                        result = self.record_view_of_sample(ch, sample)
                    except Exception as exc:
                        log.warning(f"reprocess_session_trend: skipped cap={key} ch={ch}: {exc}")
                        continue
                    if result is not None:
                        overall[str(ch)] = float(result.overall)
                grp.attrs["overall_json"] = _json.dumps(overall)
                if progress_cb:
                    progress_cb(i + 1, n)

        # Also reprocess per-frame overall_json inside each burst event
        with h5py.File(session_h5, "a") as f:
            burst_grp = f.get("burst")
            if burst_grp is not None:
                for burst_id, bid_grp in burst_grp.items():
                    if not hasattr(bid_grp, 'keys'):
                        continue
                    for fi_str in [k for k in bid_grp.keys() if k.isdigit()]:
                        fi_grp  = bid_grp[fi_str]
                        overall = {}
                        for ch, data in _stored_waveforms(fi_grp):
                            ts   = str(fi_grp.attrs.get("timestamp", ""))
                            sr   = float(fi_grp.attrs.get("samplerate",
                                                          self.config.raw_samplerate))
                            try:
                                ts_dt = _dt.fromisoformat(ts)
                            except ValueError:
                                # See note above: deliberately naive-UTC.
                                ts_dt = _dt.now(_tz.utc).replace(tzinfo=None)
                            orders, orders_key = _read_stored_orders(fi_grp[str(ch)])
                            sample = VibeSample(
                                status="OK", _timestamp=ts_dt,
                                samplerate=sr, unit="mV", overflow=False, data=data,
                                stored_orders_mv=orders, stored_orders_key=orders_key,
                            )
                            try:
                                result = self.record_view_of_sample(ch, sample)
                            except Exception as exc:
                                log.warning(f"reprocess_session_trend: skipped burst={burst_id} fi={fi_str} ch={ch}: {exc}")
                                continue
                            if result is not None:
                                overall[str(ch)] = float(result.overall)
                        fi_grp.attrs["overall_json"] = _json.dumps(overall)

        log.info(f"Reprocessed {n} captures in {session_h5.name}")
        return n
