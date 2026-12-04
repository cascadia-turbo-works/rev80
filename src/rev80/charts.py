"""The chart layout: which channels show on which chart, and how.

The channel sets the unit and amplitude mode of its series: its record unit
and mode (Channels tab), on every chart. An envelope chart shows the sensor
quantity (no integration) in the channel's mode. A chart holds at most
`MAX_CHART_UNITS` units; it shows two as subplots with a shared x axis or
on a second y axis (`ChartSpec.unit_axes`). This module holds plain data
and pure checks: no dearpygui import, so the converter for 0.x files and
headless can use it.

The layout is stored in `charts.yaml` (live data) and in each data file
(`/metadata` attribute `chart_layout_json`). Both hold `ChartSet.to_dict()`.

A layout has panes (`ChartSpec`: a chart or a summary) and pages
(`PageSpec`: one main-window tab, split into frames by a split tree
(`rev80.splits`), one pane or none in each frame). A page whose tree is a
preset's has that preset's name; any other tree is `CUSTOM_PRESET`. A pane is in at most one frame; a pane in no frame is
"not on a page" and is not shown.
"""

from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping

import yaml

from rev80 import splits
from rev80.util import integration_steps

log = logging.getLogger(__name__)

CHART_TYPES = ('waveform', 'trend', 'spectrum', 'envelope', 'orbit', 'waterfall', 'summary')
CHART_TYPE_LABELS = {
    'waveform': 'Time waveform',
    'trend':    'Trend',
    'spectrum': 'Spectrum',
    'envelope': 'Envelope',
    'orbit':    'Orbit',
    'waterfall': 'Waterfall',
    'summary':  'Summary',
}
#: Pane types with no axis. A summary card shows its channel in that
#: channel's record unit and mode: no axis is shared, so units can mix.
UNITLESS_CHART_TYPES = frozenset({'summary'})
#: Chart types that show the amplitude mode. A waveform and an orbit show
#: the signal itself.
MODE_CHART_TYPES = frozenset({'spectrum', 'trend', 'envelope', 'waterfall'})
#: Chart types whose channels share an axis, and so the unit limit. An
#: orbit has one channel on each axis. A waterfall has a trend of its
#: channels on top (one y axis for each unit), and one waterfall plot for
#: each channel.
SHARED_AXIS_CHART_TYPES = frozenset({'waveform', 'trend', 'spectrum', 'envelope',
                                     'waterfall'})
#: Chart types that show two units on a second y axis only: no subplots option.
SECOND_AXIS_ONLY_CHART_TYPES = frozenset({'waterfall'})
#: The most integration or differentiation steps from the sensor EU.
MAX_INTEGRATION_STEPS = 2
#: The most units (unit and mode) on one chart: one for each y axis or subplot.
MAX_CHART_UNITS = 2
#: How a chart shows its second unit: 'subplots' (equal heights, one shared
#: x axis) or 'second axis' (a second y axis on the one plot).
UNIT_AXES = ('subplots', 'second axis')
UNIT_AXES_LABELS = {'subplots': 'Subplots', 'second axis': 'Second y axis'}
DEFAULT_UNIT_AXES = 'second axis'
LAYOUT_VERSION = 2
DEFAULT_N_AVERAGES = 8

#: Page presets: name -> rows; a row is (row ratio, (column ratio, ...)).
#: Frames are numbered in row-major order.
PRESETS: dict[str, tuple] = {
    'single plot':     ((1, (1,)),),
    '2 side by side':  ((1, (1, 1)),),
    'main + side 3:1': ((1, (3, 1)),),
    '2 stacked':       ((1, (1,)), (1, (1,))),
    '3 stacked 1:2:1': ((1, (1,)), (2, (1,)), (1, (1,))),
    '2 over 1':        ((1, (1, 1)), (1, (1,))),
    '2x2':             ((1, (1, 1)), (1, (1, 1))),
}
DEFAULT_PRESET = 'single plot'
#: Chart type names of earlier versions, and their names now.
RENAMED_CHART_TYPES = {'xy': 'orbit'}
#: Preset names of earlier builds of layout version 2, and their names now.
#: A removed preset gets the nearest one; a pane with no frame there is not
#: on a page.
RENAMED_PRESETS = {'1': 'single plot', '3 side by side': '2 side by side'}


#: The preset name of a page whose split tree is no preset's.
CUSTOM_PRESET = 'custom'
#: `PageSpec.split` default: take the tree of the preset.
FROM_PRESET = 'from preset'
#: preset name -> its split tree.
PRESET_TREES = {name: splits.from_rows(rows) for name, rows in PRESETS.items()}


