# Chart pages — progress

Plan: `.claude/plans/2026-12-02-chart-pages.md`. Requirement: R33.
Branch: `feat/chart-pages`, from `feat/plot-setup` at `16af505`.

| Step | Content | Status | Commit | Verification |
|---|---|---|---|---|
| P1 | Model: presets, pages, rules 1 to 3, summary type, layout version 2, migration, default layout | ✅ Done | (this commit) | `test_charts.py` +27 tests. Revert checks fail a test each: rule 1 (old frame kept), rule 2 (preset and page removal delete panes), rule 3 (new pane not placed), migration (no summary), load repair (no de-duplication). Until P2 the view and the Charts tab skip summary panes |
| P2 | Summary pane renderer, view cache, cards leave the spectrum and the right column | ✅ Done | with P3, one commit | `test_gui_pages.py` (summary), `test_gui_charts.py`. Revert checks fail a test each: memo not shared, summary not in the record unit, reflow on any width, no redraw after a reflow, summary drawn off screen. The view cache is the existing `result_view()` memo plus one rule (a peaks result serves a no-peaks request). Reflow builds the cards again: `move_item` measured 0.44 s for each card |
| P3 | Pages in the main window: `gui_pages.py`, measured splits, resize watch | ✅ Done | with P2 | `test_gui_pages.py` (`split_heights`, `columns_for`, `SizeWatch`, `build_grid`, `fit_rows`), `test_gui_charts.py` (tabs from pages, empty frames, unplaced panes not built or drawn). Revert checks: last row fixed, unplaced panes drawn. Combined with P2: both rewrite the tab and card code of `gui_charts.py` |
| P4 | Pages sub-tab in the Charts tab | ✅ Done | (this commit) | `test_gui_charts_tab.py` +13: frame combos, rule 1 status, replaced pane to no page, smaller preset, add/rename/move/remove pages, last page, new pane placement and status, summary row, Close saves pages with live data and not with a file, page copy split once measured. Revert checks fail a test each: no move status, new pane not placed, no preset status, no pages made for a code layout, summary unit combo, summary without averaging |
| P5 | Layout version 2 in both file types; `rev80 convert-0x` | ✅ Done | (this commit) | No code change: both writers store `ChartSet.to_dict()` and the converter uses `default_layout()`. Tests: a measurement file and a session keep the pages; a version 1 layout in a file gets pages and a summary; the converted layout has the default page and a summary. Revert check (pages not stored) fails 7 tests. No stored test data file holds a layout: the tests write their files |
| P6 | Measurements on a 4824A, docs, reviews | ✅ Done, one gap | (this commit) | Simulated timing, old against new, in CONTRIBUTING E19: no new cost. **Gap:** not measured on a 4824A (no scope on the development machine; the GUI does not run on the Pi). Docs: README, CONTRIBUTING, CLAUDE.md, CHANGELOG, PROGRESS R33 updated with each step. Reviews offered to the owner, not started |

## Decisions

| Date | Decisions |
|---|---|
| 2026-12-02 | D1 to D9 (plan section 2) |
| 2026-12-02 | D10 default layout one page 3 stacked 1:2:1; D11 cards in each channel's record unit; D12 card grid reflows to the measured width. D13 no spectrum peak markers; D14 one peak threshold and one peak count, acquisition settings. D13 and D14 done on `feat/plot-setup` (`16af505`). No question open |

## Measurements

| Date | What | Method | Result |
|---|---|---|---|
| 2026-12-02 | GUI time for each frame, 8 channels, old (`16af505`) and new layouts | `GUI._display_frame_inner`, dearpygui context without viewport, simulated, i7-1260P, median of 40, two runs (CONTRIBUTING E19) | Old spectrum with cards 31.3 to 33.3 ms; new default page 32.5 to 33.8 ms; 2x2 32.6 to 32.8 ms; spectrum alone 27.1 to 28.6 ms. Not measured on a 4824A: no scope on this machine, and the GUI cannot run on the Pi |
