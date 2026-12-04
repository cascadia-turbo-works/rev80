# PicoScope 4000A acquisition backend for rev80
#
# Provides:
#   FindPicoScope()      — enumerate connected PS4000A devices
#   PicoScopeStream      — streaming thread that sends raw-rate blocks to
#                          DataCollector.receive_data

import ctypes
import functools
import math
import threading
import time
from datetime import datetime

import numpy as np
import scipy.signal
# Pure Python: imports without the native driver.
from picosdk.constants import PICO_STATUS

from rev80._pico_loader import ensure_pico_dlls_loadable
ensure_pico_dlls_loadable()

# The PicoSDK driver (libps4000a) is a separate native install, and
# picosdk.ps4000a raises at import when it is absent. Set PICOSDK_AVAILABLE =
# False instead: FindPicoScope() then reports no devices, and SimulatedSensor
# (CI, offline development) works as usual.
try:
    from picosdk.ps4000a import ps4000a as ps  # noqa: E402
    from picosdk.functions import assert_pico_ok  # noqa: E402
    PICOSDK_AVAILABLE = True
    _PICOSDK_IMPORT_ERROR = None
except Exception as _exc:   # CannotFindPicoSDKError, CannotOpenPicoSDKError, OSError
    ps = None
    assert_pico_ok = None
    PICOSDK_AVAILABLE = False
    _PICOSDK_IMPORT_ERROR = _exc

import rev80  # noqa: E402
from rev80 import _profile  # noqa: E402

log = rev80.get_logger(__name__)

# PICO_INFO enum values used with ps4000aGetUnitInfo
_PICO_VARIANT_INFO      = 3   # model variant string  e.g. "4461"
_PICO_BATCH_AND_SERIAL  = 4   # batch + serial string e.g. "CMY12/345"

# Rolling driver buffer size (samples). Independent of blocksize.
_DRIVER_BUFFER_SAMPLES = 1000

# Device open / reconnect tuning
_MAX_OPEN_ATTEMPTS      = 2     # retries for ps4000aOpenUnit at detection / start
_OPEN_RETRY_DELAY_S     = 1.0   # seconds between open attempts
_NOT_RESPONDING_DELAY_S = 2.0   # longer pause after PICO_NOT_RESPONDING (device resetting)

#: Streaming-clock quantum, ns. On a 4824A the streaming intervals are 12.5 ns
#: apart (80 MHz timebase), and the driver floors a request to this grid.
#: The interval that the driver writes back is always the one that is used.
#: Evidence: CONTRIBUTING.md, "E4. Sample-clock grid".
_TIMEBASE_NS = 12.5

# Streaming watchdog / recovery tuning
_WATCHDOG_TIMEOUT_S     = 5.0   # seconds of silence → assume device hung

# Device-loss recovery. A lost handle gets no driver call: recover by a new
# handle. How long to wait is config.device_wait_s (None = no limit).
# Evidence: CONTRIBUTING.md, "E21. Device loss".
_RECOVERY_POLL_MIN_S   = 0.5    # first wait between open attempts; doubles each time
_RECOVERY_POLL_MAX_S   = 2.0    # an attempt with the scope absent takes 35 ms
_RECOVERY_LOG_EVERY_S  = 300.0  # "still waiting" log interval
_MAX_ABANDONED_HANDLES = 4      # lost handles one process may hold; the limit is not measured yet
_STOP_JOIN_S           = 10.0   # recovery checks stop between attempts; one open takes 2.9 s
_FRESH_DATA_S          = 1.0    # data older than this at stop(): the scope may be gone, no Stop call

# Lost handles of this process, with their buffers and callbacks. The driver
# can still hold them, so they are never released, also when the stream
# object that made them is gone. _ABANDONED counts against the limit;
# _RETIRED keeps the references.
_ABANDONED: list = []
_RETIRED: list = []


def abandoned_handle_count() -> int:
    """Lost handles held by this process (the limit is _MAX_ABANDONED_HANDLES)."""
    return len(_ABANDONED)

# Maximum ADC rate per channel for continuous USB streaming. Above about
# 100 kHz a 4424A drops samples with status 'OKAY' and no overflow bit. The ADC
# runs at effective_osr x raw_samplerate, at or below this value, and
# antialias_decimate() filters the result back down to raw_samplerate.
# Evidence: CONTRIBUTING.md, "E1. Streaming ceiling and the raw rate".
STREAMING_CEILING_HZ = 100_000
OSR_TARGET           = 4

# Streaming-rate watchdog tuning (detects sustained-but-not-silent
# under-delivery — see PicoScopeStream.degraded).
_RATE_CHECK_INTERVAL_S     = 2.0   # seconds between rate-degradation checks
_RATE_DEGRADED_THRESHOLD   = 0.9   # effective/requested ratio below this = degraded
_RATE_DEGRADED_CONSECUTIVE = 2     # consecutive bad windows before flagging (~4s)


# Driver status values, from the picosdk table.
PICO_OK = PICO_STATUS['PICO_OK']
PICO_BUSY = PICO_STATUS['PICO_BUSY']
PICO_NOT_RESPONDING = PICO_STATUS['PICO_NOT_RESPONDING']
PICO_NOT_SUPPORTED_BY_THIS_DEVICE = PICO_STATUS['PICO_NOT_SUPPORTED_BY_THIS_DEVICE']
# OpenUnit while a lost handle of this process still owns the scope (the scope
# stayed on the same USB node). Evidence: CONTRIBUTING.md, "E21. Device loss".
PICO_HARDWARE_VERSION_NOT_SUPPORTED = PICO_STATUS['PICO_HARDWARE_VERSION_NOT_SUPPORTED']
# OpenUnit found the scope, but it must be told to run on USB power only.
_USB_POWER_ONLY = (PICO_STATUS['PICO_POWER_SUPPLY_NOT_CONNECTED'],
                   PICO_STATUS['PICO_USB3_0_DEVICE_NON_USB3_0_PORT'])
_STATUS_NAMES = {value: name for name, value in PICO_STATUS.items()}


def status_name(status: int) -> str:
    """The picosdk name of a driver status, for example 'PICO_NOT_RESPONDING'."""
    return _STATUS_NAMES.get(status, f'status {status:#x}')


def status_kind(status: int) -> str:
    """'ok', 'busy' or 'error' for a driver status."""
    if status == PICO_OK:
        return 'ok'
    if status == PICO_BUSY:
        return 'busy'
    return 'error'


