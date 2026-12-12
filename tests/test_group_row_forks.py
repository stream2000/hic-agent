"""A reading declared a fork of its base on a group table (rows already summed over the samples, one per contrast and
reading) is set against its base on the rows both give a value for, by the rule compare uses for its contrasts
(rs.fork_differences): a direction state that differs opens a fork (by the row's interval where it gives one: an
interval across 0 against a change counts, two across 0 do not; 0 against a change counts), a missing value does not,
and an order of the rows that differs opens one fork for all of them. Where every shared row agrees the two readings
are one row of the page; an across reading declared with `direction` says in its base's row whether each row's
direction holds at every value of its choice."""
from pathlib import Path
from types import SimpleNamespace

from hicrun import api, measure_page, page
from hicrun import result as rs

RECORD = {'name': 'm', 'per': 'group', 'summary': {'table': 't', 'columns': []},
          'outputs': {'contrast': {'file': 'contrast.tsv'}},
          'readings': {'change': True,
                       'main': {'column': 'change', 'table': 'contrast', 'where': {'reading': 'center'}, 'answers': 'c'},
                       'also': [{'column': 'change', 'table': 'contrast', 'where': {'reading': 'near'}, 'answers': 'n'}],
                       'beside': [{'column': 'change', 'table': 'contrast', 'where': {'reading': 'far'}, 'answers': 'f',
                                   'differs_by': 'background', 'of': {'column': 'change', 'where': {'reading': 'near'}},
                                   'fork': 'near for a question about the surroundings, far for one about the genome'}]}}


def _cells(v):
    """change, block_low, block_high of a value given as a number ('' for none) or (value, low, high)."""
    return '\t'.join(map(str, v if isinstance(v, tuple) else (v, '', '')))


def _items(tmp_path, near, far, record=RECORD, by_flank=None):
    """One group job whose contrast table has the rows of each contrast ({contrast: change, or (change, low, high)},
    '' for no value); `by_flank`: {flank: {contrast: value}} of the near reading at several flank widths."""
    path = tmp_path / 'contrast.tsv'
    rows = [('center', c, 0.5) for c in near] + [('near', c, v) for c, v in near.items()] + \
        [('far', c, v) for c, v in far.items()]
    path.write_text('contrast\treading\tchange\tblock_low\tblock_high\n'
                    + ''.join(f'{c}\t{r}\t{_cells(v)}\n' for r, c, v in rows))
    tables = {'contrast': str(path)}
    if by_flank:
        tables['by_flank'] = str(tmp_path / 'by_flank.tsv')
        Path(tables['by_flank']).write_text('contrast\treading\tflank\tchange\tblock_low\tblock_high\n' + ''.join(
            f'{c}\tnear\t{f}\t{_cells(v)}\n' for f, vals in by_flank.items() for c, v in vals.items()))
    job = SimpleNamespace(label='group', error='', facts={}, tables=tables)
    return rs.readings(record, [], [job]), job


def _page(items, job, record=RECORD):
    result = SimpleNamespace(name='made_up', record=record, readings=items, errors=[], jobs={'group': job}, depth={})
    recs, forks, _ = measure_page.records(result, [])
    return page.finalize(recs, forks)


def test_measure_card_counts_the_same_forks_as_the_result(tmp_path, monkeypatch):
    from test_result_file import _fake
    record = {**RECORD, '_path': 'm.yaml', 'recipe': 'm.py', 'summary': {'table': 'summary', 'columns': ['v']}}
    rows = [dict(contrast='B vs A', reading=k, change=v) for k, v in [('center', .5), ('near', .4), ('far', -.2)]]
    _fake(tmp_path, monkeypatch, {'m': record}, lambda m, l: {'v': 1}, tables=lambda m, l: {'contrast': rows})
    out = api.measure('m')
    assert out.status == '0 problems, 1 open fork'
    assert out.status in out.card().splitlines()[0] and out.status in out.text.splitlines()[0]
    assert out.forks[0]['id'] == 'F1'


def test_basis_columns_only_show_their_own_intervals():
    row = dict(change=3, block_low=2, block_high=4, flank_bp=500, share=0.5, share_low=0.3, share_high=0.7)
    assert rs.basis_text(row, 'change', {'basis': ['flank_bp', 'share']}) == (
        'block interval 2 to 4; flank_bp 500; share 0.5 (interval 0.3 to 0.7)')


def test_rows_read_alike_open_no_fork(tmp_path):
    items, job = _items(tmp_path, {'B vs A': 0.4, 'C vs A': 0.1}, {'B vs A': 0.3, 'C vs A': 0.05})
    assert items[2]['fork_reads']['reads'] is None and _page(items, job)[1] == []


def test_a_direction_that_differs_on_a_row_opens_a_fork(tmp_path):
    items, job = _items(tmp_path, {'B vs A': 0.4, 'C vs A': 0.1}, {'B vs A': 0.3, 'C vs A': -0.2})
    assert items[2]['fork_reads']['reads'] == ('contrast=C vs A higher', 'contrast=C vs A lower')
    recs, forks = _page(items, job)
    assert len(forks) == 1 and forks[0]['choose_by'].startswith('near for a question')
    said = {r['key']: r['conclusion'] for r in recs}
    assert [said[k] for k in forks[0]['readings']] == ['contrast=C vs A higher', 'contrast=C vs A lower']
    assert page.status([], forks) == '0 problems, 1 open fork'


