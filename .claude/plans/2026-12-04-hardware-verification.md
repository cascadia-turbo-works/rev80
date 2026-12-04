# Hardware verification session, 2026-12-04

Hardware: PicoScope 4824A (s/n 13290/0013), AWG loopback on channel A, a real
optical tachometer on channel G (index 6). Channels B to F and H open.

Rule: **one scope test at a time.** No parallel or background process opens
the scope while another one has it open.

The test scripts set roles and ranges in code. They do not change
`~/.config/rev80/`. Scripts and raw output: the session scratchpad. Results
go to CONTRIBUTING.md section 5, PROGRESS.md and the CHANGELOG.

| Step | Item | Test | Result goes to |
|---|---|---|---|
| H1 | M1 step 3 | `pytest tests/test_picoscope_hw.py` on the 4824A | PROGRESS M1 |
| H2 | R43, R45 | Real tachometer on G: RPM, quality, duty, drift over 60 s | PROGRESS R43/R45 |
| H3 | R63 | AWG linear frequency sweep as a tachometer on A: reported drift against the set drift; drift spread of the real machine on G | CONTRIBUTING E14.6, PROGRESS R63 |
| H4 | R35 | AWG sine 10 to 1000 Hz on A: band overall against the AWG amplitude | PROGRESS R35 |
| H5 | R47 | Five stream starts, 500 Hz sine: overall of frames 1 to 6 | PROGRESS R47 (data for `feat/r47-settling`) |
| H6 | R40 (part) | Open inputs B to F, H: band RMS floor at each range | PROGRESS R40 |

Not in this session:

- Waterfall GUI time on the 4824A (R24, R33): needs the GUI. An automated
  session must not start the GUI. The owner runs it.
- Headless device loss by physical unplug (R67): turn by turn with the
  owner, after H1 to H6, if the owner agrees.
- R52, R56: no code fix exists yet, so there is nothing to verify.
- R65: a Raspberry Pi measurement.

## Results (2026-12-04)

Scripts and raw output: `/tmp/claude-1000/s/692167148117/scratchpad/`
(`hw_common.py`, `h3_drift.py`, `h456.py`, `h2_real_tach.py`, `h*_out.txt`).
Channels B, C, D: 500 mV/g accelerometers on the running machine (owner).
E: also a signal (about 55 mV RMS), source not confirmed.

### H1. Hardware tests: pass

`pytest tests/test_picoscope_hw.py`: 27 passed in 229 s on the 4824A.

### H2. Real tachometer on G: pass

DC, ±20 V, 1 ppr, adaptive, 60 frames of 1 s. All 60 'ok'. 709.14 RPM
median (708.73 to 709.54), std 0.027 %. Pulse 11.82 Hz, duty 0.077, span
5477 mV, 12 edges/frame. |drift| p50 0.018 %, p99 0.074 %, max 0.076 %.
Spread p99 0.0011.

### H3. Drift limit (R63): limit is about 2 % true change, not 1 %

AWG square on A, 300 Hz at 10 ppr (1800 RPM), up-down sweep ±10 %, 1 s
block, 12 frames for each ramp. True ramp: line fit to the edge times.
Ramp = speed change over one block.

| True ramp % (median) | Drift statistic % (median) | Statistic / true | 'unsteady' |
|---|---|---|---|
| 0.004 | 0.000 | — | 0/12 |
| 0.95 | 0.48 | 0.49 | 0/12 |
| 1.38 | 0.72 | 0.51 | 0/12 |
| 1.78 | 0.89 | 0.52 | 3/12 |
| 2.26 | 1.15 | 0.51 | 9/12 |
| 2.75 | 1.33 | 0.47 | 12/12 |
| 3.04 | 1.52 | 0.51 | 11/12 (1 frame at the sweep turn) |

The statistic compares the medians of the two half-blocks, 0.5 s apart, so
it is half the change over the block. `SPEED_DRIFT_MAX_PCT = 1.0` flags a
2 % change over the block. E14.6 calls 1.0 % "drift over block" and its
peak-height table is keyed to that: open whether the simulation used the
statistic or the true change. Below 1 % the AWG steps (0.1 Hz) make the
statistic coarse.

