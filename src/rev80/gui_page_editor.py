"""The page editor of the main window: edit the layout where it shows.

The controls show only in edit mode: the "Edit layout" tab at the end of
the tab bar, or Ctrl+L, starts it, and the tab then reads "Done editing" in
the warning colour. In edit mode each page tab has a settings row (name,
layout preset, remove, a note), each frame has a header (pane selector,
split side by side, split stacked, close) and shows the chart card of its
pane in place of the pane (`gui_frame_cards`), a "+" tab adds a page
"View <n>". The edges of the frames can be dragged in both modes. A
split, a close or a mouse drag of a split edge
makes the page's layout `charts.CUSTOM_PRESET`, unless the result is a
preset.

Every edit makes a new `ChartSet`, makes it the layout in effect and, with a
device connected, saves it to `charts.yaml`. With a file on screen only the
layout in effect changes: a file's layout must never reach `charts.yaml`.
No pane is lost: a pane taken out of a frame goes to no page, and every
frame selector lists it. During a recording the editor is locked, as the
Charts setup button is: a recording ends edit mode and hides its tab.

Render thread only. `view` is the `ChartsView`; its host is the GUI.
"""

from __future__ import annotations

import logging

import dearpygui.dearpygui as dpg

import rev80
from rev80 import charts as rev80_charts
from rev80 import config as _cfg
from rev80 import gui_frame_cards
from rev80 import gui_pages
from rev80 import icons
from rev80 import splits
from rev80.util import UI_Elements as ui

log = logging.getLogger(__name__)

_NAME_W = 160
_PRESET_W = 170
#: Space for each icon button after the pane selector: the button and the
#: item spacing.
_HEADER_BUTTON_W = icons.ICON_BUTTON_W + 8
#: The selector item that makes a new pane of a type: 'New: Spectrum'.
NEW_PANE_PREFIX = 'New: '
EDIT_LABEL = 'Edit layout'
DONE_LABEL = 'Done editing'


def _c(key: str, alpha: int = 255) -> tuple:
    return rev80.hex_to_rgba(rev80.THEME_COLORS[key], alpha)


def new_pane_items() -> dict[str, str]:
    """{selector label: chart type} of the 'New: <type>' items."""
    return {f'{NEW_PANE_PREFIX}{rev80_charts.CHART_TYPE_LABELS[t]}': t
            for t in rev80_charts.CHART_TYPES}


