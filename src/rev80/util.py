import logging

import numpy as np

from rev80._paths import data_dir

# Plain stdlib logger: rev80/__init__.py imports this module, so importing
# rev80.get_logger here would be circular.
log = logging.getLogger(__name__)

# rev80/__init__.py does `from rev80.util import *`; __all__ is the public
# surface. Keep `data_dir` in it: gui.py and headless.py call
# `rev80.data_dir()`, and removing it fails at run time, not at import.
__all__ = [
    'data_dir',
    # Theme / colour
    'THEME_COLORS', 'hex_to_rgba',
    # Acquisition presets
    'MAXFREQ_PRESETS', 'BINSIZE_PRESETS', 'ISO_BAND_PRESETS',
    # Unit taxonomy
    'ACCELERATION_UNITS', 'VELOCITY_UNITS', 'DISPLACEMENT_UNITS', 'RAW_UNITS',
    'EU_OPTIONS', 'MODALITY_ORDER', 'UNIT_TO_SI',
    'modality_of', 'integration_steps',
    # Amplitude modes
    'AMPLITUDE_MODES', 'AMPLITUDE_SCALE', 'DEFAULT_AMPLITUDE_MODE',
    'amplitude_scale',
    # Channel roles
    'CHANNEL_ROLES', 'DEFAULT_CHANNEL_ROLE', 'CHANNEL_ROLE_LABELS',
    # Rotation rate units
    'ROTATION_UNITS', 'ROTATION_UNIT_LABELS', 'DEFAULT_ROTATION_UNIT',
    'rotation_scale', 'rotation_from_rpm',
    # Storage
    'SAVEDIR', 'EXT',
    # Monitor mode
    'MONITOR_INTERVAL_PRESETS', 'nearest_interval_preset',
    'ANOMALY_HOOK_LABELS', 'DEFAULT_ANOMALY_HOOK_TYPE', 'GUI_ANOMALY_HOOK_TYPES',
    'canonical_hook_type', 'hook_type_label', 'gui_hook_type',
    'DEFAULT_RMS_ALPHA', 'DEFAULT_SPEC_ALPHA',
    # Misc helpers
    'nextpow2', 'parse_sd_status',
    # Exceptions / registries
    'NoDevicesFound', 'FormatError', 'UI_Elements',
]

# ── GUI colour palette ──────────────────────────────────────────────────────
# All colours defined as hex strings (#RRGGBB).  Use hex_to_rgba() to convert
# to DearPyGui-compatible (R, G, B, A) tuples.
# Each hue has three variants: base, _LIGHT (+30 % brightness), _DARK (−30 %).

THEME_COLORS: dict = {
    # Status / signal colours
    'RED':           '#C03030',
    'RED_LIGHT':     '#E05858',
    'RED_DARK':      '#801818',
    'YELLOW':        '#C8A020',
    'YELLOW_LIGHT':  '#EAC040',
    'YELLOW_DARK':   '#8A6C10',
    'GREEN':         '#2A9040',
    'GREEN_LIGHT':   '#46C060',
    'GREEN_DARK':    '#186028',
    # Channel trace colours (match _CH_COLORS order in gui.py)
    'WHITE':         '#F0F0F0',
    'BLUE':          '#4A90E2',
    'ORANGE':        '#FFA500',
    'LIME':          '#64DC64',
    'CORAL':         '#FF5050',
    'CYAN':          '#64C8FF',
    'VIOLET':        '#C864FF',
    'GOLD':          '#FFFF64',
    'SILVER':        '#B4B4B4',
    # Neutral / UI chrome
    'BACKGROUND':    '#1E1E2E',
    'SURFACE':       '#2A2A3E',
    'SURFACE_ALT':   '#353550',   # every second card of an editor list
    'ON_SURFACE':    '#C8C8D8',
    'BORDER':        '#48485C',
    'MUTED':         '#787890',
}


def hex_to_rgba(hex_color: str, alpha: int = 255) -> tuple:
    """Convert a #RRGGBB hex string to a (R, G, B, A) tuple for DearPyGui."""
    h = hex_color.lstrip('#')
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


# ── Spectrum preset values (quick-pick selections in the GUI) ────────────────
# F_max presets, in Hz. F_max sets the display rate only; the maxfreq setter
# clamps it to what RAW_SAMPLERATE_HZ supports (10 kHz at 25600 Hz).
MAXFREQ_PRESETS = [2e2, 5e2, 1e3, 2e3, 5e3, 1e4]

# Declared-band presets for the overall, (fmin, fmax) in Hz. ISO 20816-3
# defines both bands; the standard gives the speed range for each. 'Full band' (the
# default, not in this dict) is the high-pass edge up to F_max.
ISO_BAND_PRESETS: dict[str, tuple[float, float]] = {
    'ISO 20816 (10-1000 Hz)':        (10.0, 1000.0),
    'ISO 20816 low speed (2-1000 Hz)': (2.0, 1000.0),
}
BINSIZE_PRESETS = [0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0]

# ── Unit taxonomy ──────────────────────────────────────────────────────────
# Each unit string encodes both the physical quantity (modality) and the
# measurement system.  'mV' is the raw pass-through unit (no physical dimension).

ACCELERATION_UNITS: frozenset = frozenset({'g', 'mm/s2', 'in/s2', 'mil/s2'})
VELOCITY_UNITS:     frozenset = frozenset({'mm/s', 'in/s', 'mil/s'})
DISPLACEMENT_UNITS: frozenset = frozenset({'mm', 'in', 'mil'})
RAW_UNITS:          frozenset = frozenset({'mV'})