Part B, 162.9 Hz sine (5.43 x 30 Hz), 1 Hz bins, max bin, % of the steady
tone: 1 % ramp 95.1 %, 2 % 92.9 %, 3 % 88.7 %, 4 % 83.0 %. This includes
Hann scalloping (the tone moves across bins); it does not replace E14.6.

Sweep note: `ps4000aSetSigGenBuiltIn` needs `sweeps = 0xFFFFFFFF` and an
increment of several DDS steps (here at least 0.1 Hz), or it does not sweep.

### H4. Amplitude response (R35): defect at the band edges

1 Vpp sine on A, ±1 V, F_max 1000 Hz, band 10 to 1000 Hz, high-pass on,
overall RMS against 353.55 mV.

| f Hz | 10 | 12.5 | 16 | 20 | 31.5 to 800 | 1000 |
|---|---|---|---|---|---|---|
| dB | **−8.73** | −0.23 | −0.05 | −0.01 | +0.00 to +0.02 | **−2.04** |

Cause, confirmed offline with `_overall_orders_mv`: at the achieved display
rate (−320 ppm) bin 10 is at 9.9968 Hz, outside the inclusive mask
`freq >= 10.0`. Mask alone: −7.74 dB at 10 Hz (−0.79 dB at the nominal
rate), plus −0.91 dB from the high-pass knee = −8.65 dB. At 1000 Hz: bin
1001 (1000.68 Hz) is dropped; −1.98 dB offline. 11 Hz also loses
−0.78 dB. `SimulatedSensor` runs at exactly 25600 Hz, so CI does not see
it. Earlier record: −1.05 dB at 10 Hz (2026-08-29).

### H5. First frames (R47): no gain error in the loopback chain

500 Hz, 1 Vpp, 3 starts each with 0 V and +0.5 V offset: frame 1 is
100.0 % of frame 8 in all 6 runs, crest 1.41. This shows only that the
chain does not scale the signal on frame 1. It cannot show an additive
transient: a 500 mV step through a 1 Hz AC corner adds 0.66 mV to a 354 mV
overall (0.2 %). The offset was set before each start, so runs 2 and 3 may
have had no step. It does not show that the IEPE coupler is the cause.

### H6. Input floor (R40, part)

Band RMS, mV, AC, high-pass on, median of 5 frames. F and H open.

| Range | F, H open | B, C, D (500 mV/g, machine running) |
|---|---|---|
| ±50 mV | 0.031, 0.035 | overflow |
| ±200 mV | 0.031, 0.034 | overflow |
| ±1 V | 0.135, 0.131 | 51.5, 61.9, 54.3 |
| ±10 V | 1.32, 1.17 | 51.5, 61.6, 54.4 |

At ±10 V a connected sensor on a running machine reads about 40x the open
floor. Not measured: a connected sensor on a stopped machine, and the
open-circuit step of a real IEPE coupler.

## Fix applied: band mask (R35, part)

`_dsp.band_mask`: a bin is in the band when its centre is less than half a
bin outside an edge. Same bins as before at the nominal rate for edges on
the bin grid. Record view, band 10-1000 Hz, 10 Hz tone: −8.65 dB before,
−1.71 dB after at 25591.8 Hz (−1.72 dB at 25600 Hz). Tests in
`tests/test_measurement_validity.py`; revert check fails at −8.65 dB.
Not changed: an edge tone still loses its Hann lobe outside the edge
(−0.8 to −2.0 dB at either edge).

## Review by vibration-engineer (2026-12-04)

Script: `/tmp/claude-1000/s/692167148117/scratchpad/rev_mask.py` (offline).

- R35: cause agreed. The half-bin rule is necessary, not sufficient: 10 Hz
  reads −1.7 dB (−18 %), 1000 Hz −1.98 dB, both outside ±10 %. Proposal: a
  guard of one bin outside each edge (mask loss 0.00 to 0.02 dB at both
  edges; −2.7 dB at 9 Hz, about −11.5 dB at 8 Hz), and a high-pass knee for
  −0.45 dB at the edge (0.757 x edge) with an error budget in E8.3. Check
  the ISO 2954 out-of-band clauses in the purchased text. Test at two bin
  sizes, off-bin tones 10.0, 10.3, 1000 Hz. Not closed.
