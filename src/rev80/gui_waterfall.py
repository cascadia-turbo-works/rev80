"""Waterfall chart widgets: a trend, a region-of-interest strip, a waterfall for each channel.

The pane is one column of subplots:

1. A trend of the chart's channels (the overall, in each channel's record
   unit and mode), with the x axis set to the time span of the frame cache.
2. A thin strip with a drag rectangle: a two-headed slider that selects
   the region of interest (ROI). It starts at the latest frames of the
   cache and follows the cache as frames arrive. The ROI holds at most the
   frames that draw in `wf.DRAW_BUDGET_FRACTION` of the frame period, from
   the measured draw time of a row.
3. One waterfall plot for each channel: the spectrum of each cache frame
   in the ROI, drawn at its frame time (`rev80.waterfall`).

The trend takes 1 part of the height and the waterfalls take 3 parts.
An overflow or degraded frame is a grey row with no fill.

Render thread only. `ChartsView` owns a `WaterfallView` and calls
`build()` from its chart build and `draw()` from its render.
"""

from __future__ import annotations

import time

import dearpygui.dearpygui as dpg
import numpy as np

import rev80
from rev80 import charts as rev80_charts
from rev80 import waterfall as wf
from rev80.util import UI_Elements as ui

#: Height ratio of the trend to all the waterfall plots.
TREND_RATIO = 1.0
WATERFALL_RATIO = 3.0
#: Height ratio of the ROI strip.
STRIP_RATIO = 0.18
#: Position of the scale bar: x as a fraction of F_max, y as a fraction of the y span.
BAR_X = 0.97
BAR_Y = 0.62


def _c(key: str, alpha: int = 255) -> tuple:
    return rev80.hex_to_rgba(rev80.THEME_COLORS[key], alpha)


def n_rows_for(cache_frames: int) -> int:
    """The row pool of each waterfall plot: the cache depth, at most `wf.MAX_ROWS`."""
    return max(1, min(int(cache_frames), wf.MAX_ROWS))


