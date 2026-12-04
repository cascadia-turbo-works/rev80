# Plan: continuous recording (release 1.0.0)

Branch `feat/continuous-buffer`, from `feat/plot-setup` at `60ad807`.
Worktree `.claude/worktrees/continuous-buffer`. Progress:
`2026-12-03-continuous-buffer-progress.md`. Owner decisions of 2026-12-03:

- The continuous recording goes into release 1.0.0 (owner, 2026-12-04;
  "release 2.0" of 2026-12-03 was a mistake). It merges into
  `feat/plot-setup` when this plan is complete.
- The slow-roll runout tool (owner request 2026-12-03) is the first reader of
  the recording.

The roadmap in `doc/PROGRESS.md` is a proposal (status 2026-12-03). Its rule
"start each branch from `develop`" does not apply here: this work depends on
the collector of `feat/plot-setup`, and the owner asked for this branch.
Merge `feat/plot-setup` into this branch each week until 1.0.0 is released,
then merge `develop`.

## 1. Why

### 1.1 The block-edge defect

`PicoScopeStream` anti-alias filters and decimates each raw block alone
(`antialias_decimate` → `scipy.signal.resample_poly`, `padtype='constant'`).
The filter reads zeros outside the block. Measured through the real
`_streaming_callback` at OSR 3 (195 taps), against one continuous filter run:

| Signal | Error at a block edge | Error in the block interior |
|---|---|---|
| −10 V DC | 3500 mV (sample 0 reads −6.5 V) | 0.0 mV |
| 1000 mV tone, 30.3 Hz | 322 mV | 0.0 mV |
| Bearing-like signal | 114 mV | 0.0 mV |

About 29 samples (1.1 ms) at each end of each block are wrong. The stored
hardware frames show it: the RMS of sample 0, across 38 400 frames (4 files)
and 4 536 frames (44 files), is 0.70 of the interior RMS. The model gives
0.65 for a low-frequency signal. Overall RMS +0.002 %, crest factor and
kurtosis below 0.01 %, tachometer edges and RPM unchanged. The time waveform
and every DC measurement are wrong at the block edges. `SimulatedSensor`
does not use this filter, so no simulated test sees it.

The same class of error is in every stateless step on a frame: the
display-rate `resample_poly` (`collector.decimate_to_rate`), the envelope,
the replay high-pass. Each is small today only because the Hann taper is
near zero at the frame edges.

### 1.2 What the recording gives

A continuous recording of the stream belongs to `DataCollector`. An analysis
reads any time range from it, with a margin of history, so a stateless
filter is exact inside the range. It also gives:

- spectral resolution separate from the display update (sliding windows);
- multi-resolution spectra (long windows at a low rate for the low decades);
- Welch averaging over overlapped segments (the missing part of R39);
- the runout tool as a plain reader;
- burst pre-trigger as a time range.

### 1.3 What it does not fix by itself

The recording stores what the stream gives it. If the stream output has the
block-edge glitch, the recording has it too, and an analysis window can then
put a glitch at full weight in its middle. Phase A comes first.

## 2. Phases

Each phase merges into this branch only with the full suite green. Phases A
to C change no number that the current analyses show, except the block-edge
samples that phase A corrects. Phases D and E change the analyses and the
files, one step at a time, each with an equality test against the old path.

### Phase A — continuous anti-alias decimation

1. `picoscope.StreamDecimator(factor)`: a polyphase FIR decimator with
   state. It keeps the last raw samples of each block as history for the
   next block, so its output equals one continuous `resample_poly` run over
   the whole stream, delayed by a fixed number of output samples.
   - Same taps as now (`_antialias_taps`), same stopband (−111.7 dB).
   - Cost: one `upfirdn` call for each block, as now, on the block plus
     about L − 1 history samples (L = 64·factor + 3 taps).
   - At start and after a gap the history is the first sample of the block
     repeated (edge value), not zeros: a DC input is exact from sample 0.
   - The delay is ⌊half_len / factor⌋ = 32 output samples, 1.25 ms, at
     each OSR (L = 64·factor + 3). It is a constant time shift of the whole stream.
     `rel_time` comes from the wall clock and its jitter is larger; it is
     not corrected.
2. `PicoScopeStream` uses one `StreamDecimator` for each stream. Reset it
   in `_reset_stream_state()` and when a gap is set. One object holds all
   channels (2-D state), so the channels stay aligned.
3. `antialias_decimate()` stays: the stopband tests use it.
4. Tests (`tests/test_measurement_validity.py`, "Anti-alias continuity"):
   - stitched output equals a continuous `resample_poly`, to 1e-9 relative,
     for DC, an off-bin tone with non-zero phase, and a bearing signal, at
     OSR 2, 3 and 8, through the real `_streaming_callback` with a valid
     driver-buffer harness (chunks no larger than `_DRIVER_BUFFER_SAMPLES`);
   - DC −10 V: every output sample is exact, the first block included;
   - a gap resets the history; multi-channel alignment;
   - per-block field fingerprint: sample 0 RMS ratio is 1.00 ± 0.02 on
     noise (it is 0.79 with the old code).
   Revert check: each test fails on the old `antialias_decimate` path.