def _open_once(chandle, serial: str = '') -> int:
    """One ps4000aOpenUnit with the USB-power handling. Returns the final status.

    serial '' opens the first scope found. After a partly successful open
    (a USB-power status), the driver holds the handle also when
    ChangePowerSource fails. Close it then, or the next OpenUnit gives
    PICO_NOT_FOUND. That handle is new and the scope is present, so the close
    is safe.
    """
    serial_arg = serial.encode('utf-8') if serial else None
    status = ps.ps4000aOpenUnit(ctypes.byref(chandle), serial_arg)
    if status not in _USB_POWER_ONLY:
        return status
    changed = ps.ps4000aChangePowerSource(chandle, status)
    if changed != PICO_OK:
        log.warning(f'PicoScope: power-source change failed after {status_name(status)}: '
                    f'{status_name(changed)}')
        ps.ps4000aCloseUnit(chandle)
    return changed


def _open_with_retry(chandle, serial: str = '') -> bool:
    """Open with up to _MAX_OPEN_ATTEMPTS attempts. True on success."""
    label = f'PicoScope {serial}' if serial else 'PicoScope'
    for attempt in range(1, _MAX_OPEN_ATTEMPTS + 1):
        status = _open_once(chandle, serial)
        if status == PICO_OK:
            return True
        log.info(f'{label}: open failed (attempt {attempt}/{_MAX_OPEN_ATTEMPTS}): '
                 f'{status_name(status)}')
        if attempt < _MAX_OPEN_ATTEMPTS:
            time.sleep(_NOT_RESPONDING_DELAY_S if status == PICO_NOT_RESPONDING
                       else _OPEN_RETRY_DELAY_S)
    return False


def _open_unit(chandle) -> bool:
    """Open the first scope found. True on success."""
    return _open_with_retry(chandle)


def _probe_channel_count(chandle) -> int:
    """Probe the open device to count available input channels.

    Calls ps4000aSetChannel for channels A–H and counts how many succeed.
    An invalid channel returns a non-zero status without raising; the device
    is left with all channels disabled (caller re-configures on stream start).
    Falls back to 2 if every probe call fails unexpectedly.
    """
    # PS4000A channel enum: A=0, B=1, … H=7
    # Disable the channel (enabled=0) with a nominal range — we just need to
    # know whether the channel exists, not to capture data from it.
    _RANGE_2V = 7    # PS4000A_2V — a safe mid-range value present on all variants
    count = 0
    for ch in range(8):
        status = ps.ps4000aSetChannel(
            chandle,
            ctypes.c_int32(ch),    # channel enum
            ctypes.c_int16(0),     # enabled = False
            ctypes.c_int32(1),     # coupling: AC = 1
            ctypes.c_int32(_RANGE_2V),
            ctypes.c_float(0.0),   # analogue offset
        )
        if status == 0:            # PICO_OK → channel exists
            count += 1
        else:
            break                  # channels are contiguous; first failure ends the range
    return max(count, 2)           # at least 2 for unrecognised responses


def _enumerate_serials() -> list[str]:
    """Return serial numbers for all connected PS4000A devices."""
    count      = ctypes.c_int16(0)
    serial_buf = ctypes.create_string_buffer(256)
    serial_len = ctypes.c_int16(256)
    status = ps.ps4000aEnumerateUnits(
        ctypes.byref(count), serial_buf, ctypes.byref(serial_len)
    )
    if status != 0 or count.value == 0:
        return []
    raw = serial_buf.value.decode('utf-8', errors='replace').strip()
    return [s.strip() for s in raw.split(',') if s.strip()]


def _open_unit_by_serial(chandle, serial: str) -> bool:
    """Open the scope with this serial number. True on success."""
    return _open_with_retry(chandle, serial)


def FindPicoScope() -> list:
    """
    Probe for connected PicoScope 4000A devices.

    Returns a list of dicts compatible with VibeSensor(**dev), one entry per
    detected unit.  Returns an empty list if no scope is found (does not raise).
    """
    if not PICOSDK_AVAILABLE:
        log.warning('FindPicoScope: PicoSDK driver unavailable (%s) — no hardware devices '
                    'will be reported; use the simulated sensor', _PICOSDK_IMPORT_ERROR)
        return []

    serials = _enumerate_serials()
    if not serials:
        # Fall back to open-any if enumeration yields nothing (driver quirk on first plug-in)
        chandle = ctypes.c_int16()
        if not _open_unit(chandle):
            log.info('FindPicoScope: no scope detected')
            return []
        buf      = ctypes.create_string_buffer(32)
        req_size = ctypes.c_int16(0)
        ps.ps4000aGetUnitInfo(chandle, buf, ctypes.c_int16(32),
                              ctypes.byref(req_size), ctypes.c_uint32(_PICO_BATCH_AND_SERIAL))
        serials = [buf.value.decode('utf-8', errors='replace').strip()]
        ps.ps4000aCloseUnit(chandle)

    devices = []
    for serial in serials:
        chandle = ctypes.c_int16()
        if not _open_unit_by_serial(chandle, serial):
            log.warning(f'FindPicoScope: could not open {serial}, skipping')
            continue

        def _query_info(info_id: int) -> str:
            buf      = ctypes.create_string_buffer(32)
            req_size = ctypes.c_int16(0)
            ps.ps4000aGetUnitInfo(chandle, buf, ctypes.c_int16(32),
                                  ctypes.byref(req_size), ctypes.c_uint32(info_id))
            return buf.value.decode('utf-8', errors='replace').strip()

        model  = _query_info(_PICO_VARIANT_INFO)
        num_ch = _probe_channel_count(chandle)
        ps.ps4000aCloseUnit(chandle)
        log.info(f'FindPicoScope: found PicoScope {model} s/n {serial} ({num_ch} ch)')

        devices.append({
            'device_id':     'ps4000a',
            'model_name':    f'PicoScope {model}',
            'serial_number': serial,
            'build_date':    datetime.now(),
            'format_id':     0,
            'num_channels':  num_ch,
            'sensitivity':   [1.0] * num_ch,   # raw voltage pass-through
            'scale':         [1.0] * num_ch,   # ADC→mV handled inside PicoScopeStream
            'unit':          ['mV'] * num_ch,
        })

    return devices


# Anti-alias kernel: Kaiser-windowed FIR, -111.7 dB worst stopband at q=4.
# Not scipy's default Hamming kernel (-60 dB measured). Evidence:
# CONTRIBUTING.md, "E2. Anti-alias kernel".
_AA_STOPBAND_DB: float = 100.0
_AA_TRANSITION_FRAC: float = 0.20


