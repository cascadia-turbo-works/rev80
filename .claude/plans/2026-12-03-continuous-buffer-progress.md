# Progress: continuous recording

Plan: `2026-12-03-continuous-buffer.md`. Branch `feat/continuous-buffer`.

| Phase | Step | Status | Commit | Notes |
|---|---|---|---|---|
| A | StreamDecimator, stream uses it | ✅ | (this commit) | Exact against a continuous run at OSR 2, 3, 4, 8 |
| A | Continuity tests, revert check | ✅ | (this commit) | 7 tests; all 7 fail with the per-block filter |
| A | Docs (E24, CHANGELOG, tracker) | ✅ | (this commit) | R81, R82, R83 added |
| A | Hardware check | 🔲 | | No scope connected on 2026-12-03 |
| B | `recording.py` and tests | ✅ | (this commit) | 9 tests, including a reader during writes |
| B | Collector appends each block | ✅ | (this commit) | 0.04 ms for 8 ch × 3200 samples |
| B | Docs | ✅ | (this commit) | CONTRIBUTING 4.10 |
| C | `runout.py` and tests | ✅ | (this commit) | 12 tests |
| C | `gui_runout.py`, Runout tab | ✅ | (this commit) | 6 tests, no viewport. GUI not started on screen |
| C | Docs | ✅ | (this commit) | README "Slow-roll runout" |
| C | Hardware check | 🔲 | | |
| D | Analyses read the recording | 🔲 | | Later sessions |
| E | Frame cache removed, file format | 🔲 | | Later sessions |
| F | Capture replaces Single (R84) | ✅ | (this commit) | 8 tests; revert check on the block drop. First frame high: R47 |