def preset_frames(preset: str) -> int:
    """The number of frames of `preset`. KeyError for an unknown preset."""
    return sum(len(cols) for _, cols in PRESETS[preset])


def preset_of(tree) -> str:
    """The name of the preset whose tree matches `tree`, else `CUSTOM_PRESET`."""
    return next((name for name, t in PRESET_TREES.items() if splits.matches(tree, t)),
                CUSTOM_PRESET)


@dataclass(frozen=True)
class ChartSpec:
    """One chart. `chart_id` is stable: widget tags come from it, never from the name."""
    chart_id: str
    chart_type: str
    name: str
    channels: tuple = ()          # display order; orbit: (x, y)
    unit_axes: str = DEFAULT_UNIT_AXES   # two units: 'subplots' or 'second axis'
    show_rpm: bool = False        # trend: shaft speed on its own y axis
    tach_channel: int | None = None
    averaging: bool = False       # spectrum
    n_averages: int = DEFAULT_N_AVERAGES   # spectrum; clamped to the cache at use

    def __post_init__(self):
        object.__setattr__(self, 'channels', tuple(int(c) for c in self.channels))
        object.__setattr__(self, 'n_averages', max(1, int(self.n_averages)))
        if self.unit_axes not in UNIT_AXES:
            raise ValueError(f'unknown unit_axes {self.unit_axes!r}')

    def evolve(self, **changes) -> 'ChartSpec':
        """A copy with `changes`."""
        return dataclasses.replace(self, **changes)

    def to_dict(self) -> dict:
        d = dataclasses.asdict(self)
        d['channels'] = list(self.channels)
        return d

    @classmethod
    def from_dict(cls, d: Mapping) -> 'ChartSpec':
        """Raises ValueError or TypeError for an entry that is not a chart.

        The keys `unit` and `amplitude_mode` of earlier builds are ignored:
        the channel sets both now. An unknown `unit_axes` gives the default.
        """
        if not isinstance(d, Mapping):
            raise TypeError('not a mapping')
        chart_type = RENAMED_CHART_TYPES.get(d.get('chart_type'), d.get('chart_type'))
        if chart_type not in CHART_TYPES:
            raise ValueError(f'unknown chart type {chart_type!r}')
        chart_id = d.get('chart_id')
        if not isinstance(chart_id, str) or not chart_id:
            raise ValueError('no chart_id')
        channels = d.get('channels', [])
        if not isinstance(channels, (list, tuple)):
            raise TypeError('channels is not a list')
        tach = d.get('tach_channel')
        unit_axes = d.get('unit_axes', DEFAULT_UNIT_AXES)
        if unit_axes not in UNIT_AXES:
            log.warning('Chart %r: unknown unit_axes %r; %r is used',
                        chart_id, unit_axes, DEFAULT_UNIT_AXES)
            unit_axes = DEFAULT_UNIT_AXES
        return cls(
            chart_id=chart_id,
            chart_type=chart_type,
            name=str(d.get('name') or CHART_TYPE_LABELS[chart_type]),
            channels=tuple(int(c) for c in channels),
            unit_axes=unit_axes,
            show_rpm=bool(d.get('show_rpm', False)),
            tach_channel=None if tach is None else int(tach),
            averaging=bool(d.get('averaging', False)),
            n_averages=int(d.get('n_averages', DEFAULT_N_AVERAGES)),
        )


@dataclass(frozen=True)
class PageSpec:
    """One main-window tab: a split tree of frames, one pane id or None in each.

    `page_id` is stable: widget tags come from it, never from the name.
    With `split` left at `FROM_PRESET`, the tree is the preset's. With a
    tree (`None` is one frame), `preset` becomes the name of the preset
    that it matches, else `CUSTOM_PRESET`.
    `frames` is cut or padded to the frame count of the tree.
    """
    page_id: str
    name: str
    preset: str = DEFAULT_PRESET
    frames: tuple = ()
    split: object = FROM_PRESET

    def __post_init__(self):
        if isinstance(self.split, str) and self.split == FROM_PRESET:
            if self.preset not in PRESETS:
                raise ValueError(f'unknown preset {self.preset!r}')
            tree = PRESET_TREES[self.preset]
        elif self.split is None or isinstance(self.split, splits.Split):
            tree = splits.normalized(self.split)
        else:
            raise ValueError(f'a page split must be a split tree: {self.split!r}')
        n = splits.n_frames(tree)
        frames = tuple(self.frames)[:n]
        object.__setattr__(self, 'split', tree)
        object.__setattr__(self, 'preset', preset_of(tree))
        object.__setattr__(self, 'frames', frames + (None,) * (n - len(frames)))

    def evolve(self, **changes) -> 'PageSpec':
        return dataclasses.replace(self, **changes)

    def to_dict(self) -> dict:
        """A preset page stores the preset name; a custom page also its tree."""
        d = {'page_id': self.page_id, 'name': self.name, 'preset': self.preset,
             'frames': list(self.frames)}
        if self.preset == CUSTOM_PRESET:
            d['split'] = splits.to_list(self.split)
        return d