# ADC counts -> mV. Do not use picosdk.functions.adc2mV: it is a per-sample
# Python loop, 201x to 382x slower, and it runs with the GIL held inside the
# driver callback. Keep the operation order (x * vRange / maxADC). It is
# bit-identical to adc2mV, and tests/test_adc_conversion.py checks it. The range
# table is a copy of the picosdk table, so the conversion works without the SDK.
# Evidence: CONTRIBUTING.md, "E3. ADC-to-mV conversion".
_CHANNEL_INPUT_RANGES_MV = (10, 20, 50, 100, 200, 500, 1000, 2000,
                            5000, 10000, 20000, 50000, 100000, 200000)


def _adc_to_mv(chunk_adc: np.ndarray, voltage_range: int, max_adc: int) -> np.ndarray:
    """Vectorised ADC counts -> mV. Bit-identical to picosdk's adc2mV."""
    v_range = _CHANNEL_INPUT_RANGES_MV[voltage_range]
    return np.asarray(chunk_adc, dtype=np.int16).astype(np.float64) * v_range / max_adc


@functools.lru_cache(maxsize=8)
def _antialias_taps(factor: int) -> np.ndarray:
    """Kaiser-windowed FIR decimation kernel for an integer decimation factor.

    Cached: the design depends only on `factor`, and a stream re-runs this on
    every block.
    """
    nyq_out = 0.5 / factor                      # normalised to the raw rate
    f_pass  = nyq_out * (1.0 - _AA_TRANSITION_FRAC)
    ntaps, beta = scipy.signal.kaiserord(_AA_STOPBAND_DB, (nyq_out - f_pass) * 2)
    ntaps |= 1                                  # odd -> exact linear phase
    cutoff = (f_pass + nyq_out) / 2.0
    return scipy.signal.firwin(ntaps, cutoff * 2, window=('kaiser', beta))