class PageEditor:
    """The edit controls of the page tabs, and the edits they make."""

    def __init__(self, view):
        self.view = view
        self.locked = False
        # Edit mode: the edit controls and the chart cards show.
        self.editing = False
        # The settings rows and frame headers, shown in edit mode only.
        self._panels: list = []
        # The chart card of each pane, in its frame, in edit mode.
        self.cards = gui_frame_cards.FrameCards(self)
        # A card edit changed the layout and the plots were not built again.
        self._stale = False
        # page id -> a note on the last edit, shown in the settings row. It
        # stays over the rebuild that the edit makes, until the next edit.
        self._notes: dict[str, str] = {}
        # The controls that a recording locks, of the widgets on screen.
        self._controls: list = []

    @property
    def collector(self):
        return self.view.collector

    @property
    def host(self):
        return self.view.host

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def forget(self) -> None:
        """The widgets are built again: drop the old controls."""
        self._controls.clear()
        self._panels.clear()
        self.cards.forget()

    def _control(self, tag):
        self._controls.append(tag)
        if self.locked:
            dpg.configure_item(tag, enabled=False)
        return tag

    def build_add_tab(self) -> None:
        """The "+" tab and the "Edit layout" tab at the end of the tab bar."""
        dpg.add_tab_button(label='+', tag=ui.NEW_PAGE_BUTTON, parent=ui.MAIN_CHART_TAB_BAR,
                           trailing=True, no_reorder=True,
                           show=self.editing and not self.locked,
                           callback=lambda: self.add_page())
        self.host._tooltip(ui.NEW_PAGE_BUTTON, "New page")
        dpg.add_tab_button(label=EDIT_LABEL, tag=ui.EDIT_LAYOUT_BUTTON,
                           parent=ui.MAIN_CHART_TAB_BAR, trailing=True, no_reorder=True,
                           show=not self.locked, callback=lambda: self.toggle_editing())
        self.host._tooltip(ui.EDIT_LAYOUT_BUTTON, "Ctrl+L")
        self._show_editing()
        if self.editing:
            self.cards.refresh()

    def _editing_theme(self):
        """The warning colour of the "Done editing" tab."""
        if not dpg.does_item_exist(ui.EDIT_LAYOUT_THEME):
            with dpg.theme(tag=ui.EDIT_LAYOUT_THEME):
                with dpg.theme_component(dpg.mvTabButton):
                    for col, key in ((dpg.mvThemeCol_Tab, 'YELLOW'),
                                     (dpg.mvThemeCol_TabHovered, 'YELLOW_LIGHT'),
                                     (dpg.mvThemeCol_TabActive, 'YELLOW_LIGHT'),
                                     (dpg.mvThemeCol_Text, 'BACKGROUND')):
                        dpg.add_theme_color(col, _c(key))
        return ui.EDIT_LAYOUT_THEME

    def toggle_editing(self) -> None:
        """Start or end edit mode. Refused during a recording."""
        if self._refused():
            return
        self.set_editing(not self.editing)

    def set_editing(self, on: bool) -> None:
        """Start or end edit mode: the edit controls and the chart cards show
        in place of the panes.

        No rebuild, so the zoom of the plots stays, except at the end of an
        edit mode in which a card changed a pane: its plots are built again.
        """
        was = self.editing
        self.editing = bool(on) and not self.locked
        if self.editing:
            self._show_editing()
            if not was:
                self.cards.refresh()
            return
        self.cards.clear()
        if self._stale:
            self._stale = False
            self.view._built_key = None
            self.view.rebuild()
            return
        self._show_editing()
        if was:
            # The panes were not drawn while hidden.
            self.host._redraw()

    def _show_editing(self) -> None:
        on = self.editing
        for tag in self._panels:
            if dpg.does_item_exist(tag):
                dpg.configure_item(tag, show=on)
        for cid in self.view.placed_ids():
            for tag, show in ((ui.pane(cid), not on), (ui.frame_card(cid), on)):
                if dpg.does_item_exist(tag):
                    dpg.configure_item(tag, show=show)
        if dpg.does_item_exist(ui.NEW_PAGE_BUTTON):
            dpg.configure_item(ui.NEW_PAGE_BUTTON, show=on and not self.locked)
        if dpg.does_item_exist(ui.EDIT_LAYOUT_BUTTON):
            dpg.configure_item(ui.EDIT_LAYOUT_BUTTON, label=DONE_LABEL if on else EDIT_LABEL)
            dpg.bind_item_theme(ui.EDIT_LAYOUT_BUTTON, self._editing_theme() if on else 0)

    def _name_handlers(self):
        if not dpg.does_item_exist(ui.PAGE_NAME_HANDLERS):
            with dpg.item_handler_registry(tag=ui.PAGE_NAME_HANDLERS):
                dpg.add_item_deactivated_after_edit_handler(
                    callback=lambda s, a: self.rename_page(dpg.get_item_user_data(a),
                                                           dpg.get_value(a)))
        return ui.PAGE_NAME_HANDLERS

    def build_settings(self, page, n_pages: int) -> None:
        """The settings row of `page`. Call inside its tab."""
        pid = page.page_id
        presets = list(rev80_charts.PRESETS)
        if page.preset == rev80_charts.CUSTOM_PRESET:
            presets.append(rev80_charts.CUSTOM_PRESET)
        with dpg.group(horizontal=True, show=self.editing) as row:
            self._panels.append(row)
            dpg.add_text("Name")
            name = dpg.add_input_text(tag=ui.page_field(pid, 'name'), default_value=page.name,
                                      width=_NAME_W, user_data=pid)
            dpg.bind_item_handler_registry(name, self._name_handlers())
            self._control(name)
            dpg.add_text("Layout")
            self._control(dpg.add_combo(
                presets, tag=ui.page_field(pid, 'preset'), default_value=page.preset,
                width=_PRESET_W, callback=lambda s, a, u: self.set_preset(u, a),
                user_data=pid))
            remove = self._control(dpg.add_button(
                label=icons.IC['delete'], tag=ui.page_field(pid, 'remove'),
                width=icons.ICON_BUTTON_W, callback=lambda s, a, u: self.remove_page(u),
                user_data=pid))
            if n_pages <= 1:
                dpg.configure_item(remove, enabled=False)
            self.host._tooltip(remove, "Remove page")
            dpg.add_text(self._notes.get(pid, ''), tag=ui.page_field(pid, 'note'),
                         color=_c('MUTED'))

    def build_frame_header(self, page, frame: int, labels: dict[str, str]) -> None:
        """The pane selector and the split buttons of `frame`. Call inside its cell."""
        pid = page.page_id
        cid = page.frames[frame]
        items = [gui_pages.EMPTY_LABEL] + list(labels.values()) + list(new_pane_items())
        with dpg.group(horizontal=True, show=self.editing) as header:
            self._panels.append(header)
            self._control(dpg.add_combo(
                items, tag=ui.frame_control(pid, frame, 'select'),
                default_value=labels.get(cid, gui_pages.EMPTY_LABEL),
                width=-3 * _HEADER_BUTTON_W,
                callback=lambda s, a, u: self.set_frame(u[0], u[1], a),
                user_data=(pid, frame)))
            for what, glyph, tip, cb in (
                    ('split_h', 'split_h', "Split horizontal",
                     lambda u: self.split(u[0], u[1], splits.H)),
                    ('split_v', 'split_v', "Split vertical",
                     lambda u: self.split(u[0], u[1], splits.V)),
                    ('close', 'close', "Close",
                     lambda u: self.close(u[0], u[1]))):
                # The action goes in user_data: dearpygui counts the
                # parameters of a callback and fills a fourth with None.
                tag = self._control(dpg.add_button(
                    label=icons.IC[glyph], tag=ui.frame_control(pid, frame, what),
                    width=icons.ICON_BUTTON_W, user_data=(cb, (pid, frame)),
                    callback=lambda s, a, u: u[0](u[1])))
                self.host._tooltip(tag, tip)
            if len(page.frames) <= 1:
                dpg.configure_item(ui.frame_control(pid, frame, 'close'), enabled=False)

    def set_locked(self, locked: bool) -> None:
        """Lock (or unlock) every edit control: a recording is in progress."""
        self.locked = bool(locked)
        if self.locked:
            self.set_editing(False)
        if dpg.does_item_exist(ui.EDIT_LAYOUT_BUTTON):
            dpg.configure_item(ui.EDIT_LAYOUT_BUTTON, show=not self.locked)
        self._show_editing()
        for tag in self._controls:
            if dpg.does_item_exist(tag):
                dpg.configure_item(tag, enabled=not self.locked)
        if not self.locked:
            # The remove and close buttons have their own rule.
            pages = self.view._pages
            for page in pages:
                tag = ui.page_field(page.page_id, 'remove')
                if dpg.does_item_exist(tag):
                    dpg.configure_item(tag, enabled=len(pages) > 1)
                for i in range(len(page.frames)):
                    tag = ui.frame_control(page.page_id, i, 'close')
                    if dpg.does_item_exist(tag):
                        dpg.configure_item(tag, enabled=len(page.frames) > 1)

    # ------------------------------------------------------------------
    # Edits
    # ------------------------------------------------------------------

    def _editable(self) -> rev80_charts.ChartSet:
        """The layout in effect, with the pages it shows (one for each pane
        when it has none), so that an edit has pages to change."""
        layout = self.collector.chart_layout()
        if layout.pages:
            return layout
        return rev80_charts.ChartSet(layout.charts, layout.effective_pages())

    def _commit(self, cs, pid: str | None = None, note: str = '',
                select: str | None = None, rebuild: bool = True) -> None:
        """Make `cs` the layout in effect, save it for live data, show it."""
        self.collector.chart_set = cs
        self._notes = {pid: note} if pid is not None and note else {}
        if rebuild:
            self._stale = False
        if self.host._live_data_on_screen():
            self._save(cs, pid)
        if rebuild:
            self.view.rebuild(select=select)
        else:
            self.view.adopt_layout()

    def commit_card(self, cs) -> None:
        """A chart-card edit: the layout in effect, saved for live data, no rebuild.

        The plots are built again when edit mode ends.
        """
        if self._refused():
            return
        self._commit(cs, rebuild=False)
        self._stale = True

    def _save(self, cs, pid: str | None) -> None:
        path = _cfg.charts_config_path()
        try:
            rev80_charts.save_chart_set(path, cs)
        except OSError as exc:
            log.warning("Chart layout not saved to %s: %s", path, exc)
            if pid is not None:
                self._notes[pid] = f'Not saved: {exc}'

    def _refused(self) -> bool:
        if self.locked:
            log.info("Page edit refused: a recording is in progress")
        return self.locked

    def add_page(self) -> None:
        """A new page 'View <n>' at the end, one frame, no pane; it is selected."""
        if self._refused():
            return
        cs = self._editable()
        cs = cs.with_new_page(rev80_charts.next_page_name(cs))
        self._commit(cs, select=cs.pages[-1].page_id)

    def remove_page(self, pid: str) -> None:
        """Remove page `pid`; its panes go to no page. The last page stays."""
        cs = self._editable()
        page = cs.page(pid)
        if self._refused() or page is None or len(cs.pages) <= 1:
            return
        i = cs.pages.index(page)
        names = [cs.chart(c).name for c in page.frames if c is not None]
        cs = cs.without_page(pid)
        keep = cs.pages[max(0, i - 1)].page_id
        note = f'Not on a page now: {", ".join(names)}' if names else ''
        self._commit(cs, keep, note, select=keep)

    def rename_page(self, pid: str, name: str) -> None:
        """A new tab label; no rebuild, so the zoom of the plots stays."""
        cs = self._editable()
        page = cs.page(pid)
        if self._refused() or page is None:
            return
        name = str(name).strip() or page.name
        if name == page.name:
            return
        self._commit(cs.renamed_page(pid, name), rebuild=False)
        if dpg.does_item_exist(ui.page_tab(pid)):
            dpg.configure_item(ui.page_tab(pid), label=name)

    def set_preset(self, pid: str, preset: str) -> None:
        cs = self._editable()
        page = cs.page(pid)
        if (self._refused() or page is None or preset == page.preset
                or preset not in rev80_charts.PRESETS):
            return
        before = {c.chart_id for c in cs.unplaced()}
        cs = cs.with_preset(pid, preset)
        moved = [c.name for c in cs.unplaced() if c.chart_id not in before]
        self._commit(cs, pid, f'Not on a page now: {", ".join(moved)}' if moved else '')

    def set_frame(self, pid: str, frame: int, label: str) -> None:
        """The pane of selector item `label` in `frame`: a pane, a new pane, or none.

        A pane on another frame moves here; the pane that was here goes to no page.
        """
        cs = self._editable()
        page = cs.page(pid)
        if self._refused() or page is None or not 0 <= frame < len(page.frames):
            return
        by_label = {v: k for k, v in rev80_charts.pane_labels(cs).items()}
        new_type = new_pane_items().get(label)
        if new_type is not None:
            roles, eus = self.view._channel_context()
            spec = rev80_charts.new_chart(cs, new_type, roles, eus,
                                          self.collector.record_views())
            cs, cid = cs.with_chart(spec), spec.chart_id
        elif label == gui_pages.EMPTY_LABEL:
            cid = None
        elif label in by_label:
            cid = by_label[label]
        else:
            return
        old = cs.location(cid) if cid is not None else None
        out = page.frames[frame]
        cs = cs.place(pid, frame, cid)
        notes = []
        if old is not None and old != (pid, frame):
            notes.append(f'{cs.chart(cid).name} moved from page "{cs.page(old[0]).name}"')
        if out is not None and out != cid:
            notes.append(f'{cs.chart(out).name} is not on a page now')
        self._commit(cs, pid, '. '.join(notes))

    def split(self, pid: str, frame: int, direction: str) -> None:
        cs = self._editable()
        if self._refused() or cs.page(pid) is None:
            return
        self._commit(cs.split_frame(pid, frame, direction))

    def close(self, pid: str, frame: int) -> None:
        cs = self._editable()
        page = cs.page(pid)
        if self._refused() or page is None or len(page.frames) <= 1:
            return
        out = page.frames[frame]
        note = f'{cs.chart(out).name} is not on a page now' if out is not None else ''
        self._commit(cs.close_frame(pid, frame), pid, note)

    # ------------------------------------------------------------------
    # Mouse drags of a split edge
    # ------------------------------------------------------------------

    def check_drags(self, pid: str | None) -> None:
        """On a left mouse release, store the ratios of the splits that were dragged.

        No rebuild: the frames already have the sizes. Reads the rectangle
        sizes of the splits of page `pid` only on a release.
        """
        grid = self.view._grids.get(pid) if pid is not None else None
        if grid is None or not dpg.is_mouse_button_released(dpg.mvMouseButton_Left):
            return
        changes = gui_pages.dragged(grid)
        if not changes or self.locked:
            return
        cs = self._editable()
        if cs.page(pid) is None:
            return
        for path, ratios in changes:
            cs = cs.with_split_ratios(pid, path, ratios)
        self._commit(cs, rebuild=False)
        tag = ui.page_field(pid, 'preset')
        page = cs.page(pid)
        if dpg.does_item_exist(tag):
            items = list(rev80_charts.PRESETS)
            if page.preset == rev80_charts.CUSTOM_PRESET:
                items.append(rev80_charts.CUSTOM_PRESET)
            dpg.configure_item(tag, items=items)
            dpg.set_value(tag, page.preset)