def _new_id(prefix: str, used_ids: Iterable[str]) -> str:
    """'<prefix><n>' with n above every used '<prefix><n>' id."""
    ids = set(used_ids)
    used = [int(i[len(prefix):]) for i in ids
            if i.startswith(prefix) and i[len(prefix):].isdigit()]
    n = max(used, default=0) + 1
    while f'{prefix}{n}' in ids:
        n += 1
    return f'{prefix}{n}'


@dataclass(frozen=True)
class ChartSet:
    """The panes and the pages. Every edit returns a new set.

    Construction keeps the frame rules, with no warning (a reader warns
    before it constructs): a frame that names no pane in `charts`, and every
    frame after the first that names the same pane, becomes empty. So an
    edit that removes a pane needs no page edit.
    """
    charts: tuple = ()
    pages: tuple = ()

    def __post_init__(self):
        object.__setattr__(self, 'charts', tuple(self.charts))
        ids = {c.chart_id for c in self.charts}
        placed: set[str] = set()
        pages = []
        for page in self.pages:
            frames = []
            for cid in page.frames:
                ok = cid is not None and cid in ids and cid not in placed
                frames.append(cid if ok else None)
                if ok:
                    placed.add(cid)
            pages.append(page.evolve(frames=tuple(frames)))
        object.__setattr__(self, 'pages', tuple(pages))

    # -- panes -------------------------------------------------------------

    def chart(self, chart_id: str) -> ChartSpec | None:
        return next((c for c in self.charts if c.chart_id == chart_id), None)

    def new_chart_id(self) -> str:
        """An id that no chart in the set has, and higher than every 'c<n>' id."""
        return _new_id('c', (c.chart_id for c in self.charts))

    def with_chart(self, spec: ChartSpec) -> 'ChartSet':
        """`spec` added and not on a page. See `with_new_chart()` to place it."""
        if self.chart(spec.chart_id) is not None:
            raise ValueError(f'chart id {spec.chart_id!r} is in use')
        return ChartSet(self.charts + (spec,), self.pages)

    def replace_chart(self, spec: ChartSpec) -> 'ChartSet':
        return ChartSet(tuple(spec if c.chart_id == spec.chart_id else c
                              for c in self.charts), self.pages)

    def without(self, chart_id: str) -> 'ChartSet':
        """The pane removed; its frame becomes empty."""
        return ChartSet(tuple(c for c in self.charts if c.chart_id != chart_id), self.pages)

    def with_new_chart(self, spec: ChartSpec, page_id: str | None) -> 'ChartSet':
        """`spec` added to the first empty frame of `page_id`, else not on a page."""
        cs = self.with_chart(spec)
        page = cs.page(page_id) if page_id is not None else None
        if page is None or None not in page.frames:
            return cs
        return cs.place(page.page_id, page.frames.index(None), spec.chart_id)

    def unplaced(self) -> tuple:
        """The panes on no page ("Not on a page"), in pane order."""
        placed = {cid for p in self.pages for cid in p.frames if cid is not None}
        return tuple(c for c in self.charts if c.chart_id not in placed)

    def location(self, chart_id: str) -> tuple[str, int] | None:
        """(page_id, frame) of a pane, or None when it is on no page."""
        for page in self.pages:
            if chart_id in page.frames:
                return page.page_id, page.frames.index(chart_id)
        return None

    # -- pages -------------------------------------------------------------

    def page(self, page_id: str) -> PageSpec | None:
        return next((p for p in self.pages if p.page_id == page_id), None)

    def _with_page(self, page: PageSpec) -> 'ChartSet':
        return ChartSet(self.charts, tuple(page if p.page_id == page.page_id else p
                                           for p in self.pages))

    def _page_or_raise(self, page_id: str) -> PageSpec:
        page = self.page(page_id)
        if page is None:
            raise KeyError(f'no page {page_id!r}')
        return page

    def place(self, page_id: str, frame: int, chart_id: str | None) -> 'ChartSet':
        """`chart_id` (None: empty) in `frame` of `page_id`.

        A pane is in at most one frame: it leaves the frame it was in, and
        that frame becomes empty. The pane that was in `frame` goes to no
        page.
        """
        page = self._page_or_raise(page_id)
        if not 0 <= frame < len(page.frames):
            raise IndexError(f'page {page_id!r} has no frame {frame}')
        if chart_id is not None and self.chart(chart_id) is None:
            raise KeyError(f'no pane {chart_id!r}')
        pages = tuple(p.evolve(frames=tuple(None if c == chart_id else c for c in p.frames))
                      if chart_id is not None else p for p in self.pages)
        cs = ChartSet(self.charts, pages)
        page = cs.page(page_id)
        frames = list(page.frames)
        frames[frame] = chart_id
        return cs._with_page(page.evolve(frames=tuple(frames)))

    def with_preset(self, page_id: str, preset: str) -> 'ChartSet':
        """The page in `preset`. Frames keep their index; the panes of the
        frames that the new preset does not have go to no page."""
        page = self._page_or_raise(page_id)
        return self._with_page(PageSpec(page.page_id, page.name, preset, page.frames))

    def split_frame(self, page_id: str, frame: int, direction: str) -> 'ChartSet':
        """`frame` split in two (`splits.H`: side by side, `splits.V`: stacked).

        The pane stays in the first half; the new frame, after it, is empty.
        """
        page = self._page_or_raise(page_id)
        tree = splits.split_frame(page.split, frame, direction)
        frames = page.frames[:frame + 1] + (None,) + page.frames[frame + 1:]
        return self._with_page(page.evolve(split=tree, frames=frames))

    def close_frame(self, page_id: str, frame: int) -> 'ChartSet':
        """`frame` removed; its pane goes to no page. ValueError for the last frame."""
        page = self._page_or_raise(page_id)
        tree = splits.close_frame(page.split, frame)
        frames = page.frames[:frame] + page.frames[frame + 1:]
        return self._with_page(page.evolve(split=tree, frames=frames))

    def with_split_ratios(self, page_id: str, path: tuple, ratios) -> 'ChartSet':
        """The split at `path` of the page's tree at new `ratios` (a mouse drag)."""
        page = self._page_or_raise(page_id)
        return self._with_page(page.evolve(split=splits.with_ratios(page.split, path, ratios)))

    def with_new_page(self, name: str, preset: str = DEFAULT_PRESET) -> 'ChartSet':
        """A new, empty page at the end."""
        pid = _new_id('p', (p.page_id for p in self.pages))
        return ChartSet(self.charts, self.pages + (PageSpec(pid, name, preset),))

    def without_page(self, page_id: str) -> 'ChartSet':
        """The page removed; its panes go to no page. The last page stays."""
        self._page_or_raise(page_id)
        if len(self.pages) <= 1:
            raise ValueError('the last page cannot be removed')
        return ChartSet(self.charts, tuple(p for p in self.pages if p.page_id != page_id))

    def renamed_page(self, page_id: str, name: str) -> 'ChartSet':
        return self._with_page(self._page_or_raise(page_id).evolve(name=name))

    def moved_page(self, page_id: str, step: int) -> 'ChartSet':
        """The page `step` places later (negative: earlier), clamped to the ends."""
        page = self._page_or_raise(page_id)
        pages = [p for p in self.pages if p.page_id != page_id]
        i = self.pages.index(page) + step
        pages.insert(max(0, min(len(pages), i)), page)
        return ChartSet(self.charts, tuple(pages))

    def effective_pages(self) -> tuple:
        """The pages to show: `pages`, or one page for each pane when there are none.

        A set built in code with no pages shows every pane, each on its own tab.
        """
        if self.pages:
            return self.pages
        return tuple(PageSpec(f'p{i + 1}', c.name, DEFAULT_PRESET, (c.chart_id,))
                     for i, c in enumerate(self.charts))

    # -- storage -----------------------------------------------------------

    def to_dict(self) -> dict:
        return {'version': LAYOUT_VERSION,
                'charts': [c.to_dict() for c in self.charts],
                'pages': [p.to_dict() for p in self.pages]}

    @classmethod
    def from_dict(cls, d) -> 'ChartSet':
        """The valid panes and pages of `d`. A bad entry is skipped and logged.

        A layout of version 1, or one with no `pages`, is migrated
        (`migrated_layout()`).
        """
        entries = d.get('charts') if isinstance(d, Mapping) else None
        if not isinstance(entries, list):
            log.warning('Chart layout: no list of charts; the layout is empty')
            return cls(())
        charts: list[ChartSpec] = []
        ids: set[str] = set()
        for i, entry in enumerate(entries):
            try:
                spec = ChartSpec.from_dict(entry)
                if spec.chart_id in ids:
                    raise ValueError(f'chart id {spec.chart_id!r} is in use')
            except (TypeError, ValueError) as exc:
                log.warning('Chart layout: entry %d skipped: %s', i, exc)
                continue
            ids.add(spec.chart_id)
            charts.append(spec)
        raw_pages = d.get('pages')
        if d.get('version', 1) < 2 or not isinstance(raw_pages, list):
            return migrated_layout(cls(tuple(charts)))
        return cls(tuple(charts), _pages_from_list(raw_pages, ids))