EU_OPTIONS: list = [
    'mV',
    'g', 'mm/s2', 'in/s2', 'mil/s2',
    'mm/s', 'in/s', 'mil/s',
    'mm', 'in', 'mil',
]

# Amplitude normalization modes for frequency-domain display.
# Welch PSD with scaling='spectrum' yields power (RMS²).
#   RMS  = sqrt(spectrum)
#   0-P  = RMS * sqrt(2)
#   P-P  = 0-P * 2
# TODO: add 'PSD' (eu²/Hz) and 'ASD' (eu/√Hz) density modes.  These require
#   switching scipy.welch to scaling='density' and adjusting the amplitude
#   pipeline in DataCollector._view_of_sample() — do not mix spectrum and
#   density normalization in the same AMPLITUDE_SCALE lookup.
AMPLITUDE_MODES: list = ['RMS', '0-P', 'P-P']
AMPLITUDE_SCALE: dict = {
    'RMS': 1.0,
    '0-P': np.sqrt(2),
    'P-P': 2 * np.sqrt(2),
}

# Every call site normalises an unset mode with `or '0-P'` before looking it
# up, so '0-P' is the established default and is what an unrecognised mode
# must also resolve to.
DEFAULT_AMPLITUDE_MODE = '0-P'


# ---------------------------------------------------------------------------
# Channel roles
# ---------------------------------------------------------------------------
# Keep a tachometer channel out of the vibration path: a 5 % duty pulse train
# reads 1515 mV overall and kurtosis 15.94. Evidence: CONTRIBUTING.md,
# "E14. Tachometer" (E14.1).
# 'vibration' is the default, so a config without roles keeps its meaning.
CHANNEL_ROLES: tuple = ('vibration', 'tachometer')
DEFAULT_CHANNEL_ROLE: str = 'vibration'

# ---------------------------------------------------------------------------
# Rotation rate units
# ---------------------------------------------------------------------------
# Always show a shaft speed with its unit: 30 is a plausible RPM, Hz and rad/s.
# rad/s is angular frequency omega; its label carries both names.
# Scale factors are applied to the shaft rate in **rev/s**:
ROTATION_UNITS: tuple = ('RPM', 'Hz', 'rad/s', 'deg/s')
DEFAULT_ROTATION_UNIT: str = 'RPM'

_ROTATION_SCALE: dict = {
    'RPM':   60.0,
    'Hz':     1.0,
    'rad/s':  2.0 * np.pi,
    'deg/s': 360.0,
}

ROTATION_UNIT_LABELS: dict = {
    'RPM':   'RPM',
    'Hz':    'Hz',
    'rad/s': 'rad/s (\u03c9)',
    'deg/s': 'deg/s',
}


def rotation_scale(unit) -> float:
    """Multiplier from shaft rate in rev/s to `unit`.

    An unrecognised unit falls back to the default rather than propagating: a
    hand-edited config must not be able to invent a scale factor, which would
    silently rescale every rate the instrument reports.
    """
    return _ROTATION_SCALE.get(str(unit), _ROTATION_SCALE[DEFAULT_ROTATION_UNIT])


def rotation_from_rpm(rpm, unit) -> 'float | None':
    """Convert an RPM value to `unit`. None stays None.

    Shaft speed is RPM in memory and in every stored file. The unit is a
    display setting only.
    """
    if rpm is None:
        return None
    return float(rpm) / 60.0 * rotation_scale(unit)


CHANNEL_ROLE_LABELS: dict = {
    'vibration':  'Vibration',
    'tachometer': 'Tachometer',
}


def amplitude_scale(mode) -> float:
    """Return the amplitude scale factor for `mode`.

    An unknown mode logs a warning and returns the DEFAULT_AMPLITUDE_MODE
    factor. Use this function, not AMPLITUDE_SCALE.get(), so that the live
    and the reload paths use the same fallback.
    """
    try:
        return AMPLITUDE_SCALE[mode]
    except (KeyError, TypeError):
        log.warning("Unknown amplitude mode %r — falling back to %r (%.4g). "
                    "Expected one of %s.",
                    mode, DEFAULT_AMPLITUDE_MODE,
                    AMPLITUDE_SCALE[DEFAULT_AMPLITUDE_MODE], AMPLITUDE_MODES)
        return AMPLITUDE_SCALE[DEFAULT_AMPLITUDE_MODE]

# Modality ordering: acceleration=0, velocity=1, displacement=2
# n_steps = src_order - tgt_order
#   negative  → integrate  (e.g. acc→vel: 0-1=-1, one integration)
#   positive  → differentiate (e.g. vel→acc: 1-0=+1, one differentiation)
MODALITY_ORDER: dict = {'acceleration': 0, 'velocity': 1, 'displacement': 2}

# SI base values for each unit (m/s², m/s, m as appropriate)
# amp_scale = UNIT_TO_SI[src] / UNIT_TO_SI[tgt] applies across any
# integration/differentiation because the (2πf) factors cancel with the
# SI dimension shift.
UNIT_TO_SI: dict = {
    'g':      9.80665,          # m/s²
    'mm/s2':  1e-3,             # m/s²
    'in/s2':  0.0254,           # m/s²
    'mil/s2': 0.0254e-3,        # m/s²
    'mm/s':   1e-3,             # m/s
    'in/s':   0.0254,           # m/s
    'mil/s':  0.0254e-3,        # m/s
    'mm':     1e-3,             # m
    'in':     0.0254,           # m
    'mil':    0.0254e-3,        # m
    'mV':     1.0,              # dimensionless pass-through
}