class StreamDecimator:
    """Anti-alias filter and decimate a stream of (N, channels) raw blocks.

    The output equals one continuous `antialias_decimate` run over the whole
    stream, delayed by `delay` output samples. Each block carries the last raw
    samples of the block before it as history, so the filter never reads the
    zeros outside a block. A per-block filter is wrong at about 29 samples at
    each block edge: 3.5 V on a -10 V DC input. Evidence: CONTRIBUTING.md,
    "E24. Anti-alias continuity across blocks".

    At the first block, and after `reset()`, the history is the first sample of
    the block repeated, so a DC input is exact from the first output sample.
    Each block must hold a whole multiple of `factor` raw samples.
    """

    def __init__(self, factor: int):
        if factor < 2:
            raise ValueError(f'StreamDecimator needs a factor of 2 or more, got {factor}')
        self.factor = int(factor)
        self._taps = _antialias_taps(self.factor)
        half_len = (self._taps.size - 1) // 2
        # History length: the whole filter support (L - 1 = 2 * half_len), and
        # aligned so that each output falls on raw index k * factor + half_len,
        # the centre that resample_poly uses.
        self._hist_len = 2 * half_len + (-(2 * half_len) - half_len) % self.factor
        self._first_out = -(-self._hist_len // self.factor)   # ceil(H / f)
        self.delay = half_len // self.factor
        self._history: 'np.ndarray | None' = None

    def reset(self) -> None:
        """Start a new signal: the next block gets edge-value history."""
        self._history = None

    def process(self, raw_block: np.ndarray) -> np.ndarray:
        """Decimate one (N, channels) raw block to N / factor output samples."""
        n_raw = raw_block.shape[0]
        if n_raw % self.factor:
            raise ValueError(f'block of {n_raw} samples is not a multiple of {self.factor}')
        if self._history is None:
            self._history = np.repeat(raw_block[:1], self._hist_len, axis=0)
        ext = np.concatenate([self._history, raw_block], axis=0)
        self._history = ext[-self._hist_len:].copy()
        out = scipy.signal.upfirdn(self._taps, ext, up=1, down=self.factor, axis=0)
        return out[self._first_out:self._first_out + n_raw // self.factor]


def antialias_decimate(raw_block: np.ndarray, factor: int) -> np.ndarray:
    """Anti-alias filter + decimate a (N, channels) raw block by an integer factor.

    Linear-phase polyphase FIR (see _antialias_taps): no group-delay
    distortion, and no forward/backward pass that doubles the effective order.
    At factor=1 the block is returned unchanged, without an anti-alias filter;
    PicoScopeStream._choose_osr logs a warning in that case.
    """
    if factor <= 1:
        return raw_block
    return scipy.signal.resample_poly(
        raw_block, 1, factor, axis=0, window=_antialias_taps(factor)
    )


class PicoScopeStream:
    """Stream the enabled channels of one PS4000A on a background poll thread.

    Same interface as SimulatedSensor: `active`, `start()`, `stop()`, and
    `close()` (call it after `stop()`). The callback gets one dict for each
    `raw_blocksize` samples per channel, in mV, at the achieved raw rate.
    After 5 s without data the poll thread takes the scope as lost and opens a
    new handle, for up to config.device_wait_s (None = no limit).
    `lost_since` is set while it waits. When it gives up, `fault` holds the
    reason and `active` goes False.

    A lost handle gets no driver call: Stop or CloseUnit on it can crash the
    process (SIGSEGV), and a try/except cannot catch that. An idle handle is
    checked with PingUnit before use. One lock serialises every driver call.
    Evidence: CONTRIBUTING.md, "E21. Device loss".
    `degraded` is True while the delivered rate stays below 90 % of the
    requested rate. ADC overflow is logged once per channel until it stops.
    """

    def __init__(self, config, callback, serial: str = '', siggen_config: dict | None = None):
        """Prepare the stream. `start()` opens the device.

        config: AcquisitionSettings. Uses raw_samplerate, raw_blocksize,
          enabled_channels, coupling_for() and voltage_range_for().
        callback: DataCollector.receive_data; called once for each block.
        serial: the device to open. '' opens the first device found.
        siggen_config: optional AWG settings, applied on each start(): freq_hz,
          pktopk_uv, offset_uv, wave_type (default 'PS4000A_SINE').
        """
        self.config        = config
        self._serial       = serial
        self._app_callback = callback
        self._siggen_config = siggen_config

        self._chandle      = ctypes.c_int16()
        self._maxADC       = ctypes.c_int16()
        self._active       = False
        self._device_open  = False
        self._stop_event   = threading.Event()
        self._thread: threading.Thread | None = None
        # One thread in the driver at a time (start, stop, close, poll, recovery).
        self._driver_lock  = threading.RLock()
        # The C callback of the current handle; made in _start_streaming.
        self._c_callback = None
        # Handles this stream abandoned (the process registry is _ABANDONED).
        self._abandoned: list[ctypes.c_int16] = []
        # Why the stream stopped by itself; None while it runs or after a stop().
        self.fault: str | None = None
        # time.monotonic() of the loss while a recovery waits, else None.
        self.lost_since: float | None = None
        # The first block after a recovery is marked 'gap' (see _streaming_callback).
        self._gap_pending = False
        # Non-OK poll statuses already logged (once for each value).
        self._poll_status_logged: set[int] = set()

        # The ADC runs at effective_osr x raw_samplerate; the callback path
        # filters and decimates back to raw_samplerate. See _choose_osr.
        self._effective_osr = self._choose_osr(config.raw_samplerate)

        # One rolling driver buffer per enabled channel
        self._enabled_channels: list[int] = list(config.enabled_channels)
        self._driver_buffers: dict[int, np.ndarray] = {
            ch: np.zeros(_DRIVER_BUFFER_SAMPLES, dtype=np.int16)
            for ch in self._enabled_channels
        }

        # 2-D accumulator: shape (acc_size, N) — one column per enabled channel.
        # Sized in raw (oversampled) samples — see _effective_osr above.
        N = len(self._enabled_channels)
        self._accumulator   = np.zeros((config.raw_blocksize * self._effective_osr * 2, N),
                                       dtype=np.float64)
        self._acc_ptr       = 0
        # rel_time of each block counts from the arrival of the first block
        # of the stream: that block has rel_time 0. Set by the first block
        # after start(); a recovery keeps it, so a gap shows as a jump.
        self._time_zero: float | None = None
        self._decimator     = (StreamDecimator(self._effective_osr)
                               if self._effective_osr > 1 else None)

        # Achieved raw rate after decimation, reported downstream (DataCollector,
        # VibeSample, HDF5). Set from the driver readback in _start_streaming.
        self._actual_samplerate = config.raw_samplerate
        # Achieved oversampled ADC rate. Internal only (rate watchdog).
        self._actual_raw_samplerate = config.raw_samplerate * self._effective_osr
        # Watchdog: updated by _streaming_callback whenever data arrives
        self._last_data_time    = 0.0
        # Channels already warned about overflow this stream; cleared on start/recover
        self._overflow_warned: set[int] = set()
        # Overflow bits are latched across the accumulation window: a callback
        # can raise overflow without completing a block, and that clipping
        # still corrupts the block it lands in. Cleared when a block is emitted.
        self._overflow_latch: int = 0

        # Streaming-rate watchdog state (detects sustained under-delivery —
        # see _poll_loop and _streaming_callback).
        self._rate_window_samples = 0
        self._rate_window_start   = 0.0
        self._rate_last_check     = 0.0
        self._rate_bad_windows    = 0
        self.degraded: bool = False
        self.effective_samplerate: float = 0.0

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    @property
    def active(self) -> bool:
        return self._active

    def start(self):
        """Open the scope if necessary, configure it and start the poll thread.

        Raises RuntimeError when the scope cannot be opened or started.
        """
        if self._active:
            log.warning('PicoScopeStream.start() called while already active')
            return
        if self._thread is not None and self._thread.is_alive():
            # A stop() that timed out: the old thread is still in the driver.
            raise RuntimeError('PicoScope: the previous poll thread is still in the driver; '
                               'restart the program')

        with self._driver_lock:
            self.fault = None
            # An idle handle can be lost (unplugged while stopped). Check it
            # first: a failed start must not lead to CloseUnit on a lost handle.
            if self._device_open and not self._handle_responds():
                self._abandon_handle('it does not respond after an idle period')
            self._open_device()
            try:
                self._configure_channel()
                self._setup_siggen()
                self._start_streaming()
            except Exception:
                if not self._handle_responds():
                    self._abandon_handle('the start failed and it does not respond')
                raise

        self._reset_stream_state()
        self._overflow_warned = set()   # reset per-channel overflow inhibit on each stream start
        self._time_zero = None
        self._poll_status_logged = set()

        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True,
                                        name='PicoScopeStream-poll')
        self._active = True
        self._thread.start()
        log.debug('PicoScopeStream started')

    def stop(self):
        """Stop the poll thread, then stop the scope if it is still present.

        Waits for the poll thread to leave the driver, also during a recovery.
        A handle with no data for _FRESH_DATA_S is not stopped but abandoned:
        Stop on a lost handle can crash the process.
        """
        if not self._active:
            log.warning('PicoScopeStream.stop() called while not active')
            return

        t_stop = time.monotonic()
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=_STOP_JOIN_S)
            if self._thread.is_alive():
                log.error(f'PicoScopeStream: poll thread still in the driver after '
                          f'{_STOP_JOIN_S:.0f} s; its handle is abandoned')
                self._active = False
                self._abandon_handle('the poll thread did not exit')
                return

        self._active = False
        # Read after the join: a recovery that finished during it streams on a
        # new handle with fresh data, and that handle must be stopped.
        data_age_s = t_stop - self._last_data_time
        with self._driver_lock:
            if not self._device_open:
                pass                    # recovery abandoned the handle: nothing to stop
            elif data_age_s > _FRESH_DATA_S:
                self._abandon_handle(f'no data for {data_age_s:.1f} s before the stop')
            else:
                status = ps.ps4000aStop(self._chandle)
                if status != PICO_OK:
                    log.warning(f'PicoScopeStream: ps4000aStop: {status_name(status)}')
        log.debug('PicoScopeStream stopped')

    def close(self):
        """Stop, then close the scope if the handle responds; else abandon it."""
        if self._active:
            self.stop()
        with self._driver_lock:
            if self._device_open:
                if self._handle_responds():
                    status = ps.ps4000aCloseUnit(self._chandle)
                    if status != PICO_OK:
                        log.warning(f'PicoScopeStream: ps4000aCloseUnit: {status_name(status)}')
                    self._device_open = False
                else:
                    self._abandon_handle('it does not respond at close')
        log.debug('PicoScopeStream closed')

    # ------------------------------------------------------------------
    # Handle state
    # ------------------------------------------------------------------

    def _handle_responds(self) -> bool:
        """PingUnit on an idle handle: PICO_OK only for a present, owned scope.

        Not while streaming: then PingUnit returns PICO_BUSY on a good scope.
        Evidence: CONTRIBUTING.md, "E21. Device loss".
        """
        status = ps.ps4000aPingUnit(self._chandle)
        if status != PICO_OK:
            log.warning(f'PicoScopeStream: handle {self._chandle.value} PingUnit: '
                        f'{status_name(status)}')
            return False
        return True

    def _abandon_handle(self, reason: str) -> None:
        """Stop using the current handle, with no driver call on it.

        Its buffers and callback stay referenced. The next open makes a new
        handle with new buffers and a new callback.
        """
        self._abandoned.append(self._chandle)
        _ABANDONED.append(self._chandle)
        _RETIRED.append((self._chandle, self._driver_buffers, self._c_callback))
        log.warning(f'PicoScopeStream: handle {self._chandle.value} abandoned: {reason}. '
                    f'No driver call uses it again '
                    f'({len(_ABANDONED)}/{_MAX_ABANDONED_HANDLES} abandoned in this process).')
        self._chandle = ctypes.c_int16()
        self._driver_buffers = {
            ch: np.zeros(_DRIVER_BUFFER_SAMPLES, dtype=np.int16)
            for ch in self._enabled_channels
        }
        self._c_callback = None
        self._device_open = False

    def _check_abandoned_limit(self) -> None:
        if len(_ABANDONED) >= _MAX_ABANDONED_HANDLES:
            raise RuntimeError(
                f'PicoScope lost {len(_ABANDONED)} times in this process; '
                f'restart the program')

    def _reset_stream_state(self) -> None:
        """Fresh accumulator and watchdogs, for a start or a recovery."""
        N = len(self._enabled_channels)
        self._acc_ptr         = 0
        self._accumulator     = np.zeros(
            (self.config.raw_blocksize * self._effective_osr * 2, N), dtype=np.float64)
        self._last_data_time  = time.monotonic()
        self._overflow_latch  = 0
        self._rate_window_samples = 0
        self._rate_window_start   = time.monotonic()
        self._rate_last_check     = time.monotonic()
        self._rate_bad_windows    = 0
        self.degraded              = False
        self.effective_samplerate  = 0.0
        # A new decimator for each start and recovery: the first block after
        # it is a new signal, and its history must not come from the old one.
        self._decimator = (StreamDecimator(self._effective_osr)
                           if self._effective_osr > 1 else None)

    # ------------------------------------------------------------------
    # Device setup (called from start() and _try_recover())
    # ------------------------------------------------------------------

    # PS4000A device-resolution enum values (PS4000A_DEVICE_RESOLUTION).
    # picosdk does not expose these as a named dict for the 4000A family;
    # the values match PICO_DEVICE_RESOLUTION in PicoDeviceEnums.py.
    _RES_8BIT  = 0
    _RES_12BIT = 1
    _RES_14BIT = 2
    _RES_16BIT = 4
    _RES_BITS  = {0: 8, 1: 12, 2: 14, 4: 16}

    def _open_device(self):
        if self._device_open:
            return
        self._check_abandoned_limit()
        if not _open_with_retry(self._chandle, self._serial):
            name = f'PicoScope {self._serial}' if self._serial else 'PicoScope'
            raise RuntimeError(f'{name} not connected: could not open it '
                               f'after {_MAX_OPEN_ATTEMPTS} attempts')
        self._after_open()

    def _after_open(self):
        """Read maxADC and set the resolution on a handle that just opened."""
        self._device_open = True
        assert_pico_ok(ps.ps4000aMaximumValue(self._chandle,
                                               ctypes.byref(self._maxADC)))
        log.debug(f'PicoScope opened (handle {self._chandle.value}), '
                  f'maxADC={self._maxADC.value}')
        self._set_max_resolution()

    def _set_max_resolution(self):
        """Set the highest ADC resolution for the enabled channel count.

        Programmer's guide §3.69: 16-bit for 1 channel, 14-bit for up to 4,
        12-bit for up to 8, 8-bit always. On other failures, try the next lower
        resolution. The 4824 has fixed 12-bit hardware and returns
        PICO_NOT_SUPPORTED_BY_THIS_DEVICE. maxADC stays 32767 at every
        resolution, so _adc_to_mv() needs no new _maxADC.
        """
        n_ch = len(self._enabled_channels)
        if n_ch <= 1:
            candidates = [self._RES_16BIT, self._RES_14BIT, self._RES_12BIT, self._RES_8BIT]
        elif n_ch <= 4:
            candidates = [self._RES_14BIT, self._RES_12BIT, self._RES_8BIT]
        else:
            candidates = [self._RES_12BIT, self._RES_8BIT]

        for res in candidates:
            raw = ps.ps4000aSetDeviceResolution(self._chandle, ctypes.c_int32(res))
            if raw == 0:   # PICO_OK
                log.info(f'PicoScope resolution: {self._RES_BITS[res]}-bit '
                         f'({n_ch} channel(s) enabled)')
                return
            if raw == PICO_NOT_SUPPORTED_BY_THIS_DEVICE:
                # Device has fixed resolution (e.g. 4824 is always 12-bit)
                res_out = ctypes.c_int32()
                ps.ps4000aGetDeviceResolution(self._chandle, ctypes.byref(res_out))
                native = self._RES_BITS.get(res_out.value, '?')
                log.info(f'PicoScope resolution: {native}-bit fixed '
                         f'(SetDeviceResolution not supported by this variant)')
                return
            log.debug(f'PicoScope: {self._RES_BITS[res]}-bit resolution rejected '
                      f'(status={raw:#x}), trying lower')

        log.warning('PicoScope: could not set any resolution — using hardware default')

    def _configure_channel(self):
        # PS4000A channel enum values equal channel indices: A=0, B=1, …, H=7.
        # The picosdk dict uses a *tuple* key for channel E:
        #   ('PS4000A_CHANNEL_E', 'PS4000A_MAX_4_CHANNELS') → 4
        # so ps.PS4000A_CHANNEL['PS4000A_CHANNEL_E'] raises KeyError even on an
        # 8-channel scope.  Using the index directly as the enum value is safe and
        # avoids the lookup entirely.

        for i in range(8):
            ch_id = i  # PS4000A_CHANNEL_{A..H} == 0..7 by definition
            coupling_key = ('PS4000A_AC' if self.config.coupling_for(i) == 'AC'
                            else 'PS4000A_DC')
            coupling = ps.PS4000A_COUPLING[coupling_key]
            if i in self._enabled_channels:
                try:
                    assert_pico_ok(ps.ps4000aSetChannel(
                        self._chandle, ch_id,
                        1,                               # enabled
                        coupling,
                        self.config.voltage_range_for(i),
                        0.0,
                    ))
                    log.debug(f'Channel {chr(65+i)} enabled: {coupling_key}, '
                              f'range index={self.config.voltage_range_for(i)}')
                except Exception:
                    # Hardware rejected this channel — scope doesn't have it.
                    # Remove from _enabled_channels so _start_streaming skips it.
                    log.debug(f'Channel {chr(65+i)} not available on this scope variant')
                    self._enabled_channels = [
                        ch for ch in self._enabled_channels if ch != i
                    ]
                    break
            else:
                # Disable unused channels — range index 7 (±2V) is nominal
                try:
                    assert_pico_ok(ps.ps4000aSetChannel(
                        self._chandle, ch_id, 0,
                        ps.PS4000A_COUPLING['PS4000A_DC'], 7, 0.0,
                    ))
                except Exception:
                    # Scope may not have this many channels; ignore gracefully
                    break

    def _setup_siggen(self):
        """Start the built-in signal generator if siggen_config was provided."""
        cfg = self._siggen_config
        if cfg is None:
            return
        wave_type_key = cfg.get('wave_type', 'PS4000A_SINE')
        assert_pico_ok(ps.ps4000aSetSigGenBuiltIn(
            self._chandle,
            int(cfg.get('offset_uv', 0)),
            int(cfg['pktopk_uv']),
            ps.PS4000A_WAVE_TYPE[wave_type_key],
            float(cfg['freq_hz']),
            float(cfg['freq_hz']),
            0, 1,
            ps.PS4000A_SWEEP_TYPE['PS4000A_UP'],
            0, 0, 0,
            ps.PS4000A_SIGGEN_TRIG_TYPE['PS4000A_SIGGEN_RISING'],
            ps.PS4000A_SIGGEN_TRIG_SOURCE['PS4000A_SIGGEN_NONE'],
            ctypes.c_int16(0),
        ))
        log.debug(f'PicoScope siggen started: {cfg["freq_hz"]} Hz, '
                  f'{cfg["pktopk_uv"]} µV pk-pk')

    def _start_streaming(self):

        # Register a rolling buffer for each enabled channel.
        # Use ch directly as the channel enum value (A=0, B=1, …, H=7);
        # avoids the string-key lookup that fails for channel E on picosdk
        # (which uses a tuple alias key instead of a plain string for E).
        for ch in self._enabled_channels:
            assert_pico_ok(ps.ps4000aSetDataBuffers(
                self._chandle,
                ch,                              # PS4000A_CHANNEL_{A..H} == 0..7
                self._driver_buffers[ch].ctypes.data_as(ctypes.POINTER(ctypes.c_int16)),
                None,                            # no min buffer
                _DRIVER_BUFFER_SAMPLES,
                0,                               # memory segment
                ps.PS4000A_RATIO_MODE['PS4000A_RATIO_MODE_NONE'],
            ))

        # Oversampled ADC rate, so that the anti-alias filter has content
        # above the raw-rate Nyquist to remove. Bounded by STREAMING_CEILING_HZ.
        raw_samplerate = self.config.raw_samplerate * self._effective_osr

        # Request the interval in ns, snapped to the nearest point of the
        # _TIMEBASE_NS grid, then rounded up to whole ns. The driver floors a
        # request to the grid, so a plain round(1e9 / fs) lands one point high.
        # At osr=3 this requests 13025 ns: 25591.81 Hz after decimation, -320 ppm,
        # the closest reachable rate. Evidence: CONTRIBUTING.md, "E4. Sample-clock grid".
        target_ns = 1e9 / raw_samplerate
        grid_ns   = round(target_ns / _TIMEBASE_NS) * _TIMEBASE_NS
        sample_interval_ns = ctypes.c_int32(max(1, math.ceil(grid_ns)))

        if self._c_callback is None:
            # One callback for each handle. _abandon_handle keeps the old one.
            self._c_callback = ps.StreamingReadyType(self._streaming_callback)

        assert_pico_ok(ps.ps4000aRunStreaming(
            self._chandle,
            ctypes.byref(sample_interval_ns),
            ps.PS4000A_TIME_UNITS['PS4000A_NS'],
            0,                               # maxPreTriggerSamples
            self.config.raw_blocksize * 4,       # maxPostTriggerSamples — driver buffer budget; autoStop=0 streams continuously regardless
            0,                               # autoStop = 0  → continuous
            1,                               # downsampleRatio
            ps.PS4000A_RATIO_MODE['PS4000A_RATIO_MODE_NONE'],
            _DRIVER_BUFFER_SAMPLES,
        ))

        # The driver writes the interval it really used into sample_interval_ns.
        # Everything downstream uses that value. Keep the rate a float: an int
        # loses the ns resolution.
        actual_ns = sample_interval_ns.value
        actual_raw_fs = 1e9 / actual_ns if actual_ns > 0 else float(raw_samplerate)
        if abs(actual_raw_fs - raw_samplerate) > 0.5:
            log.debug(f'PicoScope actual raw sample rate: {actual_raw_fs:.2f} Hz '
                      f'(requested {raw_samplerate} Hz, osr={self._effective_osr}, '
                      f'interval {actual_ns} ns)')
        self._actual_raw_samplerate = actual_raw_fs
        self._actual_samplerate = self._report_samplerate(actual_raw_fs)

    @staticmethod
    def _choose_osr(samplerate: float) -> int:
        """Return the oversampling ratio for the raw rate `samplerate` (Hz).

        The ratio is floor(STREAMING_CEILING_HZ / samplerate), capped at
        OSR_TARGET: 3 at 25600 Hz. Below 2 it returns 1, which means no
        anti-alias filter, and logs a warning.
        Evidence: CONTRIBUTING.md, "E6. Oversampling ratio".
        """
        osr = int(math.floor(STREAMING_CEILING_HZ / float(samplerate)))
        osr = min(OSR_TARGET, osr)
        if osr < 2:
            log.warning(
                'ANTI-ALIAS DISABLED: sample rate %g Hz leaves no headroom under '
                'the %d Hz safe streaming ceiling for even 2x oversampling. '
                'Frequencies above %g Hz will alias into the displayed band and '
                'cannot be distinguished from real signal. Lower RAW_SAMPLERATE_HZ '
                '(sample.py).',
                samplerate, STREAMING_CEILING_HZ, samplerate / 2.0,
            )
            return 1
        return osr

    def _report_samplerate(self, actual_raw_fs: float) -> float:
        """Return the achieved raw rate after decimation, in Hz (a float).

        This is actual_raw_fs / osr, not config.raw_samplerate. Every frequency
        axis downstream is built from it. Do not round it.
        Evidence: CONTRIBUTING.md, "E5. Report the achieved rate".
        """
        return float(actual_raw_fs) / float(self._effective_osr)

    # ------------------------------------------------------------------
    # Streaming callback + poll loop (run on background thread)
    # ------------------------------------------------------------------

    def _streaming_callback(self, handle, noOfSamples, startIndex, overflow,
                            triggerAt, triggered, autoStop, param):
        """Called synchronously from ps4000aGetStreamingLatestValues."""
        if noOfSamples == 0:
            return

        # Watchdog heartbeat
        self._last_data_time = time.monotonic()

        # Streaming-rate watchdog: accumulate raw samples actually delivered
        # by the driver this callback, independent of the accumulator/decimate
        # accounting below — this measures raw hardware delivery, not
        # decimated output. Checked periodically in _poll_loop.
        self._rate_window_samples += noOfSamples

        # Latch overflow for the block in accumulation. A callback that does not
        # complete a block can still report clipping, and that block must be
        # flagged.
        self._overflow_latch |= int(overflow)

        # Log ADC overflow once per channel. `overflow` is a bitmask: bit n is
        # channel n. Run this loop on every callback, not only when overflow is
        # set: the inhibit clears only on a callback where the bit is 0.
        for ch in self._enabled_channels:
            clipping = bool(overflow & (1 << ch))
            if clipping and ch not in self._overflow_warned:
                log.warning(
                    f'PicoScopeStream: ADC overflow on Channel {chr(65 + ch)}'
                )
                self._overflow_warned.add(ch)
            elif not clipping:
                # Clear the inhibit only when the channel has stopped clipping.
                # Otherwise the 1 ms poll writes hundreds of warnings each
                # second and rolls the rest of the log away.
                self._overflow_warned.discard(ch)

        # Convert ADC counts → mV for each enabled channel.
        # The driver treats the registered buffer as a circular ring, so
        # startIndex + noOfSamples may wrap past _DRIVER_BUFFER_SAMPLES.
        chunks_mv = []
        buf_size = _DRIVER_BUFFER_SAMPLES
        end_idx  = startIndex + noOfSamples
        with _profile.timed(_profile.USB_ADC2MV):
            for ch in self._enabled_channels:
                if end_idx <= buf_size:
                    chunk_adc = self._driver_buffers[ch][startIndex:end_idx].copy()
                else:
                    # Two-part read: tail of buffer + wrapped head
                    first  = self._driver_buffers[ch][startIndex:buf_size]
                    second = self._driver_buffers[ch][0:end_idx - buf_size]
                    chunk_adc = np.concatenate([first, second])

                chunks_mv.append(_adc_to_mv(
                    chunk_adc, self.config.voltage_range_for(ch), self._maxADC.value))

        N   = len(self._enabled_channels)
        end = self._acc_ptr + noOfSamples

        # Grow accumulator rows if needed. Sized in raw samples — bs below is
        # the raw (oversampled) block size needed before decimation.
        raw_bs = self.config.raw_blocksize * self._effective_osr
        if end > self._accumulator.shape[0]:
            new_rows = end + raw_bs
            grown = np.zeros((new_rows, N), dtype=np.float64)
            grown[:self._accumulator.shape[0]] = self._accumulator
            self._accumulator = grown

        for i, chunk_mv in enumerate(chunks_mv):
            self._accumulator[self._acc_ptr:end, i] = chunk_mv
        self._acc_ptr = end

        # Fire app callback for each complete raw block accumulated, decimated
        # down to config.raw_blocksize before being handed to the app callback.
        bs = raw_bs
        while self._acc_ptr >= bs:
            raw_block = self._accumulator[:bs, :].copy()   # shape (raw_bs, N)
            remainder = self._acc_ptr - bs
            self._accumulator[:remainder] = self._accumulator[bs:self._acc_ptr]
            self._acc_ptr = remainder

            # Anti-alias filter and decimate to raw_blocksize samples, with the
            # filter history carried from block to block. Downstream code does
            # not see the oversampling; 'samplerate' below is the achieved raw
            # rate. The output is 32 samples late (StreamDecimator.delay).
            with _profile.timed(_profile.USB_ANTIALIAS):
                block = (self._decimator.process(raw_block) if self._decimator
                         else raw_block)

            if self._time_zero is None:
                self._time_zero = self._last_data_time
            rel_time = self._last_data_time - self._time_zero
            # Consume the latch: it covers every callback that contributed to
            # this block, not just the one that happened to complete it.
            block_overflow = self._overflow_latch
            self._overflow_latch = 0
            status   = 'OVERFLOW' if block_overflow else 'OKAY'
            # The first block after a recovery starts a new signal: the
            # collector resets its filter state, and the frame is flagged.
            gap = self._gap_pending
            self._gap_pending = False

            samp = {
                'status':        status,
                'overflow_mask': int(block_overflow),  # bitmask: bit n set → Ch n clipped
                'rel_time':      rel_time,
                'timestamp':     datetime.now(),
                'unit':          ['mV'] * N,
                'channels':      list(self._enabled_channels),
                'data':          block,           # shape (raw_blocksize, N), mV
                'samplerate':    self._actual_samplerate,
                'degraded':      self.degraded or gap,
                'gap':           gap,
            }
            try:
                self._app_callback(samp)
            except Exception as e:
                log.error(f'PicoScopeStream: app callback error: {e}')

    def _try_recover(self) -> bool:
        """Recover from a lost scope by a new handle. True when streaming again.

        The old handle gets no driver call. Open by serial until the deadline:
        - PICO_OK: the scope re-enumerated; stream on the new handle.
        - PICO_HARDWARE_VERSION_NOT_SUPPORTED: the old handle still owns the
          scope (same USB node). Only then Stop and CloseUnit it, and open again.
        - other: the scope is not back yet; wait and try again.
        Returns False, with `fault` set, at config.device_wait_s or the
        abandoned-handle limit; also False, with no fault, when stop() was
        requested. Evidence: CONTRIBUTING.md, "E21. Device loss".
        """
        t_loss = time.monotonic()
        self.lost_since = t_loss
        try:
            return self._recover_from(t_loss)
        finally:
            self.lost_since = None

    def _recover_from(self, t_loss: float) -> bool:
        wait_s = self.config.device_wait_s
        deadline = t_loss + wait_s if wait_s else math.inf
        with self._driver_lock:
            self._abandon_handle('no data: the scope is taken as lost')
        log.warning('PicoScopeStream: waiting for the scope to come back '
                    + (f'(up to {wait_s:.0f} s)' if wait_s else '(no time limit)'))
        delay = _RECOVERY_POLL_MIN_S
        next_log = t_loss + _RECOVERY_LOG_EVERY_S
        statuses_seen: set[int] = set()
        while True:
            if len(_ABANDONED) >= _MAX_ABANDONED_HANDLES:
                return self._give_up(f'device lost {len(_ABANDONED)} times; '
                                     f'restart the program')
            if self._stop_event.wait(delay):
                log.info('PicoScopeStream: recovery cancelled by stop()')
                return False
            now = time.monotonic()
            if now >= deadline:
                return self._give_up(f'device lost: not back within {wait_s:.0f} s')
            if now >= next_log:
                next_log = now + _RECOVERY_LOG_EVERY_S
                log.warning(f'PicoScopeStream: still waiting for the scope, '
                            f'lost {(now - t_loss) / 60:.0f} min ago')
            delay = min(delay * 2, _RECOVERY_POLL_MAX_S)
            with self._driver_lock:
                status = _open_once(self._chandle, self._serial)
                if status == PICO_HARDWARE_VERSION_NOT_SUPPORTED and self._abandoned:
                    old = self._abandoned.pop()
                    _ABANDONED[:] = [h for h in _ABANDONED if h is not old]
                    self._release_owned_handle(old)
                    continue
                if status != PICO_OK:
                    if status not in statuses_seen:
                        statuses_seen.add(status)
                        log.info(f'PicoScopeStream: scope not back yet: {status_name(status)}')
                    continue
                try:
                    self._after_open()
                    self._configure_channel()
                    self._setup_siggen()
                    self._start_streaming()
                except Exception as e:
                    log.warning(f'PicoScopeStream: start on the new handle failed: {e}')
                    if self._handle_responds():
                        ps.ps4000aCloseUnit(self._chandle)
                        self._device_open = False
                    else:
                        self._abandon_handle('the start failed and it does not respond')
                    continue
            self._reset_stream_state()
            self._overflow_warned = set()
            self._gap_pending = True
            log.warning(f'PicoScopeStream: recovered on handle {self._chandle.value} '
                        f'{time.monotonic() - t_loss:.1f} s after the loss')
            return True

    def _release_owned_handle(self, old: ctypes.c_int16) -> None:
        """Stop and close a lost handle that still owns the scope (same USB node).

        Safe only in this case: the open of a new handle said so.
        """
        log.warning(f'PicoScopeStream: handle {old.value} still owns the scope; closing it')
        status = ps.ps4000aStop(old)
        log.info(f'PicoScopeStream: ps4000aStop(handle {old.value}): {status_name(status)}')
        status = ps.ps4000aCloseUnit(old)
        log.info(f'PicoScopeStream: ps4000aCloseUnit(handle {old.value}): {status_name(status)}')

    def _give_up(self, reason: str) -> bool:
        self.fault = reason
        log.error(f'PicoScopeStream: {reason}. Streaming stopped.')
        return False

    def _poll(self) -> int:
        with self._driver_lock:
            with _profile.timed(_profile.USB_POLL):
                return ps.ps4000aGetStreamingLatestValues(self._chandle, self._c_callback, None)

    def _note_poll_status(self, status: int) -> None:
        """Log each non-OK, non-BUSY poll status once. The poll still returns
        PICO_OK after a loss, so the silence watchdog is the loss detector."""
        if status_kind(status) == 'error' and status not in self._poll_status_logged:
            self._poll_status_logged.add(status)
            log.warning(f'PicoScopeStream: ps4000aGetStreamingLatestValues: '
                        f'{status_name(status)}')

    def _poll_loop(self):
        """Background thread: poll driver for new streaming data."""
        log.debug('PicoScopeStream poll loop started')

        while not self._stop_event.is_set():
            try:
                self._note_poll_status(self._poll())
            except Exception as e:
                log.error(f'PicoScopeStream: GetStreamingLatestValues error: {e}')
                self._last_data_time = -math.inf     # recover now

            # Watchdog: no callback data for a while means the scope is lost
            # (unplugged, power fault, internal reset).
            silent_s = time.monotonic() - self._last_data_time
            if silent_s > _WATCHDOG_TIMEOUT_S:
                log.error(f'PicoScopeStream: no data for {silent_s:.1f} s — '
                          f'device lost, starting recovery')
                if not self._try_recover():
                    self._active = False
                    break
                continue

            # Streaming-rate watchdog: detects sustained-but-not-silent
            # under-delivery (e.g. USB/bus bandwidth ceiling exceeded) — a
            # failure mode the silence watchdog above cannot see, since
            # callbacks keep firing regularly with status='OKAY' the whole
            # time. Deliberately does NOT call _try_recover() — see
            # _check_rate_degradation for why.
            self._check_rate_degradation()

            time.sleep(0.001)

        log.debug('PicoScopeStream poll loop exited')

    def _check_rate_degradation(self):
        """Every 2 s, compare the delivered ADC rate with the requested rate.

        The silence watchdog cannot see this fault: the driver can drop most
        samples and still call back with status 'OKAY' (see STREAMING_CEILING_HZ).
        This sets `degraded` but does not call _try_recover(), because a new
        connection does not add USB bandwidth.
        """
        now = time.monotonic()
        if now - self._rate_last_check < _RATE_CHECK_INTERVAL_S:
            return

        if self._rate_window_samples == 0:
            # No sample at all is a lost scope, not a bandwidth limit. The
            # silence watchdog owns that case.
            self.effective_samplerate = 0.0
            self._rate_window_start = now
            self._rate_last_check   = now
            return

        elapsed = now - self._rate_window_start
        effective_rate = self._rate_window_samples / elapsed if elapsed > 0 else 0.0
        self.effective_samplerate = effective_rate

        requested = self._actual_raw_samplerate
        ratio = effective_rate / requested if requested > 0 else 1.0

        if ratio < _RATE_DEGRADED_THRESHOLD:
            self._rate_bad_windows += 1
            if self._rate_bad_windows >= _RATE_DEGRADED_CONSECUTIVE and not self.degraded:
                self.degraded = True
                log.warning(
                    f'PicoScopeStream: streaming rate degraded — '
                    f'{effective_rate:.0f} Hz measured vs {requested:.0f} Hz requested '
                    f'({ratio:.0%}). This is a USB/bus bandwidth ceiling, not a '
                    f'device hang — NOT triggering recovery (reopening the device '
                    f'would not change available throughput).'
                )
        else:
            self._rate_bad_windows = 0
            if self.degraded:
                self.degraded = False
                log.info(
                    f'PicoScopeStream: streaming rate recovered — '
                    f'{effective_rate:.0f} Hz measured vs {requested:.0f} Hz requested '
                    f'({ratio:.0%})'
                )

        self._rate_window_samples = 0
        self._rate_window_start   = now
        self._rate_last_check     = now
