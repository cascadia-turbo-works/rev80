"""The chart model: specs, validation, the default layout and charts.yaml.

`rev80.charts` has no dearpygui import, so the converter and headless can
use it. Each channel sets the unit and mode of its series; a chart holds
at most two units.
"""

import logging

import pytest
import yaml

from rev80 import charts, splits
from rev80.charts import ChartSet, ChartSpec, PageSpec


def _spec(**over):
    d = dict(chart_id='c1', chart_type='spectrum', name='Spectrum',
             channels=(0, 1))
    d.update(over)
    return ChartSpec(**d)


# --- Model -------------------------------------------------------------------

def test_unit_axes_round_trip_and_an_unknown_value_gives_the_default(caplog):
    s = _spec(unit_axes='subplots')
    assert ChartSpec.from_dict(s.to_dict()) == s
    with pytest.raises(ValueError):
        _spec(unit_axes='sideways')
    with caplog.at_level(logging.WARNING, logger='rev80.charts'):
        bad = ChartSpec.from_dict({**s.to_dict(), 'unit_axes': 'sideways'})
    assert bad.unit_axes == charts.DEFAULT_UNIT_AXES
    assert 'unit_axes' in caplog.text


def test_a_stored_chart_unit_and_mode_are_ignored():
    """Layouts of earlier builds stored a unit and a mode on each chart."""
    s = ChartSpec.from_dict({'chart_id': 'c1', 'chart_type': 'spectrum', 'channels': [0],
                             'unit': 'in/s', 'amplitude_mode': 'RMS'})
    assert s == ChartSpec('c1', 'spectrum', 'Spectrum', (0,))
    assert 'unit' not in s.to_dict() and 'amplitude_mode' not in s.to_dict()


def test_spec_is_immutable_and_channels_are_a_tuple():
    s = _spec(channels=[0, 1])
    assert s.channels == (0, 1)
    with pytest.raises(AttributeError):
        s.name = 'x'


def test_round_trip_of_every_chart_type():
    cs = ChartSet((
        _spec(chart_id='w', chart_type='waveform'),
        _spec(chart_id='s', averaging=True, n_averages=4),
        _spec(chart_id='t', chart_type='trend', show_rpm=True, tach_channel=3),
        _spec(chart_id='e', chart_type='envelope'),
        _spec(chart_id='x', chart_type='orbit', channels=(1, 0)),
    ))
    again = ChartSet.from_dict(cs.to_dict())
    assert again == cs
    # The dict is plain data: YAML gives it back unchanged.
    assert ChartSet.from_dict(yaml.safe_load(yaml.safe_dump(cs.to_dict()))) == cs


def test_a_bad_entry_is_skipped_and_logged(caplog):
    good = _spec().to_dict()
    d = {'version': 2, 'pages': [], 'charts': [
        good,
        {**good, 'chart_id': 'c2', 'chart_type': 'polar'},     # unknown type
        {**good, 'chart_id': 'c3', 'channels': 'all'},         # not a list
        {**good},                                              # duplicate id
        'not a mapping',
        {**good, 'chart_id': 'c4', 'n_averages': 0},           # clamped, kept
    ]}
    with caplog.at_level(logging.WARNING, logger='rev80.charts'):
        cs = ChartSet.from_dict(d)
    assert [c.chart_id for c in cs.charts] == ['c1', 'c4']
    assert cs.chart('c4').n_averages == 1
    assert sum('skipped' in r.getMessage() for r in caplog.records) == 4


def test_from_dict_of_garbage_is_an_empty_set(caplog):
    with caplog.at_level(logging.WARNING, logger='rev80.charts'):
        assert ChartSet.from_dict(None).charts == ()
        assert ChartSet.from_dict({'charts': 5}).charts == ()


def test_edits_return_a_new_set():
    cs = ChartSet((_spec(),))
    cid = cs.new_chart_id()
    added = cs.with_chart(_spec(chart_id=cid, chart_type='waveform'))
    assert len(cs.charts) == 1 and len(added.charts) == 2
    renamed = added.replace_chart(cs.chart('c1').evolve(name='Velocity'))
    assert renamed.chart('c1').name == 'Velocity'
    assert added.chart('c1').name == 'Spectrum'
    assert [c.chart_id for c in renamed.without('c1').charts] == [cid]
    assert cid not in {'c1'} and cid == added.charts[1].chart_id


