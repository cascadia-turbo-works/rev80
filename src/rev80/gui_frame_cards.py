"""The chart cards of the Charts dialog, in the frames of the main window.

In layout edit mode (`gui_page_editor`) each frame hides its pane and
shows the card of that pane: the type, the name, remove, and the channels,
units and options. It is the dialog's card (`ChartsTab._build_row()`), with
one difference: an edit goes at once to the layout in effect, not to a
working copy that Close applies. A card edit does not build the plots
again; "Done editing" builds them once if a card changed.

Render thread only.
"""

from __future__ import annotations

import dearpygui.dearpygui as dpg

from rev80 import gui_charts_tab


class FrameCards(gui_charts_tab.ChartsTab):
    """The card of each pane on a page, in its frame, editing the live layout."""

    CARD_FILLS_PARENT = True

    def __init__(self, editor):
        super().__init__(editor.host)
        self.editor = editor
        # chart id -> the card container in its frame (ui.frame_card).
        self.containers: dict = {}

    # The layout that the card methods read and replace: the layout in
    # effect. The base class sets it to None at construction: no edit.
    @property
    def working(self):
        return self.editor._editable()

    @working.setter
    def working(self, chart_set) -> None:
        if chart_set is not None:
            self.editor.commit_card(chart_set)

    @property
    def collector(self):
        return self.editor.collector

    @staticmethod
    def _row_tag(cid: str, part: str) -> str:
        return f'FRAME_CARD_{cid}_{part.upper()}'

    @staticmethod
    def _ch_tag(cid: str, ch: int) -> str:
        return f'FRAME_CARD_{cid}_CH{ch}'

    def _status(self, text: str) -> None:
        """No status line: the page note shows the edits of the frames."""

    def forget(self) -> None:
        self.containers.clear()

    def refresh(self) -> None:
        """Build the card of each container again, from the layout in effect."""
        cs = self.working
        roles, eus = self._channel_context()
        for cid, container in list(self.containers.items()):
            spec = cs.chart(cid)
            if spec is None or not dpg.does_item_exist(container):
                continue
            dpg.delete_item(container, children_only=True)
            dpg.push_container_stack(container)
            try:
                self._build_row(spec, roles, eus, 0)
            finally:
                dpg.pop_container_stack()

    def clear(self) -> None:
        """Delete the cards (the containers stay): edit mode has ended."""
        for container in self.containers.values():
            if dpg.does_item_exist(container):
                dpg.delete_item(container, children_only=True)

    def remove_chart(self, cid: str) -> None:
        """Delete the pane: its frame becomes empty. The last pane stays."""
        cs = self.working
        if len(cs.charts) <= 1:
            return
        self.editor._commit(cs.without(cid))