def _pages_from_list(raw_pages: list, chart_ids: set[str]) -> tuple:
    """The valid pages of a stored list, with a warning for each repair."""
    pages: list[PageSpec] = []
    page_ids: set[str] = set()
    placed: set[str] = set()
    for i, entry in enumerate(raw_pages):
        if not isinstance(entry, Mapping):
            log.warning('Chart layout: page %d skipped: not a mapping', i)
            continue
        pid, preset = entry.get('page_id'), entry.get('preset')
        preset = RENAMED_PRESETS.get(preset, preset)
        frames = entry.get('frames', [])
        if not isinstance(pid, str) or not pid or pid in page_ids:
            log.warning('Chart layout: page %d skipped: no page_id, or one in use', i)
            continue
        tree = None
        if entry.get('split') is not None:
            try:
                tree = splits.from_list(entry['split'])
            except ValueError as exc:
                log.warning('Chart layout: page %r: bad split %s', pid, exc)
        if tree is None and preset not in PRESETS:
            log.warning('Chart layout: page %r skipped: unknown preset %r and no '
                        'valid split; its panes are not on a page', pid, preset)
            continue
        if tree is None:
            tree = PRESET_TREES[preset]
        if not isinstance(frames, list):
            frames = []
        n = splits.n_frames(tree)
        if len(frames) > n:
            log.warning('Chart layout: page %r has %d frames, its split has %d; '
                        'the panes of the others are not on a page', pid, len(frames), n)
        clean = []
        for cid in frames[:n]:
            if cid is not None and (cid not in chart_ids or cid in placed):
                log.warning('Chart layout: page %r: frame entry %r is not a pane, or one '
                            'already placed; the frame is empty', pid, cid)
                cid = None
            if cid is not None:
                placed.add(cid)
            clean.append(cid)
        page_ids.add(pid)
        pages.append(PageSpec(pid, str(entry.get('name') or pid), frames=tuple(clean),
                              split=tree))
    return tuple(pages)


