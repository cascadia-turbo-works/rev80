"""Page grids: a preset split into frames, built from child windows.

A page is a host child window that fills its tab. Each preset row is a
child window with a measured height; each row holds a table with one
stretch column for each frame, at the column ratios. No size here comes
from an estimate of free screen space: a row height is a share of the
measured host height, and the last row takes the rest (-1).

`build_grid()` serves the main window and the page editor of the Charts
tab. `SizeWatch` reports a new size once it has been still for
`RESIZE_SETTLE_S`, so a window drag splits the rows once, not on each tick.

Render thread only.
"""

from __future__ import annotations

import time
from typing import Callable

import dearpygui.dearpygui as dpg

from rev80 import charts as rev80_charts

#: Vertical space between two rows: ItemSpacing.y of the Rev80 theme.
ROW_GAP = 4
#: Row height before the host has been measured (no frame drawn yet).
#: The watch replaces it after the first frame.
PLACEHOLDER_ROW_H = 200
#: A host size must be still this long before the rows are split again.
RESIZE_SETTLE_S = 0.3

EMPTY_FRAME_TEXT = 'Empty frame. Set a pane in Configuration > Charts > Pages.'


def split_heights(host_h: float, row_ratios, gap: int = ROW_GAP) -> list[int]:
    """Heights of the rows of a host `host_h` high, at `row_ratios`.

    All rows but the last get `int(usable * ratio / total)`; the last row
    gets -1 (the rest), so rounding never pushes it out of the host. With
    `host_h` 0 (not measured yet) each row but the last gets
    `PLACEHOLDER_ROW_H`.
    """
    ratios = list(row_ratios)
    if not ratios:
        return []
    usable = max(int(host_h) - gap * (len(ratios) - 1), 0)
    total = sum(ratios)
    heights = [int(usable * r / total) if usable else PLACEHOLDER_ROW_H for r in ratios[:-1]]
    return heights + [-1]


def columns_for(width: float, card_w: int, n_cards: int) -> int:
    """Card columns for a pane `width` wide: as many whole cards as fit, 1 to `n_cards`."""
    return max(1, min(max(1, int(n_cards)), int(width) // max(1, int(card_w))))


def build_grid(parent, preset: str, host_h: float,
               build_frame: Callable[[int, int | str], None]) -> list[tuple]:
    """The rows of `preset` in `parent`, and `build_frame(i, container)` for each frame.

    `container` is a child window that fills frame `i` (row-major order).
    Returns [(row item, row ratio), ...] for `fit_rows()`. Rows but the last
    can be resized with the mouse; that lasts until the next host resize.
    """
    rows = []
    heights = split_heights(host_h, [r for r, _ in rev80_charts.PRESETS[preset]])
    frame = 0
    for (ratio, cols), h in zip(rev80_charts.PRESETS[preset], heights):
        with dpg.child_window(parent=parent, height=h, resizable_y=h != -1,
                              border=False, no_scrollbar=True) as row:
            rows.append((row, ratio))
            with dpg.table(header_row=False, resizable=True, borders_innerV=True,
                           policy=dpg.mvTable_SizingStretchProp, height=-1,
                           pad_outerX=False):
                for c in cols:
                    dpg.add_table_column(init_width_or_weight=float(c), width_stretch=True)
                with dpg.table_row():
                    for _ in cols:
                        with dpg.child_window(width=-1, height=-1, border=True,
                                              no_scrollbar=True) as cell:
                            build_frame(frame, cell)
                        frame += 1
    return rows


def fit_rows(rows: list[tuple], host_h: float) -> None:
    """Split `host_h` by the row ratios again. A mouse resize of a row is reset."""
    rows = [(r, ratio) for r, ratio in rows if dpg.does_item_exist(r)]
    for (r, _), h in zip(rows, split_heights(host_h, [ratio for _, ratio in rows])):
        dpg.configure_item(r, height=h)


class SizeWatch:
    """Reports the size of an item once it is new and has been still `settle_s`.

    `poll(key, size)` returns the size on the tick it settles, else None. A
    size of 0 in either dimension (the item is not on screen) is ignored.
    """

    def __init__(self, settle_s: float = RESIZE_SETTLE_S, clock=time.perf_counter):
        self.settle_s = settle_s
        self._clock = clock
        self._seen: dict = {}          # key -> (size, changed_at or None when reported)
        self._reported: dict = {}      # key -> the last size reported

    def poll(self, key, size) -> tuple | None:
        size = (int(size[0]), int(size[1]))
        if size[0] <= 0 or size[1] <= 0:
            return None
        now = self._clock()
        seen, changed_at = self._seen.get(key, (None, None))
        if size != seen:
            self._seen[key] = (size, now)
            return None
        if changed_at is None or now - changed_at < self.settle_s:
            return None
        self._seen[key] = (size, None)
        if self._reported.get(key) == size:
            return None
        self._reported[key] = size
        return size

    def forget(self) -> None:
        """Drop every key: the widgets were built again."""
        self._seen.clear()
        self._reported.clear()