def test_new_chart_ids_are_unique():
    cs = ChartSet(())
    ids = []
    for _ in range(5):
        cid = cs.new_chart_id()
        ids.append(cid)
        cs = cs.with_chart(_spec(chart_id=cid))
    assert len(set(ids)) == 5
    # An id is never reused after a remove.
    cs = cs.without(ids[-1])
    assert cs.new_chart_id() not in ids[:-1]


# --- Units -------------------------------------------------------------------

def test_unit_reachable_rules():
    r = charts.unit_reachable
    assert r(None, 'mV') and not r(None, 'g')                     # no sensor: mV only
    assert r('g', 'g') and r('g', 'in/s') and r('g', 'mil')        # two integrations
    assert not r('g', 'mV')                                        # mV is not an EU
    assert r('mV', 'mV')                                           # Source EU mV
    assert r('mil', 'g')                                           # two differentiations
    assert not r('g', 'furlongs')


def test_envelope_units_are_the_same_quantity_only():
    r = charts.unit_reachable
    assert r('g', 'mm/s2', 'envelope') and r('g', 'g', 'envelope')
    assert not r('g', 'in/s', 'envelope')
    assert r(None, 'mV', 'envelope')


def test_a_tachometer_channel_is_never_selectable():
    roles = {0: 'vibration', 2: 'tachometer'}
    eus = {0: 'g', 2: None}
    views = {0: ('g', '0-P'), 2: ('mV', '0-P')}
    ok, why = charts.channel_selectable(_spec(), 2, roles, eus, views)
    assert not ok and 'tachometer' in why
    assert charts.channel_selectable(_spec(), 0, roles, eus, views) == (True, '')


def test_a_channel_that_cannot_reach_its_record_unit_is_not_selectable():
    """A record unit that the sensor cannot reach: no sensor, and a unit set."""
    ok, why = charts.channel_selectable(_spec(), 1, {1: 'vibration'}, {1: None},
                                        {1: ('in/s', 'RMS')})
    assert not ok and 'no sensor' in why


# --- At most two units on a chart --------------------------------------------

_MIX_ROLES = {0: 'vibration', 1: 'vibration', 2: 'vibration', 3: 'vibration'}
_MIX_EUS = {0: 'g', 1: 'g', 2: 'mm', 3: 'g'}
#: ch0 and ch3 in g 0-P, ch1 in in/s RMS, ch2 (a proximity probe) in mm.
_MIX_VIEWS = {0: ('g', '0-P'), 1: ('in/s', 'RMS'), 2: ('mm', 'P-P'), 3: ('g', '0-P')}


def test_series_view_is_the_record_view_and_an_envelope_is_the_sensor_quantity():
    assert charts.series_view('spectrum', 'g', ('in/s', 'RMS')) == ('in/s', 'RMS')
    assert charts.series_view('waveform', 'g', ('in/s', 'RMS')) == ('in/s', '')
    assert charts.series_view('envelope', 'g', ('in/s', 'RMS')) == ('g', 'RMS')
    assert charts.series_view('envelope', None, ('mV', '0-P')) == ('mV', '0-P')


def test_unit_groups_keep_the_first_two_units_in_channel_order():
    spec = _spec(channels=(0, 1, 2, 3))
    groups, excluded = charts.unit_groups(spec, _MIX_ROLES, _MIX_EUS, _MIX_VIEWS)
    assert groups == [(('g', '0-P'), [0, 3]), (('in/s', 'RMS'), [1])]
    assert list(excluded) == [2] and 'third unit (mm P-P)' in excluded[2]
    assert charts.problems(spec, _MIX_ROLES, _MIX_EUS, _MIX_VIEWS) == [
        f'ch2: {excluded[2]}']


def test_a_waveform_groups_by_unit_only():
    """A waveform shows no mode, so g 0-P and g RMS share an axis."""
    views = {0: ('g', '0-P'), 1: ('g', 'RMS')}
    spec = _spec(chart_type='waveform', channels=(0, 1))
    groups, _ = charts.unit_groups(spec, _MIX_ROLES, _MIX_EUS, views)
    assert groups == [(('g', ''), [0, 1])]