def migrated_layout(cs: ChartSet) -> ChartSet:
    """Pages for a layout that has none (version 1).

    Each spectrum gets a summary pane with its channels and averaging (the
    spectrum had the cards before), and a page "main + side 3:1" with both.
    Every other pane gets a page of its own. Pages follow the pane order.
    """
    charts = list(cs.charts)
    pages: list[PageSpec] = []
    for spec in cs.charts:
        pid = f'p{len(pages) + 1}'
        if spec.chart_type == 'spectrum':
            summary = ChartSpec(_new_id('c', (c.chart_id for c in charts)), 'summary',
                                f'{spec.name} summary', spec.channels,
                                averaging=spec.averaging, n_averages=spec.n_averages)
            charts.append(summary)
            pages.append(PageSpec(pid, spec.name, 'main + side 3:1',
                                  (spec.chart_id, summary.chart_id)))
        else:
            pages.append(PageSpec(pid, spec.name, DEFAULT_PRESET, (spec.chart_id,)))
    return ChartSet(tuple(charts), tuple(pages))


# ---------------------------------------------------------------------------
# Units and channels
# ---------------------------------------------------------------------------

def unit_reachable(sensor_eu: str | None, unit: str, chart_type: str = 'spectrum') -> bool:
    """Can a channel with `sensor_eu` (None: no sensor) show `unit` on this chart type?

    No sensor: 'mV' only. With a sensor: the sensor EU itself (the Source EU
    combo offers 'mV'), or an engineering unit within two integration steps
    of it. An envelope chart allows the same quantity only (no integration).
    """
    if sensor_eu is None:
        return unit == 'mV'
    if unit == sensor_eu:
        return True
    if unit == 'mV' or sensor_eu == 'mV':
        return False
    try:
        steps = integration_steps(sensor_eu, unit)
    except ValueError:
        return False
    limit = 0 if chart_type == 'envelope' else MAX_INTEGRATION_STEPS
    return abs(steps) <= limit


def unreachable_reason(sensor_eu: str | None, unit: str, chart_type: str = 'spectrum') -> str:
    """Why `unit_reachable()` is False, for a legend or a tooltip."""
    if sensor_eu is None:
        return f'no sensor, cannot show {unit}'
    if unit == 'mV':
        return 'a sensor is assigned; mV is not an engineering unit'
    if chart_type == 'envelope':
        return f'an envelope chart shows the sensor quantity ({sensor_eu}), not {unit}'
    return f'more than two integration steps from {sensor_eu}'


