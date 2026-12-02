# Chart pages and summary panes — more than one pane on one tab

Branch: `feat/chart-pages`, from `feat/plot-setup` @ `ede9fbd`. It merges
back into `feat/plot-setup` before step R4 of the plot-setup plan (the
`v1.0.0` tag), so release 1.0.0 carries it.
Progress tracker: `.claude/plans/2026-12-02-chart-pages-progress.md`.
Requirement: R33 in `doc/PROGRESS.md`. Related: R70 (charts, the base of
this work), R74 (menu bar and docking control panel, later), R61 (split
`gui.py`).
Layout demo (untracked, local): `scripts/dpg_layout_demo.py`.

## Revisions

| Rev | Date | Change |
|---|---|---|
| 1 | 2026-12-02 | First plan. Owner decisions: child-window splits; rules 1 to 5; summary cards become a pane type; the layout format can change until 1.0.0 |
| 2 | 2026-12-02 | Q1 to Q3 decided (D10 to D12): default layout is one page, 3 stacked 1:2:1; each card in its channel's record unit and mode; the card grid reflows to the measured pane width. Q4 added: peak threshold and peak count |
| 3 | 2026-12-02 | D13: spectrum peak markers removed. Peak count moves to the summary pane; Q4 narrowed to the threshold, which the record path also uses |
| 4 | 2026-12-02 | D14 closes Q4: threshold and count are both global acquisition settings, on the Acquisition tab. The summary pane has neither. D13 and D14 are done on `feat/plot-setup`, before this work starts |

## 1. Request

1. A main-window tab becomes a **page**. A page has a **preset** (a fixed
   split into frames, with ratios) and one **pane** in each frame.
2. A pane is a chart (time waveform, trend, spectrum, envelope, XY) or a
   **summary** (the result cards of selected channels). The summary is no
   longer part of a spectrum chart.
3. In the Charts tab of the configuration dialog, the user sets exactly
   which pane goes in which frame of which page.
4. The splits are child windows, not ImPlot subplots: a frame can hold a
   pane that is not a plot.

Out of scope: docking, a menu bar and a new control panel (R74); the
tachometer cards and the frame-information card as panes (they stay in the
right column until R74).

## 2. Decisions

| # | Decision | Date |
|---|---|---|
| D1 | Splits are child windows: one child window for each row, a resizable table for the columns of a row. Not subplots, not a table of plots, not drag and drop | 2026-12-02 |
| D2 | No size comes from an estimate of free screen space. A pane fills its parent (`-1`), or the code splits the **measured** size of the parent | 2026-12-02 |
| D3 | Rule 1: a pane is in at most one frame. Selecting a placed pane for another frame moves it; the old frame becomes empty; a status line says so | 2026-12-02 |
| D4 | Rule 2: no silent loss. A preset with fewer frames, or a removed page, does not delete panes. They go to "Not on a page" | 2026-12-02 |
| D5 | Rule 3: a new pane goes into the first empty frame of the selected page, else to "Not on a page" | 2026-12-02 |
| D6 | Rule 4: a layout with no pages gets one page for each pane (preset `1`). See section 6 for the summary that a spectrum chart had | 2026-12-02 |
| D7 | Rule 5: the preset sets the ratios. A mouse drag of a frame edge lasts until the next resize of the page; it is not stored | 2026-12-02 |
| D8 | The summary is a pane type of its own. It consumes the same transform as a spectrum (`result_view()`, peaks), and shows one card for each selected channel, in a table grid | 2026-12-02 |
| D10 | Default layout: **one page**, preset `3 stacked 1:2:1`: time waveform on top, spectrum in the middle, summary at the bottom. All vibration channels on each. Replaces Q15 of the plot-setup plan | 2026-12-02 |
| D11 | A summary pane has **no unit and no mode**. Each card shows its channel in that channel's record unit and mode (Channels tab), as `charts.record_view()` gives it. There is no shared axis, so one pane can mix units. Its settings: channels and averaging (on, N). Peaks: D14 | 2026-12-02 |
| D12 | The card grid has **no column setting**. The pane reads its measured width and sets `columns = max(1, width // CARD_W)`: narrow gives one column, wider gives two, a wide short pane gives all cards in one row. It rebuilds the grid only when the column count changes | 2026-12-02 |
| D13 | **No peak markers on a spectrum chart.** A marker series has no legend entry, so a trace hidden from the legend left its peaks on the plot. The crosshair identifies a line. Done on `feat/plot-setup`. When P2 takes the cards off the spectrum, a spectrum view asks for no peaks (`peaks=False`) | 2026-12-02 |
| D14 | **One peak threshold and one peak count**, both `AcquisitionSettings` (`peak_threshold_db`, `peak_count`), on the Acquisition tab, saved in `acquisition.yaml`. The summary pane, the monitor writer (stores `peak_count` peaks of each capture) and headless use them. Done on `feat/plot-setup` | 2026-12-02 |
| D9 | The measurement file (6) and session file (7) versions stay. The layout format inside them (`chart_layout_json`) can change: version 6 is not released, and only test data files become invalid. `rev80 convert-0x` writes the new layout | 2026-12-02 |

