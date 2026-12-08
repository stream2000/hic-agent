"""The reason an empty cell is empty (a declared why_empty column) dsignals not name a row; a reading read on some rows of
its base (`where` on the beside reading only) is set side by side with those rows by name."""
from types import SimpleNamespace

from hicrun import result as rs


def test_a_why_empty_reason_does_not_name_the_row():
    rows = [{'sample': s, 'condition': c, 'contact': k, 'signal': v,
             'signal_why_empty': '', 'alternate_why_empty': 'no background available'
             if k == 'trans' else ''}
            for (s, c), v0 in ((('a1', 'A'), 1.0), (('a2', 'A'), 2.0), (('b1', 'B'), 3.0))
            for k, v in (('cis', v0), ('trans', v0 / 4))]
    record = {'name': 'm', 'summary': {'table': 't', 'columns': ['signal']},
              'readings': {'main': {'column': 'signal', 'answers': 'main', 'why_empty': 'signal_why_empty'},
                           'beside': [{'column': 'alternate', 'answers': 'alternate', 'why_empty': 'alternate_why_empty'}]}}
    line = rs.reading_value(rs.readings(record, rows, [])[0])[0]    # the declared reason columns (_why_columns)
    assert 'why_empty' not in line and '#1' not in line and 'contact=trans b1 0.75' in line, line   # rows named, by condition


def test_a_beside_reading_on_some_rows_of_its_base_is_paired_with_those_rows(tmp_path):
    def jobs(flip=False):
        out = []
        for s, v0, w in (('wt', 2.0, 0.5), ('mut', 1.5, -0.6 if flip else 0.6)):
            path = tmp_path / f'{s}-{flip}.tsv'
            rows = [(c, v, w if c.endswith(':across') else '')
                    for c, v in (('blk:across', v0), ('blk:left', v0 / 2), ('blk:core', v0 / 3))]
            path.write_text('class\toe\tstrength\n' + ''.join(f'{c}\t{v}\t{x}\n' for c, v, x in rows))
            out.append(SimpleNamespace(label=s, error='', tables={'classes': str(path)}))
        return out
    record = {'name': 'm', 'summary': {'table': 't', 'columns': []}, 'outputs': {'classes': {'file': 'classes.tsv'}},
              'readings': {'change': True, 'main': {'column': 'oe', 'table': 'classes', 'answers': 'o/e'},
                           'beside': [{'column': 'strength', 'table': 'classes', 'where': {'class': '*:across'},
                                       'answers': 's', 'differs_by': 'background'}]}}
    items = rs.readings(record, [], jobs())
    assert (items[1]['paired'], items[1]['opposite']) == (2, [])          # wt and mut, each on its across row
    items = rs.readings(record, [], jobs(flip=True))
    assert items[1]['paired'] == 2 and len(items[1]['opposite']) == 1
    assert 'opposite sign to oe in 1 of 2 rows' in rs.reading_value(items[1])[1]