def modality_of(unit: str) -> str:
    """Return 'acceleration'|'velocity'|'displacement'|'raw' for a unit string."""
    if unit in ACCELERATION_UNITS:
        return 'acceleration'
    if unit in VELOCITY_UNITS:
        return 'velocity'
    if unit in DISPLACEMENT_UNITS:
        return 'displacement'
    if unit in RAW_UNITS:
        return 'raw'
    raise ValueError(f'Unknown unit {unit!r}')


def integration_steps(source_unit: str, target_unit: str) -> int:
    """Number of frequency-domain operations needed to go from source to target.

    Negative = integrate  (e.g. acc→vel = -1, acc→disp = -2)
    Positive = differentiate  (e.g. vel→acc = +1)
    Zero     = pass-through (same modality, or either unit is mV)
    """
    if source_unit == target_unit:
        return 0
    src_mod = modality_of(source_unit)
    tgt_mod = modality_of(target_unit)
    if 'raw' in (src_mod, tgt_mod):
        return 0
    return MODALITY_ORDER[src_mod] - MODALITY_ORDER[tgt_mod]


SAVEDIR = data_dir()
EXT = '.h5'


def nextpow2(x:int) -> int:
    # calculate the next power of two above some number x
    return int( 2**np.ceil(np.log2(x)))

def parse_sd_status(sd_status):
    '''
    Parse sounddevice callbackflags objet to string
    
    :param sd_status: Sounddevice status object
    :type sd_status: sounddevice.CallbackFlags
    '''
    if not sd_status._flags:
        return 'OKAY'
    
    # Filters flags to build status string
    status = ' '.join([s for s in filter(lambda s: not s.startswith('_'), dir(sd_status)) if sd_status.__getattribute__(s)])
    if not status:
        return 'ERROR'
    return status


class NoDevicesFound(Exception):
    pass

class FormatError(Exception):
    pass