def has_unit(chart_type: str) -> bool:
    """False for a pane with no axis (a summary)."""
    return chart_type not in UNITLESS_CHART_TYPES


def series_view(chart_type: str, sensor_eu: str | None,
                record: tuple[str, str]) -> tuple[str, str]:
    """(unit, mode) of a channel's series on a chart of `chart_type`.

    The channel's record view (`record_view()`). An envelope chart shows
    the sensor quantity, so its unit is the sensor EU ('mV' with no sensor).
    The mode is '' for a type that does not show one (waveform, orbit).
    """
    unit, mode = record
    if chart_type == 'envelope':
        unit = sensor_eu or 'mV'
    return unit, (mode if chart_type in MODE_CHART_TYPES else '')


def unit_label(view: tuple[str, str]) -> str:
    """'mm/s RMS', or 'mm/s' with no mode."""
    return ' '.join(p for p in view if p)


def _views_of(spec: ChartSpec, chans: Iterable[int], sensor_eus: Mapping[int, str | None],
              record_views: Mapping[int, tuple[str, str]]) -> dict:
    return {ch: series_view(spec.chart_type, sensor_eus.get(ch), record_views[ch])
            for ch in chans if ch in record_views}


def _reach_reason(spec: ChartSpec, ch: int, view: tuple[str, str],
                  sensor_eus: Mapping[int, str | None]) -> str:
    """Why the channel cannot show its own view on `spec`; '' when it can."""
    eu = sensor_eus.get(ch)
    if unit_reachable(eu, view[0], spec.chart_type):
        return ''
    return unreachable_reason(eu, view[0], spec.chart_type)


def unit_groups(spec: ChartSpec, roles: Mapping[int, str],
                sensor_eus: Mapping[int, str | None],
                record_views: Mapping[int, tuple[str, str]]) -> tuple[list, dict]:
    """([(view, [ch, ...]), ...], {ch: reason}) of a chart's series channels.

    One group for each (unit, mode), at most `MAX_CHART_UNITS`, in the order
    of the checked channels. The second dict holds the checked, present
    vibration channels that get no data: a channel that cannot reach its
    unit, one of a further unit (a channel's unit can change after it is
    checked), or one with no record view. An absent or tachometer channel
    is in neither. A summary or
    an orbit has no shared axis: one group for each channel and no limit.
    """
    groups: dict[tuple, list[int]] = {}
    excluded: dict[int, str] = {}
    chans = [ch for ch in dict.fromkeys(spec.channels)
             if ch in roles and roles[ch] != 'tachometer']
    views = _views_of(spec, chans, sensor_eus, record_views)
    for ch in chans:
        view = views.get(ch)
        if view is None:
            excluded[ch] = 'no record view'
            continue
        why = _reach_reason(spec, ch, view, sensor_eus)
        if why:
            excluded[ch] = why
            continue
        shared = spec.chart_type in SHARED_AXIS_CHART_TYPES
        if shared and view not in groups and len(groups) >= MAX_CHART_UNITS:
            excluded[ch] = (f'a third unit ({unit_label(view)}); the chart has '
                            + ' and '.join(unit_label(v) for v in groups))
            continue
        groups.setdefault(view if shared else (view, ch), []).append(ch)
    out = [((k if spec.chart_type in SHARED_AXIS_CHART_TYPES else k[0]), v)
           for k, v in groups.items()]
    return out, excluded


def channel_selectable(spec: ChartSpec, ch: int, roles: Mapping[int, str],
                       sensor_eus: Mapping[int, str | None],
                       record_views: Mapping[int, tuple[str, str]]) -> tuple[bool, str]:
    """Can `ch` be checked on `spec`? (ok, reason).

    No tachometer; a channel that can show its own unit; on a chart with a
    shared axis, not a third unit: the units of the other checked channels
    count, so a checked channel can always be unchecked.
    """
    if roles.get(ch) == 'tachometer':
        return False, 'a tachometer channel; use it as the shaft speed of a trend'
    if not has_unit(spec.chart_type) or ch not in record_views:
        return True, ''
    view = series_view(spec.chart_type, sensor_eus.get(ch), record_views[ch])
    why = _reach_reason(spec, ch, view, sensor_eus)
    if why:
        return False, why
    if spec.chart_type not in SHARED_AXIS_CHART_TYPES:
        return True, ''
    others = spec.evolve(channels=tuple(c for c in spec.channels if c != ch))
    groups, _ = unit_groups(others, roles, sensor_eus, record_views)
    units = [v for v, _ in groups]
    if view not in units and len(units) >= MAX_CHART_UNITS:
        return False, (f'{unit_label(view)} would be a third unit; the chart has '
                       + ' and '.join(unit_label(v) for v in units))
    return True, ''


