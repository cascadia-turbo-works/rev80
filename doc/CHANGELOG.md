# Changelog

All notable changes to **Rev80** are documented here.
Sections dated before the 2026-08 rebrand describe the project under its
former name, vibechecker, and retain it as an accurate record.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [Unreleased]

### feat/plot-setup — fix: the tachometer flags a speed change of 1 % (R63, 2026-12-04)

#### Fixed
- **A shaft speed change was flagged `unsteady` only at about 2 %, not at
  the documented 1 %.** The drift value was half the speed change over the
  frame. Measured with an AWG speed ramp on a 4824A. The drift value is
  now the speed change over the frame, and the limit stays 1.0 %. Drift
  values in files written before this change are half the change.

### feat/plot-setup — fix: the overall at the band edges (R35, 2026-12-04)

#### Fixed
- **A tone at the lower band edge read up to 8.7 dB low on hardware.** The
  scope samples about 320 ppm slow, so the spectral line of the band edge
  fell just below it and the overall left it out. The simulator runs at the
  exact rate and did not show it.
- **A tone on either band edge read 1 to 2 dB low**, because the overall
  cut the part of its spectral line outside the edge.

#### Changed
- The overall keeps one spectral line outside each band edge. A tone one
  line outside the band now counts at about −2 dB; three lines outside it
  is below −30 dB.
- The high-pass loses 0.45 dB at the band edge, not 0.92 dB: the knee
  moves from 0.834 to 0.757 × the edge (7.57 Hz for a 10 Hz edge).
- Result on a 4824A, band 10 to 1000 Hz: a 10 Hz tone reads −0.55 dB (was
  −8.73 dB) and a 1000 Hz tone −0.10 dB (was −2.04 dB). Both are now inside
  the ±10 % of ISO 2954.

### feat/continuous-buffer — R84: Capture replaces Single (2026-12-04)

#### Changed
- The **Single** button is now **Capture**. It streams until the frame
  cache is full (the cache depth), then stops: a snapshot of a machine in
  steady running, for a route. The cache and the recording hold exactly the
  captured frames: blocks after the last frame are dropped. The button shows
  `Capturing k/n`; a second click stops early. Not during a monitor
  recording. `DataCollector.start_capture()`, `capture_done`.
- A capture discards the first two frames of the stream, then counts. On
  a 4824A with a 500 mV/g sensor the first frame read 2 to 4 % high in
  velocity; the second was within 1 %.

### feat/continuous-buffer — R82: slow-roll runout tool (2026-12-03)

#### Added
- **Runout** tab in the configuration dialog: the DC gap signal of a
  displacement probe while the shaft turns slowly, as a trend of the mean of
  each point interval (1 to 1000 ms, default 10 ms), with the range
  (max − min), the gap, min and max, in mV and in the probe's displacement
  unit. Tachometer pulses are 1x marks. **Start** sets DC coupling on the
  channel and starts the stream; **Stop** and the dialog close give back the
  coupling. Points that touch overflow, a degraded block or a gap are left
  out. Display only, no save. `runout.py` reads the recording (R81).

### feat/continuous-buffer — R81: the recording core (2026-12-03)

#### Added
- `rev80.recording.Recording`: the continuous recording of a stream. A
  ring buffer of the last 120 s of every channel in mV (float32), after the
  anti-alias filter and before the high-pass, with overflow and degraded
  intervals, gap discontinuities and tachometer edges. `DataCollector`
  appends each block in `receive_data`. Nothing that the views show reads
  it yet. 8 channels × 3200 samples: 0.04 ms for each block (i7-1260P).
  CONTRIBUTING 4.10.

### feat/continuous-buffer — anti-alias continuity across blocks (2026-12-03)

#### Fixed
- The anti-alias filter of `PicoScopeStream` filtered each block alone and
  read zeros outside it. About 29 samples at each end of each block were
  wrong: −6.5 V for a −10 V DC input at sample 0 (q = 3), 322 mV on a
  1000 mV tone. Stored hardware frames show it: sample 0 has 0.70 of the
  interior RMS over 38 400 field frames. The overall changed +0.002 %, crest
  factor and kurtosis less than 0.01 %; tachometer readings did not change.
  The time waveform and DC levels were wrong at the block edges.
- `StreamDecimator` carries the filter history from block to block. The
  stream now equals one continuous filter run, 1.25 ms late (32 samples).
  The cost is the same (2.21 ms for 8 channels, 3200 samples). On a 4824A
  with an AWG sine and DC offset, sample 0 of a block was wrong by 185 mV
  and is now wrong by 0.65 mV (the noise). CONTRIBUTING E24.

### feat/rpm-trend-quality — R77: trend every shaft-speed reading (2026-12-02)

#### Changed
- The RPM trend records every reading at or above the slowest measurable
  shaft, whatever its quality. Before, an `unsteady` or `inconsistent`
  reading had an RPM but no trend point, so a startup, a coastdown or a
  load step left the trend empty. Test ramp, 1200 to 2100 RPM over three
  2 s frames: 0 points before, 3 points after, each `unsteady`.
- The speed gate, the reference latch, the baselines and the alarms do not
  change: they use `ok` readings only, and the gate still fails closed.
- The trend chart draws one line through all points. A flagged point also
  has an open circle and a vertical bar from the 10th to the 90th
  percentile of the speed of each whole revolution in the frame
  (`TachResult.rpm_spread`). One legend entry hides both.
- `DataCollector.get_rpm_trend()` returns an `RpmTrend` (`rel_times`,
  `rpm`, `rpm_p10`, `rpm_p90`, `quality`) for each channel, not a pair.

#### Measured (hardware, 2026-12-04)
- 4824A, an AWG speed ramp of 3 % per frame: 20 of 20 points trended as
  `unsteady`, and the speed gate closed on each. A real machine at
  2602 RPM: 30 of 30 points `ok`.

#### Fixed
- README "Reading quality" said that a flagged reading goes to the speed
  gate. It does not.

#### File format
- Measurement files (version 6, not yet released) store
  `/tach_trend/{ch}/rpm_p10`, `rpm_p90` and `quality`. A version-6 file
  without them reads as all `ok`, with no range: such a file held only
  `ok` readings. Session files do not change: their speed trend is rebuilt
  from the stored edge times.

### feat/r47-settling — R47: frame time from the first frame (2026-12-02)

#### Changed
- `rel_time` counts from the first frame of the stream: that frame has
  `rel_time` 0. Before, `PicoScopeStream` counted from `start()`, so the
  first frame got the start latency plus one frame time, and the trend
  and the waterfall did not start at 0. The simulated stream gave the
  first frame its generation time (a few ms). A recovery keeps the time
  base, so a device gap still shows as a jump.

#### Added
- `scripts/settling-probe`: starts the stream several times on a scope
  and prints the overall of each early frame against the settled value
  of its run, and the frame from which all runs are within a tolerance.

#### Measured (simulation, R47)
- The digital chain is not the cause of the high first frame. Frames 0
  to 3 after a start, 203.3 Hz tone, 2000 Hz F_max, 2 Hz bins, overall
  error against the true RMS:

  | DC offset | High-pass | Frame 0 | Frames 1 to 3 |
  |---|---|---|---|
  | 0 mV | 2 Hz | +0.000 % | +0.000 % |
  | 0 mV | 10 Hz | +0.000 % | -0.000 % |
  | 1000 mV | 2 Hz | +0.000 % | +0.000 % |
  | 1000 mV | 10 Hz | +0.000 % | -0.000 % |

  The high-pass state is seeded from the block mean, and the anti-alias
  FIR has no state between blocks (its edge effect is the same in every
  frame). The remaining candidate is analog: the scope AC coupling or
  the IEPE coupler.

#### Measured (hardware, 2026-12-04)
- 4824A, band 10 to 1000 Hz, 1 s frames, 5 starts. A 500 mV/g sensor on a
  running machine: frame 0 within ±2 % in acceleration and +2 to +4 % in
  velocity; frame 1 within 1 %.

### feat/plot-setup — R80: edit the chart layout on the main window (2026-12-03)

#### Added
- **Edit layout** (a tab, or `Ctrl+L`): edit the pages where they show.
  In edit mode you can add a page, rename it, select its layout, split a
  frame side by side or stacked, close a frame, and put a pane in a frame
  or make a new one. Each frame shows the chart settings of its pane in
  place of the plot.
- **Custom layouts.** A page is not limited to the presets. A layout that
  you split, close or drag is saved as `custom`.
- **Drag a frame edge** to change its size, in or out of edit mode. Rev80
  keeps the new ratios.
- With a device connected, each edit is saved to `charts.yaml` at once.
- You can edit the layout during a Monitor Mode recording. The recording
  gets every frame, and its session file keeps the layout from its start.

#### Changed
- Layout format (`charts.yaml`, and the layout in measurement files 6 and
  session files 7): a `custom` page also stores its `split`. Preset pages
  are stored as before.

### feat/waterfall — waterfall draw budget (2026-12-02)

#### Changed
- The region of interest of a waterfall holds at most the frames that
  Rev80 can draw in a quarter of the frame period. Rev80 measures the draw
  time while it runs. The note above the trend shows the limit. With no
  region set, the pane shows the latest frames up to the limit
  (**Latest frames**).
- On a 1200-frame file with 8 channels of 2001 bins and 1 s frames, each
  draw took 1.1 s. Now the limit is 15 frames, and a draw takes 190 ms to
  225 ms (i7-1260P, no viewport). CONTRIBUTING.md, "E23. Waterfall draw
  budget".

### feat/waterfall — R24: waterfall chart (2026-12-02)

#### Added
- **Waterfall chart** (`chart_type: waterfall`). One pane has a trend of
  the chart's channels over the span of the frame cache, a bar that
  selects the region of interest, and one waterfall plot for each channel.
  Each row is the record spectrum of a cached frame, drawn at its frame
  time, so a gap in the stream shows as a larger space.
- The colour of a row shows the amplitude, from 0 to the peak of the
  region. A scale bar gives the amplitude, because the crosshair y value
  is a time. An overload or degraded frame is a grey row and does not set
  the scale. A region shows at most 64 frames.
- Draw time, simulated, no viewport, 2 channels, F_max 1000 Hz at 2 Hz
  bins: 2.9 ms for 15 frames and 6.8 ms for 32 frames. The series values
  are numpy arrays: dearpygui reads the buffer, about 16 times faster than
  a list (1000 points: 3.6 µs against 60 µs). Not measured on a 4824A.