class UI_Elements:

    # ── Connection Status section ──────────────────────────────────────────
    DEVICE_STATUS      = 'DEVICE_STATUS'       # drawlist tag
    DEVICE_STATUS_RECT = 'DEVICE_STATUS_RECT'
    CONN_STATUS_TEXT   = 'CONN_STATUS_TEXT'    # "Connected" / "Not Connected"
    CONN_DEVICE_NAME   = 'CONN_DEVICE_NAME'    # device model name
    CONN_CHANNEL_SUMMARY = 'CONN_CHANNEL_SUMMARY'  # group for per-channel lines
    DEVICE_INFO_GROUP  = 'DEVICE_INFO_GROUP'   # dynamic device detail lines
    BTN_DEVICE_SETUP   = 'BTN_DEVICE_SETUP'
    BTN_CHANNELS_SETUP = 'BTN_CHANNELS_SETUP'
    BTN_SENSOR_SETUP   = 'BTN_SENSOR_SETUP'
    BTN_SIGGEN_SETUP   = 'BTN_SIGGEN_SETUP'

    # ── Spectrum Setup section ─────────────────────────────────────────────
    SPECTRUM_INFO_TEXT = 'SPECTRUM_INFO_TEXT'  # readonly multi-line text
    SPECTRUM_DEGRADED_WARNING = 'SPECTRUM_DEGRADED_WARNING'  # shown only when stream is rate-degraded
    BTN_SPECTRUM_SETUP = 'BTN_SPECTRUM_SETUP'
    BTN_CHARTS_SETUP   = 'BTN_CHARTS_SETUP'

    # ── Acquisition section ────────────────────────────────────────────────
    STREAM_STATUS      = 'STREAM_STATUS'       # drawlist tag
    STREAM_STATUS_RECT = 'STREAM_STATUS_RECT'
    ACQ_TOGGLE         = 'ACQ_TOGGLE'          # Stopped / Waiting / Running button
    ACQ_CAPTURE        = 'ACQ_CAPTURE'
    ACQ_AUTOSCALE      = 'ACQ_AUTOSCALE'       # fit all plot axes to data
    ACQ_CLEAR_CACHE    = 'ACQ_CLEAR_CACHE'     # wipe frame cache + trend
    CHANNELS_CARD      = 'CHANNELS_CARD'        # left-panel Channels card window
    CHANNELS_GEN_LINE  = 'CHANNELS_GEN_LINE'   # "Gen : wave : freq x amp" text
    ACQ_BROWSE_FIRST   = 'ACQ_BROWSE_FIRST'     # << oldest frame
    ACQ_BROWSE_PREV    = 'ACQ_BROWSE_PREV'     # < older frame
    ACQ_BROWSE_NEXT    = 'ACQ_BROWSE_NEXT'     # > newer frame
    ACQ_BROWSE_LAST    = 'ACQ_BROWSE_LAST'     # >> newest frame
    ACQ_BROWSE_LABEL   = 'ACQ_BROWSE_LABEL'    # "Frame" text
    ACQ_BROWSE_INPUT   = 'ACQ_BROWSE_INPUT'    # editable frame number N
    ACQ_BROWSE_TOTAL   = 'ACQ_BROWSE_TOTAL'    # "/ M" text, M = cache depth
    ACQ_BROWSE_HANDLERS = 'ACQ_BROWSE_HANDLERS'  # item handlers of the frame number

    # ── File Handling section ──────────────────────────────────────────────
    FILE_SAVE = 'FILE_SAVE'
    FILE_LOAD = 'FILE_LOAD'
    ACQ_NOTES = 'ACQ_NOTES'

    # ── Primary window ─────────────────────────────────────────────────────
    PRIMARY_WINDOW = 'primary_window'

    # ── Dialogs ────────────────────────────────────────────────────────────
    DLG_CONFIG           = 'DLG_CONFIG'
    CONFIG_TAB_BAR       = 'CONFIG_TAB_BAR'
    CONFIG_TAB_DEVICE    = 'CONFIG_TAB_DEVICE'
    CONFIG_TAB_CHANNELS  = 'CONFIG_TAB_CHANNELS'
    CONFIG_TAB_SENSORS   = 'CONFIG_TAB_SENSORS'
    CONFIG_TAB_ACQUISITION = 'CONFIG_TAB_ACQUISITION'
    CONFIG_TAB_SIGGEN    = 'CONFIG_TAB_SIGGEN'
    CONFIG_TAB_MONITOR   = 'CONFIG_TAB_MONITOR'
    # Tachometer tab -- owns the tach role and its calibration.
    CONFIG_TAB_TACH      = 'CONFIG_TAB_TACH'
    CONFIG_TAB_RUNOUT    = 'CONFIG_TAB_RUNOUT'
    # Charts tab -- edits the chart layout (gui_charts_tab.py).
    CONFIG_TAB_CHARTS    = 'CONFIG_TAB_CHARTS'
    CHARTS_TAB_TABLE_GROUP = 'CHARTS_TAB_TABLE_GROUP'
    CHARTS_TAB_USE_LIVE  = 'CHARTS_TAB_USE_LIVE'
    CHARTS_TAB_STATUS    = 'CHARTS_TAB_STATUS'
    CHARTS_TAB_SUBTABS   = 'CHARTS_TAB_SUBTABS'
    CHARTS_SUBTAB_CHARTS = 'CHARTS_SUBTAB_CHARTS'
    CHARTS_SUBTAB_PAGES  = 'CHARTS_SUBTAB_PAGES'
    # Pages sub-tab
    PAGES_LIST           = 'PAGES_LIST'          # the group of page selectables
    PAGES_ADD            = 'PAGES_ADD'
    DEVSETUP_REFRESH     = 'DEVSETUP_REFRESH'
    PAGES_REMOVE         = 'PAGES_REMOVE'
    PAGES_UP             = 'PAGES_UP'
    PAGES_DOWN           = 'PAGES_DOWN'
    PAGES_NAME           = 'PAGES_NAME'
    PAGES_PRESET         = 'PAGES_PRESET'
    PAGES_PREVIEW        = 'PAGES_PREVIEW'       # the copy of the selected page
    PAGES_UNPLACED       = 'PAGES_UNPLACED'      # the "Not on a page" text

    @staticmethod
    def pages_item(pid: str) -> str:
        """The selectable of a page in the page list."""
        return f'PAGES_ITEM_{pid}'

    @staticmethod
    def pages_frame(i: int) -> str:
        """The pane combo of frame `i` of the selected page."""
        return f'PAGES_FRAME_{i}'

    @staticmethod
    def charts_add(chart_type: str) -> str:
        """The "+ <type>" button of the Charts tab."""
        return f'CHARTS_TAB_ADD_{chart_type}'

    @staticmethod
    def charts_row(cid: str, part: str) -> str:
        """A widget of a Charts-tab row: 'row', 'remove', 'name', 'unit', 'mode', 'orbit0',
        'orbit1', 'swap', 'rpm', 'tach', 'avg', 'n' or 'window'."""
        return f'CHARTS_ROW_{cid}_{part.upper()}'

    @staticmethod
    def charts_row_ch(cid: str, ch: int) -> str:
        return f'CHARTS_ROW_{cid}_CH{ch}'
    TACH_CHANNEL         = 'TACH_CHANNEL'
    TACH_POLARITY        = 'TACH_POLARITY'
    TACH_THRESH_MODE     = 'TACH_THRESH_MODE'
    TACH_THRESH_MV       = 'TACH_THRESH_MV'
    TACH_MIN_AMPL_MV     = 'TACH_MIN_AMPL_MV'
    TACH_REFLECTOR_MM    = 'TACH_REFLECTOR_MM'
    TACH_PPR             = 'TACH_PPR'
    TACH_ROTATION_UNIT   = 'TACH_ROTATION_UNIT'
    TACH_PLOT            = 'TACH_PLOT'
    TACH_PLOT_X          = 'TACH_PLOT_X'
    TACH_PLOT_Y          = 'TACH_PLOT_Y'
    TACH_PLOT_WAVE       = 'TACH_PLOT_WAVE'
    TACH_PLOT_THRESH     = 'TACH_PLOT_THRESH'
    TACH_PLOT_EDGES      = 'TACH_PLOT_EDGES'
    TACH_READOUT         = 'TACH_READOUT'
    TACH_STREAM_BTN      = 'TACH_STREAM_BTN'
    TACH_WARN_BOX        = 'TACH_WARN_BOX'
    TACH_WARN_THEME      = 'TACH_WARN_THEME'
    # Runout tab (gui_runout.py)
    RUNOUT_CHANNEL       = 'RUNOUT_CHANNEL'
    RUNOUT_INTERVAL_MS   = 'RUNOUT_INTERVAL_MS'
    RUNOUT_START_BTN     = 'RUNOUT_START_BTN'
    RUNOUT_CLEAR_BTN     = 'RUNOUT_CLEAR_BTN'
    RUNOUT_STATUS        = 'RUNOUT_STATUS'
    RUNOUT_READOUT       = 'RUNOUT_READOUT'
    RUNOUT_PLOT          = 'RUNOUT_PLOT'
    RUNOUT_PLOT_X        = 'RUNOUT_PLOT_X'
    RUNOUT_PLOT_Y        = 'RUNOUT_PLOT_Y'
    RUNOUT_SERIES        = 'RUNOUT_SERIES'
    RUNOUT_MARKS         = 'RUNOUT_MARKS'
    # Result card of a tachometer channel: its rate.
    @staticmethod
    def ch_tach_group(ch: int) -> str:
        return f'CH{ch}_TACH_GROUP'

    @staticmethod
    def ch_tach_rate(ch: int) -> str:
        return f'CH{ch}_TACH_RATE'

    @staticmethod
    def ch_tach_detail(ch: int) -> str:
        return f'CH{ch}_TACH_DETAIL'
    TACH_QUALITY         = 'TACH_QUALITY'
    TACH_FLOOR           = 'TACH_FLOOR'
    TACH_PPR_WARN        = 'TACH_PPR_WARN'
    # Shaft-rate readout on the main display.
    RPM_TEXT             = 'RPM_TEXT'

    # Monitor Mode setup button + card (left panel)
    BTN_MONITOR_SETUP    = 'BTN_MONITOR_SETUP'
    BTN_MONITOR_BROWSE   = 'BTN_MONITOR_BROWSE'
    MONITOR_BURST_BTN    = 'MONITOR_BURST_BTN'
    MONITOR_BURST_STATUS = 'MONITOR_BURST_STATUS'   # drawlist
    MONITOR_BURST_RECT   = 'MONITOR_BURST_RECT'     # rectangle inside drawlist
    MONITOR_BURST_TEXT   = 'MONITOR_BURST_TEXT'     # "Xs remaining" text
    DLG_SESSION_BROWSER  = 'DLG_SESSION_BROWSER'
    MONITOR_CARD         = 'MONITOR_CARD'
    MONITOR_RECORD_BTN   = 'MONITOR_RECORD_BTN'
    MONITOR_RESET_BTN    = 'MONITOR_RESET_BTN'
    MONITOR_STATUS_TEXT  = 'MONITOR_STATUS_TEXT'

    # Monitor config dialog inputs
    MON_DLG_INTERVAL     = 'MON_DLG_INTERVAL'
    MON_DLG_PRE_BUFFER   = 'MON_DLG_PRE_BUFFER'
    MON_DLG_BURST_DUR    = 'MON_DLG_BURST_DUR'
    MON_DLG_OUTPUT_DIR   = 'MON_DLG_OUTPUT_DIR'
    MON_DLG_COMPRESS     = 'MON_DLG_COMPRESS'
    MON_DLG_ESTIMATE     = 'MON_DLG_ESTIMATE'

    # Anomaly detection config (Monitor config tab) — controls the EWMA-based
    # RMS / Spectral hooks. Fixed-level and cooldown triggers below have their
    # own independent enable switches.
    MON_ANOM_ENABLED      = 'MON_ANOM_ENABLED'
    MON_ANOM_HOOK         = 'MON_ANOM_HOOK'
    MON_ANOM_RMS_GROUP    = 'MON_ANOM_RMS_GROUP'
    MON_ANOM_RMS_PCT      = 'MON_ANOM_RMS_PCT'
    MON_ANOM_RMS_S        = 'MON_ANOM_RMS_S'
    MON_ANOM_RMS_EWMA_TIME  = 'MON_ANOM_RMS_EWMA_TIME'
    MON_ANOM_RMS_ALPHA_LABEL = 'MON_ANOM_RMS_ALPHA_LABEL'
    MON_ANOM_RMS_WARMUP   = 'MON_ANOM_RMS_WARMUP'
    MON_ANOM_RMS_UNIT     = 'MON_ANOM_RMS_UNIT'
    MON_ANOM_RMS_MODE     = 'MON_ANOM_RMS_MODE'
    MON_ANOM_SPEC_GROUP   = 'MON_ANOM_SPEC_GROUP'
    MON_ANOM_SPEC_PCT     = 'MON_ANOM_SPEC_PCT'
    MON_ANOM_SPEC_N       = 'MON_ANOM_SPEC_N'
    MON_ANOM_SPEC_FMIN    = 'MON_ANOM_SPEC_FMIN'
    MON_ANOM_SPEC_FMAX    = 'MON_ANOM_SPEC_FMAX'
    MON_ANOM_SPEC_EWMA_TIME  = 'MON_ANOM_SPEC_EWMA_TIME'
    MON_ANOM_SPEC_ALPHA_LABEL = 'MON_ANOM_SPEC_ALPHA_LABEL'

    # Fixed-level threshold triggers (independent enable switches; Monitor config tab)
    MON_ANOM_FIXED_UPPER_ENABLED = 'MON_ANOM_FIXED_UPPER_ENABLED'
    MON_ANOM_FIXED_UPPER_VALUE   = 'MON_ANOM_FIXED_UPPER_VALUE'
    MON_ANOM_FIXED_UPPER_UNIT    = 'MON_ANOM_FIXED_UPPER_UNIT'
    MON_ANOM_FIXED_LOWER_ENABLED = 'MON_ANOM_FIXED_LOWER_ENABLED'
    MON_ANOM_FIXED_LOWER_VALUE   = 'MON_ANOM_FIXED_LOWER_VALUE'
    MON_ANOM_FIXED_LOWER_UNIT    = 'MON_ANOM_FIXED_LOWER_UNIT'
    MON_ANOM_FIXED_UPPER_MODE    = 'MON_ANOM_FIXED_UPPER_MODE'
    MON_ANOM_FIXED_LOWER_MODE    = 'MON_ANOM_FIXED_LOWER_MODE'
    MON_ANOM_FIXED_S             = 'MON_ANOM_FIXED_S'

    # Post-burst cooldown gate (Monitor config tab)
    MON_ANOM_COOLDOWN_ENABLED = 'MON_ANOM_COOLDOWN_ENABLED'
    MON_ANOM_COOLDOWN_S       = 'MON_ANOM_COOLDOWN_S'

    # Signal generator dialog inputs
    SIGGEN_ENABLED       = 'SIGGEN_ENABLED'
    SIGGEN_WAVE_TYPE     = 'SIGGEN_WAVE_TYPE'
    SIGGEN_FREQ_HZ       = 'SIGGEN_FREQ_HZ'
    SIGGEN_PKTOPK_MV     = 'SIGGEN_PKTOPK_MV'
    SIGGEN_OFFSET_MV     = 'SIGGEN_OFFSET_MV'

    # Acquisition dialog inputs — controls
    ACQ_DLG_MAXFREQ    = 'ACQ_DLG_MAXFREQ'
    ACQ_DLG_BINSIZE    = 'ACQ_DLG_BINSIZE'
    ACQ_DLG_WINDOW     = 'ACQ_DLG_WINDOW'
    ACQ_DLG_OVERLAP    = 'ACQ_DLG_OVERLAP'
    ACQ_DLG_HP_ENABLED = 'ACQ_DLG_HP_ENABLED'
    ACQ_DLG_HP_FC      = 'ACQ_DLG_HP_FC'
    ACQ_DLG_BAND_PRESET = 'ACQ_DLG_BAND_PRESET'
    ACQ_DLG_BAND_FMIN   = 'ACQ_DLG_BAND_FMIN'
    ACQ_DLG_BAND_FMAX   = 'ACQ_DLG_BAND_FMAX'
    ACQ_DLG_CACHE_FRAMES = 'ACQ_DLG_CACHE_FRAMES'
    # Acquisition dialog — derived display fields
    ACQ_DLG_SAMPLERATE = 'ACQ_DLG_SAMPLERATE'
    ACQ_DLG_NFFT_BINS  = 'ACQ_DLG_NFFT_BINS'
    ACQ_DLG_ACQ_TIME   = 'ACQ_DLG_ACQ_TIME'
    ACQ_DLG_REC_WINDOW = 'ACQ_DLG_REC_WINDOW'
    ACQ_DLG_MEMORY     = 'ACQ_DLG_MEMORY'

    # Sensor registry dialog
    SCOPE_REGISTRY_LIST   = 'SCOPE_REGISTRY_LIST'
    SCOPE_REGISTRY_ADD    = 'SCOPE_REGISTRY_ADD'
    SCOPE_REGISTRY_DELETE = 'SCOPE_REGISTRY_DELETE'
    SREG_FIELD_NAME       = 'SREG_FIELD_NAME'    # sensor name input
    SREG_FIELD_UNITS      = 'SREG_FIELD_UNITS'   # engineering units combo
    SREG_FIELD_SENS       = 'SREG_FIELD_SENS'    # sensitivity input
    SREG_FIELD_NOTES      = 'SREG_FIELD_NOTES'   # notes input

    # ── Device setup dialog internal groups ────────────────────────────────
    DEVSETUP_DEVICE_LIST_GROUP = 'DEVSETUP_DEVICE_LIST_GROUP'  # device picker rows
    DEVSETUP_CHANNEL_GROUP     = 'DEVSETUP_CHANNEL_GROUP'      # per-channel rows

    # Peak settings on the Acquisition tab. The threshold selects the peaks;
    # the count only limits how many are shown and stored.
    ACQ_DLG_PEAK_THRESHOLD_DB = 'ACQ_DLG_PEAK_THRESHOLD_DB'
    ACQ_DLG_PEAK_COUNT        = 'ACQ_DLG_PEAK_COUNT'

    # ── Results pane ────────────────────────────────────────────────────────
    CH_WARNINGS_SECTION = 'CH_WARNINGS_SECTION'

    # ── Frame info card ─────────────────────────────────────────────────────
    FRAME_INFO_SECTION        = 'FRAME_INFO_SECTION'
    FRAME_INFO_TIMESTAMP      = 'FRAME_INFO_TIMESTAMP'      # always (2-line)
    FRAME_INFO_REL_TIME       = 'FRAME_INFO_REL_TIME'       # burst only
    FRAME_INFO_BLOCKSIZE      = 'FRAME_INFO_BLOCKSIZE'      # always
    FRAME_INFO_SAMPLERATE     = 'FRAME_INFO_SAMPLERATE'     # always
    FRAME_INFO_BURST_HEADER   = 'FRAME_INFO_BURST_HEADER'   # "Burst" section label
    FRAME_INFO_BURST_SEP      = 'FRAME_INFO_BURST_SEP'      # burst section divider
    FRAME_INFO_TRIGGER_TS     = 'FRAME_INFO_TRIGGER_TS'     # burst only (2-line)
    FRAME_INFO_TRIGGER_TYPE   = 'FRAME_INFO_TRIGGER_TYPE'   # burst only
    FRAME_INFO_SESSION_HEADER = 'FRAME_INFO_SESSION_HEADER' # "Session" section label
    FRAME_INFO_SESSION_SEP    = 'FRAME_INFO_SESSION_SEP'    # session/burst divider
    FRAME_INFO_SESSION_START  = 'FRAME_INFO_SESSION_START'  # session or burst (2-line)
    FRAME_INFO_SESSION_END    = 'FRAME_INFO_SESSION_END'    # session or burst (2-line)
    FRAME_INFO_N_CAPTURES     = 'FRAME_INFO_N_CAPTURES'     # session or burst
    FRAME_INFO_N_BURSTS       = 'FRAME_INFO_N_BURSTS'       # session or burst
    FRAME_INFO_INTERVAL       = 'FRAME_INFO_INTERVAL'       # session or burst

    # ── Per-channel dynamic tags ───────────────────────────────────────────
    @staticmethod
    def scope_ch_header(ch: int) -> str:
        return f'SCOPE_CH{ch}_HEADER'

    @staticmethod
    def scope_ch_enabled(ch: int) -> str:
        return f'SCOPE_CH{ch}_ENABLED'

    @staticmethod
    def scope_ch_sensor(ch: int) -> str:
        return f'SCOPE_CH{ch}_SENSOR'

    @staticmethod
    def scope_ch_range(ch: int) -> str:
        return f'SCOPE_CH{ch}_RANGE'

    @staticmethod
    def scope_ch_coupling(ch: int) -> str:
        return f'SCOPE_CH{ch}_COUPLING'

    @staticmethod
    def scope_ch_name(ch: int) -> str:
        return f'SCOPE_CH{ch}_NAME'

    @staticmethod
    def scope_ch_target_unit(ch: int) -> str:
        return f'SCOPE_CH{ch}_TARGET_UNIT'

    @staticmethod
    def scope_ch_amplitude_mode(ch: int) -> str:
        return f'SCOPE_CH{ch}_AMP_MODE'

    @staticmethod
    def scope_ch_name_text(ch: int) -> str:
        return f'SCOPE_CH{ch}_NAME_TEXT'

    @staticmethod
    def ch_header_text(ch: int) -> str:
        return f'CH{ch}_HEADER_TEXT'

    @staticmethod
    def ch_overflow_warning(ch: int) -> str:
        return f'CH{ch}_OVERFLOW'

    @staticmethod
    def locked_tip(tag: str) -> str:
        """Tooltip shown on a control while a recording locks it."""
        return f'{tag}_LOCKED_TIP'

    @staticmethod
    def ch_result_section(ch: int) -> str:
        return f'CH{ch}_RESULT_SECTION'

    # ── Charts (rev80.charts). Tags come from the chart_id, never the name.
    MAIN_CHART_TAB_BAR = 'MAIN_CHART_TAB_BAR'   # one tab for each page
    MAIN_PANES         = 'MAIN_PANES'   # the controls and charts panes, 1:4

    @staticmethod
    def page_tab(pid: str) -> str:
        return f'PAGE_{pid}_TAB'

    @staticmethod
    def page_host(pid: str) -> str:
        """The child window that fills a page tab and holds its rows."""
        return f'PAGE_{pid}_HOST'

    @staticmethod
    def pane(cid: str) -> str:
        """The frame container that holds a pane (a chart or a summary)."""
        return f'PANE_{cid}'

    # ── The page editor of the main window (gui_page_editor).
    NEW_PAGE_BUTTON    = 'NEW_PAGE_BUTTON'     # the "+" tab: a new page
    PAGE_NAME_HANDLERS = 'PAGE_NAME_HANDLERS'  # a page-name edit is done
    EDIT_LAYOUT_BUTTON = 'EDIT_LAYOUT_BUTTON'  # the "Edit layout" tab: edit mode
    EDIT_LAYOUT_THEME  = 'EDIT_LAYOUT_THEME'   # its warning colour in edit mode

    @staticmethod
    def frame_card(cid: str) -> str:
        """The container of a pane's chart card, beside the pane, in edit mode."""
        return f'FRAME_CARD_{cid}'

    @staticmethod
    def page_field(pid: str, what: str) -> str:
        """A control of a page's settings row: 'name', 'preset', 'remove', 'note'."""
        return f'PAGE_{pid}_{what.upper()}'

    @staticmethod
    def frame_control(pid: str, frame: int, what: str) -> str:
        """A control of a frame header: 'select', 'split_h', 'split_v', 'close'."""
        return f'PAGE_{pid}_FRAME_{frame}_{what.upper()}'

    @staticmethod
    def summary_grid(cid: str) -> str:
        """The table of the cards of a summary pane."""
        return f'SUMMARY_{cid}_GRID'

    @staticmethod
    def chart_plot(cid: str, sub: int = 0) -> str:
        """The plot of a chart; `sub` 1 is the second subplot of a chart with two units."""
        return f'CHART_{cid}_PLOT' + (f'{sub}' if sub else '')

    @staticmethod
    def chart_axis(cid: str, axis: str) -> str:
        """axis: 'x' and 'y' (the first unit), 'yb' (the second unit: a
        second y axis or the second subplot), 'xb' (the x axis of the second
        subplot) or 'y2' (shaft speed)."""
        return f'CHART_{cid}_AX_{axis.upper()}'

    @staticmethod
    def chart_legend(cid: str, sub: int = 0) -> str:
        return f'CHART_{cid}_LEGEND' + (f'{sub}' if sub else '')

    @staticmethod
    def chart_note(cid: str) -> str:
        """The line on a chart tab that says what the chart cannot show."""
        return f'CHART_{cid}_NOTE'

    @staticmethod
    def chart_series(cid: str, ch: int) -> str:
        return f'CHART_{cid}_CH{ch}'

    @staticmethod
    def chart_rpm(cid: str) -> str:
        """The shaft-speed series on a trend chart's y2 axis.

        Its own tag, not `chart_series(cid, tach_channel)`: the tachometer
        channel can also be a vibration series of the same chart while its
        role is not yet loaded (no device at startup), and two series with
        one alias make dearpygui raise.
        """
        return f'CHART_{cid}_RPM'

    @staticmethod
    def chart_rpm_flag(cid: str, part: str) -> str:
        """A flagged shaft-speed reading on y2: part 'marker' or 'bar'."""
        return f'CHART_{cid}_RPM_FLAG_{part}'

    @staticmethod
    def chart_one_x(cid: str, ch: int) -> str:
        return f'CHART_{cid}_ONE_X_CH{ch}'

    @staticmethod
    def chart_cursor(cid: str, sub: int = 0) -> str:
        """The browse cursor on a trend chart, one for each subplot."""
        return f'CHART_{cid}_CURSOR' + (f'{sub}' if sub else '')

    @staticmethod
    def chart_bursts(cid: str, sub: int = 0) -> str:
        """The burst-time lines on a trend chart, one for each subplot."""
        return f'CHART_{cid}_BURSTS' + (f'{sub}' if sub else '')

    @staticmethod
    def chart_env(cid: str, part: str) -> str:
        """Envelope chart controls: part 'lo', 'hi', 'auto', 'info' or 'warn'."""
        return f'CHART_{cid}_ENV_{part.upper()}'

    @staticmethod
    def chart_wf(cid: str, part: str, ch: int | None = None, row: int | None = None) -> str:
        """Waterfall chart widgets. With no channel: 'strip' (the ROI plot),
        'sx', 'sy' (its axes), 'roi' (its drag rectangle), 'roi_lines' (the
        ROI edges on the trend), 'info', 'full' (the reset button). With a
        channel: 'plot', 'x', 'y', 'bar', 'bar_label', 'one_x'; with a
        channel and a row: 'fill', 'line' (a flagged row), 'seg<n>' (jet level n)."""
        tag = f'CHART_{cid}_WF_{part.upper()}'
        if ch is not None:
            tag += f'_CH{ch}'
        if row is not None:
            tag += f'_R{row}'
        return tag

    @staticmethod
    def card(cid: str, ch: int, part: str = '') -> str:
        """A result card of a summary pane, or one of its fields: 'title',
        'overall', 'scalars', 'one_x', 'avg', 'found' or 'peaks' (the table)."""
        return f'CARD_{cid}_CH{ch}' + (f'_{part.upper()}' if part else '')

    @staticmethod
    def card_peak_col(cid: str, ch: int, col: int) -> str:
        return f'CARD_{cid}_CH{ch}_PCOL{col}'

    @staticmethod
    def card_peak_row(cid: str, ch: int, row: int) -> str:
        return f'CARD_{cid}_CH{ch}_PROW{row}'

    @staticmethod
    def card_peak_cell(cid: str, ch: int, row: int, col: int) -> str:
        return f'CARD_{cid}_CH{ch}_PR{row}C{col}'


