"""A declared symmetric pair reading uses the selected rule for the matrix order and large-map summary."""
import itertools
from types import SimpleNamespace

import pytest

from hicrun import api, config, measure_page, page, result


def _install_rule(tmp_path, monkeypatch):
    """A different order and caption to check that pages use the selected assets, even without figures."""
    rules = tmp_path / 'rules'
    rules.mkdir()
    (rules / 'pair_matrix.py').write_text("""
METHOD = 'group by label'
RANKING = 'selected maps'


def clustered(names, value):
    return sorted(names)


def least_like(order, value):
    return [(order[0], value(order[0], order[1]))]
""")
    monkeypatch.setattr(config, 'assets', lambda: tmp_path)


def _call(tmp_path, names, value, enabled=True):
    table = tmp_path / 'scc.tsv'
    lines = ['sample_a\tsample_b\tchrom\tscc']
    for a, b in itertools.combinations(names, 2):
        lines += [f'{a}\t{b}\tchr1\t0.5', f'{a}\t{b}\tALL\t{value(a, b)}']
    table.write_text('\n'.join(lines) + '\n')
    spec = {'per': 'group', 'outputs': {'scc': {'file': 'scc.tsv'}},
            'readings': {'main': {'column': 'scc', 'table': 'scc', 'where': {'chrom': 'ALL'}, 'answers': 'per pair'}}}
    if enabled:
        spec['pair_matrix'] = True
    result.check_record(spec)
    job = SimpleNamespace(label='group', tables={'scc': table}, error='', facts={})
    call = api.MeasureResult('m', spec, {}, {}, {'group': job}, tmp_path,
                             dataset=SimpleNamespace(samples=lambda: []))
    call.readings = result.readings(spec, [], [job])
    columns = {}
    rows, forks, _ = measure_page.records(call, [], columns)
    return rows, forks, columns


@pytest.mark.parametrize('fields', [{'pair_matrix': 'true'}, {'pair_matrix': True, 'per': 'sample'},
                                    {'pair_matrix': True, 'per': 'group'}])
def test_matrix_declaration_requires_a_boolean_and_a_group_main_reading(fields):
    with pytest.raises(result.AssetError, match='pair_matrix'):
        result.check_record(fields)


def test_pair_columns_alone_do_not_declare_a_symmetric_similarity(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'assets', lambda: tmp_path)
    rows, _, columns = _call(tmp_path, ['a', 'b', 'c'], lambda a, b: 0.3, enabled=False)
    assert not columns and len(rows) == 1 and '0.3' in rows[0]['value']


def test_reversed_or_repeated_pairs_cannot_be_mirrored():
    def row(a, b, v):
        return (('sample_a', a), ('sample_b', b)), v

    for other in [row('b', 'a', .1), row('a', 'b', .1), row('b', 'b', .1)]:
        assert result.pair_matrix({'rows': [row('a', 'b', .9), other]}) is None


def test_pairs_of_a_few_maps_show_the_order_the_rule_gives(tmp_path, monkeypatch):
    _install_rule(tmp_path, monkeypatch)
    group = {'a1': 'A', 'b1': 'B', 'a2': 'A', 'b2': 'B'}
    rows, forks, columns = _call(tmp_path, list(group), lambda a, b: 0.95 if group[a] == group[b] else 0.80)
    matrix = [r for r in rows if r['section'] != 'readings']
    heading = matrix[0]['section']
    order = list(columns[heading][1:-1])
    assert order == ['a1', 'a2', 'b1', 'b2']
    assert [r['label'] for r in matrix] == order
    first = matrix[0]
    assert first['value'] == '—' and first['cells'][order[1]][0] == '0.95' and first['cells'][order[2]][0] == '0.8'
    text = '\n'.join(page.result_lines('', page.layout(rows, forks), rows, forks, columns))
    assert f'| map | {" | ".join(order)} |' in text
    # the reading's own row stays, every pair by value
    assert any(r['section'] == 'readings' and r['value'].startswith('6 rows; by value') for r in rows)


def test_pairs_of_many_maps_give_the_order_and_summary_of_the_selected_rule(tmp_path, monkeypatch):
    _install_rule(tmp_path, monkeypatch)
    names = [f'm{i:02d}' for i in range(14)]
    rows, _, columns = _call(tmp_path, names[::-1], lambda a, b: 0.6 if 'm13' in (a, b) else 0.95)
    assert not columns
    line = next(r for r in rows if r['label'] == 'scc, map by map')['value']
    assert line == f'14 maps, clustered order (group by label): {", ".join(names)}; selected maps: m00 0.95'
