"""Icon registry — CommitMono Nerd Font (Codicons BMP PUA)."""
from __future__ import annotations

import dearpygui.dearpygui as dpg

import rev80
from rev80._paths import resource_path

log = rev80.get_logger("icons")

FONT_SIZE = 16  # 12pt @ 96 DPI
#: Width of a button with one glyph and no text: four character cells
#: (CommitMono advances 0.6 em). Two cells clip the glyph.
ICON_BUTTON_W = round(4 * 0.6 * FONT_SIZE)

# Codicons — all in BMP PUA 0xE000-0xFFFF (safe with DPG ImWchar16).
# Codepoints verified against CommitMonoNerdFont-Regular.otf via fontTools.
IC: dict[str, str] = {
    # card header setup / sensor buttons
    'settings':            '\ueaf8',  # cod-gear
    'sensors':             '\ueaad',  # cod-broadcast
    # card section leading icons
    'developer_board':     '\uea7a',  # cod-vm
    'channels':            '\ueb2d',  # cod-plug
    'acquisition':         '\uf469',  # oct-pulse
    'folder':              '\uea83',  # cod-folder
    'monitor_heart':       '\ueb05',  # cod-heart
    # acquisition action buttons
    'play_arrow':          '\ueb2c',  # cod-play
    'stop':                '\uead7',  # cod-debug_stop
    'photo_camera':        '\uead9',  # cod-device_camera_video
    'fit_screen':          '\ueb4c',  # cod-screen_full
    'delete_sweep':        '\uea81',  # cod-trash
    # browse waveform nav
    'first_page':          '\uea9b',  # cod-arrow_left
    'navigate_before':     '\uea9e',  # cod-arrow_small_left
    'navigate_next':       '\uea9f',  # cod-arrow_small_right
    'last_page':           '\uea9c',  # cod-arrow_right
    # file handling
    'save':                '\ueb4b',  # cod-save
    'folder_open':         '\ueaf7',  # cod-folder_opened
    # monitor arm / disarm
    'record':              '\ueba7',  # cod-record
    'arm':                 '\uebf8',  # cod-target
    'disarm':              '\uead7',  # cod-debug_stop (reuse)
    # config dialog
    'refresh':             '\uea77',  # cod-sync
    'add':                 '\uea60',  # cod-add
    'remove':              '\ueb3b',  # cod-remove
    'arrow_up':            '\ueaa1',  # cod-arrow_up
    'arrow_down':          '\uea9a',  # cod-arrow_down
    'delete':              '\uea81',  # cod-trash (reuse)
    'close':               '\uea76',  # cod-close
    'split_h':             '\ueb56',  # cod-split_horizontal: side by side
    'split_v':             '\ueb57',  # cod-split_vertical: stacked
    # warnings (e.g. Monitor Mode storage estimate over 10 GB/year). Plain
    # Unicode U+26A0 WARNING SIGN is NOT in this font's cmap (verified via
    # fontTools) and renders as a missing glyph -- use the Codicon instead.
    'warning':              '\uea6c',  # cod-warning
}

_font_tag: int | str | None = None


def load() -> int | str:
    """Register the font with DPG. Idempotent within one DPG context lifetime.

    Falls back to DPG's default font (icon glyphs render as boxes rather
    than crashing) if the bundled Nerd Font is missing — e.g. a wheel built
    without running scripts/fetch_font.sh first.
    """
    global _font_tag
    if _font_tag is not None:
        return _font_tag
    font_path = resource_path('assets/fonts/CommitMonoNerdFont-Regular.otf')
    if not font_path.exists():
        log.warning(
            "Icon font not found at %s — toolbar icons will render as boxes. "
            "Run scripts/fetch_font.sh and reinstall to fix.", font_path,
        )
        _font_tag = 0
        return _font_tag
    with dpg.font_registry():
        with dpg.font(str(font_path), FONT_SIZE) as tag:
            dpg.add_font_range_hint(dpg.mvFontRangeHint_Default)
            dpg.add_font_range(0xe000, 0xffff)
    _font_tag = tag
    return tag


def reset() -> None:
    """Clear cached font tag. Call after dpg.destroy_context()."""
    global _font_tag
    _font_tag = None


def font_tag() -> int | str:
    if _font_tag is None:
        raise RuntimeError('icons.load() must be called first')
    return _font_tag
