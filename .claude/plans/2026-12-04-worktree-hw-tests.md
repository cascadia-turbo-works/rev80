# Hardware tests of the live worktrees, 2026-12-04

Hardware: PicoScope 4824A. AWG loopback on A. Real tachometer on G (about
709 RPM, fixed). 500 mV/g accelerometers on B, C, D (machine running).

Rules:
- **One scope process at a time.** The offline suites also run one at a
  time, with `--ignore=tests/test_picoscope_hw.py`.
- Each step runs in its own worktree. pytest finds the worktree `src/`
  through `pythonpath`. Scripts set `sys.path` to the worktree `src/`.
- No GUI from an automated session. GUI steps are for the owner.
- No commit on a branch without the owner.

| Worktree | Branch | Behind `feat/plot-setup` | Waits for |
|---|---|---|---|
| `continuous-buffer` | `feat/continuous-buffer` | 2 commits | Phase A and C hardware checks; Capture (R84) |
| `r47-settling` | `feat/r47-settling` | 10 commits | The settling measurement (R47) |
| `r77-plan` | `feat/rpm-trend-quality` | 10 commits | The live test (R77) |

None of these branches has the band-mask fix of today.

**R-number collision:** `feat/continuous-buffer` uses R80 for the
continuous recording; `feat/plot-setup` uses R80 for page editing. Rename
one before a merge.

## W1. `feat/continuous-buffer`

| Step | Test | Pass when |
|---|---|---|
| W1.1 | ruff and the offline suite in the worktree | All pass |
| W1.2 | `tests/test_picoscope_hw.py` in the worktree | All pass |
| W1.3 | Phase A, block edges: AWG DC offset plus a sine on A, DC coupling, 30 frames. A/B: the same script on `feat/plot-setup` (old filter) and on the branch | Old: sample 0 RMS is about 0.7 of the interior RMS. Branch: the residual of a sine fit across the frame joins equals the interior residual |
| W1.4 | Phase B, recording: 4 channels (A, B, C, G), 60 s | The head advances at the achieved rate; no discontinuity flag; a sine read across block joins is continuous; lock hold time for each block on this PC |
| W1.5 | Phase C, runout: `RunoutTrend` on A, AWG 1 Hz sine plus DC offset, DC coupling; 1x marks from G | Range = AWG peak to peak within the scope accuracy; mark interval = 1/11.82 s |
| W1.6 | Phase F, Capture: `start_capture(n)` with a render-tick loop | Exactly n frames in the cache and the recording; the stream stops |
| W1.7 | Owner: Runout tab and the Capture button on screen | Owner |

## W2. `feat/r47-settling`

| Step | Test | Pass when |
|---|---|---|
| W2.1 | ruff and the offline suite in the worktree | All pass |
| W2.2 | `tests/test_picoscope_hw.py` in the worktree (`rel_time` changed in `picoscope.py`) | All pass; frame 0 has `rel_time` 0 |
| W2.3 | `scripts/settling-probe`, loopback: 0 V and 10 mV amplitude, offset step at start, acceleration and velocity | Records the additive transient (the review found that 1 Vpp hides it) |
| W2.4 | `scripts/settling-probe` with the accelerometers: 10 starts, machine running, then stopped; frames 1 to 10 in acceleration and velocity; frame 1 waveform saved | The settling time of the IEPE chain, for the R47 flag |
| W2.5 | W2.4 again after a range change, a coupler power-up and a cable reconnect (owner does the physical step, turn by turn) | Settling for each case |

The probe reads channel A only. The sensors are on B to D. Choose: add a
`--channel` option to the probe on the branch, or move one sensor to A.

## W3. `feat/rpm-trend-quality` (R77)

| Step | Test | Pass when |
|---|---|---|
| W3.1 | ruff and the offline suite in the worktree | All pass |
| W3.2 | `tests/test_picoscope_hw.py` in the worktree | All pass |
| W3.3 | G steady, 60 frames: `get_rpm_trend()` | Every point 'ok'; p10 to p90 narrow; `speed_ok` True |
| W3.4 | A as a second tachometer, AWG up-down sweep at 3 % per block (method of H3) | Flagged points are in the trend with 'unsteady' and a p10 to p90 that spans the ramp; `speed_ok` False and no baseline or alarm input on those frames |
| W3.5 | Save and load a measurement with W3.4 data | `/tach_trend` keeps `rpm_p10`, `rpm_p90`, `quality`; the loaded trend equals the live trend |
| W3.6 | Owner: the RPM trend chart shows the flagged points | Owner |

## Order

W3, then W1, then W2. W3 and W1 need no physical step. W2.4 and W2.5 need
the owner at the machine.

## Results

### W3. `feat/rpm-trend-quality` (2026-12-04)

- W3.1: ruff clean; 1694 passed, 8 skipped (offline).
- W3.2: 26 of 27 pass. `test_four_channels_with_a_tach_stream_cleanly`
  fails with 24 overflowed channel-frames on B to D, also on
  `feat/plot-setup`: the test sets DC coupling at ±5 V, and B to D now
  carry the 11.7 V IEPE bias of the connected sensors. Set-up, not the
  branch. The test assumes open inputs on B to D.
- W3.3: G steady (2602 RPM), 30 frames: 30 trend points, all 'ok',
  `speed_ok` True, p10 to p90 width 0.10 to 0.16 %.