def test_a_third_unit_cannot_be_checked_and_a_checked_one_can_be_unchecked():
    spec = _spec(channels=(0, 1))
    ok, why = charts.channel_selectable(spec, 2, _MIX_ROLES, _MIX_EUS, _MIX_VIEWS)
    assert not ok and 'third unit' in why
    assert charts.channel_selectable(spec, 3, _MIX_ROLES, _MIX_EUS, _MIX_VIEWS) == (True, '')
    assert charts.channel_selectable(spec, 1, _MIX_ROLES, _MIX_EUS, _MIX_VIEWS) == (True, '')
    one = _spec(channels=(0,))
    assert charts.channel_selectable(one, 2, _MIX_ROLES, _MIX_EUS, _MIX_VIEWS) == (True, '')


@pytest.mark.parametrize('chart_type', ['summary', 'orbit'])
def test_a_summary_or_an_orbit_has_no_unit_limit(chart_type):
    spec = _spec(chart_type=chart_type, channels=(0, 1))
    assert charts.channel_selectable(spec, 2, _MIX_ROLES, _MIX_EUS, _MIX_VIEWS) == (True, '')
    three = spec.evolve(channels=(0, 1, 2))
    assert charts.unit_groups(three, _MIX_ROLES, _MIX_EUS, _MIX_VIEWS)[1] == {}


def test_a_waterfall_has_the_unit_limit_of_its_trend_and_shows_the_mode():
    """The trend on top of a waterfall has one y axis for each unit."""
    spec = _spec(chart_type='waterfall', channels=(0, 1))
    ok, why = charts.channel_selectable(spec, 2, _MIX_ROLES, _MIX_EUS, _MIX_VIEWS)
    assert not ok and 'third unit' in why
    assert charts.series_view('waterfall', 'g', ('in/s', 'RMS')) == ('in/s', 'RMS')
    assert 'waterfall' in charts.SECOND_AXIS_ONLY_CHART_TYPES


def test_an_orbit_in_two_units_is_drawn_with_a_warning():
    orbit = _spec(chart_type='orbit', channels=(0, 1))
    assert charts.problems(orbit, _MIX_ROLES, _MIX_EUS, _MIX_VIEWS) == [
        'Orbit in two units (g and in/s): the shape is not to scale']
    assert charts.problems(orbit.evolve(channels=(0, 3)), _MIX_ROLES, _MIX_EUS,
                           _MIX_VIEWS) == []
    roles = {**_MIX_ROLES, 1: 'tachometer'}
    assert charts.problems(orbit.evolve(channels=(0, 5)), roles, _MIX_EUS, _MIX_VIEWS) == [
        'ch5: not present']
    assert charts.problems(orbit, roles, _MIX_EUS, _MIX_VIEWS) == [
        'ch1: a tachometer channel; use it as the shaft speed of a trend']


def test_a_present_channel_with_no_record_view_is_excluded_with_a_reason():
    views = {ch: v for ch, v in _MIX_VIEWS.items() if ch != 1}
    groups, excluded = charts.unit_groups(_spec(channels=(0, 1)), _MIX_ROLES, _MIX_EUS, views)
    assert groups == [(('g', '0-P'), [0])]
    assert excluded == {1: 'no record view'}


# --- Problems shown on the chart tab -----------------------------------------

def test_problems_of_a_chart():
    roles = {0: 'vibration', 1: 'vibration', 2: 'tachometer'}
    eus = {0: 'g', 1: None, 2: None}
    views = {0: ('in/s', 'RMS'), 1: ('in/s', 'RMS'), 2: ('mV', '0-P')}
    assert charts.problems(_spec(channels=(0,)), roles, eus, views) == []
    assert charts.problems(_spec(channels=()), roles, eus, views) == ['no channel selected']
    p = charts.problems(_spec(channels=(0, 1)), roles, eus, views)
    assert p == ['ch1: no sensor, cannot show in/s']
    assert charts.problems(_spec(channels=(0, 2)), roles, eus, views) == [
        'ch2: a tachometer channel; use it as the shaft speed of a trend']
    assert charts.problems(_spec(channels=(5,)), roles, eus, views) == ['ch5: not present']
    orbit = _spec(chart_type='orbit', channels=(0,))
    assert charts.problems(orbit, roles, eus, views) == ['Orbit needs two different channels']
    assert charts.problems(orbit.evolve(channels=(0, 0)), roles, eus, views) == [
        'Orbit needs two different channels']


def test_a_trend_tach_channel_must_be_a_tachometer():
    roles = {0: 'vibration', 2: 'tachometer'}
    eus = {0: 'g', 2: None}
    views = {0: ('g', '0-P'), 2: ('mV', '0-P')}
    t = _spec(chart_type='trend', channels=(0,), show_rpm=True, tach_channel=0)
    assert charts.problems(t, roles, eus, views) == ['ch0: not a tachometer channel']
    assert charts.problems(t.evolve(tach_channel=2), roles, eus, views) == []


