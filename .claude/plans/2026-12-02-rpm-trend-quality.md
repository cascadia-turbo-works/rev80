# Trend every shaft-speed reading, with its quality flag (R77) — plan draft

Status: implemented 2026-12-02 on branch `plan/r77-rpm-trend-quality`; CHANGELOG and PROGRESS name it `feat/rpm-trend-quality` (rename before merge)
(worktree `r77-plan`, from `feat/plot-setup`). D1 and D2 decided by the
owner (below). Open until the owner tests it live. Not verified on hardware. GUI not seen on screen (no
viewport from an automated session).

## The problem

A reading with quality `'unsteady'` or `'inconsistent'` has an RPM, but it
does not go to the RPM trend. A startup, a coastdown or a load change is
`'unsteady'` (speed change > 1.0 % in one block, `SPEED_DRIFT_MAX_PCT`), so
the trend is empty for exactly the events that R10 and R77 want to see.

The rule today is in four places, all `is_usable` filters:

| Place | Path |
|---|---|
| `DataCollector.advance_frame()` | `collector.py` ~1785: live trend point |
| `DataCollector._rebuild_trends_from_frames()` | `collector.py` ~1226: session and burst load |
| `GUI` trend chart | `gui_charts.py` `_draw_rpm()`: draws what the trend holds |
| Documentation | CLAUDE.md "Tachometer channels", README "Charts / Trend", CONTRIBUTING E14.6 |

The speed gate is a different consumer: `speed_ok(usable_rpm)` in
`result_view()`, `current_rpm(usable_only=True)`, and
`monitor.anomaly.valid_results()`.

## The rule after R77

- **Trend**: every reading with an `rpm` (quality `'ok'`, `'unsteady'`,
  `'inconsistent'`) gets a trend point, with its quality.
  `'no_signal'` and `'too_few_edges'` have `rpm = None`: no point, as today.
