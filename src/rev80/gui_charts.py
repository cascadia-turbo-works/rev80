"""Main-window charts: one tab for each page of the layout in effect.

`ChartsView` builds one tab for each page of `DataCollector.chart_layout()`.
A page is a preset split into frames (`gui_pages`); each frame holds a pane:
a chart or a summary (the result cards). It draws them from one frame
snapshot. Every series and every summary card is in its channel's record
unit and mode (an envelope series: the sensor quantity, in the channel's
mode). A chart with two units shows them as two subplots with a shared x
axis, or on a second y axis (`ChartSpec.unit_axes`).

Rules (CONTRIBUTING.md, "4.1 Threads and data flow"):

- A pane is drawn only while it is on screen. A pane on no page is not
  built, not drawn and not computed.
- A channel that cannot show its unit, one of a third unit, or one that
  is not in the data, has an empty series and the reason in its legend
  label. Never mV under an engineering-unit axis.
- Crest factor and kurtosis are never averaged; a spectrum chart or a
  summary averages its own spectrum and overall over contiguous valid
  frames.

Render thread only. The host is the GUI: it gives `collector`, the channel
themes, `_sect_theme`, `_tooltip()`, `_band_suffix()` and the time-window
constants.
"""

from __future__ import annotations

import logging
import math

import dearpygui.dearpygui as dpg
import numpy as np

import rev80
from rev80 import _profile
from rev80 import charts as rev80_charts
from rev80 import envelope as rev80_env
from rev80 import gui_page_editor
from rev80 import gui_pages
from rev80 import gui_waterfall
from rev80.util import UNIT_TO_SI, UI_Elements as ui, amplitude_scale

log = logging.getLogger(__name__)

#: Height of one result card.
CARD_HEIGHT = 232
#: Width of one result card's content: the overall field, its label and the
#: two-column peaks table. A property of the card, not of the screen: the
#: summary grid has as many columns as whole cards fit in its pane.
CARD_W = 300
CARD_FIELD_W = 150
# Ratio of a sample rate to the top of its anti-alias-protected band. The
# same 2.56 as AcquisitionSettings.samplerate = 2.56 x maxfreq: at 25600 Hz
# raw, the protected band ends at 10 kHz.
PROTECTED_BAND_RATIO = 2.56
#: Chart types with a trend plot: the browse cursor and the burst lines.
TREND_CHART_TYPES = ('trend', 'waterfall')


def _c(key: str, alpha: int = 255) -> tuple:
    return rev80.hex_to_rgba(rev80.THEME_COLORS[key], alpha)


def envelope_search_fmax(samplerate: float) -> float:
    """Top of the protected band, as the fmax for envelope.suggest_band.

    Above it, the anti-alias filter attenuates the signal. A demodulation
    band there shows filter roll-off, not machine content.
    """
    return samplerate / PROTECTED_BAND_RATIO


def envelope_scale(sensor_eu: str, unit: str, mode: str) -> float:
    """Factor from the envelope spectrum in the sensor EU, 0-P, to `unit` `mode`.

    The envelope spectrum reads d·A/2 for a modulation of depth d on a
    carrier A: the 0-P amplitude of a sideband. The unit is the same
    quantity as the sensor EU (no integration), so only the SI scale and
    the amplitude mode change.
    """
    si = UNIT_TO_SI.get(sensor_eu, 1.0) / UNIT_TO_SI.get(unit, 1.0)
    return si * amplitude_scale(mode) / amplitude_scale('0-P')


def averaging_text(n_got: int, n_want: int, gap: bool) -> str:
    """'averaging k of N frames', with the reason when a gap in time stopped the walk."""
    got = int(n_got)
    suffix = '' if got >= n_want else f' of {n_want}'
    reason = ' (frames not contiguous)' if got < n_want and gap else ''
    return f'averaging {got}{suffix} frames{reason}'