#### Changed
- The phase-relationship and polar charts are dropped (owner decision).
  Orbit and the waterfall are the multi-channel charts.

### feat/chart-pages — R33: pages of panes (2026-12-02)

#### Changed
- **The channel sets the unit, not the chart.** Each series is in its
  channel's record unit and mode (Channels tab), on every chart. One unit
  for each chart forced different sensor types (an accelerometer and a
  proximity probe) to one unit. An envelope series is the sensor quantity
  in the channel's mode.
- **At most two units on a chart.** A unit includes the amplitude mode on
  a spectrum, trend or envelope chart. The Charts tab does not let you
  select a channel of a third unit, and gives the reason. A channel whose
  unit changes after you select it stays on the chart with an empty
  series, and the reason is in its legend and the chart note.
- **Two units: second y axis (default) or subplots.** Subplots are two
  plots of equal height with a linked x axis. With a second y axis, the
  shaft speed of a trend moves to a third y axis.
- **The XY chart is Orbit**, in the GUI and in `charts.yaml`
  (`chart_type: orbit`). Each axis is in its channel's unit. The axis
  scales are equal only when both units are the same. In two units, the
  chart note says that the shape is not to scale.
- **New default layout, also for `convert-0x`**: one page "View 1",
  `3 stacked 1:2:1`, with a time waveform, a spectrum and a trend of every
  vibration channel, two units on a second y axis. It has no summary pane;
  add one in the Charts tab. Files with a stored layout and an existing
  `charts.yaml` do not change.
- **Two panes: controls and charts**, 1:4 of the window width. Drag the
  border to change it. The Channel Warnings, the Frame card and the
  tachometer cards are in the left pane, below the Acquisition card, until
  the menu bar work (R74) gives them a place.
- **Charts tab**: one card for each pane, with the type, the name and
  remove in the header, and the channels, units and options below.
  **Add charts** has one button for each type (**+ Spectrum**,
  **+ Orbit**, ...). A new chart selects every vibration channel up to two
  units.
- **Channels tab**: one card for each channel, with all fields shown.

#### Added
- **Pages of panes** (chart layout version 2). A page is one tab of the
  main window, split into frames by a preset (`single plot`,
  `2 side by side`, `main + side 3:1`, `2 stacked`, `3 stacked 1:2:1`,
  `2 over 1`, `2x2`), with one pane or none in each frame. Three rules
  keep the panes:
  - A pane is in one frame at most. Placing it again moves it.
  - A smaller preset or a removed page never deletes a pane. The pane is
    then on no page.
  - A new pane goes to the first empty frame of the page.
- **Rev80 draws and computes only the panes on screen.**
- **Summary pane.** The result cards are a pane of their own. Each card
  shows its channel in that channel's record unit and mode. With averaging
  off, a card shows the record result of the frame.
- **Pages sub-tab in the Charts tab**: the page list, the preset of the
  selected page, and a copy of the page with a pane list in each frame.
  "Not on a page" lists the panes that are in no frame. The status line
  says when a pane moves, and which panes go to no page.
- **Layout migration.** A layout of an earlier 1.0 test build, or with no
  pages, gets one page for each chart; a spectrum gets a summary pane
  beside it. A bad page entry is repaired with a warning. `charts.yaml`
  and `chart_layout_json` are written as version 2.

### feat/plot-setup — release 1.0.0 work: charts (2026-10-20)

#### Added
- **Chart layout.** The main window has one tab for each page of the chart
  layout. The chart types are time waveform, spectrum, trend (shaft speed
  on its own y axis), envelope, orbit, waterfall and summary. A channel
  that a chart cannot show has an empty series with the reason in its
  legend, never mV on an engineering-unit axis.
- **Charts tab in the configuration dialog.** It sets the channels and the
  options of each pane, and the pages. **Charts** on the Channels card
  opens it; it is locked during a recording. With a device connected,
  **Close** saves the layout to `charts.yaml`. With a file on screen it
  does not, and **Use for live data** saves it. A file's layout never
  becomes the live layout by another path.
- **The chart layout and the Rev80 version are in each data file.**
  Measurement files are version 6 and sessions are version 7. `/metadata`
  has `chart_layout_json` and `rev80_version`. A measurement file stores
  the layout at Save. A session stores it at the start of the recording.
  A load sets the layout. A file with no layout or an invalid one gets the
  default layout and a warning. Headless uses `charts.yaml` when it
  exists.
- **Each capture and burst frame stores the live overalls** (`orders_mv`,
  the five mV orders from the stateful high-pass) and the settings that
  computed them (`orders_key`). A load uses them while the settings match,
  so a loaded session or burst trend, and the card of a loaded frame, equal
  what the live display showed. A frame without them is calculated from
  its waveform. A 1440-capture session loads in 1.7 s to 1.85 s against
  3.3 s without them (i7-1260P). CONTRIBUTING.md, "E22. Loaded trends from
  the stored frames".
- **`rev80 convert-0x`** writes a copy of a 0.x file in the 1.0 format. A
  measurement file of version 4 or 5 becomes `<name>.v6.h5`, and a
  version-6 session directory becomes `<directory>.v7/`, beside the source
  or in `--out`. The data does not change. The copy gets the default chart
  layout and `rev80_version` = `convert-0x <version>`. It never changes the
  source and never overwrites a copy. A version-3 file is refused: open it
  in Rev80 0.1.5 and save it again first. The command reports to the log,
  because the installed Windows program has no console.

#### Changed
- **Each data file is read at exactly its own version.** Rev80 reads
  measurement files of version 6 and sessions of version 7 only. It
  refuses an older or a newer file, and a session given to the measurement
  loader (or the reverse), before any state changes. The message names the
  file, the version and the Rev80 that wrote it, and says what to do. The
  session browser lists a session of another version as "(other
  version)", and **Save Config** does not write into it.
- **Peak settings are on the Acquisition tab.** **Peak Sig., dB** and
  **Max Shown** are saved in `acquisition.yaml`. Max Shown is the new
  setting `peak_count` (default 50). A monitor capture stores `peak_count`
  peaks for each channel, not a fixed 10.
- **No peak markers on the spectrum.** A marker had no legend entry, so a
  hidden trace left its peaks on the plot. Read a line with the crosshair;
  the summary lists the peaks.
- **Envelope and averaging belong to the charts.** The Acquisition-tab
  controls "Average spectrum", "Averages", "Avg. Window" and
  "Envelope/Demodulation" are removed. Each spectrum and summary has its
  own averaging, and an Envelope chart replaces the checkbox. At the first
  device connect, the GUI moves the keys `averaging_enabled`, `n_averages`
  and `envelope_enabled` from `acquisition.yaml` to `charts.yaml` once and
  removes them. An existing `charts.yaml` is not changed. Headless ignores
  the keys. `scripts/profile-pipeline --envelope` is removed.
- **The time-series plot below the tabs is removed.** The envelope band
  fields are on each Envelope chart.

#### Fixed
- **A stream start clears the frame cache and the trends.** Each start
  sets a new time zero, but the cache and the shaft-speed trend kept the
  frames of the previous stream, so the trends stepped back in time. This
  applies to Start, Single, a restart after a channel change and a
  reconnect. A recovery inside a running stream keeps its cache. **Clear
  Cache** also empties the shaft-speed trend.
- **`SimulatedSensor` gives the frame time from the stream start**, as the
  PicoScope stream does.

#### Measured
- GUI time for each frame, 8 channels, 4824A: CONTRIBUTING.md, "E19. GUI
  render cost". RMS hook in another unit: CONTRIBUTING.md, "E16. Anomaly
  thresholds".
- `tests/test_picoscope_hw.py` on a 4824A, AWG loopback on channel A:
  27 passed.

### feat/plot-setup — release 0.1.5 work (2026-10-19)

#### Added
- **A unit and a mode for each anomaly hook.** The RMS detector has
  **Unit** and **Amplitude** (`rms_unit`, `rms_amplitude_mode`). Each
  fixed limit has a mode beside its unit (`fixed_upper_mode`,
  `fixed_lower_mode`). There is no "same as the channel" choice. The seeds
  are `in/s` and `0-P`, and an empty or unknown value reads as the seed.
  So the RMS detector checks `in/s` 0-P by default, and a channel with no
  sensor (`mV` only) is not checked until you select `mV`. The capture
  stores the overall in the channel unit, whatever the hook unit.
- **Fixed-limit sustain.** **Sustained (s)** (`fixed_s`, default 0 s): the
  fixed level fires after the overall stays beyond a limit for that time.
  The trigger time is the first frame beyond the limit. A frame that is
  not used, a frame inside the limit and a burst end the count.
- The headless start summary shows the RMS unit and a `Fixed` line.
- Cost (i7-1260P, 8 channels, 0.5 s frames, 25591.8 Hz): the record view
  takes 12.5 ms for each frame; an RMS view in `g` and a fixed limit in 0-P
  add 4.5 ms, 0.9 % of one core. Not measured on a Raspberry Pi 3.

#### Changed
- **The browse frame number is an input field.** Type a number and press
  Enter to go to that frame. `Frame N / M` shows the cache depth as M, so
  an empty cache reads `Frame 0 / M`.
- **A burst ends the sustained count of every detector.** The RMS and the
  spectral detector kept the count across a burst, so one frame after the
  burst could complete a count that started before it.
- **The monitor gets the record results, never averaged.** With averaging
  on, the GUI gave the averaged overall to the anomaly hooks and stored it
  in the session captures. The display still averages.
- **Each frame is processed from one snapshot.** The displayed frame and
  its shaft speed come from the same frame. A frame that arrived between
  two calls could give a result the shaft speed of another frame.
  Equality test: the new processing gives the same arrays as before in 16
  cases (every unit, three modes, no sensor, averaging N = 4), to 1e-9 of
  full scale; the reference from another machine differs by up to 1.1e-10
  of full scale (FFT rounding).

#### Fixed
- **A measurement file loads all its frames.** A file with more than 32
  frames kept only its last 32. A field file of 3000 frames on 2 channels
  (12800 samples each) loads in 7.2 s with a peak RSS of 870 MB on the PC.
- **A tachometer channel on the main window.** The Channels card showed it
  as `Ch A : (none) : mV`. It now shows its name and rotation unit, for
  example `Tach A : RPM`. The plots had an empty legend entry for it, and
  its `mV` opened an empty second y axis.
- **A session that does not load does not become the current session.**
  Before, it filled the burst table, and **Save Config** then wrote into
  that file.