- R63: agreed. Scale the statistic x2 (or a line fit) so it is the true
  change, keep 1.0 % as a true-change limit. E14.6 says "1.0 s block" with
  "0.25 Hz bins": correct it. Measure again at 4 s blocks. Part B needs a
  scalloping-free peak (power sum of ±N bins).
- R47: conclusion not supported (see H5). To close: B to D, machine
  stopped and running, 10 starts each, frames 1 to 10 in acceleration and
  velocity, frame 1 waveform saved; again after a range change, a coupler
  power-up and a cable reconnect. Loopback again with 0 V or 10 mV
  amplitude, velocity order.
- R40: needs a connected sensor on a stopped machine (its floor may be
  below the scope floor), an open cable at the sensor end (mains line), a
  shorted sensor, the coupler open-circuit step; thresholds for each range.
- H2: agreed; one speed only; loopback shares the timebase, so check once
  against a strobe or a handheld tachometer.
- Method: one bin size and one F_max only; no velocity or displacement
  order checked.

## Owner notes (2026-12-04)

- Channel E: an IEPE coupler with its sensor input open. It read 53.6 to
  55.6 mV band RMS, as much as the connected sensors on B to D (R40).
- E14.6 keeps 1 %: the code must flag a 1 % true speed change per block
  (R63). To do after the worktree tests.
- The machine speed changed during the session: about 2406 RPM on G during
  the headless test.

## H7. Headless device loss by physical unplug (R67): pass

Temporary config copy (`XDG_CONFIG_HOME`): `device_wait_s: 60`,
`interval_s: 10`. Channels B, C, D and G (tachometer). Log:
`/tmp/claude-1000/s/692167148117/scratchpad/u1_headless.log`.

| Event | Result |
|---|---|
| Unplug 5 s, replug | Silence watchdog at 5.0 s; handle 1 abandoned (1/4); recovered on handle 2, 8.8 s after the loss |
| First capture after the recovery (#9) | `degraded` on all 4 channels |
| Unplug, no replug | Handle 2 abandoned (2/4); "not back within 60 s"; exit code 3; session closed |
| `faulthandler.log` | 49874 bytes before and after |
| `session.h5` | `check_file_version` passes; 17 captures with their flags |

R47 evidence from the same run: capture 0 (stream start) and capture 9
(after the recovery) carry a 10 Hz line (63 to 114 mV), and their
overalls are 15 to 35 % above the other captures. No other capture has it.
Both frames start a new high-pass state. Capture 9 is flagged; capture 0
is not.

## R63 change verified on hardware (2026-12-04)

Drift scaled x2 (`_DRIFT_HALVES_TO_BLOCK`), limit 1.0 %. Same AWG ramp:

| True % | Drift % | Ratio | 'unsteady' |
|---|---|---|---|
| 0.49 | 0.61 | 1.22 | 0/12 |
| 0.78 | 0.70 | 0.93 | 0/12 |
| 1.12 | 1.03 | 0.95 | 8/12 |
| 1.38 | 1.44 | 1.04 | 11/12 |
| 1.78 | 1.78 | 1.02 | 11/12 |

Below 1 % the AWG frequency steps make the value coarse.

## R35 closed on hardware (2026-12-04)

Owner: knee for -0.45 dB at the edge (A = 0.95, 0.757 x edge) and one guard
bin outside each edge (`BAND_GUARD_BINS = 1`). H4 again, 4824A:

| Tone Hz | 7 | 8 | 9 | 10 | 10.3 | 11 | 12.5 | 990 | 1000 | 1001 | 1003 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| dB | -62.07 | -10.22 | -1.91 | -0.55 | -0.46 | -0.30 | -0.14 | -0.05 | -0.10 | -2.07 | -32.92 |

Tests: `tests/test_measurement_validity.py` (edge tones at both rates, the
mask at the nominal rate, rejection 3 bins out); revert check: 11 fail with
no guard. `test_result_view_equality.py` pinned to the reference design
(A = 0.9, no guard). `test_session_live_orders.py` old-band test: rtol 0.10
(displacement order 0.946 live/replay; the old band is 46x).

`test_four_channels_with_a_tach_stream_cleanly` now checks overflow on
channel A only (owner: no test depends on the bench wiring).
