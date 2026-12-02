"""Card style for the editors of the configuration dialog.

A card is a bordered child window with rounded corners. Successive cards
alternate between two background colours, so the edge of each card shows
also when the cards touch. Render thread only.
"""

from __future__ import annotations

import dearpygui.dearpygui as dpg

import rev80

#: The background of even and odd cards (index 0, 2, ... and 1, 3, ...).
CARD_BG_KEYS = ('SURFACE', 'SURFACE_ALT')
CARD_ROUNDING = 6



def card_theme(index: int) -> str:
    """The theme of card `index`: the two backgrounds alternate.

    The themes have aliases, which belong to one dearpygui context, so a
    new context makes them again.
    """
    key = CARD_BG_KEYS[index % 2]
    tag = f'CARD_THEME_{key}'
    if not dpg.does_alias_exist(tag):
        with dpg.theme(tag=tag):
            with dpg.theme_component(dpg.mvChildWindow):
                dpg.add_theme_color(dpg.mvThemeCol_ChildBg,
                                    rev80.hex_to_rgba(rev80.THEME_COLORS[key]),
                                    category=dpg.mvThemeCat_Core)
                dpg.add_theme_style(dpg.mvStyleVar_ChildRounding, CARD_ROUNDING,
                                    category=dpg.mvThemeCat_Core)
    return tag