5. Docs: CONTRIBUTING "E24. Anti-alias continuity across blocks" with the
   tables of 1.1; CHANGELOG; tracker row; README "Accuracy and limits"
   (the 1.3 ms delay).
6. Hardware check when a scope is connected: AWG on channel A, DC offset
   plus a sine, DC coupling. No block-edge residual. A test in
   `tests/test_picoscope_hw.py`.

### Phase B — the recording core

New module `rev80/recording.py`, no dearpygui.

- `Recording(channels, samplerate, capacity_s)`: one ring buffer,
  `float32`, shape (capacity, channels), in mV, after the anti-alias filter
  and before the high-pass. `float32` has 6e-8 relative error, against
  1.5e-5 for one 16-bit ADC step.
- Time base: absolute sample index (int64) from the recording start. The
  index is contiguous; a gap does not leave a hole of samples. A gap adds a
  discontinuity: (index, `rel_time` of the first block after it). `time_of`
  and `index_at` map index ↔ seconds piecewise.
- Flags as intervals of index: overflow (bit mask for each channel),
  degraded, discontinuity. `flags(start, stop)` gives what a range touches.
  Intervals older than the tail are dropped.
- Tachometer edges: absolute edge indices for each tachometer channel, from
  the `TachResult` of the block, kept for the same window. No RPM gate.
- API: `append(block, *, overflow_mask, degraded, gap, rel_time)` (the
  acquisition thread only); `head`, `tail`; `read(ch, start, stop)` (a
  copy; `ValueError` outside [tail, head)); `flags(start, stop)`;
  `edges(ch, start, stop)`; `time_of(i)`; `index_at(t)`.
- One `threading.Lock`: `append` holds it to copy a block in; `read` holds
  it to copy a range out. The copy is the contract: a reader never holds a
  view into the ring. This is the first part of a thread contract for
  `DataCollector` (R59).
- `DataCollector` makes the recording on the first block of a stream and
  makes a new one when the rate or the channel list changes. `_receive_data`
  appends each block once, in stream order, before it makes the
  `VibeSample`s. The frame cache stays as it is.
- Window: `RECORDING_WINDOW_S` = 120 s. 8 channels: 25600 × 4 × 8 B =
  0.82 MB/s, 98 MB. The setting in `acquisition.yaml` waits for phase D,
  when an analysis needs a longer window. Open: the Pi window (R65).
- Tests (`tests/test_recording.py`): ring wrap, read across the wrap,
  read outside the window, discontinuity time map, flag intervals, edges,
  a reader thread that runs while the writer runs (every read range equals
  the source), and `receive_data` → recording equals the block sequence.
- Docs: CONTRIBUTING module map and "4.x The recording"; CHANGELOG.

### Phase C — slow-roll runout tool

Owner requirements (2026-12-03): a tool, not a chart; later in the menu bar
(Tools > Runout, R74); for now a **Runout** tab in the configuration dialog
that works as the Tachometer tab does. Select a channel, set the point
interval, Start. The trend shows the DC gap signal of consecutive windows,
and the range (max − min). No save for now.

- `rev80/runout.py`, no dearpygui. `RunoutTrend(recording, ch, interval_s)`:
  a cursor into the recording. `update()` reads [cursor, head) in whole
  point windows, puts the mean of each window as one point, and moves the
  cursor. A window that touches overflow, degraded or a discontinuity gives
  NaN (a break in the line) and is not in the range. Points are capped
  (`MAX_RUNOUT_POINTS`); at the cap the oldest go.
  - Point interval: 1 to 1000 ms, default 10 ms.
  - Readouts: current gap (mean of the last point), min, max, range.
  - 1x marks: tachometer edge times, if a tachometer channel is set. No
    time-to-angle map: a shaft turned by hand has no steady speed.
  - Units: mV, and the sensor unit when the channel's sensor unit is a
    displacement (`DISPLACEMENT_UNITS`), from the sensor sensitivity
    (mV per unit). Not through the record view: no high-pass, no
    integration.
- `rev80/gui_runout.py`, `RunoutTab`: channel combo (enabled vibration
  channels), interval, Start/Stop, Clear, readouts, trend plot with the 1x
  marks as vertical lines, warnings. `gui.py` builds the tab and calls
  `update()` from the render loop.
  - Start: if the channel is AC-coupled, set DC, keep the old coupling,
    restart the stream. Stop, Clear-and-close or a dialog close restores
    the coupling. The Channels-tab coupling combo of the channel is locked
    while it runs.
  - Start is refused during a monitor recording.
- Tests (`tests/test_runout.py`): window means across block edges at the
  achieved rate (25591.8 Hz), breaks, range, marks, cap; GUI with a
  dearpygui context and no viewport: coupling set and restored.