- **A locked control looked enabled.** During a recording, a disabled
  button looked the same as an enabled one. A disabled control is now
  drawn muted, with the tooltip "Stop the recording to change this."
- **State of the previous data source survived a load or a connect**: the
  speed-gate reference, the shaft-speed trend, the cache depth and the
  cursor. Each load and each connect now starts from a new state. A file
  that does not load leaves the display unchanged. A connect after a file
  load uses the settings of `acquisition.yaml`, not those of the file.
- **A session or burst load while streaming mixed live frames into the
  loaded data.** A load now stops acquisition and closes the device, as
  **Load** does.
- **A session or burst trend read 0.0 in every unit except the record
  unit.** A session recorded in in/s from a 100 mV/g accelerometer read
  in/s 273.0, 283.9, 278.5, but g 0.0 and mil 0.0 on every point. Each
  unit now has a value. A capture with no waveform gives a gap, not 0.0. A
  session now also has a shaft-speed trend, from usable readings only.
- **Averaging joined frames that were far apart in time.** Session
  captures are 600 s apart by default, so an average of 8 spanned 80 min.
  The average now stops at the first gap larger than 1.5 frame periods, or
  at a new stream. The label then says "averaging 1 of 8 frames (frames
  not contiguous)".
- **The session reprocess changed the data on screen** while the display
  read it. It now works on its own copy (part of R50).
- **A redisplay while streaming added a second trend point** for the same
  frame.
- **A fixed limit could not use another quantity.** A limit in `in/s` on a
  channel in `g` was skipped. The hook now gets the overall in its own unit
  and mode from the same frame. A channel with no sensor gives `mV` only
  and is skipped with one warning.
- **A channel disappeared when its sensor's Source EU was `mV`**: it had
  no display, trend, capture or alarm.
- **A capture could store a waveform and an overall of different frames.**
  A frame that arrived after the results were computed was stored with
  the results of the frame before it. This was also true in 0.1.4.

#### Notes for the next person
- **Not every reader uses the snapshot of the frame.** The tachometer
  result cards and the Tachometer tab take a new snapshot.
- **The session reprocess thread still calls dearpygui** (the button label)
  and adds sensors to the sensor registry from the worker thread (R50,
  R59).
- The first reading that a view sees becomes the speed-gate reference
  when `speed_gate_rpm` is not set.

### fix/device-loss-recovery — survive the loss of the PicoScope (2026-10-15)

#### Fixed
- **A lost scope crashed the process.** On 2026-10-14 a Raspberry Pi 5
  with a 4824A lost the scope three times in 13 minutes (USB over-current,
  3 A supply). Two losses ended in SIGSEGV and SIGBUS in the driver close
  call on the lost handle. On 2026-10-15 the GUI crashed after stop,
  unplug, start. Now a lost handle gets no driver call. Recovery opens a
  new handle by serial number. It waits with no time limit by default;
  `device_wait_s` in `acquisition.yaml` sets one. After 4 lost handles in
  one process, the stream stops: the safe number is not measured (R68).
  CONTRIBUTING.md, "E21. Device loss".
- **A user stop during a recovery ran driver calls in parallel** with the
  recovery. One lock now serialises every driver call.
- **The longer wait after "not responding" never applied**: the status
  value was wrong in both open helpers.
- **Headless did not notice a dead stream.** It waited for frames for
  ever, with no log line. It now exits with code 3, also when the stream
  does not start.
- **A start error was logged after the teardown**, so the failing status
  was not in the log when the teardown crashed.

#### Changed
- After a recovery the high-pass state is reset. The frames are flagged
  degraded for 2 / `highpass_fc` seconds, at least 1 frame.
- The GUI shows **Device lost — waiting** and the time since the loss
  while the stream waits, and **Device lost** with the cause when it gives
  up or a start fails. Headless logs "still waiting" every 5 min.
- Verified on an x86-64 PC with a 4824A by physical unplug, GUI: stop,
  unplug, start gives "Device lost" and no crash; stop, unplug, replug,
  start streams on a new handle; a loss during a stream recovered 4.1 s
  and 13.2 s after the loss; quit after an idle loss exits cleanly. Before
  the fix the same PC crashed in the driver close call twice on
  2026-10-15.
- Verified in headless on the same PC by physical unplug (2026-12-04): a
  loss during a stream recovered 8.8 s after the loss, and the first
  capture after it is flagged degraded. An unplug with no replug and
  `device_wait_s: 60` exits with code 3 after 60 s, and the session file
  reads back.

## [0.1.4] - 2026-09-30

### feature/headless-siggen — headless starts the signal generator (2026-09-30)

#### Fixed
- **Headless never started the signal generator.** An AWG loopback that
  worked in the GUI was silent in headless. Headless now starts the
  generator from the `siggen:` block of the device file, as the GUI does,
  and the session summary shows a `Siggen` line. Verified on a Raspberry
  Pi 3 with a PicoScope 4824A: a 30 Hz square wave looped back to channel A
  as the tachometer reads 1,800 RPM on every status line, with 2, 4, 6 and
  8 channels.

### build/arm — install on ARM computers without the GUI (2026-09-30)

#### Fixed
- **`pip install .` failed on a Raspberry Pi**, because dearpygui 2.0.0 has
  no Linux ARM wheel. dearpygui now installs on x86-64 only. A plain
  `pip install .` on a PC still installs the GUI. An optional `[gui]` extra
  was rejected, because a new user then gets no GUI from `pip install .`.

#### Changed
- **A bare `rev80` without dearpygui** prints "the GUI is not available on
  this platform" and exits with code 2.
- **Tests on ARM** leave out the test modules that need dearpygui. On a
  Raspberry Pi 3 (Debian 13, Python 3.13, PicoScope 4824A with AWG loopback
  on channel A) the suite gives 1159 passed and 44 skipped, hardware tests
  included.
- **README, "CPU and memory on a Raspberry Pi 3"**: headless CPU, memory and
  temperature for 2 to 8 channels, and the burst memory rate. The README
  advises 4 channels or fewer, or a shorter burst, on a Pi 3. The open work
  is R65.

### doc/revision — documentation split, audit record and design evidence (2026-09-30)

#### Added
- **`doc/audit-202608.md`**, the record of the August 2026 audit: one
  section for each finding, with its status and the commits that fixed it.
  This CHANGELOG and `doc/PROGRESS.md` refer to a finding only by a link,
  for example `[S-02](audit-202608.md#s-02)`.
- **`CONTRIBUTING.md`, "Design evidence"**: one subsection for each design
  decision, with the value, the measured table and the rejected
  alternatives.

#### Changed
- **The documents have separate readers.** `README.md` is the user manual.
  `CONTRIBUTING.md` is the developer guide and the design evidence. This
  CHANGELOG and `doc/PROGRESS.md` hold the history. The open audit findings
  are tracked as R50 to R62 in `doc/PROGRESS.md`.
- **This file**: the decision numbers of earlier entries are replaced by
  plain words, because no file defines them. No number, date or commit hash
  in the history changed. Where a figure is not correct for the current
  code, a dated correction line follows it.

#### Notes for the next person
- `doc/*.pdf` are build artifacts of the release workflow. The audit record
  is not rendered and is not a release asset (owner decision).

### ci/plain-artifacts — release artifacts are plain files (2026-09-30)

#### Changed
- **Each release product is its own artifact, not a zip**: the installer
  `.exe`, the wheel, the sdist and the four PDFs.
- **Artifacts expire after 7 days.** The repository is public, and any
  signed-in GitHub user can download a development build while its
  artifacts exist.

### build — installer identity and shortcut icon (2026-09-30)

#### Fixed
- **The installer shortcuts had no icon.** They now point at the icon in
  the install folder.

#### Changed
- **The installer has a new `AppId`.** Setup does not upgrade an install
  made with the old `AppId`: uninstall v0.1.3 once before you install a
  later version.

#### Notes for the next person
- Not verified by a Windows build yet. The next release-tag build verifies it.

### fix/tach — unusable tach readings, GUI compression level (2026-09-30)

#### Fixed
- **An unusable tach reading counts as no reading.** A reading with quality
  `unsteady` or `inconsistent` has a shaft speed, but it could pass the
  speed gate, set the gate reference and go into the shaft-speed trend. Now
  the gate fails closed on it: the frame is not trended, not used for a
  baseline and cannot raise an alarm. The frame is still displayed and
  stored, and the speed still shows.
- **A GUI monitor session uses `monitor.compression_level`** from
  `acquisition.yaml`, as headless does. The GUI used gzip level 4 for each
  session.

### fix/monitor — burst cap, compression and session times (2026-09-30)

