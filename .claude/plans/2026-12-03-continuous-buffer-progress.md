# Progress: continuous recording

Plan: `2026-12-03-continuous-buffer.md`. Branch `feat/continuous-buffer`.

| Phase | Step | Status | Commit | Notes |
|---|---|---|---|---|
| A | StreamDecimator, stream uses it | ✅ | (this commit) | Exact against a continuous run at OSR 2, 3, 4, 8 |
| A | Continuity tests, revert check | ✅ | (this commit) | 7 tests; all 7 fail with the per-block filter |
| A | Docs (E24, CHANGELOG, tracker) | ✅ | (this commit) | R81, R82, R83 added |
| A | Hardware check | ✅ | (this commit) | 4824A 2026-12-04: sample 0 185 → 0.65 mV; `TestContinuousStream`, fails on the per-block filter |
| B | `recording.py` and tests | ✅ | (this commit) | 9 tests, including a reader during writes |
| B | Collector appends each block | ✅ | (this commit) | 0.04 ms for 8 ch × 3200 samples |
| B | Docs | ✅ | (this commit) | CONTRIBUTING 4.10 |
| C | `runout.py` and tests | ✅ | (this commit) | 12 tests |
| C | `gui_runout.py`, Runout tab | ✅ | (this commit) | 6 tests, no viewport. GUI not started on screen |
| C | Docs | ✅ | (this commit) | README "Slow-roll runout" |
| C | Hardware check | ✅ | (this commit) | 4824A 2026-12-04: range 1002.35 mV for 1000 mV pk-pk; 1x marks at the G speed; `test_runout_range_equals_the_awg_peak_to_peak` |
| F | Discard the settling frames | ✅ | (this commit) | `CAPTURE_SETTLING_FRAMES = 2` (owner; measured need 1), E25; revert check: fails with 0 |
| D | Analyses read the recording | 🔲 | | After 1.0.0 (owner). D3 stateless with margin; D5 one trace, toggle, LogX/LogY |
| E | Frame cache removed, file format | 🔲 | | After 1.0.0 (owner); new file version |
| F | Capture replaces Single (R84) | ✅ | (this commit) | 8 tests; revert check on the block drop. Hardware: 5 frames, 5 raw blocks, stream stops. Open: start the count after the settling frame (R47) |
| — | Merge `feat/plot-setup` | ✅ | 05c823f | 2026-12-04 |