def problems(spec: ChartSpec, roles: Mapping[int, str],
             sensor_eus: Mapping[int, str | None],
             record_views: Mapping[int, tuple[str, str]]) -> list[str]:
    """What the chart cannot show, and warnings, one line each, for its
    note. Empty when all is well.

    A channel that is absent now stays on the chart: the line says so. An
    orbit in two units is drawn, with a warning: its shape is not to scale.
    """
    out: list[str] = []
    if not spec.channels:
        return ['no channel selected']
    if spec.chart_type == 'orbit' and (len(spec.channels) != 2
                                   or spec.channels[0] == spec.channels[1]):
        out.append('Orbit needs two different channels')
    groups, excluded = unit_groups(spec, roles, sensor_eus, record_views)
    orbit_units = list(dict.fromkeys(v[0] for v, _ in groups))
    if spec.chart_type == 'orbit' and len(orbit_units) > 1:
        out.append(f'Orbit in two units ({" and ".join(orbit_units)}): '
                   'the shape is not to scale')
    for ch in dict.fromkeys(spec.channels):
        if ch not in roles:
            out.append(f'ch{ch}: not present')
        elif roles[ch] == 'tachometer':
            out.append(f'ch{ch}: a tachometer channel; use it as the shaft speed of a trend')
        elif ch in excluded:
            out.append(f'ch{ch}: {excluded[ch]}')
    if spec.chart_type == 'trend' and spec.show_rpm and spec.tach_channel is not None:
        if roles.get(spec.tach_channel) != 'tachometer':
            out.append(f'ch{spec.tach_channel}: not a tachometer channel')
    return out


# ---------------------------------------------------------------------------
# Default layout and charts.yaml
# ---------------------------------------------------------------------------

def record_view(sensor_eu: str | None, target_unit: str, amplitude_mode: str) -> tuple[str, str]:
    """(unit, amplitude mode) of a channel's record view.

    The target unit, then the sensor EU; 'mV' with no sensor, because without
    a sensitivity no conversion is possible. The mode, then '0-P'. The one
    rule for every series and card (`DataCollector.default_view_of()`).
    """
    unit = (target_unit or sensor_eu) if sensor_eu else 'mV'
    return unit, amplitude_mode or '0-P'


DEFAULT_PAGE_PRESET = '3 stacked 1:2:1'
DEFAULT_PAGE_NAME = 'View 1'
#: The name of a new page, before its number: 'View 2', 'View 3', ...
NEW_PAGE_NAME = 'View'


def default_layout(vibration_channels: Iterable[int]) -> ChartSet:
    """One page "View 1", 3 stacked 1:2:1: time waveform, spectrum, trend.

    The owner's layout of 2026-12-02. All vibration channels on each; each
    series in its channel's record unit and mode; two units on a second y
    axis (`DEFAULT_UNIT_AXES`). A chart with a third unit shows the reason in the legend of that
    channel. No summary pane: add one in the Charts tab.
    """
    channels = tuple(vibration_channels)
    charts = tuple(
        ChartSpec(cid, kind, CHART_TYPE_LABELS[kind], channels)
        for cid, kind in (('c1', 'waveform'), ('c2', 'spectrum'), ('c3', 'trend')))
    page = PageSpec('p1', DEFAULT_PAGE_NAME, DEFAULT_PAGE_PRESET, ('c1', 'c2', 'c3'))
    return ChartSet(charts, (page,))


def legacy_layout(base: ChartSet, *, envelope_enabled: bool,
                  averaging_enabled: bool, n_averages: int) -> ChartSet:
    """`base` with the settings that came before the Charts tab.

    "Envelope analysis" on adds an envelope chart with the channels of the
    first spectrum, on a page of its own. "Average spectrum" on sets the
    averaging of every spectrum chart and every summary to `n_averages`.
    """
    cs = base
    if averaging_enabled:
        cs = ChartSet(tuple(c.evolve(averaging=True, n_averages=n_averages)
                            if c.chart_type in ('spectrum', 'summary') else c
                            for c in cs.charts), cs.pages)
    if envelope_enabled and not any(c.chart_type == 'envelope' for c in cs.charts):
        spectrum = next((c for c in cs.charts if c.chart_type == 'spectrum'), None)
        channels = spectrum.channels if spectrum is not None else ()
        name = CHART_TYPE_LABELS['envelope']
        spec = ChartSpec(cs.new_chart_id(), 'envelope', name, channels)
        cs = cs.with_new_page(name)
        cs = cs.with_new_chart(spec, cs.pages[-1].page_id)
    return cs