# Monitor Mode capture interval presets (seconds → display label).
# Keep 600: config.py seeds interval_s: 600, and the combo must hold the
# seeded value, or a save writes a different interval.
MONITOR_INTERVAL_PRESETS: dict[int, str] = {
    5:      '5 s',
    30:     '30 s',
    60:     '1 min',
    300:    '5 min',
    600:    '10 min',
    900:    '15 min',
    3600:   '1 h',
    21600:  '6 h',
    86400:  '1 day',
    172800: '2 days',
}


def nearest_interval_preset(seconds: float) -> int:
    """Return the MONITOR_INTERVAL_PRESETS key closest to `seconds`.

    Use it when a stored interval is not a preset. A value that is not a
    number maps to the preset nearest 3600 s.
    """
    try:
        target = float(seconds)
    except (TypeError, ValueError):
        target = 3600.0
    return min(MONITOR_INTERVAL_PRESETS, key=lambda k: abs(k - target))


# ---------------------------------------------------------------------------
# Anomaly hook type — canonical lowercase, with display labels for the GUI
# ---------------------------------------------------------------------------
# Store and compare hook types in canonical lowercase ('rms', as config.py
# seeds). Capitalised labels are for display only; always normalise with
# canonical_hook_type() before a comparison.
ANOMALY_HOOK_LABELS: dict[str, str] = {
    'rms':      'RMS',
    'spectral': 'Spectral',
    'both':     'Both',
}
DEFAULT_ANOMALY_HOOK_TYPE = 'rms'