## 3. Open questions

| # | Question | Proposal |
|---|---|---|
| — | None open | |

## 4. Model (`rev80.charts`, no dearpygui)

### 4.1 Presets

A fixed table. Each preset is a tuple of rows; a row is `(row_ratio,
(column_ratio, ...))`. Frames are numbered in row-major order.

| Preset | Rows | Frames |
|---|---|---|
| `1` | `(1, (1,))` | 1 |
| `2 side by side` | `(1, (1, 1))` | 2 |
| `main + side 3:1` | `(1, (3, 1))` | 2 |
| `2 stacked` | `(1, (1,)), (1, (1,))` | 2 |
| `3 stacked 1:2:1` | `(1, (1,)), (2, (1,)), (1, (1,))` | 3 |
| `3 side by side` | `(1, (1, 1, 1))` | 3 |
| `2 over 1` | `(1, (1, 1)), (1, (1,))` | 3 |
| `2x2` | `(1, (1, 1)), (1, (1, 1))` | 4 |

`preset_frames(name) -> int`; `PRESETS`; `DEFAULT_PRESET = '1'`.

### 4.2 Pages

```python
@dataclass(frozen=True)
class PageSpec:
    page_id: str            # stable: widget tags come from it, never from the name
    name: str               # the tab label
    preset: str
    frames: tuple           # one entry for each frame: a chart_id or None
```

`ChartSet` gets `pages: tuple = ()`. Invariants, checked in
`ChartSet.__post_init__` or by the edit functions:

- `len(frames) == preset_frames(preset)`.
- Every `chart_id` in a frame exists in `charts`.
- A `chart_id` is in at most one frame of all pages (rule 1).

Pure edit functions, each returning a new `ChartSet`:

| Function | Rule |
|---|---|
| `place(cs, page_id, frame, chart_id \| None)` | Rule 1: removes `chart_id` from its old frame |
| `with_preset(cs, page_id, preset)` | Keeps frames by index; the panes of removed frames go to "Not on a page" (rule 2) |
| `new_page(cs, name)`, `without_page(cs, page_id)`, `renamed_page`, `moved_page(cs, page_id, step)` | `without_page`: its panes go to "Not on a page" (rule 2) |
| `with_new_chart(cs, spec, page_id)` | Rule 3 |
| `without(cs, chart_id)` (exists) | Also clears its frame |
| `unplaced(cs) -> tuple[ChartSpec]` | The "Not on a page" list, in chart order |

The last page cannot be removed (the same rule as the last chart).

### 4.3 The summary pane type

`CHART_TYPES` gets `'summary'`, label "Summary". It is in
**not** in `MODE_CHART_TYPES`: it has no unit and no mode (D11). Its
fields: `channels`, `averaging`, `n_averages`. Its peaks tables use the
acquisition settings `peak_threshold_db` and `peak_count` (D14). `unit` and `amplitude_mode` stay empty. Each card uses
`charts.record_view(sensor_eu, target_unit, mode)` of its channel. A
channel whose record unit is not reachable shows the reason on its card,
never mV under a unit label. A tachometer channel is refused, as on every
chart.

### 4.4 Serialisation

`ChartSet.to_dict()` gives `{'version': 2, 'charts': [...], 'pages':
[...]}`. `from_dict()`:

- version 2: reads the pages. A frame with an unknown `chart_id`, or a
  `chart_id` that is already placed, becomes empty, with a warning. A page
  with an unknown preset is skipped, with a warning; its panes go to "Not
  on a page".
- version 1 or no `pages` key: `migrated_layout()` (section 6).

One reader for `charts.yaml`, the measurement file and the session file, as
now.

