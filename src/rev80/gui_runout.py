"""The Runout tab of the configuration dialog: the slow-roll runout tool.

Select a channel and a point interval, then Start. Start sets DC coupling on
the channel (a probe's gap voltage is DC) and starts the stream; Stop, and a
close of the dialog, restore the coupling that the channel had. The trend
reads the continuous recording (`rev80.runout.RunoutTrend`). Later this tool
moves to Tools > Runout in a menu bar (R74).

README.md, "Slow-roll runout".
"""

from __future__ import annotations

import logging

import dearpygui.dearpygui as dpg
import numpy as np

from rev80 import runout as rev80_runout
from rev80.util import UI_Elements as ui

log = logging.getLogger(__name__)

_NONE = "(none)"


def _label(cfg, ch: int) -> str:
    return f"{chr(65 + ch)}: {cfg.name_for(ch)}"


class RunoutTab:
    """The widgets and the run state of the Runout tab."""

    def __init__(self, host):
        self.host = host
        self.trend: 'rev80_runout.RunoutTrend | None' = None
        # (channel, coupling before Start) while a run holds the channel.
        self._held: 'tuple[int, str] | None' = None
        self._shown_points = -1

    @property
    def collector(self):
        return self.host.collector

    @property
    def running(self) -> bool:
        return self._held is not None

    # ------------------------------------------------------------------
    # Build and populate
    # ------------------------------------------------------------------

    def build(self) -> None:
        """The static widgets. Call inside the tab of the dialog."""
        dpg.add_text("Slow-roll runout")
        dpg.add_separator()
        dpg.add_combo(label="Channel", tag=ui.RUNOUT_CHANNEL, items=[_NONE],
                      default_value=_NONE, width=220)
        self.host._tooltip(ui.RUNOUT_CHANNEL,
                           "The displacement probe. Start sets DC coupling on it; "
                           "Stop gives back its coupling.")
        dpg.add_input_float(label="Point interval (ms)", tag=ui.RUNOUT_INTERVAL_MS,
                            default_value=rev80_runout.DEFAULT_INTERVAL_S * 1e3,
                            min_value=rev80_runout.MIN_INTERVAL_S * 1e3,
                            max_value=rev80_runout.MAX_INTERVAL_S * 1e3,
                            min_clamped=True, max_clamped=True, step=0, width=120,
                            format="%.0f")
        self.host._tooltip(ui.RUNOUT_INTERVAL_MS,
                           "Each point is the mean of this much signal.")
        with dpg.group(horizontal=True):
            dpg.add_button(label="Start", tag=ui.RUNOUT_START_BTN, width=90,
                           callback=lambda: self.toggle())
            dpg.add_button(label="Clear", tag=ui.RUNOUT_CLEAR_BTN, width=90,
                           callback=lambda: self.clear())
        dpg.add_text("", tag=ui.RUNOUT_STATUS, wrap=0)
        dpg.add_text("--", tag=ui.RUNOUT_READOUT)
        with dpg.plot(label="Gap signal", height=-1, width=-1, tag=ui.RUNOUT_PLOT):
            dpg.add_plot_axis(dpg.mvXAxis, label="s from Start", tag=ui.RUNOUT_PLOT_X)
            with dpg.plot_axis(dpg.mvYAxis, label="mV", tag=ui.RUNOUT_PLOT_Y):
                dpg.add_line_series([], [], label="gap", tag=ui.RUNOUT_SERIES)
                dpg.add_inf_line_series([], label="1x", tag=ui.RUNOUT_MARKS)

    def populate(self) -> None:
        """Fill the channel list from the enabled vibration channels."""
        if not dpg.does_item_exist(ui.RUNOUT_CHANNEL):
            return
        cfg = self.collector.config
        items = [_NONE] + [_label(cfg, ch) for ch in cfg.vibration_channels]
        dpg.configure_item(ui.RUNOUT_CHANNEL, items=items)
        if dpg.get_value(ui.RUNOUT_CHANNEL) not in items:
            dpg.set_value(ui.RUNOUT_CHANNEL, _NONE)

    def _selected_channel(self) -> 'int | None':
        val = dpg.get_value(ui.RUNOUT_CHANNEL) or _NONE
        return None if val == _NONE else ord(val[0]) - 65

    def _status(self, text: str) -> None:
        if dpg.does_item_exist(ui.RUNOUT_STATUS):
            dpg.set_value(ui.RUNOUT_STATUS, text)

    # ------------------------------------------------------------------
    # Start and stop
    # ------------------------------------------------------------------

    def toggle(self) -> None:
        if self.running:
            self.stop()
        else:
            self.start()

    def start(self) -> bool:
        """Hold the channel in DC coupling, start the stream and a new trend."""
        ch = self._selected_channel()
        if ch is None:
            self._status("Select a channel.")
            return False
        if self.collector.sensor is None:
            self._status("Connect a device first.")
            return False
        if self.host._refuse_while_recording("Runout start"):
            self._status("Not during a monitor recording.")
            return False
        cfg = self.collector.config
        self._held = (ch, cfg.coupling_for(ch))
        self._set_coupling(ch, 'DC')
        interval = float(dpg.get_value(ui.RUNOUT_INTERVAL_MS)) / 1e3
        tach = cfg.tach_channels[0] if cfg.tach_channels else None
        self.trend = rev80_runout.RunoutTrend(ch, interval, tach_ch=tach)
        self._shown_points = -1
        if self.collector.is_streaming:
            self.host._stop_stream()
        self.collector.reconnect_stream()
        self.host._start_stream()
        # A started stream starts a new recording (None until its first
        # block), so the trend reads it whole. With no restart, skip what
        # the recording held before Start.
        self.trend.begin(self.collector.recording)
        dpg.configure_item(ui.RUNOUT_CHANNEL, enabled=False)
        dpg.configure_item(ui.RUNOUT_INTERVAL_MS, enabled=False)
        dpg.configure_item(ui.RUNOUT_START_BTN, label="Stop")
        self._status(f"Recording {_label(cfg, ch)}, DC coupled.")
        return True

    def stop(self) -> None:
        """Stop the stream and give the channel back its coupling. Keep the trend."""
        if not self.running:
            return
        ch, coupling = self._held
        self._held = None
        if self.collector.is_streaming:
            self.host._stop_stream()
        self._set_coupling(ch, coupling)
        self.collector.reconnect_stream()
        if dpg.does_item_exist(ui.RUNOUT_START_BTN):
            dpg.configure_item(ui.RUNOUT_CHANNEL, enabled=True)
            dpg.configure_item(ui.RUNOUT_INTERVAL_MS, enabled=True)
            dpg.configure_item(ui.RUNOUT_START_BTN, label="Start")
        self._status(f"Stopped. Coupling of {chr(65 + ch)} is {coupling} again.")

    def on_dialog_close(self) -> None:
        """The dialog closes: a run ends and the coupling goes back."""
        self.stop()

    def _set_coupling(self, ch: int, coupling: str) -> None:
        """Set the coupling in the config and in the Channels-tab combo.

        The dialog close reads the combo back into the config, so both must
        agree. The combo is locked while a run holds the channel.
        """
        self.collector.config.channel_couplings[ch] = coupling
        tag = ui.scope_ch_coupling(ch)
        if dpg.does_item_exist(tag):
            dpg.set_value(tag, coupling)
            dpg.configure_item(tag, enabled=not self.running)

    def clear(self) -> None:
        if self.trend is not None:
            self.trend.clear()
            self._shown_points = -1

    # ------------------------------------------------------------------
    # Render tick
    # ------------------------------------------------------------------

    def update(self) -> None:
        """Read the new points and redraw. Call once for each render tick."""
        if self.trend is None:
            return
        if self.running:
            self.trend.update(self.collector.recording)
        n = len(self.trend.values_mv)
        if n == self._shown_points or not dpg.does_item_exist(ui.RUNOUT_SERIES):
            return
        self._shown_points = n
        self._draw()

    def _draw(self) -> None:
        trend = self.trend
        t, v = trend.times, trend.values_mv
        t0 = t[0] if t.size else 0.0
        unit = rev80_runout.displacement_unit(
            self.collector.scope_sensors.get(trend.ch))
        scale, name = (1.0, "mV") if unit is None else (1.0 / unit[1], unit[0])
        dpg.set_value(ui.RUNOUT_SERIES, [(t - t0).tolist(), (v * scale).tolist()])
        dpg.set_value(ui.RUNOUT_MARKS, [(trend.marks - t0).tolist()])
        dpg.configure_item(ui.RUNOUT_PLOT_Y, label=name)
        dpg.fit_axis_data(ui.RUNOUT_PLOT_X)
        dpg.fit_axis_data(ui.RUNOUT_PLOT_Y)
        dpg.set_value(ui.RUNOUT_READOUT, self._readout(unit))
        if trend.full:
            self._status(f"{rev80_runout.MAX_RUNOUT_POINTS} points: the oldest "
                         "points are removed.")

    def _readout(self, unit: 'tuple[str, float] | None') -> str:
        s = self.trend.stats()
        if s.range_mv is None:
            return "Waiting for data..."

        def both(mv: float) -> str:
            if unit is None:
                return f"{mv:.1f} mV"
            return f"{mv / unit[1]:.3f} {unit[0]} ({mv:.1f} mV)"

        return (f"Range {both(s.range_mv)}\n"
                f"Gap {both(s.last_mv)}   min {both(s.min_mv)}   max {both(s.max_mv)}\n"
                f"Points {np.count_nonzero(np.isfinite(self.trend.values_mv))}")