- W3.4: A, AWG ramp 3 % per block at 10 ppr, 20 frames: 20 trend points,
  all 'unsteady', `speed_ok` False on all 20 (fails closed), p10 to p90
  width 1.8 to 2.4 %.
- W3.5: save and load: rel_times, rpm, rpm_p10, rpm_p90 and quality equal.
- W3.6: owner.

Scripts: `/tmp/claude-1000/s/692167148117/scratchpad/w3_rpm_trend.py`
(`REV80_SRC`, `REV80_TESTS` select the worktree).

### DC level of the IEPE couplers (R40)

DC coupling, ±20 V: B, C, D at 11.7 V (connected 500 mV/g sensors); E (open
sensor input) at the +20 V range limit. These couplers pass DC: bias
monitoring is possible with this set-up.

Note: the owner had the rev80 GUI open for a time; W3 was run again from
W3.2 with no other rev80 process. Same results.

### W1. `feat/continuous-buffer` (2026-12-04)

- W1.1: ruff clean; 1809 passed, 8 skipped (offline).
- W1.2: 26 of 27 pass; the same set-up failure as W3.2 (IEPE bias at DC
  ±5 V).
- W1.3, block edges, AWG 30.3 Hz 1 Vpp + 0.5 V, DC, ±2 V, 18 frames,
  residual of a sine + DC fit:

  | | `feat/plot-setup` (filter for each block) | branch (`StreamDecimator`) |
  |---|---|---|
  | sample 0 error, median (max) | 184.9 mV (350.9) | 0.65 mV (1.79) |
  | edge 40 samples RMS / interior RMS | 39.6 | 0.93 |

- W1.4, recording, A (30.3 Hz sine), B, C, G, 30 s: 768000 samples at
  25591.811 Hz; sine fit over the whole 30 s: residual 0.507 mV RMS (0.38
  after the first 32 samples, the decimator start, 1.2 ms). One flagged
  block, 0 to 1 s, overflow on B and C: the AC-coupling start transient of
  the 11.7 V IEPE bias. No discontinuity. G: 1308 edges, 2616 RPM.
  `append()` on this PC: median 0.04 ms, p99 0.22 ms, max 0.32 ms.
- W1.5, runout, A: AWG 1 Hz 1000 mV pk-pk + 0.5 V, DC, ±2 V, 10 ms
  points: range 1002.35 mV (+0.24 %), mean 502.5 mV, 1100 points, no NaN.
  1x marks from G: 479, interval 22.948 ms (2614.6 RPM), spread 0.056 ms.
- W1.6, Capture of 5 frames: `capture_done` after 8.3 s (stream start
  included); cache 5 frames; recording exactly 5 raw blocks; the stream
  stopped.
- W1.7: owner (Runout tab and Capture button on screen).

Scripts: `w1_block_edge.py`, `w1_rec.py` in the scratchpad.

### W2. `feat/r47-settling` (2026-12-04)

- W2.1: ruff clean; 1686 passed, 8 skipped. W2.2: 26 of 27 (the set-up
  failure, since fixed on `feat/plot-setup`).
- `scripts/settling-probe` has `--channel`, `--sensor-mv-per-g` and
  `--save-first` (owner: use a flag).
- W2.3, loopback, band 10-1000 Hz, 1 s frames, 5 starts, 500 mV/g scaling:
  10 mVpp 500 Hz + 0.5 V: g frame 0 within ±0.4 %; velocity is noise.
  0 V + 0.5 V: velocity frame 0 +21 % median on a 0.011 mm/s floor
  (about 0.003 mm/s); frames 1-9 scatter up to ±39 % (one transform).
- W2.4, sensor on B, running machine: frame 0 g within ±2 %, velocity +2
  to +4 %; frame 1 within 1 %. Run 2: the machine level changed during
  the run.
- W2.5, B, AC, 1 s frames, velocity against the connected level (files
  in `DEVDATA/w25/`): stream start at ±1, ±5, ±20 V: frame 0 +10 to +13 %,
  frame 1 within 1 %. Coupler off 6 s: off frames +37 to +59 %, power-up
  frame +3837 %, then 0.0 %, +2.6 %, settled. Cable open 12 s: open frames
  +40 to +75 %, reconnect frame +1810 %, then +1.8 %, settled. Acceleration
  with the cable open or the coupler off: within 4 % (undetectable by
  level). No frame flagged. Evidence for R40 and R47.
- The probe failed on runs over 32 frames (the cache depth); fixed.

## Merges (2026-12-04, owner: "if no issues, merge")

- `feat/r47-settling` and `feat/rpm-trend-quality` merged into
  `feat/plot-setup`; 1804 passed offline.
- `feat/continuous-buffer` (R81 to R84, the runout DC trend included):
  the owner corrected "release 2.0": all of it is for 1.0.0. Do not merge
  it until its plan is complete (owner, 2026-12-04). A resolved merge is on
  `merge/plot-setup-with-continuous-buffer` (1846 passed offline); redo it
  if `feat/plot-setup` moves on. The "release 2.0" text in PROGRESS R83 and
  R84 on that branch must change at the merge.
- Hardware tests on the merged branch: not run; a rev80 GUI held the scope.