# --- Default layout ----------------------------------------------------------

def test_default_layout_is_one_page_of_waveform_spectrum_and_trend():
    cs = charts.default_layout([0, 1, 3])
    assert [c.chart_type for c in cs.charts] == ['waveform', 'spectrum', 'trend']
    assert all(c.channels == (0, 1, 3) for c in cs.charts)
    wf, sp, tr = cs.charts
    assert {c.unit_axes for c in cs.charts} == {'second axis'}
    assert charts.DEFAULT_UNIT_AXES == 'second axis'
    assert len({wf.chart_id, sp.chart_id, tr.chart_id}) == 3
    assert not sp.averaging and not tr.show_rpm
    (page,) = cs.pages
    assert (page.name, page.preset) == ('View 1', '3 stacked 1:2:1')
    assert page.frames == (wf.chart_id, sp.chart_id, tr.chart_id)
    assert cs.unplaced() == ()


def test_default_layout_with_no_channel():
    cs = charts.default_layout([])
    assert [(c.chart_type, c.channels) for c in cs.charts] == [
        ('waveform', ()), ('spectrum', ()), ('trend', ())]


# --- charts.yaml -------------------------------------------------------------

def test_save_and_load(tmp_path):
    path = tmp_path / 'charts.yaml'
    cs = charts.default_layout([0])
    charts.save_chart_set(path, cs)
    assert charts.load_chart_set(path, lambda: ChartSet(())) == (cs, True)


def test_a_missing_file_gives_the_default(tmp_path):
    default = charts.default_layout([0])
    assert charts.load_chart_set(tmp_path / 'none.yaml', lambda: default) == (default, False)


@pytest.mark.parametrize('content', ['charts: [', '- just a list\n', '\x00\x01'])
def test_a_bad_file_gives_the_default_and_is_not_overwritten(tmp_path, caplog, content):
    path = tmp_path / 'charts.yaml'
    path.write_text(content)
    default = charts.default_layout([0])
    with caplog.at_level(logging.WARNING, logger='rev80.charts'):
        cs, ok = charts.load_chart_set(path, lambda: default)
    assert (cs, ok) == (default, False)
    assert path.read_text() == content
    assert any('charts.yaml' in r.getMessage() for r in caplog.records)


def test_a_file_with_no_valid_chart_gives_the_default(tmp_path):
    path = tmp_path / 'charts.yaml'
    path.write_text(yaml.safe_dump({'version': 1, 'charts': [{'chart_type': 'polar'}]}))
    default = charts.default_layout([0])
    assert charts.load_chart_set(path, lambda: default) == (default, False)


def test_charts_config_path_is_in_the_config_dir(monkeypatch, tmp_path):
    import rev80.config as cfg
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    monkeypatch.setattr(cfg.sys, 'platform', 'linux')
    assert cfg.charts_config_path() == tmp_path / 'rev80' / 'charts.yaml'


def test_no_dearpygui_import():
    from pathlib import Path
    lines = Path(charts.__file__).read_text().splitlines()
    imports = [ln for ln in lines if ln.lstrip().startswith(('import ', 'from '))]
    assert not any('dearpygui' in ln for ln in imports)


# --- Settings before the Charts tab ------------------------------------------

def test_legacy_settings_add_an_envelope_chart_and_spectrum_averaging():
    base = charts.default_layout([0, 1])
    cs = charts.legacy_layout(base, envelope_enabled=True,
                              averaging_enabled=True, n_averages=6)
    assert [c.chart_type for c in cs.charts] == ['waveform', 'spectrum', 'trend', 'envelope']
    env = cs.charts[3]
    assert env.channels == (0, 1)
    assert env.chart_id not in {'c1', 'c2', 'c3'}
    sp, tr = cs.charts[1], cs.charts[2]
    assert (sp.averaging, sp.n_averages) == (True, 6)
    assert not tr.averaging                         # a trend does not average
    assert cs.location(env.chart_id) == (cs.pages[-1].page_id, 0)   # a page of its own


def test_legacy_settings_off_change_nothing():
    """No trend is added: the default layout is a waveform and a spectrum."""
    base = charts.default_layout([0])
    assert charts.legacy_layout(base, envelope_enabled=False,
                                averaging_enabled=False, n_averages=8) == base