## 5. Main window (`rev80.gui_charts`, new `rev80.gui_pages`)

### 5.1 The page grid

New module `gui_pages.py` (new GUI code does not go in `gui.py`, R61):

- `split_heights(host_h, row_ratios, gap) -> list[int]`: a pure function.
  All rows but the last get `int(usable * ratio / total)`; the last row
  gets `-1` (the rest), so rounding never pushes it off the window. With
  `host_h == 0` (not measured yet) each row but the last gets a placeholder.
  This is the demo's `_row_heights()`.
- `build_grid(parent, preset, build_frame)`: one child window for each row
  (`resizable_y` except the last row), a table with stretch columns at the
  column ratios, and `build_frame(frame_index, cell)` for each cell. The
  dialog's page editor (section 7) uses the same builder.
- `PageGridWatch`: each render tick, it reads the measured size of each
  page host. When a size changes and is still for `RESIZE_SETTLE_S`
  (0.3 s), it sets the row heights again. Heights only: the panes stay.

### 5.2 Tabs and drawing

- One tab for each page, not for each chart. Tags from `page_id`.
- An empty frame shows a muted text: "Empty frame. Set a pane in
  Configuration > Charts > Pages."
- A pane that is not on a page is not built, not drawn and not computed.
- `on_screen()` works for each pane: the plot of a chart, the container of
  a summary. A tab change draws every pane of the new page at once (the
  `force` argument becomes a page id).
- `_build_key()` includes the pages, so a page edit rebuilds and an
  unchanged layout keeps the axes (the fix of `1d04649`).

### 5.3 Summary pane

- The card code of `_build_cards()` and `_update_cards()` moves from the
  spectrum chart to the summary pane, unchanged in content: overall in the
  band, crest factor, kurtosis, 1x level, averaging text, peaks found, and
  the peaks table. Each card has its channel's record unit and mode in its
  header (D11).
- **Reflow (D12).** The cards are in a `dpg.table`. The pane reads its
  measured width each render tick (the `PageGridWatch` of 5.1 does it) and
  sets `columns = max(1, width // CARD_W)`. `CARD_W` is the width of one
  card's content, a design constant of the card, not of the screen. The
  grid is rebuilt only when the column count changes; the cards keep their
  tags, so the values stay. Too many cards for the height: the pane
  scrolls.
- The right-column group `ui.CHART_CARDS` is removed. The right column keeps
  the frame information and the tachometer cards.
- A summary pane updates only when it is on screen, as a chart does. Today
  the cards of every spectrum update on each frame. The monitor does not
  use the cards: it gets the record results (`MonitorController.on_results()`).
- **View cache.** For one render tick, `result_view()` results are kept by
  `(ch, unit, mode, n_averages)`. A spectrum and a summary with the same
  settings compute one transform. The cache is cleared at the start of each
  `render()`, so it never crosses frames. A summary card with averaging off
  uses the record unit with no average: that is the record result of the
  frame (`results_for()`), so it needs no new transform.

### 5.4 What does not change

The measurement chain, `result_view()`, the record results, trending,
storage of frames, and every invariant of CLAUDE.md. This work changes
only where the views show.

## 6. Layouts with no pages (rule 4)

`migrated_layout(cs)` for a version 1 layout or a layout with no `pages`:

1. For each spectrum chart, add a summary pane with the same channels and
   averaging, named "<spectrum name> summary". This keeps the cards that
   the spectrum had. The cards now show the record unit of each channel
   (D11), not the spectrum's unit.
2. For each spectrum, one page, preset `main + side 3:1`: the spectrum and
   its summary.
3. For each other chart, one page, preset `1`.

The page order is the chart order. `charts.yaml` on a development machine
and the test data files of version 6 and 7 load with the same screen as
today. A new save writes version 2.

## 7. Configuration dialog (`rev80.gui_charts_tab`)

The Charts tab gets two sub-tabs:

**Charts.** The current table, with the summary type in the type combo. A
summary row has channels and averaging, and no unit column (D11). A new pane
follows rule 3: the status line says where it went.

**Pages.**

```
 Pages                     Page: "Bearing overview"   Preset [3 stacked 1:2:1 v]
 ┌────────────────────┐   ┌──────────────────────────────────────────┐
 │> Bearing overview  │   │ [ Waveform A              v ]            │  1
 │  Spectra           │   ├──────────────────────────────────────────┤
 │  Orbit             │   │ [ Spectrum A,B (in/s)     v ]            │  2
 │                    │   ├──────────────────────────────────────────┤
 │ [+] [-] [^] [v]    │   │ [ Summary A,B             v ]            │  1
 └────────────────────┘   └──────────────────────────────────────────┘
 Name [Bearing overview    ]
 Not on a page: Envelope B, XY A/B
```