class WaterfallView:
    """Waterfall widgets and their state, for each waterfall chart of a `ChartsView`."""

    def __init__(self, charts_view):
        self.view = charts_view
        # chart id -> the ROI (lo, hi) in frame time; absent or None: the full window.
        self.roi: dict[str, tuple | None] = {}
        # (id(sample), ch) -> (sample, settings key, freq, amplitude).
        self._spectra: dict[tuple, tuple] = {}
        self._themes: dict[str, int] = {}
        # chart id -> the cache window of the last draw.
        self._window: dict[str, tuple] = {}
        # chart id -> the region drawn: the ROI, or the latest frames; None: all.
        self._shown: dict[str, tuple | None] = {}
        # chart id -> the ROI edge that stays when the frame limit cuts it.
        self._keep: dict[str, str] = {}
        # chart id -> measured draw time of one row of one channel, s.
        self._row_cost: dict[str, float] = {}
        # chart id -> the frame limit of the ROI in use.
        self._limit: dict[str, int] = {}
        # (chart id, ch) -> the rows that hold data, from row 0.
        self._filled: dict[tuple, int] = {}
        # Time of the spectra computed in this draw: not part of the row cost.
        self._spectra_s = 0.0

    @property
    def collector(self):
        return self.view.collector

    def forget(self) -> None:
        """Drop the widget state: the widgets are built again. The ROI stays."""
        self._window.clear()
        self._filled.clear()

    def clear(self) -> None:
        """The cache was cleared: drop the spectra and every ROI."""
        self._spectra.clear()
        self.roi.clear()
        self._window.clear()
        self._shown.clear()
        self._keep.clear()

    # ------------------------------------------------------------------
    # Themes
    # ------------------------------------------------------------------

    def _theme(self, name: str) -> int:
        """'plot' (background), 'fill' (row fill), 'grey' (flagged row), 'bar',
        'level<n>' (jet colour level n); made once."""
        theme = self._themes.get(name)
        if theme is not None and dpg.does_item_exist(theme):
            return theme
        with dpg.theme() as theme:
            with dpg.theme_component(dpg.mvAll):
                if name == 'plot':
                    dpg.add_theme_color(dpg.mvPlotCol_PlotBg, _c('BACKGROUND'),
                                        category=dpg.mvThemeCat_Plots)
                elif name == 'fill':
                    dpg.add_theme_color(dpg.mvPlotCol_Fill, _c('BACKGROUND'),
                                        category=dpg.mvThemeCat_Plots)
                elif name == 'grey':
                    dpg.add_theme_color(dpg.mvPlotCol_Line, _c('MUTED', 200),
                                        category=dpg.mvThemeCat_Plots)
                elif name.startswith('level'):
                    colour = wf.level_colours()[int(name[len('level'):])]
                    dpg.add_theme_color(dpg.mvPlotCol_Line, colour,
                                        category=dpg.mvThemeCat_Plots)
                elif name == 'bar':
                    dpg.add_theme_color(dpg.mvPlotCol_Line, _c('ON_SURFACE'),
                                        category=dpg.mvThemeCat_Plots)
                    dpg.add_theme_style(dpg.mvPlotStyleVar_LineWeight, 2.0,
                                        category=dpg.mvThemeCat_Plots)
        self._themes[name] = theme
        return theme

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def build(self, spec, groups, roles) -> None:
        """The pane's widgets in the current container. `groups`: `charts.unit_groups()`."""
        cid = spec.chart_id
        view = self.view
        channels = view._series_channels(spec)
        with dpg.group(horizontal=True):
            full = dpg.add_button(label='Latest frames', tag=ui.chart_wf(cid, 'full'),
                                  callback=lambda *_: self.reset_roi(cid))
            view.host._tooltip(
                full,
                "Select the latest frames; the region then follows the cache. "
                "Drag the edges of the bar below the trend to select a region "
                "of interest; drag its middle to move it.\n\n"
                "A region holds at most the frames that draw in a quarter of "
                "the frame period, so the screen keeps up with the data.")
            dpg.add_text('', tag=ui.chart_wf(cid, 'info'), color=_c('MUTED'))
        n_wf = max(1, len(channels))
        ratios = ([TREND_RATIO, STRIP_RATIO]
                  + [WATERFALL_RATIO / n_wf] * n_wf)
        y_labels = ([view._y_label(spec, v) for v, _ in groups]
                    or [view._y_label(spec, None)])
        with dpg.subplots(2 + n_wf, 1, label=spec.name, width=-1, height=-1,
                          row_ratios=ratios, no_resize=False):
            view._add_plot(spec, 0, f'{spec.name}##{cid}_trend', 'Time, s', y_labels)
            self._build_strip(cid)
            for ch in channels:
                self._build_channel_plot(spec, ch, roles, n_rows_for(
                    self.collector.config.cache_frames))
        view._plot_axes[cid] = [('x', 'y')]
        view._build_series(spec, roles)
        dpg.add_inf_line_series([], label='##roi', tag=ui.chart_wf(cid, 'roi_lines'),
                                parent=ui.chart_axis(cid, 'y'))

    def _build_strip(self, cid: str) -> None:
        with dpg.plot(label=f'##{cid}_strip', tag=ui.chart_wf(cid, 'strip'),
                      width=-1, height=-1, no_title=True, no_menus=True,
                      no_box_select=True, no_mouse_pos=True):
            dpg.add_plot_axis(dpg.mvXAxis, tag=ui.chart_wf(cid, 'sx'),
                              no_tick_labels=True, no_gridlines=True)
            dpg.add_plot_axis(dpg.mvYAxis, tag=ui.chart_wf(cid, 'sy'),
                              no_tick_labels=True, no_gridlines=True)
            dpg.set_axis_limits(ui.chart_wf(cid, 'sy'), 0.0, 1.0)
            dpg.add_drag_rect(tag=ui.chart_wf(cid, 'roi'), default_value=(0.0, 0.0, 1.0, 1.0),
                              color=_c('BLUE', 160),
                              callback=lambda s, a: self._on_roi_drag(cid))

    def _build_channel_plot(self, spec, ch: int, roles, n_rows: int) -> None:
        cid = spec.chart_id
        view = self.view
        unit = ''
        for v, chs in view._groups.get(cid, []):
            if ch in chs:
                unit = rev80_charts.unit_label(v)
        title = view._series_label(spec, ch, roles) + (f', {unit}' if unit else '')
        with dpg.plot(label=title, tag=ui.chart_wf(cid, 'plot', ch), width=-1, height=-1,
                      crosshairs=True) as plot:
            dpg.bind_item_theme(plot, self._theme('plot'))
            dpg.add_plot_axis(dpg.mvXAxis, label='Frequency, Hz', tag=ui.chart_wf(cid, 'x', ch))
            y = dpg.add_plot_axis(dpg.mvYAxis, label='Frame time, s',
                                  tag=ui.chart_wf(cid, 'y', ch))
            # Row 0 is drawn first, at the back: the latest frame. A row is
            # its fill, a grey line (a flagged frame only) and one segment
            # series for each jet level (a valid frame).
            for row in range(n_rows):
                fill = dpg.add_shade_series([], [], y2=[], parent=y,
                                            tag=ui.chart_wf(cid, 'fill', ch, row),
                                            label=f'##fill{row}')
                dpg.bind_item_theme(fill, self._theme('fill'))
                line = dpg.add_line_series([], [], parent=y, label=f'##row{row}',
                                           tag=ui.chart_wf(cid, 'line', ch, row))
                dpg.bind_item_theme(line, self._theme('grey'))
                for level in range(wf.N_COLOUR_LEVELS):
                    seg = dpg.add_line_series([], [], parent=y, segments=True,
                                              label=f'##row{row}_{level}',
                                              tag=ui.chart_wf(cid, f'seg{level}', ch, row))
                    dpg.bind_item_theme(seg, self._theme(f'level{level}'))
            dpg.add_inf_line_series([], label='##1x', parent=y,
                                    tag=ui.chart_wf(cid, 'one_x', ch))
            bar = dpg.add_line_series([], [], parent=y, label='##bar',
                                      tag=ui.chart_wf(cid, 'bar', ch))
            dpg.bind_item_theme(bar, self._theme('bar'))
            dpg.add_plot_annotation(label='', tag=ui.chart_wf(cid, 'bar_label', ch),
                                    default_value=(0.0, 0.0), offset=(-8.0, 0.0),
                                    color=_c('SURFACE'))

    # ------------------------------------------------------------------
    # Region of interest
    # ------------------------------------------------------------------

    def _on_roi_drag(self, cid: str) -> None:
        tag = ui.chart_wf(cid, 'roi')
        if not dpg.does_item_exist(tag):
            return
        roi = wf.roi_of_drag(dpg.get_value(tag), self._window.get(cid))
        before = self._shown.get(cid) or self._window.get(cid)
        if roi is not None and before is not None:
            # The edge that moved less stays when the frame limit cuts the ROI.
            moved_hi = abs(roi[1] - before[1]) > abs(roi[0] - before[0])
            self._keep[cid] = 'lo' if moved_hi else 'hi'
        self.roi[cid] = roi
        # The next drag event can come before the next draw.
        self._shown[cid] = roi
        self.view.host._redraw()

    def reset_roi(self, cid: str) -> None:
        """The ROI back to the latest frames, which then follow the cache."""
        self.roi[cid] = None
        self._keep[cid] = 'hi'
        self.view.host._redraw()

    # ------------------------------------------------------------------
    # Draw
    # ------------------------------------------------------------------

    def draw(self, spec, snapshot) -> None:
        start = time.perf_counter()
        self._spectra_s = 0.0
        cid = spec.chart_id
        view = self.view
        view._draw_trend(spec)
        frames = snapshot.frames
        times = [self._frame_time(f) for f in frames]
        window = wf.cache_window(times)
        self._window[cid] = window
        n_rows = n_rows_for(self.collector.config.cache_frames)
        channels = view._series_channels(spec)
        limit = self._limit_for(cid, len(channels), n_rows)
        roi = wf.clamp_roi(self.roi.get(cid), window)
        if roi is not None:
            roi = wf.limit_roi(times, roi, limit, self._keep.get(cid, 'hi'))
        self.roi[cid] = roi
        shown = roi if roi is not None else wf.limit_roi(times, None, limit)
        self._shown[cid] = shown
        self._draw_roi(cid, window, shown)
        self._prune(frames)
        counts, n_drawn = None, 0
        for ch in channels:
            got = self._draw_channel(spec, ch, snapshot, shown, n_rows)
            counts = counts or got
            n_drawn += got[0] if got else 0
        self._measure(cid, time.perf_counter() - start - self._spectra_s, n_drawn)
        self._set_info(cid, window, roi, shown, counts, limit)

    def _limit_for(self, cid: str, n_channels: int, n_rows: int) -> int:
        """The frame limit of the ROI, from the measured row cost (the seed before one)."""
        cost = self._row_cost.get(cid, wf.SEED_ROW_COST_S)
        measured = wf.max_roi_frames(self.collector.config.acquisition_period, cost,
                                     n_channels, n_rows)
        limit = wf.next_limit(self._limit.get(cid), measured)
        self._limit[cid] = limit
        return limit

    def _measure(self, cid: str, seconds: float, n_drawn: int) -> None:
        """Update the row cost: the draw time, less new spectra, over the rows drawn.

        The fixed part of a draw (the trend, the 1x line) is spread over the
        rows, so the limit settles where the whole draw fits the budget.
        """
        if n_drawn <= 0 or seconds <= 0.0:
            return
        cost = seconds / n_drawn
        old = self._row_cost.get(cid)
        self._row_cost[cid] = cost if old is None else 0.5 * (old + cost)
    @staticmethod
    def _frame_time(frame: dict) -> float:
        sample = next((v for k, v in frame.items() if isinstance(k, int)), None)
        return float(sample.rel_time) if sample is not None else float('nan')

    def _draw_roi(self, cid: str, window, roi) -> None:
        """The trend and the strip on the cache window; the rectangle and the
        trend lines on the region drawn (`roi`; None: the whole cache)."""
        if window is None:
            view_set(ui.chart_wf(cid, 'roi_lines'), [[]])
            return
        for axis in (ui.chart_axis(cid, 'x'), ui.chart_wf(cid, 'sx')):
            if dpg.does_item_exist(axis):
                dpg.set_axis_limits(axis, window[0], window[1])
        lo, hi = roi if roi is not None else window
        rect = ui.chart_wf(cid, 'roi')
        if dpg.does_item_exist(rect):
            want = [lo, 0.0, hi, 1.0]
            if list(dpg.get_value(rect)) != want:
                dpg.set_value(rect, want)
        view_set(ui.chart_wf(cid, 'roi_lines'), [[lo, hi]] if roi is not None else [[]])

    def _set_info(self, cid: str, window, roi, shown, counts, limit: int) -> None:
        if window is None or counts is None:
            view_set(ui.chart_wf(cid, 'info'), 'no frames')
            return
        lo, hi = shown if shown is not None else window
        n, n_flagged = counts
        which = 'region' if roi is not None else (
            'full cache' if shown is None else 'latest')
        text = f'{which} {lo:.1f} to {hi:.1f} s: {n} frames'
        if n_flagged:
            text += f', {n_flagged} overload or degraded (grey)'
        text += f'; limit {limit} frames'
        view_set(ui.chart_wf(cid, 'info'), text)

    def _settings_key(self, ch: int) -> tuple:
        """Everything that changes the spectrum of a stored frame in its record view."""
        cfg = self.collector.config
        sensor = self.collector.scope_sensors.get(ch)
        return (self.collector.default_view_of(ch), cfg.maxfreq, cfg.binsize,
                cfg.fft_window, cfg.welch_overlap, cfg.highpass_enabled, cfg.highpass_fc,
                tuple(cfg.band),
                None if sensor is None else (sensor.engineering_units, sensor.sensitivity))

    def _prune(self, frames) -> None:
        """Forget the spectra of frames that left the cache."""
        live = {id(s) for f in frames for k, s in f.items() if isinstance(k, int)}
        self._spectra = {k: v for k, v in self._spectra.items() if k[0] in live}

    def spectrum_of(self, ch: int, sample, key: tuple):
        """(freq, amplitude) of one frame in the channel's record view, or None.

        Kept for each frame: a frame in the cache does not change, so each
        new frame costs one new spectrum, not one for each row.
        """
        hit = self._spectra.get((id(sample), ch))
        if hit is not None and hit[0] is sample and hit[1] == key:
            return hit[2], hit[3]
        start = time.perf_counter()
        r = self.collector.record_view_of_sample(ch, sample)
        self._spectra_s += time.perf_counter() - start
        if r is None or r.freq is None or len(r.freq) == 0:
            return None
        out = (np.asarray(r.freq, dtype=float), np.asarray(r.spectrum, dtype=float))
        self._spectra[(id(sample), ch)] = (sample, key) + out
        return out

    def _draw_channel(self, spec, ch: int, snapshot, roi, n_rows: int):
        """Draw one channel's rows; (rows, flagged rows), or None with no data."""
        cid = spec.chart_id
        if not dpg.does_item_exist(ui.chart_wf(cid, 'plot', ch)):
            return None
        if not self.view._has_data(spec, ch):
            self._empty_rows(cid, ch, n_rows)
            return None
        timed = []
        for f in snapshot.frames:
            s = f.get(ch)
            ok = s is not None and s.blocksize > 1
            timed.append((float(s.rel_time) if ok else float('nan'),
                          bool(ok and (s.overflow or s.degraded))))
        rows = wf.select_rows(timed, roi, n_rows)
        key = self._settings_key(ch)
        spectra = [self.spectrum_of(ch, snapshot.frames[r.index][ch], key) for r in rows]
        drawn = [(r, sp) for r, sp in zip(rows, spectra) if sp is not None]
        if not drawn:
            self._empty_rows(cid, ch, n_rows)
            return 0, 0
        valid = [sp[1] for r, sp in drawn if not r.flagged] or [sp[1] for _, sp in drawn]
        peak = max(float(np.max(a)) if len(a) else 0.0 for a in valid)
        last = snapshot.frames[drawn[-1][0].index][ch]
        fallback = last.blocksize / float(last.samplerate) if last.samplerate > 0 else 1.0
        times = [r.rel_time for r, _ in drawn]
        period = wf.row_period(times, fallback)
        k = wf.row_scale(peak, period)
        self._set_rows(cid, ch, drawn, k, peak, n_rows)
        y_lo = times[0] - 0.5 * period
        y_hi = times[-1] + (wf.ROW_HEIGHT_PERIODS + 0.5) * period
        y_axis = ui.chart_wf(cid, 'y', ch)
        if dpg.does_item_exist(y_axis):
            dpg.set_axis_limits(y_axis, y_lo, y_hi)
        fmax = float(drawn[-1][1][0][-1])
        self._set_scale_bar(cid, ch, peak, k, fmax, y_lo, y_hi)
        self._set_one_x(cid, ch, snapshot)
        return len(drawn), sum(1 for r, _ in drawn if r.flagged)

    def _set_rows(self, cid: str, ch: int, drawn: list, k: float, peak: float,
                  n_rows: int) -> None:
        """Row 0 is the latest frame (the back), the last used row the earliest (the front).

        A valid row is coloured by amplitude on a jet scale from 0 to `peak`
        (the peak of the region), one segment series for each level. A
        flagged row is one grey line with no fill.

        The row series exist when the channel plot exists: `_put()`, no
        existence check. A row that is empty already is not set again.
        """
        filled = self._filled.get((cid, ch), 0)
        self._filled[(cid, ch)] = min(len(drawn), n_rows)
        for row in range(min(max(len(drawn), filled), n_rows)):
            fill, line = ui.chart_wf(cid, 'fill', ch, row), ui.chart_wf(cid, 'line', ch, row)
            if row >= len(drawn):
                self._empty_row(cid, ch, row)
                continue
            r, (freq, amp) = drawn[len(drawn) - 1 - row]
            top = r.rel_time + k * amp
            if r.flagged:
                _put(line, [freq, top])
                _put(fill, [[], [], []])
                self._set_segments(cid, ch, row, None)
                continue
            _put(line, [[], []])
            _put(fill, [freq, top, np.full(len(freq), r.rel_time)])
            levels = wf.segment_levels(amp, peak)
            self._set_segments(cid, ch, row, (freq, top, levels))

    def _set_segments(self, cid: str, ch: int, row: int, data) -> None:
        """The jet segment series of one row; None empties them."""
        parts = wf.segments_by_level(*data) if data is not None else None
        for level in range(wf.N_COLOUR_LEVELS):
            tag = ui.chart_wf(cid, f'seg{level}', ch, row)
            # numpy arrays: set_value reads the buffer, about 16 times
            # faster than a list.
            _put(tag, [[], []] if parts is None else list(parts[level]))

    def _empty_row(self, cid: str, ch: int, row: int) -> None:
        _put(ui.chart_wf(cid, 'fill', ch, row), [[], [], []])
        _put(ui.chart_wf(cid, 'line', ch, row), [[], []])
        self._set_segments(cid, ch, row, None)

    def _empty_rows(self, cid: str, ch: int, n_rows: int) -> None:
        if not dpg.does_item_exist(ui.chart_wf(cid, 'plot', ch)):
            return
        for row in range(min(self._filled.get((cid, ch), n_rows), n_rows)):
            self._empty_row(cid, ch, row)
        self._filled[(cid, ch)] = 0
        view_set(ui.chart_wf(cid, 'bar', ch), [[], []])
        view_set(ui.chart_wf(cid, 'one_x', ch), [[]])
        if dpg.does_item_exist(ui.chart_wf(cid, 'bar_label', ch)):
            dpg.configure_item(ui.chart_wf(cid, 'bar_label', ch), label='')

    def _set_scale_bar(self, cid: str, ch: int, peak: float, k: float, fmax: float,
                       y_lo: float, y_hi: float) -> None:
        """A vertical bar of a round amplitude: the crosshair y is a time, not an amplitude."""
        amp = wf.scale_bar_amplitude(peak)
        label = ui.chart_wf(cid, 'bar_label', ch)
        if amp <= 0.0 or k <= 0.0:
            view_set(ui.chart_wf(cid, 'bar', ch), [[], []])
            if dpg.does_item_exist(label):
                dpg.configure_item(label, label='')
            return
        x = BAR_X * fmax
        y0 = y_lo + BAR_Y * (y_hi - y_lo)
        view_set(ui.chart_wf(cid, 'bar', ch), [[x, x], [y0, y0 + k * amp]])
        unit, mode = self.collector.default_view_of(ch)
        if dpg.does_item_exist(label):
            dpg.set_value(label, (x, y0 + 0.5 * k * amp))
            dpg.configure_item(label, label=f'{amp:g} {unit} {mode}; red {peak:.3g}')

    def _set_one_x(self, cid: str, ch: int, snapshot) -> None:
        """The shaft rate of the displayed frame; none with no usable reading."""
        r = self.collector.result_view(snapshot, ch, None, None, peaks=False)
        f_1x = None if r is None else r.one_x_hz
        view_set(ui.chart_wf(cid, 'one_x', ch), [[float(f_1x)]] if f_1x is not None else [[]])

    # ------------------------------------------------------------------
    # Axes
    # ------------------------------------------------------------------

    def autoscale(self, spec) -> None:
        """Fit the trend y axes and the frequency axes. The time axes are set on each draw."""
        cid = spec.chart_id
        for name in ('y', 'yb'):
            axis = ui.chart_axis(cid, name)
            if dpg.does_item_exist(axis):
                dpg.fit_axis_data(axis)
        for ch in self.view._series_channels(spec):
            axis = ui.chart_wf(cid, 'x', ch)
            if dpg.does_item_exist(axis):
                dpg.fit_axis_data(axis)


def view_set(tag, value) -> None:
    if dpg.does_item_exist(tag):
        dpg.set_value(tag, value)


def _put(tag, value) -> None:
    """`set_value` with no existence check, for the row series of a built plot.

    `does_item_exist` searches the item tree: about 120 us for each call
    with 8 waterfalls of 64 rows, 73 % of the draw time (CONTRIBUTING E23).
    """
    dpg.set_value(tag, value)