def test_collector_layout_is_the_default_until_one_is_set():
    import rev80 as vc
    cfg = vc.AcquisitionSettings()
    cfg.enabled_channels = [0, 2]
    cfg.channel_roles = {2: 'tachometer'}
    dc = vc.DataCollector(config=cfg)
    assert dc.chart_set is None
    default = dc.chart_layout()
    assert [c.channels for c in default.charts] == [(0,), (0,), (0,)]
    assert [c.chart_type for c in default.charts] == ['waveform', 'spectrum', 'trend']
    own = ChartSet((_spec(channels=(0,)),))
    dc.chart_set = own
    assert dc.chart_layout() is own


# ---------------------------------------------------------------------------
# Charts-tab edits
# ---------------------------------------------------------------------------

_ROLES = {0: 'vibration', 1: 'vibration', 2: 'tachometer', 3: 'vibration'}
_EUS = {0: 'g', 1: 'g', 2: None, 3: None}


def _record(ch):
    return {0: ('in/s', 'RMS'), 1: ('g', '0-P')}.get(ch, ('mV', '0-P'))


def test_channel_toggles_keep_channel_order():
    spec = _spec(channels=(3,))
    spec = charts.with_channel(spec, 0, True)
    assert spec.channels == (0, 3)
    assert charts.with_channel(spec, 3, False).channels == (0,)


def test_orbit_selectors_and_swap():
    orbit = ChartSpec('c9', 'orbit', 'Orbit', channels=(0, 1))
    assert charts.swapped_orbit(orbit).channels == (1, 0)
    assert charts.with_orbit(orbit, 1, 3).channels == (0, 3)
    # An empty slot takes the channel too, so Y stays Y.
    assert charts.with_orbit(ChartSpec('c9', 'orbit', 'Orbit'), 1, 3).channels == (3, 3)


def _views(record=_record, chans=(0, 1, 2, 3)):
    return {ch: record(ch) for ch in chans}


@pytest.mark.parametrize('chart_type', ['spectrum', 'waveform', 'envelope', 'orbit', 'waterfall'])
def test_a_new_chart_takes_the_vibration_channels_that_it_can_show(chart_type):
    """ch3 has no sensor: mV, a third unit beside in/s RMS and g 0-P. On an
    envelope ch0 and ch1 are g RMS and g 0-P: a mode is part of the unit."""
    cs = charts.default_layout([0, 1, 3])
    spec = charts.new_chart(cs, chart_type, _ROLES, _EUS, _views())
    expect = {'spectrum': (0, 1), 'waveform': (0, 1), 'envelope': (0, 1),
              'orbit': (0, 1), 'waterfall': (0, 1)}[chart_type]
    assert spec.channels == expect
    assert spec.chart_id not in {'c1', 'c2'}
    assert 2 not in spec.channels                     # never a tachometer


def test_a_new_trend_takes_the_first_tachometer_and_a_free_name():
    cs = ChartSet((ChartSpec('c1', 'trend', 'Trend'),))
    spec = charts.new_chart(cs, 'trend', _ROLES, _EUS, _views())
    assert (spec.show_rpm, spec.tach_channel, spec.name) == (True, 2, 'Trend 2')
    no_tach = charts.new_chart(cs, 'trend', {0: 'vibration'}, _EUS, _views())
    assert (no_tach.show_rpm, no_tach.tach_channel) == (False, None)


# ---------------------------------------------------------------------------
# Pages: presets and frames
# ---------------------------------------------------------------------------


def _paged(preset='2x2', frames=('c1', 'c2', None, None), n_charts=3):
    specs = tuple(_spec(chart_id=f'c{i + 1}', name=f'S{i + 1}') for i in range(n_charts))
    return ChartSet(specs, (PageSpec('p1', 'Main', preset, frames),))


def test_every_preset_has_frames_and_positive_ratios():
    for name, rows in charts.PRESETS.items():
        assert charts.preset_frames(name) >= 1
        assert all(r > 0 and all(c > 0 for c in cols) for r, cols in rows), name


def test_a_page_is_padded_or_cut_to_its_preset():
    assert PageSpec('p1', 'x', '2x2', ('c1',)).frames == ('c1', None, None, None)
    assert PageSpec('p1', 'x', 'single plot', ('c1', 'c2')).frames == ('c1',)
    with pytest.raises(ValueError):
        PageSpec('p1', 'x', '5x5')


