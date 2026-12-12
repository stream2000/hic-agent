"""A reading over pairs of maps (sample_a, sample_b) is printed map by map: the matrix in clustered order up to twelve
maps, the clustered order and the maps least like the others above that."""
import itertools
from types import SimpleNamespace

from hicrun import api, measure_page, page, result


def _call(tmp_path, names, value):
    table = tmp_path / 'scc.tsv'
    lines = ['sample_a\tsample_b\tchrom\tscc']
    for a, b in itertools.combinations(names, 2):
        lines += [f'{a}\t{b}\tchr1\t0.5', f'{a}\t{b}\tALL\t{value(a, b)}']
    table.write_text('\n'.join(lines) + '\n')
    spec = {'per': 'group', 'outputs': {'scc': {'file': 'scc.tsv'}},
            'readings': {'main': {'column': 'scc', 'table': 'scc', 'where': {'chrom': 'ALL'}, 'answers': 'per pair'}}}
    result.check_record(spec)
    job = SimpleNamespace(label='group', tables={'scc': table}, error='', facts={})
    call = api.MeasureResult('m', spec, {}, {}, {'group': job}, tmp_path,
                             dataset=SimpleNamespace(samples=lambda: []))
    call.readings = result.readings(spec, [], [job])
    columns = {}
    rows, forks, _ = measure_page.records(call, [], columns)
    return rows, forks, columns


def test_pairs_of_a_few_maps_are_a_matrix_with_alike_maps_side_by_side(tmp_path):
    group = {'a1': 'A', 'b1': 'B', 'a2': 'A', 'b2': 'B'}
    rows, forks, columns = _call(tmp_path, list(group), lambda a, b: 0.95 if group[a] == group[b] else 0.80)
    matrix = [r for r in rows if r['section'] != 'readings']
    heading = matrix[0]['section']
    order = list(columns[heading][1:-1])
    assert sorted(order) == sorted(group) and len({group[o] for o in order[:2]}) == 1
    assert [r['label'] for r in matrix] == order
    first = matrix[0]
    assert first['value'] == '—' and first['cells'][order[1]][0] == '0.95' and first['cells'][order[2]][0] == '0.8'
    text = '\n'.join(page.result_lines('', page.layout(rows, forks), rows, forks, columns))
    assert f'| map | {" | ".join(order)} |' in text
    # the reading's own row stays, every pair by value
    assert any(r['section'] == 'readings' and r['value'].startswith('6 rows; by value') for r in rows)


def test_pairs_of_many_maps_give_the_clustered_order_and_the_maps_least_like_the_others(tmp_path):
    names = [f'm{i:02d}' for i in range(14)]
    rows, _, columns = _call(tmp_path, names,
                             lambda a, b: 0.6 if 'm13' in (a, b) else 0.95 if int(a[1:]) % 2 == int(b[1:]) % 2 else 0.85)
    assert not columns
    line = next(r for r in rows if r['label'] == 'scc, map by map')['value']
    order = line.split('): ', 1)[1].split('; ')[0].split(', ')
    assert sorted(order) == names
    evens = [i for i, n in enumerate(order) if n != 'm13' and int(n[1:]) % 2 == 0]
    assert evens == list(range(evens[0], evens[0] + 7))         # the even maps side by side
    assert line.split('least like the others (mean with them): ')[1].startswith('m13 0.6')