def same_time_indices(t_x: np.ndarray, t_y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Indices of the samples of two traces of one frame that have the same time.

    Two channels in one unit can need a different number of
    integration steps, and so have a different overlap-save trim. A pair by
    index would then join samples that are not simultaneous.
    """
    t_x, t_y = np.asarray(t_x, dtype=float), np.asarray(t_y, dtype=float)
    if len(t_x) < 2 or len(t_y) < 2:
        n = min(len(t_x), len(t_y))
        return np.arange(n), np.arange(n)
    period = float(t_x[1] - t_x[0])
    kx = np.rint(t_x / period).astype(np.int64)
    ky = np.rint(t_y / period).astype(np.int64)
    _, ix, iy = np.intersect1d(kx, ky, assume_unique=True, return_indices=True)
    return ix, iy


def page_id_of_tab(alias: str) -> str | None:
    """The page id of a tab alias from `ui.page_tab()`, else None."""
    if alias and alias.startswith('PAGE_') and alias.endswith('_TAB'):
        return alias[len('PAGE_'):-len('_TAB')]
    return None


class ChartsView:
    """The page tabs of the main window: charts and summaries in frames."""

    def __init__(self, host):
        self.host = host
        self.layout = rev80_charts.ChartSet(())
        self._pages: tuple = ()
        self._peak_rows: dict[tuple, int] = {}
        self._peak_state: dict[tuple, tuple] = {}
        self._time_x0_ms: dict[str, float] = {}
        self._env_auto_band: dict[tuple, tuple] = {}
        self._burst_times: list[float] = []
        # _build_key() of the widgets on screen; None before the first build.
        self._built_key: tuple | None = None
        # page id -> its splits on screen, for gui_pages.fit() and the drags.
        self._grids: dict[str, gui_pages.Grid] = {}
        # summary id -> its card column count now.
        self._summary_cols: dict[str, int] = {}
        self._watch = gui_pages.SizeWatch()
        # The last measured page-host height: the first split of a new build.
        self._host_h = 0
        # chart id -> the build's unit groups [(view, [ch, ...])], the
        # checked channels with no data {ch: reason}, and the (x, y) axis
        # names of each plot (two for subplots).
        self._groups: dict[str, list] = {}
        self._excluded: dict[str, dict] = {}
        self._plot_axes: dict[str, list] = {}
        self._waterfall = gui_waterfall.WaterfallView(self)
        self.editor = gui_page_editor.PageEditor(self)

    @property
    def collector(self):
        return self.host.collector

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def _build_key(self) -> tuple:
        """Everything that the tabs, series labels, axis labels and cards show.

        Two equal keys give the same widgets. Over-inclusion costs only an
        unnecessary build; a missing input leaves a label stale. The layout
        holds the pages, so a page edit builds again.
        """
        cfg = self.collector.config
        layout = self.collector.chart_layout()
        roles, eus = self._channel_context()
        channels = sorted({ch for spec in layout.charts for ch in spec.channels}
                          | {spec.tach_channel for spec in layout.charts
                             if spec.tach_channel is not None})
        records = tuple((ch, self.collector.default_view_of(ch)) for ch in channels)
        return (id(self.collector), layout,
                tuple(sorted(roles.items())), tuple(sorted(eus.items())),
                tuple((ch, cfg.name_for(ch), cfg.role_for(ch)) for ch in channels),
                records, self.host._band_suffix(), cfg.rotation_unit,
                cfg.cache_frames)   # the row pool of a waterfall

    def rebuild(self, select: str | None = None) -> None:
        """Build the page tabs again from the layout in effect.

        When nothing that the widgets show has changed, keep them: a new plot
        starts at axes 0 to 1, and the user's zoom is lost. Otherwise build
        them again and autoscale on the next frame. Both request a redraw.
        Page `select` is selected, else the selected page if it is still in
        the layout.
        """
        key = self._build_key()
        if key == self._built_key:
            self.host._redraw()
            return
        selected = select or self.selected_page_id()
        self.layout = self.collector.chart_layout()
        self._pages = self.layout.effective_pages()
        self._peak_rows.clear()
        self._peak_state.clear()
        self._env_auto_band.clear()
        self._time_x0_ms.clear()
        self._grids.clear()
        self.editor.forget()
        self._summary_cols.clear()
        self._groups.clear()
        self._excluded.clear()
        self._plot_axes.clear()
        self._waterfall.forget()
        self._watch.forget()
        roles, eus = self._channel_context()
        if dpg.does_item_exist(ui.MAIN_CHART_TAB_BAR):
            dpg.delete_item(ui.MAIN_CHART_TAB_BAR, children_only=True)
            for page in self._pages:
                self._build_page(page, roles, eus)
            self.editor.build_add_tab()
            ids = [p.page_id for p in self._pages]
            keep = selected if selected in ids else (ids[0] if ids else None)
            if keep is not None:
                dpg.set_value(ui.MAIN_CHART_TAB_BAR, ui.page_tab(keep))
        self.set_burst_lines(self._burst_times)
        if dpg.does_item_exist(ui.MAIN_CHART_TAB_BAR):
            self._built_key = key
            # New plots start at axes 0 to 1: scale them to the data.
            self.host._autoscale_pending = True
        # The new series and cards are empty: draw the frame on screen again.
        self.host._redraw()

    def _build_page(self, page, roles, eus) -> None:
        pid = page.page_id
        labels = rev80_charts.pane_labels(self.layout)
        with dpg.tab(label=page.name, tag=ui.page_tab(pid), parent=ui.MAIN_CHART_TAB_BAR):
            self.editor.build_settings(page, len(self._pages))
            host = dpg.add_child_window(tag=ui.page_host(pid), border=False, height=-1,
                                        no_scrollbar=True)

        def build_frame(i: int, cell) -> None:
            cid = page.frames[i]
            spec = self.layout.chart(cid) if cid is not None else None
            dpg.push_container_stack(cell)
            try:
                self.editor.build_frame_header(page, i, labels)
            finally:
                dpg.pop_container_stack()
            if spec is None:
                dpg.add_text(gui_pages.EMPTY_FRAME_TEXT, parent=cell, color=_c('MUTED'), wrap=0)
                return
            editing = self.editor.editing
            # Edit mode shows the pane's chart card in its place (gui_frame_cards).
            self.editor.cards.containers[cid] = dpg.add_child_window(
                tag=ui.frame_card(cid), parent=cell, width=-1, height=-1, border=False,
                show=editing)
            with dpg.child_window(tag=ui.pane(cid), parent=cell, width=-1, height=-1,
                                  border=False, no_scrollbar=spec.chart_type != 'summary',
                                  show=not editing):
                if spec.chart_type == 'summary':
                    self._build_summary(spec, roles, eus)
                else:
                    self._build_chart(spec, roles, eus)

        dpg.push_container_stack(host)
        try:
            self._grids[pid] = gui_pages.build_grid(host, page.split, self._host_h, build_frame)
        finally:
            dpg.pop_container_stack()

    def adopt_layout(self) -> None:
        """Take the layout in effect as built, with no rebuild.

        For an edit that the widgets already show (a page name, a drag of a
        frame edge): a rebuild would reset the zoom of every plot.
        """
        self.layout = self.collector.chart_layout()
        self._pages = self.layout.effective_pages()
        self._built_key = self._build_key()

    def placed_ids(self) -> set:
        """The ids of the panes on a page: the panes that have widgets."""
        return {cid for p in self._pages for cid in p.frames if cid is not None}

    def selected_page_id(self) -> str | None:
        if not dpg.does_item_exist(ui.MAIN_CHART_TAB_BAR):
            return None
        try:
            value = dpg.get_value(ui.MAIN_CHART_TAB_BAR)
            alias = dpg.get_item_alias(value) if value else ''
        except Exception:                                    # noqa: BLE001
            return None
        return page_id_of_tab(alias or '')

    def _channel_context(self) -> tuple[dict, dict]:
        """({ch: role}, {ch: sensor EU or None}) for the channels present."""
        cfg = self.collector.config
        roles = {ch: cfg.role_for(ch) for ch in cfg.enabled_channels}
        eus = {}
        for ch in roles:
            sensor = self.collector.scope_sensors.get(ch)
            eus[ch] = sensor.engineering_units if sensor is not None else None
        return roles, eus

    def _series_channels(self, spec) -> list[int]:
        """The channels of `spec` that get a series: no tachometer, no repeats.

        The role comes from the config, not from the enabled channels: a
        disabled tachometer is still a tachometer.
        """
        role_for = self.collector.config.role_for
        return [ch for ch in dict.fromkeys(spec.channels) if role_for(ch) != 'tachometer']

    def _series_label(self, spec, ch, roles) -> str:
        name = self.collector.config.name_for(ch)
        if ch not in roles:
            return f'{name}: not present'
        why = self._excluded.get(spec.chart_id, {}).get(ch)
        return f'{name}: {why}' if why else name

    def _y_label(self, spec, view) -> str:
        """The y label for the series in `view` (unit, mode); no unit for None."""
        unit = f', {rev80_charts.unit_label(view)}' if view else ''
        if spec.chart_type in ('trend', 'waterfall'):
            return f'Overall{unit}{self.host._band_suffix()}'
        if spec.chart_type == 'envelope':
            return f'Envelope{unit}'
        return f'Amplitude{unit}'

    def _build_chart(self, spec, roles, eus) -> None:
        """A chart in the current container: its note, its controls and its plot or subplots."""
        cid = spec.chart_id
        views = self.collector.record_views()
        problems = rev80_charts.problems(spec, roles, eus, views)
        dpg.add_text('; '.join(problems), tag=ui.chart_note(cid),
                     color=_c('YELLOW'), wrap=0, show=bool(problems))
        if spec.chart_type == 'envelope':
            self._build_envelope_controls(spec)
        groups, excluded = rev80_charts.unit_groups(spec, roles, eus, views)
        self._groups[cid], self._excluded[cid] = groups, excluded
        if spec.chart_type == 'orbit':
            self._build_orbit_plot(spec, groups)
            self._build_series(spec, roles)
            return
        if spec.chart_type == 'waterfall':
            self._waterfall.build(spec, groups, roles)
            return
        x_label = {
            'waveform': 'Time, ms', 'spectrum': 'Frequency, Hz', 'trend': 'Time, s',
            'envelope': 'Modulation frequency, Hz',
        }[spec.chart_type]
        y_labels = [self._y_label(spec, v) for v, _ in groups] or [self._y_label(spec, None)]
        if len(y_labels) > 1 and spec.unit_axes == 'subplots':
            # Equal heights; one x range for both.
            with dpg.subplots(len(y_labels), 1, label=spec.name, width=-1, height=-1,
                              link_all_x=True, row_ratios=[1.0] * len(y_labels)):
                for i, y_label in enumerate(y_labels):
                    self._add_plot(spec, i, f'##{cid}_{i}', x_label, [y_label])
            self._plot_axes[cid] = [('x', 'y'), ('xb', 'yb')]
        else:
            self._add_plot(spec, 0, spec.name, x_label, y_labels)
            self._plot_axes[cid] = [('x', 'y')]
        self._build_series(spec, roles)

    def _add_plot(self, spec, sub: int, label: str, x_label: str, y_labels: list,
                  equal_aspects: bool = False) -> None:
        """One plot: an x axis and one y axis for each label (the second is
        'yb', on the right); on the first plot of a trend, the shaft-speed axis."""
        cid = spec.chart_id
        with dpg.plot(label=label, width=-1, height=-1, tag=ui.chart_plot(cid, sub),
                      crosshairs=True, equal_aspects=equal_aspects):
            dpg.add_plot_legend(location=dpg.mvPlot_Location_East,
                                tag=ui.chart_legend(cid, sub))
            dpg.add_plot_axis(dpg.mvXAxis, label=x_label,
                              tag=ui.chart_axis(cid, 'xb' if sub else 'x'))
            y_types = (dpg.mvYAxis, dpg.mvYAxis2)
            for j, y_label in enumerate(y_labels):
                name = 'yb' if sub or j else 'y'
                dpg.add_plot_axis(y_types[j], label=y_label, tag=ui.chart_axis(cid, name))
            if sub == 0 and spec.chart_type == 'trend' and spec.show_rpm:
                rpm_type = dpg.mvYAxis2 if len(y_labels) == 1 else dpg.mvYAxis3
                dpg.add_plot_axis(rpm_type, label=self._rpm_axis_label(),
                                  tag=ui.chart_axis(cid, 'y2'))

    def _build_orbit_plot(self, spec, groups) -> None:
        """Y against X, each axis in its channel's unit; equal aspects in one unit."""
        unit_of = {chs[0]: view[0] for view, chs in groups}
        units = [unit_of.get(ch, '') for ch in spec.channels[:2]]
        units += [''] * (2 - len(units))
        x_label, y_label = (self._orbit_name(spec, i) + (f', {u}' if u else '')
                            for i, u in enumerate(units))
        self._add_plot(spec, 0, spec.name, x_label, [y_label],
                       equal_aspects=bool(units[0]) and units[0] == units[1])
        self._plot_axes[spec.chart_id] = [('x', 'y')]

    def _orbit_name(self, spec, i: int) -> str:
        if len(spec.channels) > i:
            return self.collector.config.name_for(spec.channels[i])
        return 'X' if i == 0 else 'Y'

    def _rpm_axis_label(self) -> str:
        from rev80.util import DEFAULT_ROTATION_UNIT, ROTATION_UNIT_LABELS
        unit = self.collector.config.rotation_unit or DEFAULT_ROTATION_UNIT
        return f'Shaft speed, {ROTATION_UNIT_LABELS.get(unit, unit)}'

    def _axis_of(self, cid: str) -> dict:
        """{ch: y axis name} of the build: the first unit 'y', the second 'yb'."""
        return {ch: ('yb' if g else 'y')
                for g, (_, chs) in enumerate(self._groups.get(cid, [])) for ch in chs}

    def _build_series(self, spec, roles) -> None:
        cid = spec.chart_id
        themes = self.host._channel_themes
        if spec.chart_type == 'orbit':
            if len(spec.channels) == 2:
                ch = spec.channels[1]
                tag = ui.chart_series(cid, ch)
                label = f'{self._orbit_name(spec, 1)} against {self._orbit_name(spec, 0)}'
                dpg.add_line_series([], [], label=label, tag=tag,
                                    parent=ui.chart_axis(cid, 'y'))
                if themes:
                    dpg.bind_item_theme(tag, themes[ch % len(themes)])
            return
        axis_of = self._axis_of(cid)
        for ch in self._series_channels(spec):
            y_axis = ui.chart_axis(cid, axis_of.get(ch, 'y'))
            tag = ui.chart_series(cid, ch)
            dpg.add_line_series([], [], label=self._series_label(spec, ch, roles),
                                tag=tag, parent=y_axis)
            if themes:
                dpg.bind_item_theme(tag, themes[ch % len(themes)])
            if spec.chart_type == 'spectrum':
                # Vertical marker at the shaft rate. A line's frequency is
                # diagnostic only relative to 1x.
                # No peak markers: a marker series has no legend entry, so
                # hiding a trace from the legend left its peaks on the plot.
                # The crosshair identifies a line; a summary lists the peaks.
                dpg.add_inf_line_series([], label=f'##onex_{cid}_{ch}',
                                        tag=ui.chart_one_x(cid, ch), parent=y_axis)
        if spec.chart_type == 'trend' and spec.show_rpm and spec.tach_channel is not None:
            if dpg.does_item_exist(ui.chart_axis(cid, 'y2')):
                y2 = ui.chart_axis(cid, 'y2')
                name = self.collector.config.name_for(spec.tach_channel)
                dpg.add_line_series([], [], tag=ui.chart_rpm(cid), parent=y2,
                                    label=f'{name} shaft speed')
                # One label for both parts: one legend entry hides both.
                flag_label = f'{name} not steady, 10-90 %'
                dpg.add_error_series([], [], [], [], tag=ui.chart_rpm_flag(cid, 'bar'),
                                     parent=y2, label=flag_label)
                dpg.add_scatter_series([], [], tag=ui.chart_rpm_flag(cid, 'marker'),
                                       parent=y2, label=flag_label)
                for part in ('bar', 'marker'):
                    dpg.bind_item_theme(ui.chart_rpm_flag(cid, part), self._rpm_flag_theme())

    def _build_envelope_controls(self, spec) -> None:
        # A bearing defect's impulses ring a housing resonance at 2-20 kHz
        # and are modulated at the defect rate; the envelope of the resonance
        # shows that as a clean line.
        cid = spec.chart_id
        dpg.add_text('', tag=ui.chart_env(cid, 'warn'), color=_c('YELLOW'), show=False, wrap=0)
        with dpg.group(horizontal=True):
            dpg.add_text('Band')
            dpg.add_input_float(label='-', tag=ui.chart_env(cid, 'lo'), default_value=0.0,
                                min_value=0.0, step=0, format='%.0f', width=80,
                                callback=lambda *_: self._on_env_band_change(cid))
            dpg.add_input_float(label='Hz', tag=ui.chart_env(cid, 'hi'), default_value=0.0,
                                min_value=0.0, step=0, format='%.0f', width=80,
                                callback=lambda *_: self._on_env_band_change(cid))
            auto = dpg.add_button(label='Auto', tag=ui.chart_env(cid, 'auto'),
                                  callback=lambda *_: self._on_env_auto_band(cid))
            self.host._tooltip(
                auto,
                "Pick a demodulation band from the current frame: the strongest "
                "concentration of high-frequency energy, which is where a housing "
                "resonance shows up. Leave the band at 0 to auto-select every frame.")
        dpg.add_text('', tag=ui.chart_env(cid, 'info'), color=_c('MUTED'))

    # ------------------------------------------------------------------
    # Summary pane
    # ------------------------------------------------------------------

    def card_view(self, ch: int) -> tuple[str, str]:
        """(unit, mode) of a summary card: the channel's record unit and mode."""
        return self.collector.default_view_of(ch)

    def _card_title(self, ch, roles, eus) -> str:
        """The channel name, or why it shows nothing: never mV under a unit label."""
        name = self.collector.config.name_for(ch)
        if ch not in roles:
            return f'{name}: not present'
        unit, _ = self.card_view(ch)
        if not rev80_charts.unit_reachable(eus.get(ch), unit, 'spectrum'):
            return f'{name}: {rev80_charts.unreachable_reason(eus.get(ch), unit)}'
        return name

    def _build_summary(self, spec, roles, eus, n_cols: int = 1) -> None:
        """The cards of a summary in a table of `n_cols` columns.

        `watch_sizes()` measures the pane and calls `reflow_summary()`.
        """
        cid = spec.chart_id
        channels = self._series_channels(spec)
        self._summary_cols[cid] = n_cols
        if not channels:
            dpg.add_text('No channel selected.', color=_c('MUTED'))
            return
        with dpg.table(header_row=False, tag=ui.summary_grid(cid),
                       policy=dpg.mvTable_SizingStretchSame, pad_outerX=False):
            for _ in range(n_cols):
                dpg.add_table_column()
            for start in range(0, len(channels), n_cols):
                with dpg.table_row():
                    for ch in channels[start:start + n_cols]:
                        self._build_card(spec, ch, roles, eus)

    def reflow_summary(self, cid: str, width: float) -> bool:
        """Card columns for a pane `width` wide. True when the grid was built again.

        A width that keeps the column count changes nothing. A new count
        builds the cards again and requests a redraw, which fills them from
        the frame on screen (dearpygui's move_item takes about 0.4 s for each
        item, so the cards are not moved).
        """
        spec = self.layout.chart(cid)
        pane = ui.pane(cid)
        if spec is None or not dpg.does_item_exist(pane):
            return False
        roles, eus = self._channel_context()
        channels = self._series_channels(spec)
        n_cols = gui_pages.columns_for(width, CARD_W, len(channels))
        if n_cols == self._summary_cols.get(cid):
            return False
        dpg.delete_item(pane, children_only=True)
        for ch in channels:
            self._peak_rows.pop((cid, ch), None)
            self._peak_state.pop((cid, ch), None)
        dpg.push_container_stack(pane)
        try:
            self._build_summary(spec, roles, eus, n_cols)
        finally:
            dpg.pop_container_stack()
        self.host._redraw()
        return True

    def _build_card(self, spec, ch, roles, eus) -> None:
        cid = spec.chart_id
        band = self.host._band_suffix()
        unit, mode = self.card_view(ch)
        with dpg.child_window(border=True, width=-1, height=CARD_HEIGHT,
                              no_scrollbar=True, tag=ui.card(cid, ch)) as card:
            if self.host._sect_theme is not None:
                dpg.bind_item_theme(card, self.host._sect_theme)
            with dpg.group(horizontal=True):
                with dpg.drawlist(width=14, height=14):
                    colours = self.host._channel_colors or [_c('BLUE')]
                    dpg.draw_rectangle(pmin=(2, 2), pmax=(12, 12),
                                       fill=colours[ch % len(colours)],
                                       color=(0, 0, 0, 0), rounding=2)
                dpg.add_text(self._card_title(ch, roles, eus), tag=ui.card(cid, ch, 'title'))
            dpg.add_separator()
            dpg.add_input_text(label=f'Overall, {unit} {mode}{band}',
                               tag=ui.card(cid, ch, 'overall'), readonly=True,
                               default_value='--', width=CARD_FIELD_W)
            sc = dpg.add_text('Crest -   Kurt -', tag=ui.card(cid, ch, 'scalars'),
                              color=_c('MUTED'))
            ox = dpg.add_text('', tag=ui.card(cid, ch, 'one_x'), color=_c('MUTED'),
                              show=False)
            dpg.add_text('', tag=ui.card(cid, ch, 'avg'), color=_c('MUTED'),
                         show=spec.averaging)
            dpg.add_text('', tag=ui.card(cid, ch, 'found'), color=_c('MUTED'))
            self.host._tooltip(
                ox,
                "Vibration level at 1x shaft rate.\n\n1x rarely lands on a bin "
                "centre, so this is the larger of the two bins straddling it -- no "
                "interpolation, the same rule the peak table uses.")
            self.host._tooltip(
                sc,
                "Crest factor = peak / RMS: 1.41 for a pure sine, ~3-4 for random "
                "noise, higher when the signal is impulsive.\n\nKurtosis = 3.0 for "
                "random noise, 1.5 for a pure sine. Above about 4 means impulsive. "
                "Neither is averaged.")
            dpg.add_table(header_row=True, row_background=True, borders_innerV=True,
                          no_host_extendX=True, tag=ui.card(cid, ch, 'peaks'))

    # ------------------------------------------------------------------
    # Sizes: called on each render tick
    # ------------------------------------------------------------------

    def watch_sizes(self) -> None:
        """Split the rows of the page on screen, and reflow its summaries,
        after a size change that has been still for `gui_pages.RESIZE_SETTLE_S`.

        Reads rectangle sizes only. Pages not on screen measure 0 and are
        skipped; a tab change measures them then.
        """
        pid = self.selected_page_id()
        page = next((p for p in self._pages if p.page_id == pid), None)
        if page is None or not dpg.does_item_exist(ui.page_host(pid)):
            return
        size = self._watch.poll(('host', pid), dpg.get_item_rect_size(ui.page_host(pid)))
        if size is not None:
            self._host_h = size[1]
        grid = self._grids.get(pid)
        if grid is not None:
            gui_pages.fit(grid, self._watch, pid)
            self.editor.check_drags(pid)
        for cid in page.frames:
            if cid is None or cid not in self._summary_cols:
                continue
            pane = ui.pane(cid)
            if not dpg.does_item_exist(pane):
                continue
            size = self._watch.poll(('pane', cid), dpg.get_item_rect_size(pane))
            if size is not None:
                self.reflow_summary(cid, size[0])

    # ------------------------------------------------------------------
    # Draw
    # ------------------------------------------------------------------

    def on_screen(self, cid: str) -> bool:
        """True when the pane's frame is rendered. Fails open on a query error.

        Queries the frame, not the tab: an unselected tab shows its header
        button, so the tab always reports visible. False for a pane on no page.
        """
        tag = ui.pane(cid)
        if not dpg.does_item_exist(tag):
            return False
        try:
            return bool(dpg.is_item_visible(tag))
        except Exception:                                    # noqa: BLE001
            return True

    def n_averages_for(self, spec) -> int:
        """The frames a spectrum chart or a summary averages, clamped to the cache depth."""
        return self.collector.n_averages_for(spec)

    def render(self, snapshot, force: str | None = None) -> None:
        """Draw the panes on screen.

        `force` is a page id whose panes are drawn also when they are not on
        screen yet: a tab change. dearpygui reports a new tab's frames
        visible only after it draws them. Summaries draw first: they ask for
        peaks, and a spectrum with the same settings then reuses their
        transform (`DataCollector.result_view()` memo).
        """
        forced = set()
        if force is not None:
            page = next((p for p in self._pages if p.page_id == force), None)
            forced = {c for c in page.frames if c is not None} if page else set()
        placed = self.placed_ids()
        specs = sorted((s for s in self.layout.charts if s.chart_id in placed),
                       key=lambda s: s.chart_type != 'summary')
        for spec in specs:
            if not (spec.chart_id in forced or self.on_screen(spec.chart_id)):
                continue
            kind = spec.chart_type
            if kind == 'summary':
                self._update_cards(spec, self._summary_views(spec, snapshot))
            elif kind == 'spectrum':
                self._draw_spectrum(spec, self._spectrum_views(spec, snapshot))
            elif kind == 'waveform':
                self._draw_waveform(spec, snapshot)
            elif kind == 'trend':
                self._draw_trend(spec)
            elif kind == 'envelope':
                with _profile.timed(_profile.GUI_ENVELOPE):
                    self._draw_envelope(spec, snapshot)
            elif kind == 'orbit':
                self._draw_orbit(spec, snapshot)
            elif kind == 'waterfall':
                self._waterfall.draw(spec, snapshot)
        self.update_cursors(snapshot)

    def _has_data(self, spec, ch) -> bool:
        """False for a channel of the build that gets no data (`unit_groups()`)."""
        return ch not in self._excluded.get(spec.chart_id, {})

    def _spectrum_views(self, spec, snapshot) -> dict:
        """Each series in its channel's record unit and mode (None: the record view)."""
        n = self.n_averages_for(spec)
        return {ch: (self.collector.result_view(snapshot, ch, None, None,
                                                n_averages=n, peaks=False)
                     if self._has_data(spec, ch) else None)
                for ch in self._series_channels(spec)}

    def _summary_views(self, spec, snapshot) -> dict:
        """Each card in its channel's record unit and mode (None: the record view)."""
        n = self.n_averages_for(spec)
        return {ch: self.collector.result_view(snapshot, ch, None, None,
                                               n_averages=n, peaks=True)
                for ch in self._series_channels(spec)}

    @staticmethod
    def _set(tag, value) -> None:
        if dpg.does_item_exist(tag):
            dpg.set_value(tag, value)

    def _peak_cap(self) -> int:
        """The acquisition setting `peak_count`: the most peaks a table shows."""
        return max(1, int(self.collector.config.peak_count))

    def _draw_spectrum(self, spec, views: dict) -> None:
        cid = spec.chart_id
        for ch, r in views.items():
            if r is None:
                self._set(ui.chart_series(cid, ch), [[], []])
                self._set(ui.chart_one_x(cid, ch), [[]])
                continue
            self._set(ui.chart_series(cid, ch), [r.freq.tolist(), r.spectrum.tolist()])
            f_1x = r.one_x_hz
            self._set(ui.chart_one_x(cid, ch), [[float(f_1x)]] if f_1x is not None else [[]])

    def _update_cards(self, spec, views: dict) -> None:
        cid = spec.chart_id
        cap = self._peak_cap()
        want = self.n_averages_for(spec)
        for ch, r in views.items():
            if r is None:
                self._set(ui.card(cid, ch, 'overall'), '--')
                self._set(ui.card(cid, ch, 'scalars'), 'Crest -   Kurt -')
                self._set(ui.card(cid, ch, 'found'), '')
                self._set(ui.card(cid, ch, 'avg'), '')
                if dpg.does_item_exist(ui.card(cid, ch, 'one_x')):
                    dpg.configure_item(ui.card(cid, ch, 'one_x'), show=False)
                self._update_peaks_table(cid, ch, ['Frequency (Hz)', 'Amp.'], [])
                continue
            self._set(ui.card(cid, ch, 'overall'), f'{r.overall:.4f}')
            self._set(ui.card(cid, ch, 'scalars'),
                      f'Crest {r.crest_factor:.2f}   Kurt {r.kurtosis:.2f}')
            self._update_one_x_text(cid, ch, r)
            if spec.averaging:
                self._set(ui.card(cid, ch, 'avg'),
                          averaging_text(r.n_averages, want, r.averaging_gap))
            n_found = len(r.peaks)
            self._set(ui.card(cid, ch, 'found'),
                      'no significant peaks' if n_found == 0
                      else f'{n_found} peaks, showing {cap}' if n_found > cap
                      else f'{n_found} peaks')
            top = r.peaks[:cap]
            rows = list(zip(np.round(r.freq[top], 2).tolist(),
                            np.round(r.spectrum[top], 6).tolist()))
            self._update_peaks_table(
                cid, ch, ['Frequency (Hz)', f'Amp., {r.unit} {r.amplitude_mode}'], rows)

    def _update_one_x_text(self, cid, ch, r) -> None:
        """The 1x level, or hidden with no shaft-speed reading: never 0.0."""
        tag = ui.card(cid, ch, 'one_x')
        if not dpg.does_item_exist(tag):
            return
        if r.one_x_hz is None:
            dpg.configure_item(tag, show=False)
            return
        amp = r.one_x_amplitude
        shown = '--' if amp is None else f'{amp:.4g} {r.unit} {r.amplitude_mode}'
        dpg.set_value(tag, f'1x @ {r.one_x_hz:.2f} Hz:  {shown}')
        dpg.configure_item(tag, show=True)

    def _update_peaks_table(self, cid, ch, columns, rows) -> None:
        """Refresh one card's peaks table in place, reusing its widgets.

        Rows are a pool: created on demand, then updated with set_value;
        surplus rows are hidden, not deleted. Only what changed since the
        last frame is pushed: the cells that differ, and the show state of
        the rows between the old and the new count. Evidence:
        CONTRIBUTING.md, "E19. GUI render cost".
        """
        with _profile.timed(_profile.GUI_PEAKS_TBL):
            table = ui.card(cid, ch, 'peaks')
            if not dpg.does_item_exist(table):
                return
            key = (cid, ch)
            columns, rows = tuple(columns), tuple(rows)
            known = key in self._peak_state
            old_cols, old_rows = self._peak_state.get(key, ((), ()))
            if known and (old_cols, old_rows) == (columns, rows):
                return
            self._peak_state[key] = (columns, rows)
            if columns != old_cols:
                for c, label in enumerate(columns):
                    col = ui.card_peak_col(cid, ch, c)
                    if dpg.does_item_exist(col):
                        dpg.configure_item(col, label=label)
                    else:
                        dpg.add_table_column(label=label, tag=col, parent=table)
            pool = self._peak_rows.get(key, 0)
            # With no known state (after a clear), any pooled row can be shown.
            n_old = len(old_rows) if known else pool
            while pool < len(rows):
                with dpg.table_row(parent=table, tag=ui.card_peak_row(cid, ch, pool)):
                    for c in range(len(columns)):
                        dpg.add_text('', tag=ui.card_peak_cell(cid, ch, pool, c))
                pool += 1
            self._peak_rows[key] = pool
            for i, row in enumerate(rows):
                before = old_rows[i] if i < len(old_rows) else None
                for c, value in enumerate(row):
                    if before is None or before[c] != value:
                        dpg.set_value(ui.card_peak_cell(cid, ch, i, c), f'{value}')
            n_new = len(rows)
            first = min(n_old, n_new) if known else 0
            for i in range(first, max(n_old, n_new)):
                dpg.configure_item(ui.card_peak_row(cid, ch, i), show=i < n_new)

    def _draw_waveform(self, spec, snapshot) -> None:
        cid = spec.chart_id
        for ch in self._series_channels(spec):
            r = (self.collector.result_view(snapshot, ch, None, None, peaks=False)
                 if self._has_data(spec, ch) else None)
            if r is None:
                self._set(ui.chart_series(cid, ch), [[], []])
                continue
            t_ms = r.time_vec * 1000.0
            # Integrated traces cover only the middle of the block
            # (overlap-save), so the trace can start after t = 0.
            if len(t_ms):
                self._time_x0_ms[cid] = float(t_ms[0])
            self._set(ui.chart_series(cid, ch), [t_ms.tolist(), r.time_data.tolist()])

    def _trend_data(self, spec) -> dict:
        """{ch: (times, values)}: each channel in its record view; ([], []) with no data."""
        channels = [ch for ch in self._series_channels(spec) if self._has_data(spec, ch)]
        data = self.collector.get_trend_for_display(None, None, channels)
        return {ch: data.get(ch, ([], [])) for ch in self._series_channels(spec)}

    def _draw_trend(self, spec) -> None:
        cid = spec.chart_id
        data = self._trend_data(spec)
        for ch in data:
            times, values = data.get(ch, ([], []))
            self._set(ui.chart_series(cid, ch), [list(times), list(values)])
        if spec.show_rpm and spec.tach_channel is not None:
            self._draw_rpm(spec)

    def _draw_rpm(self, spec) -> None:
        """Shaft speed on y2, in the rotation unit. No unit scaling.

        One line through every reading. A reading that is not 'ok' also gets
        an open circle and a bar from the 10th to the 90th percentile of the
        speed in its frame.
        """
        from rev80.tach import QUALITY_OK
        from rev80.util import DEFAULT_ROTATION_UNIT, rotation_scale
        unit = self.collector.config.rotation_unit or DEFAULT_ROTATION_UNIT
        scale = rotation_scale(unit) / 60.0
        trend = self.collector.get_rpm_trend().get(spec.tach_channel)
        xs, ys = [], []
        fx, fy, below, above = [], [], [], []
        if trend is not None:
            for t, r, p10, p90, q in zip(*trend):
                v = float(r) * scale
                if not math.isfinite(v):
                    continue
                xs.append(float(t))
                ys.append(v)
                if q != QUALITY_OK and math.isfinite(p10) and math.isfinite(p90):
                    fx.append(float(t))
                    fy.append(v)
                    below.append(max(0.0, v - float(p10) * scale))
                    above.append(max(0.0, float(p90) * scale - v))
        cid = spec.chart_id
        if not dpg.does_item_exist(ui.chart_rpm(cid)):
            return
        # The flag series are built with the line: one lookup for the three.
        dpg.set_value(ui.chart_rpm(cid), [xs, ys])
        dpg.set_value(ui.chart_rpm_flag(cid, 'marker'), [fx, fy])
        dpg.set_value(ui.chart_rpm_flag(cid, 'bar'), [fx, fy, below, above])

    def _rpm_flag_theme(self) -> int:
        """Open circle and error bar of a flagged shaft speed, made once."""
        theme = getattr(self, '_rpm_flag_theme_id', None)
        if theme is None or not dpg.does_item_exist(theme):
            colour = _c('YELLOW')
            with dpg.theme() as theme:
                with dpg.theme_component(dpg.mvAll):
                    dpg.add_theme_style(dpg.mvPlotStyleVar_Marker, dpg.mvPlotMarker_Circle,
                                        category=dpg.mvThemeCat_Plots)
                    dpg.add_theme_style(dpg.mvPlotStyleVar_MarkerSize, 4,
                                        category=dpg.mvThemeCat_Plots)
                    dpg.add_theme_color(dpg.mvPlotCol_MarkerOutline, colour,
                                        category=dpg.mvThemeCat_Plots)
                    dpg.add_theme_color(dpg.mvPlotCol_MarkerFill, (0, 0, 0, 0),
                                        category=dpg.mvThemeCat_Plots)
                    dpg.add_theme_color(dpg.mvPlotCol_ErrorBar, colour,
                                        category=dpg.mvThemeCat_Plots)
            self._rpm_flag_theme_id = theme
        return theme

    def _draw_orbit(self, spec, snapshot) -> None:
        """Channel Y against channel X, the same frame, each in its record unit."""
        cid = spec.chart_id
        if len(spec.channels) != 2 or spec.channels[0] == spec.channels[1]:
            return
        cx, cy = spec.channels
        tag = ui.chart_series(cid, cy)
        if (len(self._series_channels(spec)) != 2       # a tachometer is never a trace
                or not (self._has_data(spec, cx) and self._has_data(spec, cy))):
            self._set(tag, [[], []])
            return
        rx = self.collector.result_view(snapshot, cx, None, None, peaks=False)
        ry = self.collector.result_view(snapshot, cy, None, None, peaks=False)
        if rx is None or ry is None:
            self._set(tag, [[], []])
            return
        ix, iy = same_time_indices(rx.time_vec, ry.time_vec)
        self._set(tag, [rx.time_data[ix].tolist(), ry.time_data[iy].tolist()])

    # ------------------------------------------------------------------
    # Envelope
    # ------------------------------------------------------------------

    def _env_band(self, cid, signal, samplerate, ch):
        """The typed band, else the auto band of this frame (cached), else None."""
        lo_tag, hi_tag = ui.chart_env(cid, 'lo'), ui.chart_env(cid, 'hi')
        lo = float(dpg.get_value(lo_tag) or 0.0) if dpg.does_item_exist(lo_tag) else 0.0
        hi = float(dpg.get_value(hi_tag) or 0.0) if dpg.does_item_exist(hi_tag) else 0.0
        if lo > 0 and hi > lo:
            return (lo, hi)
        # Cached, so the auto band and the envelope axis stay the same from
        # frame to frame. A new sample rate makes a new key.
        key = (cid, ch, float(samplerate))
        if key in self._env_auto_band:
            return self._env_auto_band[key]
        try:
            band = rev80_env.suggest_band(signal, samplerate,
                                          fmax=envelope_search_fmax(samplerate))
        except (ValueError, IndexError):
            return None
        self._env_auto_band[key] = band
        return band

    def _on_env_band_change(self, cid) -> None:
        """Band edited by hand: drop the chart's cached auto bands, then redraw."""
        self._env_auto_band = {k: v for k, v in self._env_auto_band.items() if k[0] != cid}
        self.host._redraw()

    def _on_env_auto_band(self, cid) -> None:
        """Fill the band fields from the frame on screen, then redraw."""
        spec = self.layout.chart(cid)
        if spec is None:
            return
        snapshot = self.collector.snapshot()
        ch = next((c for c in self._series_channels(spec) if c in snapshot.frame), None)
        if ch is None:
            return
        signal, samplerate, _eu = self.collector.eu_scaled_raw(ch, snapshot.frame[ch])
        self._env_auto_band = {k: v for k, v in self._env_auto_band.items() if k[0] != cid}
        band = self._env_band(cid, signal, samplerate, ch)
        if band is None:
            return
        dpg.set_value(ui.chart_env(cid, 'lo'), float(band[0]))
        dpg.set_value(ui.chart_env(cid, 'hi'), float(band[1]))
        self.host._redraw()

    def envelope_series(self, spec, ch, sample):
        """(freq, amplitude) of one channel's envelope spectrum, or None.

        In the sensor quantity (no integration) and the channel's record mode.
        """
        sensor = self.collector.scope_sensors.get(ch)
        eu = sensor.engineering_units if sensor is not None else None
        unit, mode = rev80_charts.series_view('envelope', eu, self.collector.default_view_of(ch))
        if (sample is None or not self._has_data(spec, ch)
                or not rev80_charts.unit_reachable(eu, unit, 'envelope')):
            return None
        signal, samplerate, sensor_eu = self.collector.eu_scaled_raw(ch, sample)
        self._update_env_warning(spec.chart_id, samplerate)
        band = self._env_band(spec.chart_id, signal, samplerate, ch)
        if band is None:
            return None
        try:
            freq, amp = rev80_env.envelope_spectrum(signal, samplerate, band=band)
        except ValueError:
            self._set(ui.chart_env(spec.chart_id, 'info'),
                      f'band {band[0]:.0f}-{band[1]:.0f} Hz is outside this frame\'s usable range')
            return None
        info = ui.chart_env(spec.chart_id, 'lo')
        auto = ('' if dpg.does_item_exist(info) and float(dpg.get_value(info) or 0.0) > 0
                else '  (auto)')
        if len(freq):
            self._set(ui.chart_env(spec.chart_id, 'info'),
                      f'demodulating {band[0]:.0f}-{band[1]:.0f} Hz{auto}   '
                      f'envelope to {freq[-1]:.0f} Hz')
        return freq, amp * envelope_scale(sensor_eu, unit, mode)

    def _draw_envelope(self, spec, snapshot) -> None:
        for ch in self._series_channels(spec):
            out = self.envelope_series(spec, ch, snapshot.frame.get(ch))
            tag = ui.chart_series(spec.chart_id, ch)
            self._set(tag, [[], []] if out is None else [out[0].tolist(), out[1].tolist()])

    def _update_env_warning(self, cid, samplerate) -> None:
        """Warn when the raw-rate Nyquist is below envelope.MIN_USEFUL_NYQUIST_HZ."""
        tag = ui.chart_env(cid, 'warn')
        if not dpg.does_item_exist(tag):
            return
        nyquist = samplerate / 2.0
        if nyquist < rev80_env.MIN_USEFUL_NYQUIST_HZ:
            dpg.set_value(tag, f"This recording's acquisition bandwidth gives only "
                               f"{nyquist:.0f} Hz of headroom -- a bearing resonance "
                               f"(typically 2-20 kHz) may not fit under Nyquist at all. "
                               f"Envelope results here should not be trusted for genuine "
                               f"defect detection.")
            dpg.configure_item(tag, show=True)
        else:
            dpg.configure_item(tag, show=False)

    # ------------------------------------------------------------------
    # Trend cursor and burst lines
    # ------------------------------------------------------------------

    def update_cursors(self, snapshot) -> None:
        """A line on each trend chart at the browsed frame; hidden while streaming."""
        rel_time = None
        if not self.collector.is_streaming and snapshot.frame:
            sample = next((v for k, v in snapshot.frame.items() if isinstance(k, int)), None)
            rel_time = None if sample is None else float(sample.rel_time)
        for spec in self.layout.charts:
            if spec.chart_type not in TREND_CHART_TYPES:
                continue
            for sub, (_, y) in enumerate(self._plot_axes.get(spec.chart_id, [])):
                self._set_cursor(ui.chart_cursor(spec.chart_id, sub),
                                 ui.chart_axis(spec.chart_id, y), rel_time)

    def _set_cursor(self, tag: str, axis: str, rel_time: float | None) -> None:
        if rel_time is None:
            if dpg.does_item_exist(tag):
                dpg.configure_item(tag, show=False)
            return
        if not dpg.does_item_exist(axis):
            return
        if not dpg.does_item_exist(tag):
            dpg.add_inf_line_series([rel_time], tag=tag, parent=axis, label='##cursor')
            dpg.bind_item_theme(tag, self._cursor_theme())
        else:
            dpg.set_value(tag, [[rel_time]])
        dpg.configure_item(tag, show=True)

    def _cursor_theme(self) -> int:
        """The theme of the trend cursor, made once."""
        theme = getattr(self, '_cursor_theme_id', None)
        if theme is None or not dpg.does_item_exist(theme):
            with dpg.theme() as theme:
                with dpg.theme_component(dpg.mvAll):
                    dpg.add_theme_color(dpg.mvPlotCol_Line, _c('RED_LIGHT', 220))
                    dpg.add_theme_style(dpg.mvPlotStyleVar_LineWeight, 1.5)
            self._cursor_theme_id = theme
        return theme

    def set_burst_lines(self, rel_times) -> None:
        """Vertical lines at the burst trigger times on every trend chart; [] removes them."""
        self._burst_times = list(rel_times)
        for spec in self.layout.charts:
            if spec.chart_type not in TREND_CHART_TYPES:
                continue
            for sub, (_, y) in enumerate(self._plot_axes.get(spec.chart_id, [])):
                tag = ui.chart_bursts(spec.chart_id, sub)
                if dpg.does_item_exist(tag):
                    dpg.delete_item(tag)
                axis = ui.chart_axis(spec.chart_id, y)
                if self._burst_times and dpg.does_item_exist(axis):
                    dpg.add_inf_line_series(self._burst_times, parent=axis, tag=tag,
                                            label='Burst')

    # ------------------------------------------------------------------
    # Axes, legends, clear
    # ------------------------------------------------------------------

    def autoscale(self, time_window_offset_ms: float, time_window_range_ms: float) -> list[str]:
        """Scale every chart's axes; returns the axes locked with set_axis_limits.

        The host releases them one frame later, so the user can pan and zoom.
        Each unit's y axis is scaled to its own series.
        """
        locked: list[str] = []
        for spec in self.layout.charts:
            cid = spec.chart_id
            axis = {a: ui.chart_axis(cid, a) for a in ('x', 'xb', 'y', 'yb', 'y2')}
            if not dpg.does_item_exist(axis['x']):
                continue
            xs = [axis[a] for a in ('x', 'xb') if dpg.does_item_exist(axis[a])]
            ys = [axis[a] for a in ('y', 'yb') if dpg.does_item_exist(axis[a])]
            kind = spec.chart_type
            if kind == 'waveform' and self.collector.config.acquisition_period > 0.5:
                start = self._time_x0_ms.get(cid, 0.0) + time_window_offset_ms
                for x in xs:
                    dpg.set_axis_limits(x, start, start + time_window_range_ms)
                    locked.append(x)
                for y in ys:
                    dpg.fit_axis_data(y)
            elif kind == 'waterfall':
                self._waterfall.autoscale(spec)
            elif kind == 'trend':
                locked += self._autoscale_trend(spec, xs)
                if dpg.does_item_exist(axis['y2']):
                    dpg.fit_axis_data(axis['y2'])
            else:
                for a in xs + ys:
                    dpg.fit_axis_data(a)
        return locked

    def _autoscale_trend(self, spec, xs: list) -> list[str]:
        """x over every series, padded; each unit's y axis from 0 to 1.1 x its peak."""
        data = self._trend_data(spec)
        times = [t for ts, _ in data.values() for t in ts if math.isfinite(t)]
        locked = []
        for x in xs:
            if times:
                pad = max((max(times) - min(times)) * 0.1, 0.5)
                dpg.set_axis_limits(x, min(times) - pad, max(times) + pad)
                locked.append(x)
            else:
                dpg.fit_axis_data(x)
        by_axis: dict[str, list[float]] = {}
        for ch, name in self._axis_of(spec.chart_id).items():
            values = data.get(ch, ([], []))[1]
            by_axis.setdefault(name, []).extend(v for v in values if math.isfinite(v))
        for name in ('y', 'yb'):
            y = ui.chart_axis(spec.chart_id, name)
            if not dpg.does_item_exist(y):
                continue
            peak = max(by_axis.get(name, []), default=0.0)
            if peak > 0.0:
                dpg.set_axis_limits(y, 0.0, peak * 1.1)
                locked.append(y)
            else:
                dpg.fit_axis_data(y)
        return locked

    def ensure_legends(self) -> None:
        """Re-create a legend that dearpygui dropped after a series change."""
        for spec in self.layout.charts:
            for sub in range(len(self._plot_axes.get(spec.chart_id, []))):
                plot = ui.chart_plot(spec.chart_id, sub)
                legend = ui.chart_legend(spec.chart_id, sub)
                if dpg.does_item_exist(plot) and not dpg.does_item_exist(legend):
                    dpg.add_plot_legend(location=dpg.mvPlot_Location_East, tag=legend,
                                        parent=plot)

    def clear(self) -> None:
        """Empty every series and card: the cache was cleared."""
        for spec in self.layout.charts:
            cid = spec.chart_id
            for ch in set(spec.channels):
                self._set(ui.chart_series(cid, ch), [[], []])
                self._set(ui.chart_one_x(cid, ch), [[]])
            self._set(ui.chart_rpm(cid), [[], []])
            self._set(ui.chart_rpm_flag(cid, 'marker'), [[], []])
            self._set(ui.chart_rpm_flag(cid, 'bar'), [[], [], [], []])
            if spec.chart_type == 'summary':
                self._update_cards(spec, dict.fromkeys(self._series_channels(spec)))
            for sub in range(len(self._plot_axes.get(cid, []))):
                tag = ui.chart_cursor(cid, sub)
                if dpg.does_item_exist(tag):
                    dpg.configure_item(tag, show=False)
            if spec.chart_type == 'waterfall':
                for ch in self._series_channels(spec):
                    self._waterfall._empty_rows(
                        cid, ch, gui_waterfall.n_rows_for(self.collector.config.cache_frames))
        self._waterfall.clear()
        self._env_auto_band.clear()