def test_rule_1_placing_a_placed_pane_moves_it():
    cs = _paged().place('p1', 3, 'c1')
    assert cs.page('p1').frames == (None, 'c2', None, 'c1')
    assert cs.location('c1') == ('p1', 3)


def test_rule_1_moves_a_pane_between_pages():
    cs = _paged().with_new_page('Two', 'single plot')
    cs = cs.place('p2', 0, 'c2')
    assert cs.page('p1').frames == ('c1', None, None, None)
    assert cs.page('p2').frames == ('c2',)


def test_rule_1_the_pane_that_was_in_the_frame_goes_to_no_page():
    cs = _paged().place('p1', 0, 'c3')
    assert cs.page('p1').frames == ('c3', 'c2', None, None)
    assert [c.chart_id for c in cs.unplaced()] == ['c1']


def test_placing_an_unknown_pane_or_frame_raises():
    with pytest.raises(KeyError):
        _paged().place('p1', 0, 'c9')
    with pytest.raises(IndexError):
        _paged().place('p1', 4, 'c1')
    with pytest.raises(KeyError):
        _paged().place('p9', 0, 'c1')


def test_rule_2_a_smaller_preset_keeps_the_panes_off_the_page():
    cs = _paged(frames=('c1', 'c2', 'c3', None)).with_preset('p1', '2 stacked')
    assert cs.page('p1').frames == ('c1', 'c2')
    assert [c.chart_id for c in cs.unplaced()] == ['c3']
    assert len(cs.charts) == 3


def test_rule_2_a_removed_page_keeps_its_panes():
    cs = _paged().with_new_page('Two', 'single plot').place('p2', 0, 'c3')
    cs = cs.without_page('p2')
    assert [p.page_id for p in cs.pages] == ['p1']
    assert [c.chart_id for c in cs.unplaced()] == ['c3']
    assert len(cs.charts) == 3


def test_the_last_page_cannot_be_removed():
    with pytest.raises(ValueError):
        _paged().without_page('p1')


def test_rule_3_a_new_pane_goes_to_the_first_empty_frame():
    cs = _paged()
    cs = cs.with_new_chart(_spec(chart_id=cs.new_chart_id()), 'p1')
    assert cs.page('p1').frames == ('c1', 'c2', 'c4', None)


def test_rule_3_with_no_empty_frame_a_new_pane_is_on_no_page():
    cs = _paged(preset='2 stacked', frames=('c1', 'c2'))
    cs = cs.with_new_chart(_spec(chart_id='c4'), 'p1')
    assert cs.location('c4') is None
    assert [c.chart_id for c in cs.unplaced()] == ['c3', 'c4']


def test_removing_a_pane_empties_its_frame():
    cs = _paged().without('c1')
    assert cs.page('p1').frames == (None, 'c2', None, None)


def test_construction_keeps_a_pane_in_one_frame():
    cs = _paged(frames=('c1', 'c1', 'c9', None))
    assert cs.page('p1').frames == ('c1', None, None, None)


def test_page_rename_and_reorder():
    cs = _paged().with_new_page('Two').with_new_page('Three')
    cs = cs.renamed_page('p2', 'Second')
    assert cs.page('p2').name == 'Second'
    assert [p.page_id for p in cs.moved_page('p3', -1).pages] == ['p1', 'p3', 'p2']
    assert [p.page_id for p in cs.moved_page('p1', -5).pages] == ['p1', 'p2', 'p3']
    assert [p.page_id for p in cs.moved_page('p1', 9).pages] == ['p2', 'p3', 'p1']


def test_new_page_ids_are_unique():
    cs = _paged().with_new_page('a').with_new_page('b').without_page('p2').with_new_page('c')
    assert [p.page_id for p in cs.pages] == ['p1', 'p3', 'p4']


def test_a_set_with_no_pages_shows_each_pane_on_its_own_page():
    cs = ChartSet((_spec(chart_id='c1', name='A'), _spec(chart_id='c2', name='B')))
    assert [(p.name, p.frames) for p in cs.effective_pages()] == [
        ('A', ('c1',)), ('B', ('c2',))]


def test_pages_round_trip_through_yaml():
    cs = _paged().with_new_page('Two', '3 stacked 1:2:1').place('p2', 1, 'c3')
    d = yaml.safe_load(yaml.safe_dump(cs.to_dict()))
    assert d['version'] == charts.LAYOUT_VERSION == 2
    assert ChartSet.from_dict(d) == cs