def test_zero_against_a_change_opens_a_fork_and_a_missing_value_does_not(tmp_path):
    items, _ = _items(tmp_path, {'B vs A': 0.4}, {'B vs A': 0})
    assert items[2]['fork_reads']['reads'] == ('higher', 'unchanged')        # one row: no row name needed
    items, _ = _items(tmp_path, {'B vs A': 0.4, 'C vs A': 0.1}, {'B vs A': -0.3, 'C vs A': ''})
    assert items[2]['fork_reads']['reads'] == ('contrast=B vs A higher', 'contrast=B vs A lower')   # C left out


def test_rows_in_another_order_open_one_fork_for_the_order(tmp_path):
    items, job = _items(tmp_path, {'B vs A': 0.4, 'C vs A': 0.1, 'D vs A': 0.2},
                        {'B vs A': 0.1, 'C vs A': 0.3, 'D vs A': 0.2})
    assert items[2]['fork_reads']['reads'] is None
    recs, forks = _page(items, job)
    assert len(forks) == 1 and forks[0]['by'].endswith('order of the rows')
    said = [r['conclusion'] for r in recs if r['key'] in forks[0]['readings']]
    assert said == ['contrast=B vs A > contrast=D vs A > contrast=C vs A',
                    'contrast=C vs A > contrast=D vs A > contrast=B vs A']


def test_compare_and_a_group_table_use_one_rule():
    assert rs.fork_differences({'x': 0.2, 'y': 0.1}, {'x': 0.1, 'y': 0.0}) == (['y'], None)
    assert rs.fork_differences({'x': 0.2, 'y': None}, {'x': 0.1, 'y': -1}) == ([], None)
    assert rs.fork_differences({'x': 0.2, 'y': 0.1}, {'x': 0.1, 'y': 0.3})[1] == (('x', 'y'), ('y', 'x'))


def test_a_level_per_map_opens_no_fork_on_the_measure_page(tmp_path):
    """Levels with no neutral value (one per map) have no direction, and the order of the maps is no change: compare
    reads their change and opens the fork there."""
    record = {**RECORD, 'readings': {**RECORD['readings'], 'change': False}}
    path = tmp_path / 'contrast.tsv'
    path.write_text('contrast\treading\tchange\n' + ''.join(
        f'{c}\t{r}\t{v}\n' for r, vals in (('center', (1, 1)), ('near', (2.0, 3.0)), ('far', (5.0, 4.0)))
        for c, v in zip(('m1', 'm2'), vals)))
    job = SimpleNamespace(label='group', error='', facts={}, tables={'contrast': str(path)})
    assert rs.readings(record, [], [job])[2]['fork_reads'] is None


def test_the_direction_is_read_by_the_interval_where_the_row_gives_one(tmp_path):
    """Two intervals across 0 are one state whatever the signs of the values; a rise whose interval clears 0 against
    one across 0 is another."""
    items, _ = _items(tmp_path, {'B vs A': (0.2, -0.1, 0.5)}, {'B vs A': (-0.1, -0.3, 0.1)})
    assert items[2]['fork_reads']['reads'] is None
    items, _ = _items(tmp_path, {'B vs A': (0.2, 0.1, 0.3)}, {'B vs A': (0.2, -0.1, 0.5)})
    assert items[2]['fork_reads']['reads'] == ('higher', 'interval across 0')
    assert rs.fork_differences({'x': (0.2, (0.1, 0.3))}, {'x': (0.1, (-0.1, 0.3))}) == (['x'], None)


def test_two_readings_that_agree_on_every_row_are_one_row(tmp_path):
    items, job = _items(tmp_path, {'B vs A': (0.4, 0.1, 0.7), 'C vs A': 0.1}, {'B vs A': (0.3, 0.2, 0.4), 'C vs A': 0.05})
    recs, forks = _page(items, job)
    one = [r for r in recs if 'reading=far' in r['label']]
    assert forks == [] and len(one) == 1 and 'reading=near' in one[0]['label']
    assert '0.4' in one[0]['value'] and '0.3' in one[0]['value']             # both readings' values on the one row
    items, job = _items(tmp_path, {'B vs A': 0.4, 'C vs A': 0.1}, {'B vs A': 0.3, 'C vs A': -0.2})
    far = [r for r in _page(items, job)[0] if 'reading=far' in r['label']]       # apart where a row differs,
    assert len(far) == 1


def test_the_flank_row_says_whether_its_direction_holds_at_every_width(tmp_path):
    across = {'table': 'by_flank', 'column': 'change', 'by': 'flank', 'at': 500, 'where': {'reading': 'near'},
              'of': {'column': 'change', 'where': {'reading': 'near'}}, 'answers': 'w', 'direction': True}
    record = {**RECORD, 'outputs': {'contrast': {'file': 'contrast.tsv'}, 'by_flank': {'file': 'by_flank.tsv'}},
              'readings': {**RECORD['readings'], 'across': [across]}}
    rs.check_record(record)          # raises on a declaration it does not take
    near, far = {'B vs A': (0.2, 0.1, 0.3), 'C vs A': 0.1}, {'B vs A': -0.3, 'C vs A': -0.1}
    widths = {60: {'B vs A': (0.3, 0.2, 0.4), 'C vs A': 0.2}, 500: {'B vs A': (0.2, -0.1, 0.5), 'C vs A': 0.1}}
    items, job = _items(tmp_path, near, far, record, widths)
    row = next(r for r in _page(items, job, record)[0] if r['label'].startswith('change rows reading=near'))
    assert 'differs by flank' in row['basis'] and 'interval across 0 at 500' in row['basis']
    widths[500]['B vs A'] = (0.2, 0.1, 0.5)
    items, job = _items(tmp_path, near, far, record, widths)
    row = next(r for r in _page(items, job, record)[0] if r['label'].startswith('change rows reading=near'))
    assert 'differs by flank' not in row['basis'] and 'every flank' in row['basis']
