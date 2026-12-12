from types import SimpleNamespace

from hicrun import api, measure_page, result


def test_declared_key_pivots_values_without_changing_the_sample_labels(tmp_path):
    table = tmp_path / 'copies.tsv'
    table.write_text('sample\tcondition\tset\tcopy\tdip\n'
                     'early\tA\tanchors\tcopy1\t1\n'
                     'early\tA\tanchors\tcopy2\t2\n'
                     'late\tB\tanchors\tcopy2\t4\n'
                     'late\tB\tanchors\tcopy1\t3\n')
    spec = {'per': 'group', 'outputs': {'copies': {'file': 'copies.tsv',
            'id_columns': ['set', 'copy'],
            'side_by_side': {'key': 'copy', 'sample_labels': 'activity'}}},
            'readings': {'main': {'column': 'dip', 'table': 'copies'}}}
    result.check_record(spec)
    job = SimpleNamespace(label='group', tables={'copies': table}, error='', facts={})
    records = {'early': {'activity': {'copy1': 'active', 'copy2': 'active'}},
               'late': {'activity': {'copy1': 'inactive'}}}
    ds = SimpleNamespace(samples=lambda: [SimpleNamespace(name=n, record=r) for n, r in records.items()])
    call = api.MeasureResult('m', spec, {}, {}, {'group': job}, tmp_path, dataset=ds)
    call.readings = result.readings(spec, [], [job])
    columns = {}
    rows, _, _ = measure_page.records(call, [], columns)
    section = rows[0]['section']
    assert columns[section][1:-1] == ('copy1', 'copy2')
    assert [(r['value'], r['cells']['copy2'][0]) for r in rows] == [
        ('1 · active', '2 · active'), ('3 · inactive', '4')]