# --- Summary pane ------------------------------------------------------------

def test_a_summary_has_no_unit():
    assert not charts.has_unit('summary')


def test_a_summary_takes_every_vibration_channel_whatever_its_unit():
    roles = {0: 'vibration', 1: 'vibration', 2: 'tachometer'}
    eus = {0: 'g', 1: None, 2: None}
    views = {0: ('in/s', 'RMS'), 1: ('mV', '0-P'), 2: ('mV', '0-P')}
    s = charts.new_chart(ChartSet(()), 'summary', roles, eus, views)
    assert s.channels == (0, 1)
    assert charts.channel_selectable(s, 1, roles, eus, views) == (True, '')
    assert not charts.channel_selectable(s, 2, roles, eus, views)[0]
    assert charts.problems(s, roles, eus, views) == []


# --- Layouts with no pages ---------------------------------------------------

def test_a_version_1_layout_gets_pages_and_a_summary_for_each_spectrum():
    v1 = {'version': 1, 'charts': [
        _spec(chart_id='c1', chart_type='waveform', name='Wave').to_dict(),
        _spec(chart_id='c2', name='Spec', averaging=True, n_averages=4).to_dict(),
        _spec(chart_id='c3', chart_type='trend', name='Trend').to_dict(),
    ]}
    cs = ChartSet.from_dict(v1)
    su = cs.charts[3]
    assert (su.chart_id, su.chart_type, su.name) == ('c4', 'summary', 'Spec summary')
    assert (su.channels, su.averaging, su.n_averages) == ((0, 1), True, 4)
    assert [(p.name, p.preset, p.frames) for p in cs.pages] == [
        ('Wave', 'single plot', ('c1',)),
        ('Spec', 'main + side 3:1', ('c2', 'c4')),
        ('Trend', 'single plot', ('c3',)),
    ]
    assert cs.unplaced() == ()


def test_a_version_2_layout_with_no_pages_key_is_migrated():
    d = {'version': 2, 'charts': [_spec().to_dict()]}
    cs = ChartSet.from_dict(d)
    assert [c.chart_type for c in cs.charts] == ['spectrum', 'summary']
    assert len(cs.pages) == 1


@pytest.mark.parametrize('page, expect', [
    ({'page_id': 'p1', 'name': 'M', 'preset': '2x2', 'frames': ['c1', 'c9']}, ('c1', None, None, None)),
    ({'page_id': 'p1', 'name': 'M', 'preset': '2x2', 'frames': ['c1', 'c1']}, ('c1', None, None, None)),
    ({'page_id': 'p1', 'name': 'M', 'preset': 'single plot', 'frames': ['c1', 'c2']}, ('c1',)),
])
def test_a_bad_frame_entry_is_repaired_with_a_warning(caplog, page, expect):
    d = {'version': 2, 'charts': [_spec(chart_id='c1').to_dict(), _spec(chart_id='c2').to_dict()],
         'pages': [page]}
    with caplog.at_level(logging.WARNING, logger='rev80.charts'):
        cs = ChartSet.from_dict(d)
    assert cs.page('p1').frames == expect
    assert any("page 'p1'" in r.getMessage() for r in caplog.records)


def test_an_unknown_preset_skips_the_page_with_a_warning(caplog):
    d = {'version': 2, 'charts': [_spec().to_dict()],
         'pages': [{'page_id': 'p1', 'name': 'M', 'preset': '9x9', 'frames': ['c1']}]}
    with caplog.at_level(logging.WARNING, logger='rev80.charts'):
        cs = ChartSet.from_dict(d)
    assert cs.pages == ()
    assert [c.chart_id for c in cs.unplaced()] == ['c1']
    assert any('unknown preset' in r.getMessage() for r in caplog.records)


def test_a_page_placed_twice_across_pages_keeps_the_first(caplog):
    d = {'version': 2, 'charts': [_spec().to_dict()], 'pages': [
        {'page_id': 'p1', 'name': 'A', 'preset': 'single plot', 'frames': ['c1']},
        {'page_id': 'p2', 'name': 'B', 'preset': 'single plot', 'frames': ['c1']}]}
    with caplog.at_level(logging.WARNING, logger='rev80.charts'):
        cs = ChartSet.from_dict(d)
    assert [p.frames for p in cs.pages] == [('c1',), (None,)]
    assert caplog.records


