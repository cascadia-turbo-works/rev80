# Progress: continuous recording

Plan: `2026-12-03-continuous-buffer.md`. Branch `feat/continuous-buffer`.

| Phase | Step | Status | Commit | Notes |
|---|---|---|---|---|
| A | StreamDecimator, stream uses it | ✅ | (this commit) | Exact against a continuous run at OSR 2, 3, 4, 8 |
| A | Continuity tests, revert check | ✅ | (this commit) | 7 tests; all 7 fail with the per-block filter |
| A | Docs (E24, CHANGELOG, tracker) | ✅ | (this commit) | R80, R81, R82 added |
| A | Hardware check | 🔲 | | No scope connected on 2026-12-03 |
| B | `recording.py` and tests | 🔲 | | |
| B | Collector appends each block | 🔲 | | |
| B | Docs | 🔲 | | |
| C | `runout.py` and tests | 🔲 | | |
| C | `gui_runout.py`, Runout tab | 🔲 | | |
| C | Docs | 🔲 | | |
| C | Hardware check | 🔲 | | |
| D | Analyses read the recording | 🔲 | | Later sessions |
| E | Frame cache removed, file format | 🔲 | | Later sessions |
