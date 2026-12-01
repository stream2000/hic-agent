"""A measure owns the settings of its inputs (`inputs_at:`): a given result made at another setting is made again."""
from pathlib import Path

from hicrun import api

RECORD = {'inputs_at': {'tracks': {'window': {'param': 'window', 'grid': 'resolution'}}}}


def _tracks(window, resolution=40000):
    call = {'samples': None, 'given': {'resolution': resolution, 'window': window, 'chroms': 'all'}, 'label': None,
            'units': 'registry', 'cores_per_job': 2}
    return api.MeasureResult('insulation_track', {}, {'resolution': resolution, 'window': window}, {}, {},
                             Path('/x'), None, call=call)


def test_on_grid_rounds_half_up():
    assert [api._on_grid(500000, b) for b in (10000, 40000, 45000, 100000)] == [500000, 520000, 495000, 500000]
    assert api._on_grid(200000, 40000) == 200000 and api._on_grid(10, 40000) == 40000


def test_remade_at_the_measure_window_on_the_grid(monkeypatch):
    calls = []

    def fake_measure(name, ds=None, **kw):
        calls.append((name, kw))
        return _tracks(kw['window'])

    monkeypatch.setattr(api, 'measure', fake_measure)
    given = _tracks(200000)
    inputs, call_given = {'tracks': given}, {'tracks': given}
    lines = api._inputs_at(RECORD, {'window': 500000}, inputs, call_given)
    assert len(calls) == 1 and calls[0][0] == 'insulation_track'
    kw = calls[0][1]
    assert kw['window'] == 520000 and kw['chroms'] == 'all' and kw['resolution'] == 40000 and kw['depth_draws'] == 0
    assert inputs['tracks'] is call_given['tracks'] and inputs['tracks'].params['window'] == 520000
    assert lines == ['tracks (insulation_track) made again at window=520 kb, window=500000 on the 40 kb grid '
                     '(given: 200 kb); pass window=200000 to compare at the given window']


def test_kept_when_the_setting_matches_or_the_input_is_a_table(monkeypatch):
    monkeypatch.setattr(api, 'measure', lambda *a, **k: (_ for _ in ()).throw(AssertionError('no remake')))
    for given, window in ((_tracks(200000), 200000), (_tracks(520000), 500000), ({'a': '/t.tsv'}, 500000)):
        inputs = {'tracks': given}
        assert api._inputs_at(RECORD, {'window': window}, inputs, dict(inputs)) == []
        assert inputs['tracks'] is given
    assert api._inputs_at({}, {'window': 500000}, {'tracks': _tracks(200000)}, {}) == []


BESIDE = {'inputs_at': {'tracks': {'window': {'param': 'window', 'grid': 'resolution', 'beside': 'window_beside'}}}}


def test_beside_made_at_the_second_window(monkeypatch):
    calls = []

    def fake_measure(name, ds=None, **kw):
        calls.append(kw['window'])
        return _tracks(kw['window'])

    monkeypatch.setattr(api, 'measure', fake_measure)
    given = _tracks(520000)
    inputs, call_given = {'tracks': given}, {'tracks': given}
    lines = api._inputs_at(BESIDE, {'window': 500000, 'window_beside': 200000}, inputs, call_given)
    assert calls == [200000] and inputs['tracks'] is given
    assert inputs['tracks_beside'] is call_given['tracks_beside'] and inputs['tracks_beside'].params['window'] == 200000
    assert lines == ['tracks_beside (insulation_track) made at window=200 kb beside the 520 kb input and read beside it; '
                     'pass window_beside=0 to skip it']


def test_beside_after_the_remake_and_skipped(monkeypatch):
    calls = []

    def fake_measure(name, ds=None, **kw):
        calls.append(kw['window'])
        return _tracks(kw['window'])

    monkeypatch.setattr(api, 'measure', fake_measure)
    inputs = {'tracks': _tracks(200000)}
    api._inputs_at(BESIDE, {'window': 500000, 'window_beside': 200000}, inputs, dict(inputs))
    assert calls == [520000, 200000]          # the main input made again first, the beside one from it
    for alt in (0, 500000):                   # off, or the main window itself: none made
        calls.clear()
        inputs = {'tracks': _tracks(520000)}
        assert api._inputs_at(BESIDE, {'window': 500000, 'window_beside': alt}, inputs, dict(inputs)) == []
        assert calls == [] and 'tracks_beside' not in inputs
    given_side = _tracks(200000)               # given (or redone on drawn maps in an equal-depth branch): kept
    inputs = {'tracks': _tracks(520000), 'tracks_beside': given_side}
    assert api._inputs_at(BESIDE, {'window': 500000, 'window_beside': 200000}, inputs, dict(inputs)) == []
    assert inputs['tracks_beside'] is given_side and calls == []