def test_a_renamed_preset_is_read_with_its_new_name():
    raw = [{'page_id': 'p1', 'name': 'A', 'preset': '1', 'frames': ['c1']},
           {'page_id': 'p2', 'name': 'B', 'preset': '3 side by side',
            'frames': ['c2', 'c3', None]}]
    pages = charts._pages_from_list(raw, {'c1', 'c2', 'c3'})
    assert [(p.preset, p.frames) for p in pages] == [
        ('single plot', ('c1',)), ('2 side by side', ('c2', 'c3'))]


def test_a_stored_xy_chart_is_read_as_an_orbit():
    spec = ChartSpec.from_dict({'chart_id': 'c1', 'chart_type': 'xy', 'name': 'XY',
                                'channels': [0, 1], 'unit': 'g'})
    assert spec.chart_type == 'orbit'


# ---------------------------------------------------------------------------
# Split trees on a page: custom layouts
# ---------------------------------------------------------------------------

def _one_page(frames=('c1',), preset='single plot'):
    cs = ChartSet((ChartSpec('c1', 'waveform', 'W', (0,)), ChartSpec('c2', 'spectrum', 'S', (0,))))
    return ChartSet(cs.charts, (PageSpec('p1', 'Main', preset, frames),))


def test_a_split_makes_a_preset_page_custom_and_adds_an_empty_frame():
    cs = _one_page(('c1', 'c2'), '2 side by side').split_frame('p1', 0, splits.V)
    page = cs.page('p1')
    assert page.preset == charts.CUSTOM_PRESET
    assert page.frames == ('c1', None, 'c2')


def test_a_split_that_gives_a_preset_takes_its_name():
    cs = _one_page().split_frame('p1', 0, splits.H)
    assert cs.page('p1').preset == '2 side by side'
    assert cs.page('p1').frames == ('c1', None)


def test_a_closed_frame_sends_its_pane_to_no_page():
    cs = _one_page(('c1', 'c2'), '2 stacked').close_frame('p1', 1)
    assert cs.page('p1').preset == 'single plot'
    assert [c.chart_id for c in cs.unplaced()] == ['c2']


def test_the_last_frame_of_a_page_cannot_be_closed():
    with pytest.raises(ValueError):
        _one_page().close_frame('p1', 0)


def test_a_dragged_ratio_makes_the_page_custom():
    cs = _one_page(('c1', 'c2'), '2 side by side').with_split_ratios('p1', (), (700, 300))
    assert cs.page('p1').preset == charts.CUSTOM_PRESET


def test_a_custom_page_stores_its_tree_and_reads_back():
    cs = _one_page(('c1', 'c2'), '2 side by side').split_frame('p1', 1, splits.V)
    cs = cs.with_split_ratios('p1', (), (3, 1))
    d = cs.to_dict()
    assert d['pages'][0]['preset'] == charts.CUSTOM_PRESET and 'split' in d['pages'][0]
    back = ChartSet.from_dict(yaml.safe_load(yaml.safe_dump(d)))
    assert back.page('p1').frames == cs.page('p1').frames
    assert splits.matches(back.page('p1').split, cs.page('p1').split)


def test_a_preset_page_stores_no_tree():
    assert 'split' not in _one_page().to_dict()['pages'][0]


def test_a_custom_page_with_a_bad_tree_is_skipped():
    d = _one_page().to_dict()
    d['pages'][0].update(preset='custom', split=['x', [1], []])
    assert ChartSet.from_dict(d).pages == ()


def test_a_bad_tree_on_a_preset_page_falls_back_to_the_preset():
    d = _one_page().to_dict()
    d['pages'][0]['split'] = 'nonsense'
    assert ChartSet.from_dict(d).page('p1').preset == 'single plot'


def test_a_new_page_is_named_view_and_the_smallest_free_number():
    cs = charts.default_layout([0])
    assert charts.next_page_name(cs) == 'View 2'
    cs = cs.with_new_page('View 3')
    assert charts.next_page_name(cs) == 'View 2'


def test_pane_labels_add_the_id_only_when_a_label_repeats():
    cs = ChartSet((ChartSpec('c1', 'spectrum', 'S', (0,)), ChartSpec('c2', 'spectrum', 'S', (0,)),
                   ChartSpec('c3', 'trend', 'T', (0,))))
    assert charts.pane_labels(cs) == {'c1': 'S (Spectrum) [c1]', 'c2': 'S (Spectrum) [c2]',
                                      'c3': 'T (Trend)'}