- Left: the page list (selectables), add, remove, move up, move down. The
  name input below edits the selected page.
- Right: the preset combo and a small copy of the page, built by
  `gui_pages.build_grid()` at the same ratios. Each frame holds a combo:
  "(empty)" and every pane by name and type. The copy fills its parent and
  splits its measured height (D2).
- Below: the "Not on a page" list.
- Every edit goes to the working copy, as now. Close applies it. The rules
  for `charts.yaml` and for a layout from a file do not change: a file's
  layout reaches `charts.yaml` only by "Use for live data".

## 8. Files and the converter

- Both file types store `ChartSet.to_dict()` version 2 in
  `chart_layout_json` (D9). File versions stay 6 and 7.
- `rev80 convert-0x` writes a version 2 layout: the default layout of
  D10 from the stored channels, sensor, record unit and mode
  (`charts.record_view()`).
- Regenerate the test data files of version 6 and 7 that tests read, or
  let the tests write them.

## 9. Steps

| Step | Content | Verification |
|---|---|---|
| P1 | Model: presets, `PageSpec`, `ChartSet.pages`, edit functions, summary type, serialisation version 2, `migrated_layout()`, default layout (D10) | `test_charts.py`: rule 1 move; rule 2 for a smaller preset and a removed page; rule 3 with a free frame and with none; last page not removable; round trip through YAML; version 1 and no-pages migration; a bad frame entry, a duplicate placement and an unknown preset each give a warning and a valid set. Revert check for each rule |
| P2 | Summary pane renderer; each card in its record unit; reflow; view cache; `ui.CHART_CARDS` removed; spectrum without cards and without peak markers (D13) | `test_gui_charts.py`: two channels with different record units on one pane, each card in its own unit; `columns_for(width)` pure tests (narrow 1, two card widths 2, wide all in one row); a width change that keeps the column count does not rebuild; summary cards equal to the old spectrum cards for the same unit and settings, on an off-bin tone with a non-zero phase (`test_measurement_validity.py` rules); one transform for a spectrum and a summary with equal settings (count the calls); a summary off screen is not computed; `GenerateBearingVibration` for crest and kurtosis. Equality, not tolerance, for the moved card values |
| P3 | Pages in the main window: `gui_pages.py`, one tab for each page, empty-frame text, resize watch | `split_heights()` pure tests (last row `-1`, placeholder, gap); tabs from pages; tab change draws the new page; panes not on a page not built; unchanged layout keeps the axes; a dearpygui context with no viewport |
| P4 | Pages sub-tab in the Charts tab | `test_gui_charts_tab.py`: combos per frame; rule 1 status text; preset change sends panes to "Not on a page"; add, remove, rename, reorder; Close with a device saves `charts.yaml`; a file's layout does not reach `charts.yaml`. Revert checks as in D3 of the plot-setup plan |
| P5 | Files and converter | `test_file_layout.py`: version 2 in both file types; version 1 migrates; `test_convert_0x.py`: the converted layout has pages and a summary |
| P6 | Measure, document, review | GUI time for each frame on a 4824A, 8 channels, AWG on A: one-chart page, `2x2` page, summary of 8 channels; before and after (CONTRIBUTING E19). README (Charts tab, pages, summary pane, presets), CONTRIBUTING 4.x and section 5, CLAUDE.md "Charts", CHANGELOG, PROGRESS R33. Offer `python-reviewer` and `vibration-engineer` reviews |

Each step leaves the suite green at its last commit.

## 10. Risks

- **Draw cost.** A `2x2` page draws four panes on each frame. E19 measured
  23.3 ms for 6 charts with 16 cards on a 4824A. P6 measures it; frames
  come every 0.5 to 2 s.
- **Resize watch.** It runs on every render tick. It reads rectangle sizes
  only; P6 includes it in the measured time.
- **Lost cards.** A user who removes the summary pane has no overall on
  screen. The monitor and the stored data do not change. Rule 2 keeps a
  removed-from-page summary in "Not on a page".
- **Docking later (R74).** Pages are inside the main window. Docking moves
  windows, not frames, so this work does not block R74.