#### Fixed
- **An anomaly burst keeps its pre-trigger frames**
  ([S-02](audit-202608.md#s-02)). An anomaly burst kept only its last 4
  frames. Now the cap is `max_burst_s` / frame period + 1 frames after the
  trigger, plus the pre-trigger frames.
- **A manual burst uses the same limits as an anomaly burst**
  ([S-02](audit-202608.md#s-02)): `max_burst_s` and the same frame cap.
- **A session without compression records.** `--no-compress`,
  `monitor.compression: none` and the GUI compression box made the first
  write fail, and the session stopped.
- **The resource trail logs the capture count.** It always logged
  `captures -1`.
- **Headless reads `monitor.compression_level`.** Headless sessions always
  used gzip level 4.
- **The headless session ID uses local time** ([S-10](audit-202608.md#s-10)),
  as the GUI and `start_time` do. It used UTC.
- **The headless shutdown message is correct.** It said "after current
  interval". The loop stops within approximately 1 s.
- **The headless tachometer full-accuracy limit uses the achieved rate.**
  The summary prints before the stream starts, so it uses the nominal rate
  and says so. After the first frame, headless logs the limit again at the
  achieved rate.
- **The trigger time of an anomaly burst describes its t = 0 frame**, the
  frame that confirms the anomaly, on the session clock. The onset is in the
  new `onset_timestamp` attribute (anomaly bursts only).

### fix/gui — monitor config and four GUI defects (2026-09-30)

#### Fixed
- **A config dialog close keeps the monitor block of `acquisition.yaml`.**
  Only an open of the Monitor tab loaded the config into the Monitor
  widgets, but each dialog close saved them. So a close on any other tab
  wrote the widget defaults over the user's monitor block: interval 1 h,
  pre-trigger 60 s, burst 60 s, anomaly off, RMS threshold 10 %, warm-up
  30 frames. A recording started without an open of the Monitor tab also
  used those defaults. Now the GUI loads the config into the widgets at
  startup. The save keeps the keys that have no widget (`max_burst_s`,
  `compression_level`, `rms_alpha`, `spec_alpha`) and a stored interval
  that is not a preset.
- **The automatic envelope band stays in the protected band.** The search
  went up to the raw Nyquist frequency (12.8 kHz at 25600 Hz), where the
  anti-alias filter attenuates the signal. It now ends at the raw rate /
  2.56 (10 kHz).
- **The degraded-rate warning compares two raw rates**, for example
  "25000/25600 Hz". It compared the raw rate with the display rate.
- **The monitor storage estimate has correct units**: "GB", "MB" and "kB"
  (decimal). It does not count a tachometer channel, which stores only edge
  times. Its tooltip says that the 50 % gzip saving is an assumption.
- **A recording refuses a stream stop.** Ctrl+K, the Acquisition button and
  the Tachometer tab button could stop the stream while a recording ran,
  and the recording then got no frames. Now the stop is refused with an
  info message.
- **The Welch Overlap tooltip is correct.** Welch uses one segment for each
  frame, so the overlap has no effect: the spectrum is bit-identical at 0 %
  and 90 % overlap, at six F_max and bin-size presets.

### fix/collector — reprocess a session with a tachometer channel (2026-09-29)

#### Fixed
- **"Reprocess session" accepts a session with a tachometer channel.** It
  stopped with `KeyError`, because a tachometer channel has no waveform. It
  now skips each channel group with no waveform.

### fix/monitor — burst alignment and live-only recording (2026-09-29)

#### Fixed
- **A manual burst writes each overall beside its own waveform**
  ([S-06](audit-202608.md#s-06)). Each overall after the trigger was
  written beside the previous frame, and the last frame had no overall.
- **A monitor recording contains only live frames**
  ([S-03](audit-202608.md#s-03)). A file load, or a browse through the
  cache, wrote frames that were not live into the live `session.h5`.
- **A recording locks file access.** While a recording runs, File Load,
  Load Session, Clear Cache and Ctrl+O are refused. So the session browser
  cannot open the session file while the writer appends to it.

### fix/collector — each file type has its own version limit (2026-09-29)

#### Fixed
- **A current monitor session does not give a false version warning.** Each
  load of a version-6 session logged "File version 6 is newer than this
  build supports (5)", because the session loaders used the limit of the
  measurement files.

### fix/paths — logs go to the user directory in every install (2026-09-29)

#### Fixed
- **The log directory does not change with the working directory.** Only a
  frozen build used `~/Documents/Rev80/logs/`. Other installs used `log/`
  in the working directory: a desktop launcher wrote to `~/log/`, and
  `rev80-headless` under systemd without `WorkingDirectory=` stopped with
  `PermissionError` before logging started. Now every install writes its
  logs, and `faulthandler.log`, to `~/Documents/Rev80/logs/`.

### build/ci — rendered docs are release artifacts, not commits (2026-09-28)

#### Changed
- **`doc/*.pdf` are build artifacts, not commits.** The pre-commit hook
  rendered them at each commit. Measured before the change: 10.3 MB of PDF
  blobs across 34 commits, against 13.4 MB for every version of every
  source file. Each commit that touched a document added approximately
  300 KB, because git cannot delta a PDF. The release workflow now renders
  them (`scripts/render_docs.sh`), and the draft release attaches them, so
  a PDF given to a client is pinned to a release.
- **The pre-commit hook runs ruff only.**

#### Fixed
- **Each PDF rendered after the August rebrand said "vibechecker"** in the
  page header. Now it is "Rev80".

#### Notes for the next person
- **Rendering in `build.sh` was considered and rejected.** `build.sh` runs
  under Git Bash on Windows, where WeasyPrint needs GTK, and the output
  would still be committed.
- **The history was not rewritten** to recover the 10.3 MB, because the
  GitHub remote is live.

### feature/tachometer — one session factory, and two defects it hid (2026-09-21)

#### Fixed
- **Headless kept one pre-trigger frame less than configured.** Each
  unattended burst had one frame less lead-in than configured, without a
  notice. Both front ends now size the frame cache by one rule.
- **The setting `max_burst_s` had no effect.** It was seeded in
  `acquisition.yaml` and printed in the headless summary, but both front
  ends applied 600 s, and the GUI wrote 600 back on save. This setting
  stops an unattended burst before it grows until the OOM killer stops the
  process ([S-02](audit-202608.md#s-02)). Now both front ends read it, and
  the GUI keeps it on save. It has no widget.

### feature/tachometer — headless runs a tachometer (R44) (2026-09-21)

`rev80-headless` refused tachometer channels. A tachometer channel through
the vibration path gives overall 1514.9 mV, crest 5.00, kurtosis 15.94 and
63 spectral peaks on a 5 % duty 1800 RPM square wave. An analyst who reads
that session concludes that a bearing is badly damaged.

#### Added
- **Headless runs a tachometer** from the same `devices/*.yaml` that the
  GUI writes. An unknown role reads as vibration, with a warning.
- **The session stores the channel role**, and a tachometer channel's
  settings, so the shaft speed can be calculated again at a different
  pulses per revolution.
- **The simulated sensor gives a tachometer channel a pulse train** locked
  to the shaft rate of the vibration channels. Before, it got the
  accelerometer waveform and read `no_signal`.
- **A tachometer block in the headless session summary**: channel,
  threshold mode, polarity, pulses/rev, the slowest shaft that can be
  measured, and the speed up to which full accuracy applies.
- **Shaft speed on the headless status line.** It shows `--`, never `0`,
  when there is no reading (R45), and `[off-speed]` when the speed gate
  excludes a frame.

#### Fixed
- **Each monitor session stored the full waveform of a tachometer
  channel**: about 427 times the stored size of the edge times (25600
  samples against 60 edge times for each frame, measured). It also lost the
  shaft speed, quality and edge times of each frame. Now a session stores
  edge times, as a measurement file does.
- **`--channels` applied in only part of the run, and could write
  `enabled: false` on a tachometer channel.** Now `--channels` agrees with
  the roles. If it omits the tachometer, headless drops the tachometer for
  this run only and logs a warning, because each frame then has no speed
  and, with the speed gate on, is excluded from trend and alarm.

#### Notes for the next person
- **Verified end to end offline.** `rev80-headless --device sim`, with a
  device file that has a tachometer channel, reads 3600 RPM on a 60 Hz
  simulated shaft. That channel has `edge_times` and `pulse_widths` and no
  `data`. Each capture has `rpm` and `speed_ok`.

### feature/tachometer — configurable pulses/rev, gated on revolutions (2026-09-18)

`pulses_per_rev` is a user setting. One pulse per revolution is still the
default and the recommended setting. But an operator cannot remove a
keyphasor or an encoder that is already on a machine.

#### Changed
- **A reading needs 2 whole revolutions in the frame**, not 3 edges. The
  two rules agree at 1 pulse/rev only. A 6 pulse/rev block with 1.5
  revolutions passed the old gate and gave `quality='ok'` and 1800.0 RPM
  from a fraction of a turn. CONTRIBUTING.md, "E14.4. One pulse per
  revolution and `MIN_REVS`".
- **The quality string stays `'too_few_edges'`**, although the limit is now
  in revolutions, because each stored tach group contains the string.
- A pulses-per-revolution value that is zero, negative or not a whole
  number logs a warning and reads as 1.

#### Added
- **Pulses/rev in the Tachometer tab.**
- **A caution in the Tachometer tab** when the pulse rate is higher than
  edge interpolation can resolve (70 samples for each pulse; about 0.8 %
  error below it, measured). It is a caution, not a gate.
  - Correction (2026-09-30): the limits first given here (6000 RPM at
    6 pulses/rev, 600 RPM at 60) are correct at a raw rate of 41666.5 Hz.
    At 25600 Hz they are about 3657 RPM and 366 RPM (calculated, not
    measured). The caution uses the achieved rate of the stream.

#### Fixed
- **The x axis of the tach preview plot used the shaft period in place of
  the pulse period.** At 6 pulses/rev the window was six times too wide.

#### Notes for the next person
- **Verified electrically** on a 4424A (AWG loopback, channel A), 27
  hardware tests pass:
  - At 1, 2 and 6 pulses/rev against a 60 Hz square wave: 3600, 1800 and
    600 RPM, within ±0.2 % of reading.
  - 5 Hz in a 1 s block at 6 pulses/rev is 0.8 of a revolution. Before
    this change it returned 50 RPM with `quality='ok'`. Now it returns no
    reading.
- **A finer encoder does not read a much slower shaft.** At a 1 s block the
  slowest shaft goes from 180 RPM at 1 pulse/rev to 121 RPM at 60. To read
  a slower shaft, use a longer block.
- **Replay uses the same gate.** A file captured at 1 pulse/rev and read
  again as a 60-line encoder gives no reading. It does not report 29 RPM
  for a 1762 RPM shaft.

## [0.1.3] - 2026-09-17

Tag v0.1.2 was not released: its build failed on the Windows runner. 0.1.3
contains the same content and the CI fix that installs PicoSDK on the Windows
runner (`951ff47`).

### fix/stability-cluster (2026-08-30, merged 2026-09-11)

This branch fixes the four audit findings about whether the app stays up:
[S-01](audit-202608.md#s-01) and [S-02](audit-202608.md#s-02) (critical),
and [H-07](audit-202608.md#h-07) and [H-03](audit-202608.md#h-03), which
decide whether a crash leaves evidence. 927 unit tests and all 23 hardware
tests pass on the merged result (4424A, AWG loopback).

#### Added
- **Crash evidence.**
  - An exception in any thread goes to `error.log` with its traceback. The
    entry names the thread. Before, a worker thread died to stderr, which
    goes nowhere when a desktop entry starts the app.
  - **`faulthandler.log`** records a hard crash (SIGSEGV). It is the only
    evidence that survives a driver-level crash
    ([X-05](audit-202608.md#x-05)), and it tells such a crash from an OOM
    kill, which leaves nothing. (fix/paths, 2026-09-29, moved the file to
    `~/Documents/Rev80/logs/`.)
  - **A resource line every 5 minutes during a session**: RSS, thread
    count, burst frames held, writer queue depth. An OOM kill cannot be
    trapped, so this line is the only evidence before it.

#### Fixed
- **[S-01](audit-202608.md#s-01) (critical): the app could skip shutdown,
  and then the device stayed open.** The reported symptom: "the session was
  truncated, and then the scope wouldn't connect until I replugged it."
  - App close did not stop the monitor. The writer is a daemon thread, so
    captures still in the queue were lost. Now the app stops the monitor
    first, then closes the device, then closes the GUI. Each step has its
    own guard, because a device left open makes the next start fail with
    `PICO_NOT_FOUND`.
  - An exception in the render loop skipped the shutdown. Now the shutdown
    always runs. A bad `.h5` (for example `binsize=0`) is a logged error,
    not a crash with the device left open ([X-02](audit-202608.md#x-02)).
  - The render loop logs each exception type once and stops after 30
    consecutive failures. Without this, a persistent fault writes a
    traceback at frame rate and rolls all other diagnostics out of the log
    ([S-09](audit-202608.md#s-09)).
- **[S-02](audit-202608.md#s-02) (critical): each resource that an
  unattended run can grow now has a limit.** An OOM kill leaves no
  traceback and no log line: the app disappears.
  - Burst memory had no cap. Now `max_burst_s` and the frame period set the
    cap, and the cap gives one warning when it is reached.
  - `max_burst_s` had no effect on an anomaly burst. Now both burst paths
    apply it. 0 or `None` means "not set".
  - The writer queue had no limit, and the UI counted captures that were
    never written to disk. Now the queue has a limit. When it is full, it
    drops the capture, counts it and logs it (`dropped_captures`), and does
    not block acquisition.
  - **Measured: a burst holds 2.76 times the raw block**, so uncapped
    growth is 2.26 MB/s on 4 channels (about 8.1 GB/h), independent of
    F_max and bin size. At the default `max_burst_s` of 600 s, the cap
    holds one burst to about 1.36 GB. CONTRIBUTING.md, "E17. Burst memory".
- **[H-03](audit-202608.md#h-03): a field log could not be tied to a
  build.** The log now records the version from `git describe`, or from the
  version file of an installed build.
  - Correction: `setuptools_scm` writes the version file at build or
    install time. The pre-commit hook does not.

#### Notes for the next person
- All fixes are revert-checked. The first revert check found a test helper
  that made its own bounded queue, so an unbounded queue still passed. The
  tests now use the real writer.
- **[H-01](audit-202608.md#h-01) is not addressed.** `_build_anomaly_hook`
  is still copied between `gui.py` and `headless.py`.

---

### feature/tachometer (R43) (2026-09-01)

#### Added
- **Tachometer channels.** A channel can have the role `tachometer`. Rev80
  detects its edges (a Schmitt trigger with sub-sample interpolation) and
  gives the shaft speed from the median of the pulse intervals. The median
  tolerates a missed edge: at 1800 RPM, one dropped edge costs
  first-to-last 62.09 RPM and the median 0.15 RPM.
- **Reading quality**: `ok`, `no_signal`, `too_few_edges`, `inconsistent`,
  `unsteady`. **The shaft speed is `None` when there is no usable reading,
  never `0.0`.** "I cannot see a tach signal" and "the shaft is stopped"
  send an analyst to different places.
- **Tachometer tab** in the configuration dialog. It owns the tachometer
  role: channel, polarity, threshold mode and level, minimum amplitude,
  reflector size, rate units, and a live plot of the signal with the
  threshold and the detected edges. The plot puts the first pulse at
  t = 0, so successive frames overlay. The Channels tab shows a claimed
  channel read-only, so two screens cannot disagree about the role.
- **Rotation-rate units**: RPM, Hz, rad/s, deg/s, for display only. Files
  always store RPM. The unit shows wherever a shaft speed shows: 30 is a
  plausible RPM, Hz and rad/s.
- **The slowest measurable shaft** for the bin size shows as information,
  not as an error, so you can set up the tach on a machine that does not
  turn.
- **1x marker and level.** A vertical line on the spectrum at 1x, and the
  1x level on each result card: the larger of the two bins beside 1x. Both
  are hidden when there is no shaft speed, and the level is `--` when 1x
  is outside the displayed band.
- **Duty cycle and pulse widths** of the tach signal. A pulse across a block
  boundary is dropped, not truncated. Duty is measured against the pulse
  period.
- **Speed gate** (`speed_gate_enabled`, `speed_gate_rpm`,
  `speed_gate_tolerance_pct`, off by default). A frame outside the speed
  window is measured, shown and stored, but not trended, used for the
  baseline or alarmed on. The gate fails closed: no speed reading excludes
  the frame. `speed_gate_rpm: null` takes the first reading as the
  reference.
- **`RmsThresholdHook` default 10 % → 50 %.** For a rigid rotor below its
  first critical speed, the 1x velocity changes as the cube of the speed,
  so a 3.2 % speed change alone moved the overall by 10 %, the old
  threshold. On a VFD or load-following machine the detector measured load.
  CONTRIBUTING.md, "E16.1. RMS threshold 50 %".
- **Monitor sessions record shaft speed** (`rpm`, `speed_ok` on each
  capture and burst; `session.h5` version 5 → 6). `rpm` is NaN when there
  is no reading, never 0.0. A tachometer channel no longer gives a
  pre-trigger overall of 0.0.
- **Tachometer persistence** (measurement file version 4 → 5). A tachometer
  channel stores `edge_times`, not a `data` waveform, so the shaft speed
  can be calculated again at another pulses per revolution. The threshold
  cannot change after capture. Readers must branch on the presence of
  `data`. A newer file version gives a warning, not a wrong reading.
- **No high-pass on a tachometer channel.** The filter overshoot added
  edges: 31 became 108 at 15 % duty, and 1800 RPM read 6270 RPM. A
  tachometer channel gives no result card, no overall and no trend in an
  engineering unit.
- **Simulated tachometer signals**: a pulse train with a finite rise,
  locked to the shaft of the simulated machine.
- **Hardware tests on the 4424A** (AWG loopback, channel A), 23 hardware
  tests pass:
  - Shaft speed is within ±0.2 % of reading from 300 to 10200 RPM at
    1 pulse/rev (worst 0.164 % at 300 RPM).
  - The reported rate is the achieved rate (41666.5 Hz at that time), not
    the nominal rate. A shaft speed from the nominal rate read 4.166 % high
    on hardware and exactly right in CI.
  - `MIN_PULSE_AMPLITUDE_MV = 1000.0`: the idle input span was at most
    42.5 mV. Without this gate, an adaptive threshold on noise gave about
    9100 edges in a block.
  - **Adaptive threshold is the default.** AC coupling removes the mean.
    At 30 Hz, a fixed threshold detected nothing above about 55 % duty
    (the AC-coupled maximum falls to 980 mV at 70 % duty and 750 mV at
    85 %). Adaptive read 1801.7 RPM in all ten duty and coupling cases. The
    fixed-threshold failure gives no error and reads as a stopped machine.
  - `SPEED_DRIFT_MAX_PCT = 1.0` (the `unsteady` limit) is the only constant
    set from simulation, not from the bench.
- **`rev80-headless` refuses tachometer channels.** Superseded by
  feature/tachometer — headless runs a tachometer (R44) (2026-09-21).

#### Changed
- **One pulse per revolution is the default and the recommended setting.**
  At 1 pulse/rev each interval is one revolution, so encoder division error
  and once-per-revolution speed modulation cancel in each interval. A
  60-line encoder model gave 0.091 % error at 1 revolution, and 1 pulse/rev
  gave 0.0013 %. CONTRIBUTING.md, "E14.4. One pulse per revolution and
  `MIN_REVS`".
  - Rejected: to infer the pulse count from the pulse periods. A pair of
    reflectors that is almost evenly spaced reads an exact multiple of the
    speed.
  - Correction: feature/tachometer — configurable pulses/rev (2026-09-18)
    adds a pulses/rev control and a gate of 2 whole revolutions.
- The slowest measurable shaft is `180 / T_block` RPM, 3 times higher than
  first stated: 45 RPM at 0.25 Hz bins, 180 RPM at 1 Hz, and 1800 RPM at
  10 Hz.

#### Fixed
- **A copy of the acquisition settings lost the channel roles**
  ([H-08](audit-202608.md#h-08)). Each tachometer then became a vibration
  channel again, with no notice, and showed kurtosis about 16.

#### Notes for the next person
- Sub-sample interpolation works only on a band-limited edge, as the
  anti-alias filter gives. Accuracy tests must send their signals through
  the anti-alias filter. The first revert check of the tach tests found 5 of
  11 invariants pinned by nothing, because the tests used ideal rectangles.

### hotfix/RAW_SAMPLERATE (2026-09-09)

#### Fixed
- **The Acquisition dialog showed a sample rate that the instrument never
  produced.** The display rate was rounded up to a power of two, so it
  overstated the rate by up to 2 times: at the 10 kHz preset the dialog
  showed 32.8 kS/s, and the data was at 25.6 kS/s. The line count came
  from a rate that did not exist. The display rate is now exactly
  2.56 × F_max, and each preset decimates from the raw rate by an exact
  integer factor.
- **The frame length is `ceil(display rate / bin size)` samples**, not the
  next power of two. The worst frame-length overshoot across the 54 preset
  combinations fell from 56.2 % to 17.2 %. The delivered bin is never
  coarser than the requested one. CONTRIBUTING.md, "E11. Display rate,
  block size and line count".
  - Correction (2026-09-30): at the current presets, 10 of the 54
    combinations give a block size that is not 5-smooth, and 43
    combinations are exact. Calculated from the presets.
- **The raw rate is 25600 Hz** (2.56 × the 10 kHz top preset). A short-lived
  value of 10000 Hz made the 5 kHz and 10 kHz presets unreachable with no
  notice. Validated on a 4424A (2026-09-09): 0 overflow and 0
  rate-degradation events over 45 s at 3 and 4 channels, and all 9
  AWG-loopback hardware tests pass.
- **The hardware tests asserted a sample rate that the stream never
  requested**, with a 40 % tolerance that could hide a rate wrong by a
  factor of 1.56. The rate tolerance is now 5 %, against a measured
  quantisation error of 0.16 %.

#### Changed
- The declared-band test used an out-of-band tone that the decimation
  filter removed (−240 dB measured), so it passed with no effect from the
  band mask. The tone is now at 1100 Hz, which survives decimation at
  −0.7 dB. Revert-checked: without the band clamp the test fails by
  +123.6 %.
- **A moved checkout broke the git hooks and the installed commands with no
  error**, while all 737 tests passed, because pytest finds the package
  through `pythonpath = ["src"]`. Green CI does not prove that the app
  starts. CONTRIBUTING.md, "2. Moving the checkout", gives the procedure.

### experimental/profiling (2026-09-11)

The GUI stuttered on a 4824A from 3 enabled channels and was worse at 8.
Processing never fell behind acquisition, because the frame cache skips to
the latest frame, so a main-thread overrun showed as latency, not as a
backlog. There were three independent causes, each linear in the channel
count.

#### Added
- **`rev80 --profile`** (and `REV80_PROFILE=1`): logs a table of the time of
  each pipeline stage at exit. The cost when it is off is 442 ns for each
  call (CONTRIBUTING.md, "E18. Profiler overhead").
- **`scripts/profile-pipeline`**: a sweep over channel counts, simulated or
  `--hardware`. Its `--raw-rate` defaults to the clock that hardware gives,
  because the main defect below is not visible at exactly 25600 Hz.

#### Fixed
- **Cause 1: the decimation designed a 512,821-tap filter on each call, on
  hardware only.** The resample ratio had no bound against the achieved
  clock. On hardware one call took 73.62 ms, in simulation 0.64 ms: at 8
  channels, 589 ms of main-thread work against a 500 ms frame. Green CI was
  not evidence. The short output also changed the delivered bin width with
  no notice. Two fixes, each sufficient alone:
  - **The ratio has a bound.** At the hardware rate, 73.62 ms → 0.42 ms.
    CONTRIBUTING.md, "E7. Resample ratio bound".
  - **The sample interval is requested on the clock grid of the device**
    (12.5 ns on a 4824A). Each displayed line was 0.16 % high: a 1000 Hz
    line read 1001.6 Hz. The achieved raw rate is now 25591.81 Hz
    (−320 ppm), the nearest that this hardware can reach. CONTRIBUTING.md,
    "E4. Sample-clock grid".
  - The F_max control keeps its round value. The frequency axis uses the
    achieved rate. Files and sessions store the rate as a float, so replay
    takes the same path as the live display.
- **Cause 2: the ADC-to-mV conversion was a Python loop for each sample**
  in the driver callback. The vectorised conversion is 201 to 382 times
  faster and bit-identical. CONTRIBUTING.md, "E3. ADC-to-mV conversion".
- **Cause 3: the peaks table of each channel was destroyed and made again
  on each frame**: about 1300 widget operations for each frame at 8
  channels. The table now updates in place. CONTRIBUTING.md, "E19. GUI
  render cost".

#### Changed
- **The running median of the peak finder is faster**: 1.274 ms → 0.563 ms
  for each channel, bit-identical. CONTRIBUTING.md, "E19. GUI render cost".
- **Envelope analysis runs only when its plot is on screen.** It cost about
  2.8 ms for each channel and frame, plus 1.4 ms to 1.9 ms with an
  automatic band.
- **The automatic envelope band is kept from frame to frame**, so the
  envelope axis is stable. Auto, or an edit of the band fields, selects a
  new band.
- The stale-frame watchdog does not start a thread for each frame, and does
  not change the GUI from another thread.

#### Notes for the next person
- **Result after the fixes**, `scripts/profile-pipeline --hardware` on the
  4824A (s/n 13290/0013), 8 channels, ms of work for each second: driver
  poll 128.6 (it contains the next stages), ADC conversion 23.0, anti-alias
  58.3, processing 84.1. Processing at 8 channels is 39.5 ms against a
  500 ms frame. Zero overflow and zero rate degradation at 1, 3, 4 and 8
  channels.
- The anti-alias filter is now the largest cost on the acquisition thread.
  It is necessary work.
- **Not done, intentionally:** a streaming rate that adapts to the channel
  count, and a cap on the channel count. Both give up measurement
  capability.

### build/ci — release automation (2026-09-17)

A `vX.Y.Z` tag builds the Windows installer and the Python wheel, and
attaches both to a **draft** GitHub Release. Not yet run against a real
remote at the time of this entry.

#### Added
- **`.github/workflows/release.yml`**: a test gate, a wheel and sdist
  build, a Windows installer build, and a draft release.
- **`scripts/build.sh wheel`**: builds the wheel and sdist. It is the only
  target that runs outside Windows.
- **CI installers have no PicoSDK DLLs.** The user installs PicoSDK, and the
  installer warns when it is missing. A local `./scripts/build.sh` still
  bundles the DLLs.
  - Correction: the release workflow of 0.1.3 installs PicoSDK on the
    Windows runner, because the `picosdk` wrapper does not install without
    it (`951ff47`). The installer is still without the DLLs.

#### Fixed
- **The font download script could ship an installer without the font,
  with no error.** Each failure now exits with an error, and the build uses
  the font file in the repository first.

#### Notes for the next person
- **`fetch-depth: 0` is necessary, and its failure is silent.** Without
  tags, `setuptools_scm` gives `0.0.0+unknown`. Both build jobs check for
  that string.
- **`python -m build` cannot run from the repository root**, because the
  `build/` directory hides the `build` package. Use
  `./scripts/build.sh wheel`.
- **A `v*` tag builds on any branch.** The old `rc0.x` tags do not match.
- **The wheel is a release asset, not a PyPI package**, because `picosdk` is
  a git URL dependency.
- **Releases are drafts**, because the installer is not signed.

## [0.1.0] - 2026-09-01

First tagged release. Each section below records one branch that this
release contains.

### release fix — version tag parsing (2026-09-01)

#### Fixed
- **`setuptools_scm` could not parse a `vX.Y.Z` tag** (`a332aeb`). The
  custom tag pattern for the old `rc0.2` tags is removed.

#### Notes for the next person
- A rehearsal tag must be a valid version: use `v0.0.1rc1`, not
  `v0.0.1rcx`. CONTRIBUTING.md, "11. Automated releases".

### feature/raw-stream-retention (2026-08-31)

#### Added
- **The raw rate is independent of F_max.** Envelope analysis needs
  bandwidth in the 2 kHz to 20 kHz range of bearing housing resonances, but
  users usually set F_max to 1 kHz to 2 kHz. Now Rev80 acquires and stores
  every frame at a fixed raw rate, and F_max controls only the spectrum
  display.
  - The raw rate was 40000 Hz in this release, validated on a PicoScope
    4424A with up to 4 channels. It is now 25600 Hz: see
    hotfix/RAW_SAMPLERATE under [0.1.3].
  - The spectrum decimates each frame from the raw rate to the display rate
    with an anti-alias filter, and uses the rate that it achieved.
    - Correction (2026-09-30): the resample ratio now has a bound. See
      experimental/profiling under [0.1.3].
  - **Envelope analysis uses the raw-rate signal**, not the decimated one.
  - **`SimulatedSensor` generates and reports at the raw rate**, as the
    scope does, so offline work and CI run the decimation.
  - **`scripts/validate-streaming-capacity`**: a streaming stress test
    against a real PicoScope. It reports overflow, rate degradation and the
    achieved rate. This script selected the raw rate.
  - The monitor storage estimate turns red above 10 GB a year. A low F_max
    no longer decreases the storage, because each stored frame is at the raw
    rate.

---

### hotfix/cli-ux-refactor (2026-08-30)

#### Added
- **Linux desktop entry**: `rev80 --install-desktop-entry` and
  `--uninstall-desktop-entry`. The entry starts the `rev80` of the
  environment where Rev80 is installed. The icons are PNG, because the Qt
  and KDE SVG renderer draws this icon incorrectly.
- **One `rev80` command**: a `headless` subcommand, information commands
  (`--init-config`, `--list-devices`, `--list-sensors`, `--edit-config`)
  that need no GUI and no hardware, and `--version`. `rev80-headless`
  stays as a shortcut.
- **`CONTRIBUTING.md`** holds the development and build topics of the
  README.

#### Fixed
- **A non-editable `pip install .` gave a broken app**: the logging
  configuration and the icon font were not in the package. Every resource
  now resolves from the package directory.
- **The pre-commit hook is restored.**
  - Correction (2026-09-30): the hook now runs `ruff check src/ tests/`
    only, and a ruff finding stops the commit. It does not stamp the version
    or render PDFs. See build/ci (2026-09-28) under [0.1.4].

#### Changed
- **Measurements always go to `~/Documents/Rev80/data/`**, also in a
  development run. This fixes the data part of
  [X-08](audit-202608.md#x-08).

#### Removed
- **The target unit of a sensor in the sensor library.** You could not set
  it. The target unit is a channel setting, because one sensor can connect
  to channels with different targets.

---

### feature/spectral-averaging (2026-08-29)

#### Added
- **Power averaging of the spectrum over N frames** (off by default). Welch
  runs one segment for each frame, so each bin of the noise floor scatters
  by its own mean, and a small line is hard to see.
  - An **Avg. Window** field shows N × frame time: how long the machine must
    stay steady. N is limited by the frame cache.
  - A line "averaging 12 of 16 frames" shows the count achieved.
  - **One rule for live and replay**: the N most recent valid frames up to
    and including the displayed frame. A step through a loaded file shows
    what the live display showed.
  - **The file holds no averaged data.** Averaging is a view on the stored
    frames, so you can change N after a load.
  - Measured with noise plus a 300 Hz line, F_max 1000 Hz, 2 Hz bins (the
    source, synthetic or hardware, is not recorded):

    | N | floor CV | 1/√N predicted | floor level | line amplitude |
    |---|---|---|---|---|
    |  1 | 0.5260 | 0.5260 | 0.03387 | 0.22366 |
    |  4 | 0.2248 | 0.2630 | 0.03626 | 0.22183 |
    | 16 | 0.1189 | 0.1315 | 0.03740 | 0.21965 |
    | 64 | 0.0604 | 0.0657 | 0.03800 | 0.21878 |

    The scatter follows 1/√N. The floor level rises 12 % from the Rayleigh
    mean to the RMS, as the power domain predicts.

#### Notes for the next person
- **Power domain, never amplitude.** On a coherent line both give the same
  result. On the noise floor an average of magnitudes reads about 11 % low
  (a Rayleigh magnitude has mean 0.886 × the RMS). The first revert check
  did not detect amplitude averaging; two tests now check against both
  answers.
- **Overloaded frames are not used in the average.** Crest factor and
  kurtosis are not averaged: they exist to catch the frame that is not
  steady.
- **Still open:** `welch_overlap` has no effect, because each frame is one
  Welch segment.

---

### round 2: vibration-analysis integrity (2026-08-29)

Second remediation round of the three-discipline audit. Round 1 fixed how
the numbers were calculated. This round fixes what they were calculated
over, and adds the diagnostics that an instrument in this class needs.

#### Added
- **Envelope analysis.** It band-passes around a structural resonance,
  takes the Hilbert magnitude, removes the mean and gives the amplitude
  spectrum. An Auto button selects a band from the frame. Verified against
  the simulated bearing: auto band 2546 Hz to 5046 Hz against a 4000 Hz
  resonance, BPFO expected at 325.8 Hz and found at 324.0 Hz (within one
  bin) at 125 times SNR. CONTRIBUTING.md, "E13. Envelope band search".
- **Crest factor and kurtosis** on each result card, trended and stored.
  Kurtosis is non-excess (Gaussian = 3.0). Both come from the band-limited
  displayed trace, never from the tapered array of the overall.
- **Declared measurement band** (`band_fmin`, `band_fmax`), with the ISO
  20816 presets 10 Hz to 1000 Hz and 2 Hz to 1000 Hz. The band shows on the
  result card and the trend axes, and is stored.
- **A realistic simulated bearing defect** (`GenerateBearingVibration`): an
  impulse train that rings a structural resonance, modulated by the load
  zone, with slip jitter. It is the default `SimulatedSensor` signal.
  CONTRIBUTING.md, "E15. Simulation model constants".

#### Fixed
- **[M-06](audit-202608.md#m-06): the overall was not band-limited.** It
  included content above F_max (+25 % on the case of the audit, enough to
  cross an ISO 20816 zone boundary), so overalls at different F_max were
  not comparable. All five integration orders now use one masked,
  Hann-tapered path. Hardware (4424A, AWG loopback, band 10 Hz to 1000 Hz):
  1100 Hz reads −58.2 dB. CONTRIBUTING.md, "E10. Band RMS".
- **ISO 2954: the high-pass −3 dB point was on the declared band edge**, so
  the overall read 29 % low at 10 Hz. `highpass_fc` is now the band edge,
  and the knee is at 0.834 × the edge. Hardware: 10 Hz −1.05 dB (was
  −3.0 dB). CONTRIBUTING.md, "E8. High-pass filter".
- **[M-12](audit-202608.md#m-12): the anti-alias stopband was −60.0 dB**
  with scipy's default kernel. The Kaiser kernel reaches −111.7 dB.
  CONTRIBUTING.md, "E2. Anti-alias kernel".
- **[M-14](audit-202608.md#m-14): the simulated bearing signal was not a
  valid oracle**: pure cosines with kurtosis about 3, which cannot show a
  broken envelope analyser.
- **[S-12](audit-202608.md#s-12): `SimulatedSensor` stopped with no error
  above two channels**, while it reported a healthy stream.
- **[H-08](audit-202608.md#h-08): a copy of the acquisition settings** kept
  only F_max and the bin size, and lost every other field.

#### Changed
- **The spectral anomaly hook is removed from the GUI.** See
  hotfix/claude-ultrareview below.
- `doc/PROGRESS.md` gets R34 to R38 (standards conformance), R39 (spectral
  hook) and R40 (sensor-fault detection). IEPE bias monitoring is not
  possible on this hardware: the coupler blocks the DC bias.

---

### hotfix/claude-ultrareview (2026-08-29)

Integration branch for the remediation of the three-discipline audit. The
sections for the individual branches follow.

#### Changed
- **The spectral anomaly hook is removed from the GUI.** It fires on almost
  every healthy frame: each bin of a one-segment spectrum scatters by its
  own mean, so on about 2000 bins some bin always crosses the threshold.
  Headless still accepts it. A stored `spectral` or `both` is kept when the
  GUI saves, so the GUI cannot rewrite a headless configuration
  ([S-07](audit-202608.md#s-07)). Tracked as R39 for a decision to fix or
  remove. CONTRIBUTING.md, "E16.2. Spectral hook statistics".

---

### feature/peak-selection (2026-08-29)

#### Added
- **Peaks by significance above the local noise floor**, not the top N by
  amplitude. The floor changes by up to 7 times within one spectrum, so a
  rank by amplitude ranked lines by how loud their neighbourhood was. In
  one field spectrum the sidebands of a bearing fault ranked 10th and 4th,
  and the table of 6 split the family. Now Rev80 estimates the floor for
  each bin and reports each line that stands above it. The count is a
  result, and the setting is a threshold in dB.
  - **The amplitude does not change**: the value is the maximum bin, with no
    interpolation and no energy sum. The table is sorted by amplitude.
  - **Default 9.5 dB**: on pure noise the mean count is 37.9 at 6.0 dB, 0.8
    at 9.5 dB and 0.0 at 12.0 dB. The floor window, the edge handling and
    the corpus counts are in CONTRIBUTING.md, "E12. Peak selection".
  - The prominence window has a bound. Without it, one broad hump across
    the band has prominence 34.6, and its apex looks like the most
    prominent feature.
  - **Broad features are rejected on purpose.** A hump with σ = 40 bins
    never reaches the table. It stays visible in the plot.

#### Changed
- **"Peak Sig., dB"** replaces the "Peak Display" count. The count is now a
  limit on the table (default 50). At the default threshold the corpus
  count is median 40, p10 22, p90 49. A text line reports how many lines passed and whether the limit
  hides any.

---

### fix/measurement-validity (2026-08-28)

Nine measurement-validity defects from the vibration-engineering audit
([M-01](audit-202608.md#m-01) to [M-05](audit-202608.md#m-05) and
[M-08](audit-202608.md#m-08) to [M-11](audit-202608.md#m-11)), and one
related logging defect ([S-09](audit-202608.md#s-09)).

**The root cause of the whole class was a degenerate test suite
([M-13](audit-202608.md#m-13)).** Every amplitude test used a tone on an
exact bin, where the FFT wrap error is zero, with the high-pass off. Phase 1
of this branch was a red commit on purpose: 110 tests, 92 failing, before
any fix. The new tests then started every tone at phase 0, which is
degenerate in the same way; hardware showed it. The tones now start at a
non-zero phase.

#### Added
- **`tests/test_measurement_validity.py`**: all tones off-bin, the
  high-pass on, across block boundaries and at every preset.

#### Changed
- **The 20 kHz and 50 kHz F_max presets are removed.** The maximum F_max is
  10 kHz (see [M-03](audit-202608.md#m-03)).
- The sample rate is a float everywhere, also in the files.
- **The line count is the displayed lines** (0 Hz to F_max): 1001 at the
  default preset.

#### Fixed
- **[M-01](audit-202608.md#m-01): FFT wrap leakage corrupted every
  integrated overall and waveform.** The overall card, the trend, the
  stored overall, the input of the anomaly detector and the displayed
  waveform were wrong; the spectrum was not. Example: displacement overall
  at 61.0 Hz +470.59 % → +0.18 %. The overall now uses a Hann taper. The
  displayed integrated waveform is the middle 50 % of the block. Reflection
  padding was tried and is much worse (+1918 %). CONTRIBUTING.md, "E9.
  Tapers for integration".
- **[M-02](audit-202608.md#m-02): the reported sample rate was not the rate
  in use.** At F_max 2000 Hz the hardware ran at 8333.25 Hz while Rev80
  labelled it 8192 Hz (−1.70 %). On a 4424A a commanded 1000.00 Hz tone
  read 983.062 Hz (−1.694 %); it now reads 1000.012 Hz. CONTRIBUTING.md, "E5. Report the
  achieved rate".
- **[M-03](audit-202608.md#m-03): no anti-alias filter above F_max =
  20 kHz**, and the 50 kHz preset asked for a raw rate of 131072 Hz, 31 %
  above the measured streaming limit. An accelerometer resonance at 50 kHz folded
  into the displayed band and looked like real signal. A non-preset F_max
  now logs a warning that names the frequency above which content
  aliases.
- **[M-04](audit-202608.md#m-04): the high-pass filter state was reset on
  every block**, so each frame started with a transient: with 1000 mV of
  DC offset the acceleration overall read +14321.74 %. Live streaming now
  carries the filter state from block to block. Replay filters each frame
  alone, with the state seeded from the block mean. CONTRIBUTING.md, "E8.1.
  Stateful filter" and "E8.2. Seed from the block mean".
- **[M-05](audit-202608.md#m-05): overload and degraded frames were
  trended, alarmed on, and lost their flags on save.** A clipped frame
  reads high, so the trend recorded a step that did not occur and the
  detector fired; after a reload, the record looked clean. Now the flags
  are kept for each block, stored and read back. Flagged frames are shown,
  but not trended, used for the baseline or alarmed on.
- **[M-08](audit-202608.md#m-08): the acquisition dialog calculated the
  sample rate with 2×, not 2.56×**, so it showed the wrong rate, lines,
  frame time and memory.
- **[M-09](audit-202608.md#m-09): a bin-size change did not change the
  spectrum** after a file load or in browse: the cached spectrum came back.
- **[M-10](audit-202608.md#m-10): the stated line count and bin width did
  not match the spectrum** in 40 of 72 preset combinations. The worst: a
  real resolution of 20.480 Hz for 20 Hz bins. Now 0 of 72.
- **[M-11](audit-202608.md#m-11): the spectrum was shown out to half the
  display rate**, in the transition band of the anti-alias filter, where
  alias rejection is about 12 dB. It now stops at F_max.
- **[S-09](audit-202608.md#s-09): the ADC overflow warning flooded the
  log**: 10 warnings from 20 callbacks.

---

### chore/config-consistency-ci (2026-08-28)

#### Added
- **The first CI of the project** ([H-05](audit-202608.md#h-05), part):
  ruff and pytest on Python 3.10 to 3.13, without the PicoSDK driver.
- **10 min** is a capture-interval preset.

#### Fixed
- **The pre-commit hook blocked every commit after the rebrand**
  ([H-03](audit-202608.md#h-03)), and shipped builds reported a version 34
  commits behind, so a field bug report could not be tied to a build.
- **A clean install could fail** ([H-04](audit-202608.md#h-04)). Rev80 needs
  Python 3.10 or later; pip installed it on 3.8 and 3.9, and it failed on
  the first import. dearpygui is a required dependency. `pandas` and
  `matplotlib` are removed. The other dependencies have lower bounds
  ([X-04](audit-202608.md#x-04), part).
- **The ruff rule set is explicit and the version is bounded**: on the same
  tree, a new ruff release gave 167 errors against 0.
- **"Save Config" of the session browser did nothing**
  ([S-05](audit-202608.md#s-05)), and its log message sent the user to disk
  permissions.
- **The GUI failed to start without the icon font.** It now uses the
  default font with a warning.
- **Rev80 failed to import without the PicoSDK driver.** It now starts, and
  the device list is empty with a warning.
- **[M-07](audit-202608.md#m-07): the pre-trigger trend points of each burst
  were not converted from mV to the engineering unit**: about 10 times too
  large for a 10.2 mV/g sensor, beside correct points on the same plot.
- **README and CLAUDE.md gave a wrong sensor-library key**
  (`sensitivity_mv_per_eu`). The key is `sensitivity`.
- **The sensor library could be destroyed with no warning**
  ([X-01](audit-202608.md#x-01)). One unreadable entry erased every
  calibrated sensor definition, and nothing was logged. A load of a
  colleague's `.h5` could cause it. Now:
  1. The configuration writer uses `yaml.safe_dump`, so a bad value fails at
     write time and the file stays.
  2. A sensor entry accepts only plain values.
  3. A bad entry is logged and skipped. A bad file raises, so a read failure
     can never become an overwrite.
- **The GUI rewrote two monitor defaults with no warning**
  ([S-07](audit-202608.md#s-07)):
  - The seeded `hook_type: rms` did not match the GUI list. One open of the
    Monitor tab disabled anomaly detection with no warning while **Enable**
    was on.
  - The seeded 600 s interval was not a preset. A save wrote 3600 s, so a
    10-minute interval became hourly. Now 600 s is a preset, and an
    interval that is not a preset shows the nearest preset.
- **A Spectral-only anomaly configuration crashed**
  ([S-04](audit-202608.md#s-04)). In headless this occurred after the
  stream started, and left the PicoScope open.
- **The GUI and headless anomaly defaults agree**
  ([H-01](audit-202608.md#h-01), part): warm-up 10 frames, `spec_n` 10,
  and the same EWMA factors.
- **The bundled PicoScope DLLs were not found in a development run on
  Windows** ([X-06](audit-202608.md#x-06)).
- **A loaded trend in an unknown amplitude mode read 1.414 times off** the
  live trend ([H-08](audit-202608.md#h-08), part). All paths use one
  default, `0-P`.

#### Notes for the next person
- **`.python-version` names a virtualenv, not an interpreter**
  ([H-08](audit-202608.md#h-08), item 5). `vibecheck` is a real
  pyenv-virtualenv. A change to `3.13` selected a bare interpreter and gave
  15 collection errors. It was reverted.

---

### refactor/event-pipeline (merged 2026-04-29)

Date: the merge commit `c5cba7d` into develop.

#### Changed
- **All consumers read frames from the frame cache** through one event, not
  through callbacks. This removes a GUI update from the hardware thread.
- The trend of a loaded HDF5 file shows in offline browse.

---

### hotfix/hpf-integration-fix (2026-08-28)

#### Fixed
- **High-pass plus integration gave a large false value**: a spike at about
  1 Hz to 2 Hz, reported from the field.
  - The integration amplified bin 1 (one bin size) on the residual near-DC
    energy: 0.313 in/s at bin 1 against a real 0.747 in/s tone in a
    captured file. Bin 1 is now set to zero for integration. A weighting by
    the high-pass response was tried first and rejected: it distorted the
    waveform at both block edges.
  - The zero-phase high-pass overshot the raw signal by 35 % to 45 % at both
    block edges. The high-pass is causal again. CONTRIBUTING.md, "E8.
    High-pass filter".
  - Verified on a hardware capture (78 Hz, 0.75 in/s 0-P tone): the overall
    reads 0.760 in/s.

---

### feature/anti-alias (2026-08-26)

#### Added
- **Mandatory anti-alias filtering in the PicoScope stream.** In the field,
  a high-frequency bearing harmonic aliased into the low band, because the
  ADC ran at the analysis rate with no filter. The scope now always
  oversamples, filters and decimates. On a PicoScope 4424A with AWG
  loopback, a tone that aliased to a false 125 mV peak is suppressed by
  61.9 dB. An in-band tone near F_max passes with no attenuation.
- **A streaming-rate watchdog** flags frames as degraded when the USB stream
  delivers less than the requested rate. The driver reports no error in
  that case.

#### Changed
- The display rate is 2.56 × F_max, to leave room for the transition band
  of the anti-alias filter. The F_max presets above 50 kHz are removed:
  they exceed the measured streaming limit of the scope and corrupt the
  data with no warning.
- The `degraded` flag is stored in `.h5` files with `overflow`, and a
  warning line shows when the stream is degraded.

#### Removed
- The **Lowpass** setting (`lowpass_enabled`, `lowpass_fc`). It ran after
  the ADC had sampled the signal, so it could never prevent aliasing.

---

### rebrand-to-rev80 (2026-08-19 – 2026-08-28)

From this branch on, the product name is **Rev80** (formerly vibechecker).
The earlier sections below keep the name "vibechecker" as an accurate
record of the codebase at that time.

#### Changed
- Rebrand vibechecker → Rev80 across the codebase, the packaging and the
  documents. The package is `rev80`, with the commands `rev80` and
  `rev80-headless`.
- The user data directory moved to `~/Documents/Rev80/`. The config
  directory moved to `~/.config/rev80/`.
- The build searches a bundled `vendor/` folder for the PicoSDK DLLs first,
  so a build does not need a system-wide PicoSDK.
- The documents moved into `doc/`, and the development scripts into
  `scripts/`.

---

### hotfix/welch_leakage (2026-08-18)

#### Fixed
- **The window of the Welch spectrum increased the overall** by a factor
  that depends on the window (Hann: √(3/2)). The overall now comes from the
  RMS of the time-domain signal, not from a sum of spectral peaks.

---

### feature/monitor_mode (2026-05-28 – 2026-06-30)

#### Added
- **Monitor Mode**: an interval datalogger with one `session.h5` for each
  session. `/monitor/{N}` holds the interval captures, `/burst/{id}` holds
  the bursts, and `burst_list` lets the browser list the bursts without a
  load of frame data.
- **Bursts**: manual and anomaly-triggered, with pre-trigger frames from
  the frame cache. The session browser loads all captures of a session.
- **Anomaly detection**:
  - RMS: an EWMA baseline for each channel. It triggers when the overall
    deviates by more than a threshold for N consecutive frames, and records
    the onset time.
  - Spectral: an EWMA baseline for each bin.
  - Fixed level: independent upper and lower limits.
  - The EWMA can be set as a time constant in seconds.
  - A cooldown after each burst. Interval captures continue.
  - **Reset Baseline**.
- **Headless datalogger**: Monitor Mode without the GUI, with
  `--device sim`, `--from-file`, `--[no-]autodetect` and `--init-config`.
  It shuts down cleanly on SIGINT and SIGTERM.
- **Linux driver install script**:
  `drivers/install-picoscope4000a-driver.sh`.
- **Frame card**: frame time, block size and sample rate; for a burst, the
  time from the trigger, the burst ID, the trigger type and the maximum
  overall of each channel.
- **Keyboard shortcuts**: Ctrl+A autoscale, Ctrl+K start/stop, Ctrl+S save,
  Ctrl+O load, Ctrl+Q quit, Left/Right frame browse.
- **Cache Frames**: the frame cache depth (default 32), with the recording
  window and memory use.

#### Changed
- **Configuration files**: `acquisition.yaml` (acquisition, monitor and
  anomaly settings), `devices/picoscope-<model>-<SN>.yaml` (channels and
  signal generator of one device) and `devices/picoscope-defaults.yaml`
  (the template for a new device). There is no migration: delete
  `~/.config/vibechecker` to seed the files again.
- The overall is calculated over the full spectrum. The "Trend Frequency
  Window" setting is removed.
- The installer version comes from the build.

#### Removed
- Arm and disarm. Anomaly detection runs for the whole session, and only
  the cooldown after a burst stops it.

---

### refactor/mv-domain-trend (2026-05-05)

#### Changed
- **Frames are stored in mV.** The sensitivity conversion, the filter and
  the spectrum are calculated at display time. The trend stores the five
  integration orders in mV, so it shows in any unit (HDF5 v4).
- The signal generator starts on the first stream start. Before, it
  started only after a reconnect.

#### Added
- Keyboard shortcuts and a configurable frame cache depth. See
  feature/monitor_mode.

---

### feature/windows-build (2026-03-29 – 2026-05-27)

#### Added
- **Windows installer**: a PyInstaller build and an Inno Setup installer.
  It installs for the user with no administrator rights, checks for
  PicoSDK, and makes Start Menu and desktop shortcuts.
- Data goes to `~/Documents/vibechecker/data/` in a frozen build.
- The PicoScope DLLs are bundled with the frozen build.

#### Fixed
- PicoSDK 11.x is detected by the DLL path when the registry key is absent.

#### Changed
- **More than one scope**: Rev80 lists every connected scope and opens the
  selected one by serial number.
- The channel count of a scope comes from the scope, not from a model
  table.

---

### feature/channel-naming (2026-04-03 – 2026-04-13)

#### Added
- **Channel names, target units, amplitude modes, coupling and range for
  each channel.**
- **Offline post-analysis**: a file load sets the channels and F_max from
  the file. The Device card shows "File Loaded" (yellow). The trend has a
  cursor at the browsed frame.
- **Native file dialogs** (kdialog on KDE, native on Windows).
- **Measurement Notes**, saved in the file.

#### Changed
- **HDF5 format v3**: a `/metadata/` group with the acquisition settings,
  each sensor once, and the settings of each channel. Frames store the raw
  samples only.
- The amplitude mode is a channel setting, not a sensor setting.
- Peak display: 6 peaks by default ("Peak Display").

---

### refactor/queue-handoff (2026-04-08)

#### Changed
- **The GUI and the collector are decoupled.** The render always shows the
  latest frame and skips the frames between. All frames stay in the frame
  cache for browse, whatever the render rate.

---

### feature/picoscope (2026-03-13)

Date: commit `cf89848` (Phase 1 backend). The git history has no merge
commit for this branch.

#### Added
- **PicoScope 4000A acquisition**: a streaming backend that converts ADC
  counts to mV, makes blocks of the frame size and reads back the achieved
  sample rate.
- **Voltage range and coupling** settings.
- **`mV`** as a raw unit.

#### Changed
- The PicoScope replaces the sounddevice and Digiducer path.

---

## [0.0.1] - 2025

Early prototype on the sounddevice/Digiducer path. This version was never
tagged. The CHANGELOG records only the year.

- The `VibeSensor` / `SimulatedSensor` / `DataCollector` pipeline.
- Welch spectrum, velocity spectrum, HDF5 save and load.
- A dearpygui GUI with time-domain and frequency-domain plots.
- A Butterworth high-pass filter (4th order, default 10 Hz).
- Simulated bearing-defect signals.