def load_chart_set(path: Path, default: Callable[[], ChartSet]) -> tuple[ChartSet, bool]:
    """The layout in `path`, and True; or `default()` and False.

    A missing, unreadable or invalid file, or one with no valid chart, gives
    the default. The file is never written here, so a bad file stays for the
    user to repair.
    """
    path = Path(path)
    if not path.exists():
        return default(), False
    try:
        with open(path) as f:
            data = yaml.safe_load(f)
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as exc:
        log.warning('%s cannot be read (%s); the default chart layout is used, '
                    'and the file is not changed', path, exc)
        return default(), False
    cs = ChartSet.from_dict(data)
    if not cs.charts:
        log.warning('%s holds no valid chart; the default chart layout is used, '
                    'and the file is not changed', path)
        return default(), False
    return cs, True


def save_chart_set(path: Path, chart_set: ChartSet) -> None:
    """Write `chart_set` to `path` atomically."""
    from rev80.config import _atomic_yaml_write
    _atomic_yaml_write(Path(path), chart_set.to_dict())


# ---------------------------------------------------------------------------
# Charts-tab edits (pure; the widgets are in gui_charts_tab.py)
# ---------------------------------------------------------------------------

def vibration_channels_of(roles: Mapping[int, str]) -> list[int]:
    """The present channels that can be a series, in channel order."""
    return sorted(ch for ch, role in roles.items() if role != 'tachometer')


def with_channel(spec: ChartSpec, ch: int, on: bool) -> ChartSpec:
    """`spec` with `ch` checked or not. Checked channels stay in channel order."""
    channels = set(spec.channels)
    if on:
        channels.add(ch)
    else:
        channels.discard(ch)
    return spec.evolve(channels=tuple(sorted(channels)))


def with_orbit(spec: ChartSpec, axis: int, ch: int) -> ChartSpec:
    """An orbit chart with channel `ch` on axis 0 (X) or 1 (Y).

    An empty slot takes `ch` too, so the channel stays on its axis; the
    chart then says that Orbit needs two different channels.
    """
    pair = list(spec.channels[:2]) + [None] * (2 - len(spec.channels[:2]))
    pair[axis] = ch
    return spec.evolve(channels=tuple(ch if c is None else c for c in pair))


def swapped_orbit(spec: ChartSpec) -> ChartSpec:
    return spec.evolve(channels=tuple(reversed(spec.channels[:2])))


def _free_name(chart_set: ChartSet, base: str) -> str:
    names = {c.name for c in chart_set.charts}
    if base not in names:
        return base
    n = 2
    while f'{base} {n}' in names:
        n += 1
    return f'{base} {n}'


def next_page_name(chart_set: ChartSet) -> str:
    """'View <n>' for a new page: the smallest n >= 1 that no page has."""
    names = {p.name for p in chart_set.pages}
    n = 1
    while f'{NEW_PAGE_NAME} {n}' in names:
        n += 1
    return f'{NEW_PAGE_NAME} {n}'


def pane_labels(chart_set: ChartSet) -> dict[str, str]:
    """{chart_id: selector label}: 'Name (Type)', with the id when a label repeats."""
    base = {c.chart_id: f'{c.name} ({CHART_TYPE_LABELS[c.chart_type]})'
            for c in chart_set.charts}
    values = list(base.values())
    return {cid: (f'{label} [{cid}]' if values.count(label) > 1 else label)
            for cid, label in base.items()}


def new_chart(chart_set: ChartSet, chart_type: str, roles: Mapping[int, str],
              sensor_eus: Mapping[int, str | None],
              record_views: Mapping[int, tuple[str, str]]) -> ChartSpec:
    """A new chart of `chart_type` for the present channels, ready to edit.

    Channels: every vibration channel, in channel order, up to the unit
    limit (the channels of a third unit are left unchecked); for an orbit,
    the first two. A trend gets the shaft speed of the first tachometer
    channel, if there is one.
    """
    if chart_type not in CHART_TYPES:
        raise ValueError(f'unknown chart type {chart_type!r}')
    spec = ChartSpec(chart_id=chart_set.new_chart_id(), chart_type=chart_type,
                     name=_free_name(chart_set, CHART_TYPE_LABELS[chart_type]))
    channels: list[int] = []
    for ch in vibration_channels_of(roles):
        trial = spec.evolve(channels=tuple(channels) + (ch,))
        if not unit_groups(trial, roles, sensor_eus, record_views)[1].get(ch):
            channels.append(ch)
    if chart_type == 'orbit':
        channels = channels[:2]
    tachs = sorted(ch for ch, role in roles.items() if role == 'tachometer')
    is_trend = chart_type == 'trend'
    return spec.evolve(channels=tuple(channels),
                       show_rpm=is_trend and bool(tachs),
                       tach_channel=tachs[0] if is_trend and tachs else None)