- Docs: README "Slow-roll runout"; CONTRIBUTING; CHANGELOG; tracker row.
- Hardware check: AWG DC offset plus a 1 Hz sine, DC coupling. The range
  equals the AWG peak-to-peak within the scope accuracy.

### Phase D — the analyses read the recording (later sessions)

Each step keeps the old path until its equality test passes, then removes
it. Order:

1. **Envelope** (`envelope.py`, `eu_scaled_raw`): read the frame range plus
   a margin. Equality: interior equal to the frame path on a long frame.
2. **Window schedule.** A rule that gives each analysis its range: end =
   the newest index at the frame tick, length = 1/binsize. Live and replay
   use the same rule (replay must show what live showed). Validity: a
   window that touches a flag interval is invalid, as an overflow frame is
   today.
3. **Overall and trend.** The overall stays one Hann-tapered, band-masked
   transform over the declared band (E10), on the scheduled window.
   High-pass from the recording with a margin, or stateful on the head: to
   decide with a measurement of the settling (R47).
4. **Spectrum with Welch averaging** over overlapped segments of a longer
   window. This changes the spectral statistics: R39 can then use band
   RMS with a threshold in standard deviations.
5. **Multi-resolution display.** Open decision: one trace with steps in bin
   width, or a fixed line count for each decade. The overall is never
   joined from decades (each decade has its own noise bandwidth).

### Phase E — remove the frame cache; file format (later sessions)

- Remove the `VibeSample` → `ChannelResult` frame path.
- Measurement and session files store continuous segments with their flag
  intervals and edge indices: new versions, read at exactly that version,
  with a converter from version 6 / 7. Per roadmap rule 4, all file changes
  of the release go into one version change.
- Burst pre-trigger becomes a time range of the recording.

### Phase F — Capture replaces Single

Owner request (2026-12-04): the **Single** button captures one frame and no
one uses it. Replace it with **Capture**: stream until the frame cache is
full, then stop. Use: a route snapshot of a machine in steady running, with
no planned transient.

- `DataCollector.start_capture(n)` (default the cache depth) starts the
  stream with `capture_target = n`. The acquisition thread drops every block
  after frame n, so the cache and the recording hold exactly n frames. The
  render tick sees `capture_done` and stops the stream: the acquisition
  thread cannot stop its own stream (the stop waits for that thread).
- Not the driver `autoStop`: it counts oversampled raw samples, not frames,
  and `SimulatedSensor` has no such mode.
- GUI: the button shows `Capturing k/n`; a second click stops early and
  keeps the frames. Refused during a monitor recording. A plain start ends a
  capture.
- `collect_sample()` stays for tests and scripts.
- A capture discards `CAPTURE_SETTLING_FRAMES` = 2 frames at the start of
  its stream, then counts (owner, 2026-12-04; measured need 1; CONTRIBUTING
  E25).
- Tests: `tests/test_capture.py` (exact count, revert check), 
  `tests/test_gui_capture.py` (stop on the render tick, early stop,
  refusal).

## 3. Risks

| Risk | Control |
|---|---|
| The decimator changes the stream's numbers | Equality test against a continuous run; interior equal to the old output to 1e-9 |
| A lock on the acquisition thread stalls it | The lock covers one `memcpy` of one block; measure the hold time on the Pi |
| Memory on a Pi 3 | 98 MB for 8 channels at 120 s; R65 decides the Pi window |
| Long-lived branch | Merge `feat/plot-setup` / `develop` each week; phases A–C are complete without D and E |
| The frame path and the recording disagree during D | Each D step has an equality test before the old path goes |

## 4. Decisions and open points

Owner, 2026-12-04:

- Phases A to C and F merge into `feat/plot-setup` for 1.0.0 now. Phases D
  and E come after 1.0.0; E then needs a file version change.
- D3: the high-pass is stateless with a margin of history from the
  recording. Live and replay are then equal by construction.
- D5: one trace with steps in bin width, so that a spectrum is one legend
  item. A spectrum plot option turns the multi-resolution display on and
  off. The spectrum options also get LogX and LogY switches.

Direction for D and E (owner, 2026-12-04):

- The stream block is fixed and short, so the recording updates with low
  latency. It no longer depends on the bin size.
- The acquisition settings become settings of each chart: a waveform chart
  has a time base; a spectrum chart has a bin size and an F_max. Each chart
  reads its own window from the recording.
- The tachometer reads the last N pulses from the recording, as many as its
  statistics need, and not 3 pulses in one frame. This lowers the slowest
  measurable shaft: target a pulse period of up to about 1 s for each
  revolution (60 RPM at 1 ppr). Much of the block-based drift detection
  (R63) is then not needed.

Open:

1. Recording window on a Pi (phase B uses 120 s everywhere; R65).
2. The fixed block length, and how the overall, the trend and the monitor
   intervals are scheduled when no frame length exists.
