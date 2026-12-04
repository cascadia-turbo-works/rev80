"""Page grids: a split tree of frames, built from child windows.

A page is a host child window that fills its tab, split by a tree
(`rev80.splits`). A stacked split is a column of child windows, each with
a measured height; a side-by-side split is a table with one stretch column
for each child, at the ratios. No size here comes from an estimate of free
screen space: a row height is a share of the measured height of its
container, and the last row takes the rest (-1).

`build_grid()` serves the main window and the page editor of the Charts
tab. `SizeWatch` reports a new size once it has been still for
`RESIZE_SETTLE_S`, so a window drag splits the rows once, not on each tick.

Render thread only.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

import dearpygui.dearpygui as dpg

from rev80 import splits

#: Vertical space between two rows: ItemSpacing.y of the Rev80 theme.
ROW_GAP = 4
#: Row height before the host has been measured (no frame drawn yet).
#: The watch replaces it after the first frame.
PLACEHOLDER_ROW_H = 200
#: A host size must be still this long before the rows are split again.
RESIZE_SETTLE_S = 0.3
#: A split edge moved by more than this is a mouse drag. More than the cell
#: padding, which makes a column's measured share differ from its ratio.
DRAG_TOLERANCE_PX = 12

EMPTY_FRAME_TEXT = 'Empty frame. Click Edit layout, then select a pane above.'
#: The pane-selector item of an empty frame.
EMPTY_LABEL = '(empty)'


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


@dataclass
class Stack:
    """A `V` split on screen: rows of measured heights in `container`."""
    path: tuple
    container: int | str
    rows: list
    ratios: tuple
    #: The heights last set; the last row is -1 (the rest).
    heights: list


@dataclass
class Columns:
    """An `H` split on screen: a table with one stretch column for each cell."""
    path: tuple
    cells: list
    ratios: tuple


@dataclass
class Grid:
    """The splits of one page on screen, for `fit()` and `dragged()`."""
    stacks: list = field(default_factory=list)
    columns: list = field(default_factory=list)


def build_grid(parent, tree, host_h: float,
               build_frame: Callable[[int, int | str], None]) -> Grid:
    """The frames of split `tree` in `parent`, and `build_frame(i, container)` for each.

    `container` is a child window that fills frame `i` (depth-first order).
    A `V` split is a stack of child windows; all rows but the last can be
    resized with the mouse. An `H` split is a table of resizable stretch
    columns. `host_h` is the measured height of `parent`; a stack inside a
    column gets placeholder heights until `fit()` measures it.
    """
    grid = Grid()
    _build_node(parent, tree, (), host_h, build_frame, grid, [0])
    return grid


def _build_node(parent, node, path, host_h, build_frame, grid, counter) -> int | str:
    """Build `node` in `parent`; returns the item that holds it."""
    if node is None:
        with dpg.child_window(parent=parent, width=-1, height=-1, border=True,
                              no_scrollbar=True) as cell:
            build_frame(counter[0], cell)
        counter[0] += 1
        return cell
    if node.direction == splits.V:
        heights = split_heights(host_h, node.ratios)
        rows = []
        for i, (child, h) in enumerate(zip(node.children, heights)):
            with dpg.child_window(parent=parent, height=h, resizable_y=h != -1,
                                  border=False, no_scrollbar=True) as row:
                rows.append(row)
            _build_node(row, child, path + (i,), 0, build_frame, grid, counter)
        grid.stacks.append(Stack(path, parent, rows, node.ratios, heights))
        return parent
    cells = []
    with dpg.table(parent=parent, header_row=False, resizable=True,
                   borders_innerV=True, policy=dpg.mvTable_SizingStretchProp,
                   height=-1, pad_outerX=False) as table:
        for r in node.ratios:
            dpg.add_table_column(init_width_or_weight=float(r), width_stretch=True)
        with dpg.table_row() as row:
            for i, child in enumerate(node.children):
                if child is None:
                    cells.append(_build_node(row, None, path + (i,), 0,
                                             build_frame, grid, counter))
                    continue
                with dpg.child_window(parent=row, width=-1, height=-1, border=False,
                                      no_scrollbar=True) as cell:
                    cells.append(cell)
                # A stack in a column: measured by fit() after the first draw.
                _build_node(cell, child, path + (i,), 0, build_frame, grid, counter)
    grid.columns.append(Columns(path, cells, node.ratios))
    return table


def fit_stack(stack: Stack, container_h: float) -> None:
    """Split `container_h` by the stack's ratios again. A mouse resize is reset."""
    heights = split_heights(container_h, stack.ratios)
    for row, h in zip(stack.rows, heights):
        if dpg.does_item_exist(row):
            dpg.configure_item(row, height=h)
    stack.heights = heights


def fit(grid: Grid, watch: 'SizeWatch', key) -> None:
    """Split each stack of `grid` again once its container has a new, still size."""
    for stack in grid.stacks:
        if not dpg.does_item_exist(stack.container):
            continue
        size = watch.poll((key, stack.path), dpg.get_item_rect_size(stack.container))
        if size is not None:
            fit_stack(stack, size[1])


def dragged(grid: Grid) -> list[tuple]:
    """[(path, ratios)] of the splits that a mouse drag changed. Call on a mouse release.

    A stack row is dragged when its height is not the height last set (a
    container resize changes only the last row). A column is dragged when
    its share of the measured width is off its ratio by more than
    `DRAG_TOLERANCE_PX`; the cell padding is in that tolerance.
    """
    out = []
    for stack in grid.stacks:
        sizes = [dpg.get_item_rect_size(r)[1] for r in stack.rows
                 if dpg.does_item_exist(r)]
        if len(sizes) != len(stack.rows) or min(sizes) <= 0:
            continue
        if any(abs(m - h) > DRAG_TOLERANCE_PX
               for m, h in zip(sizes[:-1], stack.heights[:-1])):
            stack.heights = [int(m) for m in sizes[:-1]] + [-1]
            stack.ratios = tuple(float(m) for m in sizes)
            out.append((stack.path, stack.ratios))
    for cols in grid.columns:
        widths = [dpg.get_item_rect_size(c)[0] for c in cols.cells
                  if dpg.does_item_exist(c)]
        if len(widths) != len(cols.cells) or min(widths) <= 0:
            continue
        total, rsum = sum(widths), sum(cols.ratios)
        if any(abs(w - total * r / rsum) > DRAG_TOLERANCE_PX
               for w, r in zip(widths, cols.ratios)):
            cols.ratios = tuple(float(w) for w in widths)
            out.append((cols.path, cols.ratios))
    return out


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
