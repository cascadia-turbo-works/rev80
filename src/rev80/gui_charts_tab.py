"""The Charts tab of the configuration dialog: edit the chart layout.

Two sub-tabs. **Charts**: one table row for each pane (a chart or a
summary): remove, type, name, channels, units and options; below the table a
type combo and an add button. **Pages**: the page list (add, remove, move,
rename), the preset of the selected page and a copy of the page with one
pane combo in each frame, and the panes that are on no page. The rules of
an edit (which channels, at most two units on a chart, a new pane, a pane
in one frame at most, no pane lost) are pure functions in `rev80.charts`; this module holds
the widgets only.

Edits go to a working copy. The dialog's Close calls `apply()`: the copy
becomes the layout in effect (`collector.chart_set`). With a device
connected, Close also saves `charts.yaml`. With no device (a file on screen,
or nothing), Close changes the layout in effect only, and a later Save
stores it in a measurement file; "Use for live data" copies the layout to
`charts.yaml`. With no device, the channel roles, sensors and channel count
are not known, so an edit is not valid for the device.

The table never removes a channel because it is absent now: a checked
channel that is not present shows "not present" and stays checked.

Render thread only. The host is the GUI: it gives `collector`,
`_channel_colors`, `_tooltip()` and `_live_data_on_screen()`.
"""

from __future__ import annotations

import logging

import dearpygui.dearpygui as dpg

import rev80
from rev80 import charts as rev80_charts
from rev80 import config as _cfg
from rev80 import gui_cards
from rev80 import gui_pages
from rev80 import icons
from rev80.util import UI_Elements as ui

log = logging.getLogger(__name__)

_NAME_W = 140
_ORBIT_W = 110
_N_W = 90
_UNIT_AXES_W = 120
#: Channel checkboxes in one line of a pane card; more go to the next line.
#: Height of a channel chip: 1.5 x the text line height (the font size).
CHIP_H = round(1.5 * icons.FONT_SIZE)
#: The most chips in one column; more channels start a new column.
CHIP_ROWS = 4
#: Space between two chips, across and down (twice the cell padding).
CHIP_GAP = 4


def _chip_table_theme() -> str:
    """The cell padding that makes the gap between the chips.

    A selectable stretches over half of the item spacing on each side, so
    two chips with item spacing touch. The chip theme sets it to 0, and
    each chip has its own table cell.
    """
    tag = 'CHIP_TABLE_THEME'
    if not dpg.does_alias_exist(tag):
        with dpg.theme(tag=tag):
            with dpg.theme_component(dpg.mvTable):
                dpg.add_theme_style(dpg.mvStyleVar_CellPadding, CHIP_GAP / 2, CHIP_GAP / 2,
                                    category=dpg.mvThemeCat_Core)
    return tag
#: Opacity of the channel colour that fills a selected channel chip: the
#: light label text stays readable on every channel colour. Hover is lighter.
_CHIP_ALPHA = 120
_CHIP_HOVER_ALPHA = 70
#: Column weights of a pane card: channels, units, options.
_CARD_COLUMN_WEIGHTS = (3.0, 1.2, 1.6)
_PAGE_LIST_W = 200
_PRESET_W = 180
#: Space under the page copy for the "Not on a page" line and the status.
_PAGES_FOOTER_H = 70
EMPTY_LABEL = gui_pages.EMPTY_LABEL


def _c(key: str, alpha: int = 255) -> tuple:
    return rev80.hex_to_rgba(rev80.THEME_COLORS[key], alpha)


