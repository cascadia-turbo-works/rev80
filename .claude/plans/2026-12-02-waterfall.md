# Waterfall chart (R24, part) — plan draft

Status: implemented 2026-12-02, not committed. GUI not seen on screen (no
viewport from an automated session); GUI time on a 4824A not measured. Source: `plot_waterfall()` in
`falador:code/reveng/projects/AirProducts/airproducts_event.py:872` (plotly).

## What the plotly version does

- One subplot for each channel (probe).
- For each frame from back (latest) to front (earliest): a fill in the
  background colour from `t` to `t + k * a` (it hides the rows behind), then
  the spectrum line at `y = t + k * a`.
- x: frequency 0 to `fmax`. y: time of the frame. `k`: time per amplitude
  unit (`min_per_mil`).
- Extras: reference frequency lines with labels, event markers at a time, a
  scale bar "1 mil P-P".

## Port to dearpygui

1. `charts.py`: add `'waterfall'` to `CHART_TYPES` and `CHART_TYPE_LABELS`;
   add it to `MODE_CHART_TYPES`; not in `SHARED_AXIS_CHART_TYPES` (one
   subplot for each channel, own unit, as an orbit has no shared axis).
   Add `ChartSpec.n_frames` (default 15, clamped to the cache at use) with
   `to_dict`/`from_dict`. Tests in `tests/test_charts.py`.
2. `gui_charts.py`, build: `dpg.subplots(n_channels, 1, link_all_x=True)`;
   each plot x "Frequency, Hz", y "Frame time, s".
   Series for each frame, created latest first (dearpygui draws in creation
   order): `add_shade_series(f, y_top, y1=t)` bound to a theme with the plot
   background colour, then `add_line_series(f, y_top)` with the channel
   theme. Create a fixed pool of `n_frames` pairs at build; set values on
   draw (no create or delete on the render path).
3. Frames: the N most recent valid frames up to and including the displayed
   frame (the same rule as averaging, `_contiguous_history`). Overflow and
   degraded frames are left out, as the trend does.
4. Spectra: each frame in the channel's record unit and mode, through
   `DataCollector.result_view()`-equivalent for a past sample
   (`_view_of_sample`). Cache by (sample id, ch, view key) in `ChartsView`:
   past spectra do not change, so each render computes one new spectrum,
   not N.
5. Scale `k`: automatic. The largest amplitude of the shown frames is 3
   frame spacings high. A scale bar (a line series and `add_plot_annotation`)
   gives a round amplitude value in the unit, because the crosshair y is
   time plus scaled amplitude, not amplitude.
6. 1x line: an `add_inf_line_series` at the shaft rate of the displayed
   frame, as on the spectrum. Reference frequencies and event markers: not
   in this step.
7. `gui_charts_tab.py`: an "Frames" integer input for a waterfall, as for
   `n_averages`.
8. Measure GUI time on the simulator and on a 4824A (8 channels, 15 and 32
   frames) before done; table in CONTRIBUTING "5. Design evidence".
9. Update README (Charts), CHANGELOG, PROGRESS R24 in the same change.

## Owner decisions (2026-12-02)

- Time axis: frame time from stream start, as the trend. Plus a region of
  interest: subplots 1:3, a trend on top on the cache time span, a
  two-headed slider below it (default: the full cache), the waterfall
  below. dearpygui has no two-headed slider: a thin plot with a drag
  rectangle is the slider.
- Flagged (overflow, degraded) frames: shown dimmed (grey, no fill), not
  in the scale.