# Hook types the GUI offers. 'spectral' and 'both' are not offered: the
# spectral hook fires on healthy frames. Headless still accepts them. Fix or
# remove is tracked as R39 in doc/PROGRESS.md. Evidence: CONTRIBUTING.md,
# "E16. Anomaly thresholds" (E16.2).
GUI_ANOMALY_HOOK_TYPES: tuple[str, ...] = ('rms',)


def canonical_hook_type(value) -> str:
    """Normalise any spelling of a hook type to its canonical lowercase form."""
    key = str(value).strip().lower()
    return key if key in ANOMALY_HOOK_LABELS else DEFAULT_ANOMALY_HOOK_TYPE


def gui_hook_type(value) -> str:
    """Clamp a hook type to one the GUI can actually offer.

    A combo set to a value outside its item list falls back without a
    message, so a stored 'spectral' or 'both' shows as the default here.
    This is for display only: GUI._hook_type_to_save keeps the stored value.
    """
    key = canonical_hook_type(value)
    return key if key in GUI_ANOMALY_HOOK_TYPES else DEFAULT_ANOMALY_HOOK_TYPE


def hook_type_label(value) -> str:
    """Return the GUI display label for a hook type, in any spelling."""
    return ANOMALY_HOOK_LABELS[canonical_hook_type(value)]


# Default EWMA smoothing factors, shared by the GUI and headless hook builders
# so the two cannot drift apart. These mirror the values config.py seeds.
DEFAULT_RMS_ALPHA  = 0.97
DEFAULT_SPEC_ALPHA = 0.995