class ChartsTab:
    """The widgets of the Charts tab and its working copy of the layout."""

    #: False: a card is as high as its content (a list of cards). True: it
    #: fills its parent (one card in a frame).
    CARD_FILLS_PARENT = False

    def __init__(self, host):
        self.host = host
        self.working: rev80_charts.ChartSet | None = None
        self.edited = False
        # The collector that the working copy came from. A new data source
        # while the dialog is open (a connect) drops the copy: the layout of
        # one source must never reach another, or charts.yaml.
        self._source = None
        self._check_themes: dict[int, int] = {}
        # The page that the Pages sub-tab shows.
        self.page_id: str | None = None
        # The splits of the page copy, and a watch that splits them again
        # when the dialog has measured (or resized) the copy.
        self._preview: gui_pages.Grid | None = None
        self._watch = gui_pages.SizeWatch()

    @property
    def collector(self):
        return self.host.collector

    # ------------------------------------------------------------------
    # Build, populate, apply
    # ------------------------------------------------------------------

    def build(self) -> None:
        """The static widgets. Call inside the tab of the dialog."""
        with dpg.group(horizontal=True):
            dpg.add_button(label="Use for live data", tag=ui.CHARTS_TAB_USE_LIVE,
                           callback=lambda: self.use_for_live_data(), show=False)
            dpg.add_text("", tag=ui.CHARTS_TAB_STATUS, color=_c('ON_SURFACE'), wrap=0)
        self.host._tooltip(ui.CHARTS_TAB_USE_LIVE,
                           "No device is connected: Close changes the layout on "
                           "screen only. This button also saves the layout for "
                           "live data (charts.yaml).")
        with dpg.tab_bar(tag=ui.CHARTS_TAB_SUBTABS):
            with dpg.tab(label="Charts", tag=ui.CHARTS_SUBTAB_CHARTS):
                self._build_charts_subtab()
            with dpg.tab(label="Pages", tag=ui.CHARTS_SUBTAB_PAGES):
                self._build_pages_subtab()

    def _build_charts_subtab(self) -> None:
        dpg.add_text("Panes: charts and summaries. Place them on pages in the Pages tab.")
        dpg.add_separator()
        dpg.add_group(tag=ui.CHARTS_TAB_TABLE_GROUP)
        dpg.add_spacer(height=6)
        dpg.add_text("Add charts")
        with dpg.group(horizontal=True):
            for chart_type in rev80_charts.CHART_TYPES:
                dpg.add_button(
                    label=f"{icons.IC['add']} {rev80_charts.CHART_TYPE_LABELS[chart_type]}",
                    tag=ui.charts_add(chart_type),
                    callback=lambda s, a, u: self.add_chart(u), user_data=chart_type)

    def _build_pages_subtab(self) -> None:
        with dpg.group(horizontal=True):
            with dpg.group():
                dpg.add_text("Pages, in tab order")
                with dpg.child_window(width=_PAGE_LIST_W, height=-_PAGES_FOOTER_H - 60,
                                      border=True):
                    dpg.add_group(tag=ui.PAGES_LIST)
                with dpg.group(horizontal=True):
                    for tag, glyph, tip, cb in (
                            (ui.PAGES_ADD, 'add', "Add", self.add_page),
                            (ui.PAGES_REMOVE, 'remove', "Remove", self.remove_page),
                            (ui.PAGES_UP, 'arrow_up', "Move up", lambda: self.move_page(-1)),
                            (ui.PAGES_DOWN, 'arrow_down', "Move down",
                             lambda: self.move_page(1))):
                        dpg.add_button(label=icons.IC[glyph], tag=tag, width=icons.ICON_BUTTON_W,
                                       callback=lambda s, a, u: u(), user_data=cb)
                        self.host._tooltip(tag, tip)
            with dpg.group():
                with dpg.table(header_row=False, policy=dpg.mvTable_SizingFixedFit):
                    dpg.add_table_column()
                    dpg.add_table_column()
                    with dpg.table_row():
                        dpg.add_text("Name")
                        dpg.add_input_text(tag=ui.PAGES_NAME, width=_PRESET_W,
                                           callback=lambda s, a: self.rename_page(a))
                    with dpg.table_row():
                        dpg.add_text("Layout preset")
                        dpg.add_combo(list(rev80_charts.PRESETS), tag=ui.PAGES_PRESET,
                                      width=_PRESET_W,
                                      callback=lambda s, a: self.set_preset(a))
                self.host._tooltip(ui.PAGES_PRESET,
                                   "How the page is split. A preset with fewer frames "
                                   "keeps the panes of the other frames: they go to "
                                   "\"Not on a page\".")
                # The copy fills the rest of the tab, less the footer: its
                # rows split its measured height (gui_pages).
                dpg.add_child_window(tag=ui.PAGES_PREVIEW, height=-_PAGES_FOOTER_H,
                                     border=False, no_scrollbar=True)
        dpg.add_text("", tag=ui.PAGES_UNPLACED, color=_c('MUTED'), wrap=0)

    def populate(self) -> None:
        """A new working copy from the layout in effect. Call when the dialog opens.

        A layout with no pages (made in code) gets the pages it shows: one
        for each pane. That is not an edit.
        """
        layout = self.collector.chart_layout()
        if not layout.pages:
            layout = rev80_charts.ChartSet(layout.charts, layout.effective_pages())
        self.working = layout
        self.page_id = layout.pages[0].page_id if layout.pages else None
        self.edited = False
        self._source = self.collector
        self._status("")
        self.refresh()

    def refresh(self) -> None:
        """Build the table again from the working copy and the channels now."""
        if self.working is None or not dpg.does_item_exist(ui.CHARTS_TAB_TABLE_GROUP):
            return
        if self._source is not self.collector:
            self.populate()
            return
        if dpg.does_item_exist(ui.CHARTS_TAB_USE_LIVE):
            dpg.configure_item(ui.CHARTS_TAB_USE_LIVE,
                               show=not self.host._live_data_on_screen())
        self._refresh_pages()
        dpg.delete_item(ui.CHARTS_TAB_TABLE_GROUP, children_only=True)
        roles, eus = self._channel_context()
        dpg.push_container_stack(ui.CHARTS_TAB_TABLE_GROUP)
        try:
            for i, spec in enumerate(self.working.charts):
                self._build_row(spec, roles, eus, i)
        finally:
            dpg.pop_container_stack()
        if not self.working.charts:
            dpg.add_text("No chart. Select a type and click +.",
                         parent=ui.CHARTS_TAB_TABLE_GROUP, color=_c('YELLOW'))

    def apply(self) -> bool:
        """Make the working copy the layout in effect. True if it changed.

        With live data on screen, also save `charts.yaml`. With a file on
        screen, only the layout in effect changes. An unedited copy changes
        nothing, so the dialog's Close writes no file for it.
        """
        if self.working is None or not self.edited:
            return False
        if self._source is not self.collector:
            log.warning("Chart edits dropped: the data source changed while "
                        "the dialog was open")
            self.working, self.edited = None, False
            return False
        self.collector.chart_set = self.working
        if self.host._live_data_on_screen():
            self._save(self.working)
        self.edited = False
        return True

    def use_for_live_data(self) -> None:
        """Save the working copy to `charts.yaml` for live data."""
        if self.working is not None:
            self._save(self.working)

    def _save(self, chart_set) -> None:
        path = _cfg.charts_config_path()
        try:
            rev80_charts.save_chart_set(path, chart_set)
        except OSError as exc:
            log.warning("Chart layout not saved to %s: %s", path, exc)
            self._status(f"Not saved: {exc}")
            return
        log.info("Chart layout saved to %s", path)
        self._status(f"Saved to {path}")

    def _status(self, text: str) -> None:
        if dpg.does_item_exist(ui.CHARTS_TAB_STATUS):
            dpg.set_value(ui.CHARTS_TAB_STATUS, text)

    # ------------------------------------------------------------------
    # Edits
    # ------------------------------------------------------------------

    def _edit(self, spec) -> None:
        self.working = self.working.replace_chart(spec)
        self.edited = True

    def _spec(self, cid: str):
        return self.working.chart(cid)

    def add_chart(self, chart_type: str) -> None:
        """A new pane, in the first empty frame of the selected page, else on no page."""
        roles, eus = self._channel_context()
        spec = rev80_charts.new_chart(self.working, chart_type, roles, eus,
                                      self.collector.record_views())
        self.working = self.working.with_new_chart(spec, self.page_id)
        self.edited = True
        self.refresh()
        self._status(self._where(spec.chart_id, f'{spec.name} added'))

    def remove_chart(self, cid: str) -> None:
        if len(self.working.charts) <= 1:
            return
        self.working = self.working.without(cid)
        self.edited = True
        self.refresh()

    # -- pages -------------------------------------------------------------

    def _page(self):
        return self.working.page(self.page_id) if self.page_id else None

    def _page_label(self, pid: str) -> str:
        page = self.working.page(pid)
        n = self.working.pages.index(page) + 1
        return f'{n}. {page.name}'

    def _where(self, cid: str, what: str) -> str:
        """'<what>: page "Main", frame 2' or '<what>: not on a page'."""
        loc = self.working.location(cid)
        if loc is None:
            return f'{what}: not on a page'
        return f'{what}: page "{self.working.page(loc[0]).name}", frame {loc[1] + 1}'

    def select_page(self, pid: str) -> None:
        self.page_id = pid
        self._refresh_pages()

    def add_page(self) -> None:
        self.working = self.working.with_new_page(rev80_charts.next_page_name(self.working))
        self.page_id = self.working.pages[-1].page_id
        self.edited = True
        self.refresh()

    def remove_page(self) -> None:
        """Remove the selected page; its panes go to no page. The last page stays."""
        page = self._page()
        if page is None or len(self.working.pages) <= 1:
            return
        names = [self.working.chart(c).name for c in page.frames if c is not None]
        i = self.working.pages.index(page)
        self.working = self.working.without_page(page.page_id)
        self.page_id = self.working.pages[max(0, i - 1)].page_id
        self.edited = True
        self.refresh()
        if names:
            self._status(f'Not on a page now: {", ".join(names)}')

    def move_page(self, step: int) -> None:
        if self._page() is None:
            return
        self.working = self.working.moved_page(self.page_id, step)
        self.edited = True
        self._refresh_pages()

    def rename_page(self, name: str) -> None:
        # Only the list label changes: a rebuild of the field takes its focus.
        page = self._page()
        if page is None:
            return
        self.working = self.working.renamed_page(page.page_id, name.strip() or page.name)
        self.edited = True
        tag = ui.pages_item(page.page_id)
        if dpg.does_item_exist(tag):
            dpg.configure_item(tag, label=self._page_label(page.page_id))

    def set_preset(self, preset: str) -> None:
        page = self._page()
        if page is None or preset == page.preset or preset not in rev80_charts.PRESETS:
            return
        before = {c.chart_id for c in self.working.unplaced()}
        self.working = self.working.with_preset(page.page_id, preset)
        self.edited = True
        self._refresh_pages()
        moved = [c.name for c in self.working.unplaced() if c.chart_id not in before]
        self._status(f'Not on a page now: {", ".join(moved)}' if moved else '')

    def set_frame(self, frame: int, cid: str | None) -> None:
        """`cid` (None: empty) in `frame` of the selected page. A placed pane moves."""
        page = self._page()
        if page is None:
            return
        old = self.working.location(cid) if cid is not None else None
        out = page.frames[frame]
        self.working = self.working.place(page.page_id, frame, cid)
        self.edited = True
        self._refresh_pages()
        notes = []
        if old is not None and old != (page.page_id, frame):
            src = self.working.page(old[0]).name
            notes.append(f'{self.working.chart(cid).name} moved from page "{src}", '
                         f'frame {old[1] + 1}; that frame is empty now')
        if out is not None and out != cid:
            notes.append(f'{self.working.chart(out).name} is not on a page now')
        self._status('. '.join(notes))

    def set_name(self, cid: str, name: str) -> None:
        # No refresh: a rebuild of the table takes the focus from the field.
        self._edit(self._spec(cid).evolve(name=name.strip() or self._spec(cid).name))

    def set_channel(self, cid: str, ch: int, on: bool) -> None:
        self._edit(rev80_charts.with_channel(self._spec(cid), ch, on))
        self.refresh()

    def set_orbit(self, cid: str, axis: int, ch: int) -> None:
        self._edit(rev80_charts.with_orbit(self._spec(cid), axis, ch))
        self.refresh()

    def swap_orbit(self, cid: str) -> None:
        self._edit(rev80_charts.swapped_orbit(self._spec(cid)))
        self.refresh()

    def set_unit_axes(self, cid: str, label: str) -> None:
        """'Subplots' or 'Second y axis' (a combo label, or the value itself)."""
        by_label = {v: k for k, v in rev80_charts.UNIT_AXES_LABELS.items()}
        # No refresh: the choice changes no other widget of the card.
        self._edit(self._spec(cid).evolve(unit_axes=by_label.get(label, label)))

    def set_show_rpm(self, cid: str, on: bool) -> None:
        spec = self._spec(cid)
        tach = spec.tach_channel
        if on and tach is None:
            tachs = self._tach_channels()
            tach = tachs[0] if tachs else None
        self._edit(spec.evolve(show_rpm=bool(on), tach_channel=tach))
        self.refresh()

    def set_tach(self, cid: str, ch: int) -> None:
        self._edit(self._spec(cid).evolve(tach_channel=int(ch)))

    def set_averaging(self, cid: str, on: bool) -> None:
        self._edit(self._spec(cid).evolve(averaging=bool(on)))
        self.refresh()

    def set_n_averages(self, cid: str, n: int) -> None:
        n = max(1, min(int(n), self._cache_depth()))
        self._edit(self._spec(cid).evolve(n_averages=n))
        tag = self._row_tag(cid, 'window')
        if dpg.does_item_exist(tag):
            dpg.set_value(tag, self._window_text(n))

    # ------------------------------------------------------------------
    # Pages sub-tab widgets
    # ------------------------------------------------------------------

    def _pane_labels(self) -> dict[str, str]:
        return rev80_charts.pane_labels(self.working)

    def _refresh_pages(self) -> None:
        """Build the page list, the preset, the page copy and the unplaced list again."""
        if self.working is None or not dpg.does_item_exist(ui.PAGES_LIST):
            return
        if self.working.page(self.page_id or '') is None:
            self.page_id = self.working.pages[0].page_id if self.working.pages else None
        dpg.delete_item(ui.PAGES_LIST, children_only=True)
        for p in self.working.pages:
            dpg.add_selectable(label=self._page_label(p.page_id), tag=ui.pages_item(p.page_id),
                               parent=ui.PAGES_LIST, default_value=p.page_id == self.page_id,
                               callback=lambda s, a, u: self.select_page(u),
                               user_data=p.page_id)
        page = self._page()
        n_pages = len(self.working.pages)
        i = self.working.pages.index(page) if page is not None else -1
        dpg.configure_item(ui.PAGES_REMOVE, enabled=n_pages > 1)
        dpg.configure_item(ui.PAGES_UP, enabled=i > 0)
        dpg.configure_item(ui.PAGES_DOWN, enabled=0 <= i < n_pages - 1)
        dpg.set_value(ui.PAGES_NAME, page.name if page else '')
        dpg.set_value(ui.PAGES_PRESET, page.preset if page else '')
        self._build_preview(page)
        unplaced = [c.name for c in self.working.unplaced()]
        dpg.set_value(ui.PAGES_UNPLACED,
                      'Not on a page: ' + (', '.join(unplaced) if unplaced else 'none'))

    def _build_preview(self, page) -> None:
        """A copy of the page at its preset ratios, with a pane combo in each frame."""
        dpg.delete_item(ui.PAGES_PREVIEW, children_only=True)
        if page is None:
            return
        labels = self._pane_labels()
        by_label = {v: k for k, v in labels.items()}
        items = [EMPTY_LABEL] + list(labels.values())

        def build_frame(i: int, cell) -> None:
            cid = page.frames[i]
            dpg.add_text(f'Frame {i + 1}', parent=cell, color=_c('MUTED'))
            dpg.add_combo(items, parent=cell, width=-1, tag=ui.pages_frame(i),
                          default_value=labels.get(cid, EMPTY_LABEL),
                          callback=lambda s, a, u: self.set_frame(u, by_label.get(a)),
                          user_data=i)

        host_h = dpg.get_item_rect_size(ui.PAGES_PREVIEW)[1]
        dpg.push_container_stack(ui.PAGES_PREVIEW)
        try:
            self._preview = gui_pages.build_grid(ui.PAGES_PREVIEW, page.split,
                                                 host_h, build_frame)
        finally:
            dpg.pop_container_stack()
        self._watch.forget()

    def watch_sizes(self) -> None:
        """Call on each render tick. Splits the page copy again when its size
        is new and still. Reads one rectangle size for each stacked split; the
        copy measures 0 while the dialog or the Pages sub-tab is closed."""
        if self._preview is None or not dpg.does_item_exist(ui.PAGES_PREVIEW):
            return
        gui_pages.fit(self._preview, self._watch, 'preview')

    # ------------------------------------------------------------------
    # Rows
    # ------------------------------------------------------------------

    def _build_row(self, spec, roles, eus, index: int = 0) -> None:
        """One card for each pane: the type, the name and remove in the header;
        below, panes for the channels, the units and the options."""
        cid = spec.chart_id
        views = self.collector.record_views()
        size = {'height': -1} if self.CARD_FILLS_PARENT else {'auto_resize_y': True}
        with dpg.child_window(border=True, width=-1, tag=self._row_tag(cid, 'row'),
                              **size) as card:
            dpg.bind_item_theme(card, gui_cards.card_theme(index))
            with dpg.group(horizontal=True):
                dpg.add_text(rev80_charts.CHART_TYPE_LABELS[spec.chart_type],
                             color=_c('ON_SURFACE'))
                dpg.add_input_text(default_value=spec.name, width=_NAME_W,
                                   tag=self._row_tag(cid, 'name'), hint="Name",
                                   callback=lambda s, a: self.set_name(cid, a))
                # The last pane stays: an empty layout is not a valid charts.yaml.
                dpg.add_button(label=icons.IC['delete'], tag=self._row_tag(cid, 'remove'),
                               enabled=len(self.working.charts) > 1,
                               callback=lambda: self.remove_chart(cid))
            self.host._tooltip(self._row_tag(cid, 'remove'), "Remove")
            dpg.add_separator()
            with dpg.table(header_row=True, policy=dpg.mvTable_SizingStretchProp,
                           borders_innerV=True, pad_outerX=False):
                for label, weight in zip(('Channels', 'Units', 'Options'),
                                         _CARD_COLUMN_WEIGHTS):
                    dpg.add_table_column(label=label, init_width_or_weight=weight)
                with dpg.table_row():
                    with dpg.group():
                        if spec.chart_type == 'orbit':
                            self._build_orbit_selectors(spec, roles)
                        else:
                            self._build_channel_checks(spec, roles, eus, views)
                    with dpg.group():
                        self._build_units(spec, roles, eus, views)
                    with dpg.group():
                        self._build_options(spec)

    def _build_units(self, spec, roles, eus, views) -> None:
        """The units of the checked channels: each channel sets its own."""
        cid = spec.chart_id
        if not rev80_charts.has_unit(spec.chart_type):
            t = dpg.add_text("Record unit", tag=self._row_tag(cid, 'unit'), color=_c('MUTED'))
            self.host._tooltip(t, "Each card shows its channel in the channel's record "
                                  "unit and mode (Channels tab), so channels with "
                                  "different units can share a summary.")
            return
        groups, _ = rev80_charts.unit_groups(spec, roles, eus, views)
        labels = list(dict.fromkeys(rev80_charts.unit_label(v) for v, _ in groups))
        with dpg.group(tag=self._row_tag(cid, 'unit')):
            for label in labels or ['-']:
                dpg.add_text(label, color=_c('ON_SURFACE') if labels else _c('MUTED'))
        self.host._tooltip(
            self._row_tag(cid, 'unit'),
            "Each channel shows in its record unit and mode (Channels tab). "
            + ("An envelope shows the sensor quantity, in the channel's mode. "
               if spec.chart_type == 'envelope' else '')
            + ("A chart holds at most two units." if spec.chart_type in
               rev80_charts.SHARED_AXIS_CHART_TYPES else ''))

    def _build_channel_checks(self, spec, roles, eus, views) -> None:
        """One toggle chip for each channel, in columns of at most
        `CHIP_ROWS`, filled top to bottom: 8 channels are 2 columns of 4.
        The columns have equal widths, so the chips line up whatever their
        names; `CHIP_GAP` separates them."""
        shown = rev80_charts.vibration_channels_of(roles)
        absent = [ch for ch in spec.channels if ch not in roles]
        chans = sorted(set(shown) | set(absent))
        if not chans:
            dpg.add_text("No vibration channel", color=_c('YELLOW'))
            return
        n_cols = -(-len(chans) // CHIP_ROWS)
        n_rows = min(len(chans), CHIP_ROWS)
        with dpg.table(header_row=False, policy=dpg.mvTable_SizingStretchSame,
                       pad_outerX=False) as table:
            dpg.bind_item_theme(table, _chip_table_theme())
            for _ in range(n_cols):
                dpg.add_table_column()
            for r in range(n_rows):
                with dpg.table_row():
                    for c in range(n_cols):
                        i = c * CHIP_ROWS + r
                        if i < len(chans):
                            self._build_channel_check(spec, chans[i], roles, eus, views)
                        else:
                            dpg.add_spacer()

    def _build_channel_check(self, spec, ch, roles, eus, views) -> None:
        """A selectable: click to toggle; selected, it fills in the channel colour."""
        cid = spec.chart_id
        tag = self._ch_tag(cid, ch)
        name = self.collector.config.name_for(ch)
        theme = self._check_theme(ch)
        if ch not in roles:
            dpg.add_selectable(label=f'{name} (not present)', tag=tag, default_value=True,
                               height=CHIP_H,
                               callback=lambda s, a, u: self.set_channel(cid, u, a),
                               user_data=ch)
            self.host._tooltip(tag, "Not in the data now. The chart keeps it.")
        else:
            ok, why = rev80_charts.channel_selectable(spec, ch, roles, eus, views)
            checked = ch in spec.channels
            # A selected channel stays enabled, so it can be deselected.
            dpg.add_selectable(label=name, tag=tag, default_value=checked,
                               enabled=ok or checked, height=CHIP_H,
                               callback=lambda s, a, u: self.set_channel(cid, u, a),
                               user_data=ch)
            if not ok:
                self.host._tooltip(tag, why)
        if theme is not None:
            dpg.bind_item_theme(tag, theme)

    def _build_orbit_selectors(self, spec, roles) -> None:
        cid = spec.chart_id
        chans = rev80_charts.vibration_channels_of(roles)
        chans += [ch for ch in dict.fromkeys(spec.channels) if ch not in roles]
        by_ch = self._labels(chans, absent=[ch for ch in chans if ch not in roles])
        names = {n: ch for ch, n in by_ch.items()}
        for axis, label in ((0, 'X'), (1, 'Y')):
            current = spec.channels[axis] if len(spec.channels) > axis else None
            with dpg.group(horizontal=True):
                dpg.add_text(label)
                dpg.add_combo(list(names), width=_ORBIT_W,
                              default_value=by_ch.get(current, ''),
                              tag=self._row_tag(cid, f'orbit{axis}'),
                              callback=lambda s, a, u: self.set_orbit(cid, u, names[a]),
                              user_data=axis)
        dpg.add_button(label="Swap", tag=self._row_tag(cid, 'swap'),
                       callback=lambda: self.swap_orbit(cid))

    def _build_unit_axes(self, spec) -> None:
        """How the chart shows a second unit: subplots or a second y axis."""
        cid = spec.chart_id
        dpg.add_combo(list(rev80_charts.UNIT_AXES_LABELS.values()), width=_UNIT_AXES_W,
                      default_value=rev80_charts.UNIT_AXES_LABELS[spec.unit_axes],
                      tag=self._row_tag(cid, 'axes'),
                      callback=lambda s, a: self.set_unit_axes(cid, a))
        self.host._tooltip(self._row_tag(cid, 'axes'),
                           "Two units: two subplots of equal height with one "
                           "x axis, or a second y axis on the right.")

    def _build_options(self, spec) -> None:
        cid = spec.chart_id
        if (spec.chart_type in rev80_charts.SHARED_AXIS_CHART_TYPES
                and spec.chart_type not in rev80_charts.SECOND_AXIS_ONLY_CHART_TYPES):
            self._build_unit_axes(spec)
        if spec.chart_type == 'waterfall':
            dpg.add_text("Region: drag the bar below the trend", color=_c('MUTED'))
        elif spec.chart_type == 'trend':
            tachs = self._tach_channels()
            dpg.add_checkbox(label="Shaft speed", default_value=spec.show_rpm,
                             tag=self._row_tag(cid, 'rpm'), enabled=bool(tachs) or spec.show_rpm,
                             callback=lambda s, a: self.set_show_rpm(cid, a))
            if spec.show_rpm:
                by_ch = self._labels(tachs)
                names = {n: ch for ch, n in by_ch.items()}
                current = by_ch.get(spec.tach_channel, '')
                dpg.add_combo(list(names), default_value=current, width=_ORBIT_W,
                              tag=self._row_tag(cid, 'tach'),
                              callback=lambda s, a: self.set_tach(cid, names[a]))
            if not tachs:
                self.host._tooltip(self._row_tag(cid, 'rpm'),
                                   "No tachometer channel. Set one up on the Tachometer tab.")
        elif spec.chart_type in ('spectrum', 'summary'):
            dpg.add_checkbox(label="Average", default_value=spec.averaging,
                             tag=self._row_tag(cid, 'avg'),
                             callback=lambda s, a: self.set_averaging(cid, a))
            self.host._tooltip(
                self._row_tag(cid, 'avg'),
                "Average the spectrum over N successive valid frames, in the power "
                "domain. A single frame has a scatter in each bin equal to its "
                "mean; N frames cut it by sqrt(N): 4 halves it, 16 quarters it. "
                "Averaging does not lower the noise floor, only its scatter.\n\n"
                "The machine must be steady over the window. A speed drift smears "
                "the lines. Overload and degraded frames are skipped, so the card "
                "shows the count used. N is limited to the frame cache.")
            if spec.averaging:
                n = min(spec.n_averages, self._cache_depth())
                dpg.add_input_int(label="frames", default_value=n, min_value=1,
                                  max_value=self._cache_depth(), min_clamped=True,
                                  max_clamped=True, width=_N_W, tag=self._row_tag(cid, 'n'),
                                  callback=lambda s, a: self.set_n_averages(cid, a))
                dpg.add_text(self._window_text(n), tag=self._row_tag(cid, 'window'),
                             color=_c('MUTED'))
        elif spec.chart_type not in rev80_charts.SHARED_AXIS_CHART_TYPES:
            dpg.add_text("-", color=_c('MUTED'))

    # ------------------------------------------------------------------
    # Context
    # ------------------------------------------------------------------

    def _channel_context(self) -> tuple[dict, dict]:
        """({ch: role}, {ch: sensor EU or None}) of the enabled channels."""
        cfg = self.collector.config
        roles = {ch: cfg.role_for(ch) for ch in cfg.enabled_channels}
        eus = {}
        for ch in roles:
            sensor = self.collector.scope_sensors.get(ch)
            eus[ch] = sensor.engineering_units if sensor is not None else None
        return roles, eus

    def _labels(self, chans, absent=()) -> dict[int, str]:
        """{ch: combo label}, unique: a repeated name gets its channel number."""
        name_for = self.collector.config.name_for
        names = [name_for(ch) for ch in chans]
        out = {}
        for ch, name in zip(chans, names):
            label = f'{name} (ch{ch})' if names.count(name) > 1 else name
            out[ch] = f'{label} (not present)' if ch in absent else label
        return out

    def _tach_channels(self) -> list[int]:
        return list(self.collector.config.tach_channels)

    def _cache_depth(self) -> int:
        return max(1, int(self.collector.config.cache_frames))

    def _window_text(self, n: int) -> str:
        return f"{n * self.collector.config.acquisition_period:.1f} s"


    # The tags of the card widgets. A subclass that shows the cards in
    # another place (gui_frame_cards) gives its own, so the two never collide.
    @staticmethod
    def _row_tag(cid: str, part: str) -> str:
        return ui.charts_row(cid, part)

    @staticmethod
    def _ch_tag(cid: str, ch: int) -> str:
        return ui.charts_row_ch(cid, ch)

    def _check_theme(self, ch: int):
        """The theme of a channel chip: the channel colour fills it when selected."""
        colors = self.host._channel_colors
        if not colors:
            return None
        if ch not in self._check_themes:
            r, g, b = colors[ch % len(colors)][:3]
            with dpg.theme() as t:
                with dpg.theme_component(dpg.mvSelectable):
                    for col, alpha in ((dpg.mvThemeCol_Header, _CHIP_ALPHA),
                                       (dpg.mvThemeCol_HeaderActive, _CHIP_ALPHA),
                                       (dpg.mvThemeCol_HeaderHovered, _CHIP_HOVER_ALPHA)):
                        dpg.add_theme_color(col, (r, g, b, alpha))
                    # The label in the vertical middle of the taller chip.
                    dpg.add_theme_style(dpg.mvStyleVar_SelectableTextAlign, 0.0, 0.5,
                                        category=dpg.mvThemeCat_Core)
                    # No spacing for the chip to stretch over: the table
                    # cell padding is the gap (_chip_table_theme).
                    dpg.add_theme_style(dpg.mvStyleVar_ItemSpacing, 0, 0,
                                        category=dpg.mvThemeCat_Core)
            self._check_themes[ch] = t
        return self._check_themes[ch]