- **Speed gate, reference latch, baseline, alarms**: unchanged. Usable
  readings only. The gate still fails closed. `TachResult.is_usable` keeps
  its meaning; only its docstring changes ("must not go to a speed gate, a
  baseline or an alarm; the trend shows it with its flag").
- **Storage**: the quality goes beside the value in `/tach_trend`.

## Steps

### 1. Collector trend model (`collector.py`)

1. `_empty_tach_trend()`: add `'quality': np.empty(0, dtype=object)`.
2. `_update_tach_trend(ch, rel_time, rpm, quality)`: append and trim the
   three arrays together (`trend_max_points`).
3. `advance_frame()`: condition becomes `tres.rpm is not None`; pass
   `tres.quality`. Update the docstring ("only a usable shaft speed is").
4. `_rebuild_trends_from_frames()`: same change; build the `quality` array.
   Update the docstring.
5. `get_rpm_trend()`: return `{ch: (rel_times, rpm, quality)}`. Callers:
   `gui_charts._draw_rpm()` and four tests (`test_session_trend_from_frames`,
   `test_tach_persistence`, `test_tach_pipeline`, `test_gui_charts`).
6. `clear_trend()` and `init_trend_channels()` use `_empty_tach_trend()`,
   so they get the key with no change. `test_gui_collector_swap.py:127` and
   `test_gui_charts.py:624` build a trend dict by hand; add `quality` there.

### 2. File format (`/tach_trend/{ch}/quality`)

- Save: dataset `quality`, `h5py.string_dtype('ascii')`, (M,), beside
  `rel_times` and `rpm`.
- Load: read it. See decision D1 for a version-6 file without it.
- `_FILE_VERSION` stays 6: version 6 is not released (last tag v0.1.4).
- `session.h5` (version 7) needs no change: its speed trend is rebuilt from
  the frames, and `tach_for()` computes the quality again from the stored
  edge times.
- README "Data files": add the line
  `/tach_trend/{ch}/quality  (M,) str  ok | unsteady | inconsistent`.

### 3. Trend chart (`gui_charts.py`)

- Keep the line series on y2 through **all** points, so a ramp is a
  continuous line.
- Add one scatter series on y2 for each flag (decision D2), built in the
  same block as `ui.chart_rpm(cid)` (~line 402), with a marker theme
  made once. New tag helpers in `util.py` beside `chart_rpm`.
- `_draw_rpm()`: split the points by quality into the line and the flag
  series. Clear the flag series where `chart_rpm` is cleared (~line 1058).
- Legend labels: "`<name>` shaft speed", "`<name>` unsteady",
  "`<name>` inconsistent". A hidden legend entry hides its markers.
- No create or delete on the render path; only `set_value`.

### 4. Tests (write first; revert check for each)

| Test | File | Checks |
|---|---|---|
| unusable reading fails the gate **and is trended with its flag** | `test_tach_usable.py` (rewrite of `test_unusable_reading_fails_the_gate_and_is_not_trended`) | `speed_ok is False`, trend size 1, `quality[0] == quality` |
| unusable reading does not latch the reference | `test_tach_usable.py` | unchanged; must still pass |
| no-signal frame gives no point | `test_tach_usable.py` | `rpm None` gives trend size 0 |
| ramp is trended | `test_tach_pipeline.py` | a pulse train with a linear speed ramp (> 1 % per block), made in the test: the simulator makes a fixed speed only (`simulation.py:249`). Every block has a point, flagged `'unsteady'`, RPM rising monotonic |
| quality trimmed with values | `test_tach_usable.py` | `trend_max_points = 3`, 5 updates: three arrays of length 3, aligned |
| rebuild keeps flags | `test_session_trend_from_frames.py` | a session with an unsteady frame rebuilds with the flag |
| save/load round trip | `test_tach_persistence.py` | `quality` dataset written, read back equal |
| D1 case | `test_tach_persistence.py` | per decision D1 |
| chart split | `test_gui_charts.py` | line has all points; flag series have only flagged points |
| gate, baseline, alarm unchanged | existing `test_anomaly*`, `test_speed_gate*` | still pass with no change |

Revert check: restore the `is_usable` filter in `advance_frame()` and in the
rebuild; the new trend tests must fail.

### 5. Documentation (same change)

- **CLAUDE.md**, "Tachometer channels": replace "Only a usable reading goes
  to the speed gate and the RPM trend" with: the speed gate, the baseline
  and the alarms get a usable reading only; the RPM trend gets every
  reading that has an `rpm`, with its quality, and shows a flagged point
  with a marker.
- **CONTRIBUTING.md** E14.6: change the paragraph "An 'inconsistent' or
  'unsteady' reading keeps its `rpm` ..." to the same rule; add one line on
  why (a ramp is unsteady by definition; the trend must show it).
- **README.md**: "Charts / Trend" ("A frame with no usable reading has no
  point" becomes the flag rule and the marker legend); "Tachometer" section;
  "Data files" (the new dataset).
- **doc/CHANGELOG.md**: new entry under [Unreleased], with a before/after
  (ramp: N blocks, 0 points before, N points after).
- **doc/PROGRESS.md**: R77 status; R10 note (startup and coastdown now on
  the RPM trend).

### 6. Verification

- `python -m ruff check src/ tests/`, full pytest (`--ignore` the hw file).
- If the 4424A is connected: AWG square wave on channel A as the tach, with
  a frequency sweep (the AWG sweep mode), headless run, save, load in a
  script: trend points through the sweep flagged `'unsteady'`, steady parts
  `'ok'`, and `speed_ok` False on every flagged frame. Not a GUI run.
- Offer a `vibration-engineer` review before close (gate rule and the
  meaning of an `'inconsistent'` point).

## Decisions (owner, 2026-12-02)

**D1. A version-6 file without `/tach_trend/{ch}/quality`.** Read it as all
`'ok'`, with no spread (NaN). True, not a guess: before R77 only `'ok'`
readings went to the trend.

**D2. How a flagged point shows.** The line stays continuous through every
reading at or above the slowest measurable speed (`slowest_rpm_for` of the
acquisition period), whatever the flag. A flagged (`'unsteady'` or
`'inconsistent'`) point also gets an open circle and a vertical error bar
from the 10th to the 90th percentile of the speed in the frame.

Implementation of D2:
- `TachResult.rpm_spread`: percentiles of 60 / (time of each whole
  revolution), consecutive revolutions overlapping. Whole revolutions, so
  the line spacing of a multi-ppr encoder does not widen the bar.
- dearpygui 2.0.0 `add_error_series` (vertical by default) and
  `add_scatter_series`, one theme: `mvPlotMarker_Circle`, transparent
  `MarkerFill`, yellow outline and bar. Both series have one label, so one
  legend entry hides both.
- `_draw_rpm` checks only the line series exists, then sets the three
  (render-path rule: one item lookup, not one for each series).
- Stored as `/tach_trend/{ch}/rpm_p10` and `rpm_p90` beside `quality`.

## Not in scope

- The vibration trend: an off-speed frame is still trended as today (only
  overflow and degraded frames are left out). No change.
- Frames that a render stall skipped get no RPM point, as before.
- Below the slowest measurable speed (180 RPM at 1 s, 1 ppr) the quality is
  `'too_few_edges'`: no point. The end of a coastdown is not shown. Note
  this in README "Tachometer".
- `_build_anomaly_hook` (both copies): no change, because the gate is
  unchanged.
