"""A fork of found / not found on a registered time course (the dataset's `series: {by, time}`) names, in each `by`
where the two readings differ, the first time at which each finds a value: the onset each reading gives. A time course
the two readings start at the same time, or a dataset with no series, adds nothing. Synthetic rows only."""
from types import SimpleNamespace

from hicrun import result as rs


def _record():
    return {'name': 'm', 'per': 'sample', 'summary': {'table': 'summary', 'columns': []},
            'readings': {'change': False, 'main': {'answers': 'main', 'column': 'ps_max_balanced_bp'},
                         'beside': [{'answers': 'other', 'column': 'ps_max_raw_bp',
                                     'differs_by': 'balanced or raw counts'}]}}


def _samples(times):
    ds = SimpleNamespace(record={'series': {'by': 'batch', 'time': 'minutes_after_release'}})
    return [SimpleNamespace(name=n, dataset=ds, record={'batch': b, 'minutes_after_release': t})
            for n, (b, t) in times.items()]


ROWS = [  # batch A: raw finds a peak at 15 min, balanced first at 30; batch B: both first at 30
    {'sample': 'a5', 'ps_max_balanced_bp': '', 'ps_max_raw_bp': ''},
    {'sample': 'a15', 'ps_max_balanced_bp': '', 'ps_max_raw_bp': 3550000},
    {'sample': 'a30', 'ps_max_balanced_bp': 5300000, 'ps_max_raw_bp': 5300000},
    {'sample': 'a60', 'ps_max_balanced_bp': '', 'ps_max_raw_bp': 8430000},
    {'sample': 'b15', 'ps_max_balanced_bp': '', 'ps_max_raw_bp': ''},
    {'sample': 'b30', 'ps_max_balanced_bp': 6900000, 'ps_max_raw_bp': 6900000},
]
TIMES = {'a5': ('A', 5), 'a15': ('A', 15), 'a30': ('A', 30), 'a60': ('A', 60), 'b15': ('B', 15), 'b30': ('B', 30)}


def test_the_fork_names_the_first_time_each_reading_finds_a_value_in_each_batch_where_they_differ():
    items = rs.readings(_record(), ROWS, [])
    (p,) = rs.flipped_problems(_record(), items, series=rs.series_of(_samples(TIMES)))
    assert ('First found along minutes_after_release in each batch where the two differ: batch A: '
            'ps_max_balanced_bp at minutes_after_release 30 (a30), ps_max_raw_bp at minutes_after_release 15 (a15)'
            in p['text'])
    assert 'batch B' not in p['text']           # both first at 30 there
    assert 'the first minutes_after_release at which it is found depends on balanced or raw counts' in p['means']


def test_no_series_and_the_same_onset_add_nothing():
    items = rs.readings(_record(), ROWS, [])
    (p,) = rs.flipped_problems(_record(), items)
    assert 'irst found along' not in p['text']
    same = {**TIMES, 'a15': ('A', 40)}           # raw's 3.55 Mb peak now comes after 30 min: both first at 30 in A
    (p,) = rs.flipped_problems(_record(), items, series=rs.series_of(_samples(same)))
    assert 'irst found along' not in p['text']
    assert rs.series_of([SimpleNamespace(name='x', dataset=SimpleNamespace(record={}), record={})]) is None
