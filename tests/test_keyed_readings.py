"""Behaviors for comparisons of declared row keys and their accompanying readings."""
import csv
from types import SimpleNamespace

import pytest

from hicrun import api, comparison


def _table(path, rows):
    with path.open('w', newline='') as handle:
        writer = csv.DictWriter(handle, list(rows[0]), delimiter='\t')
        writer.writeheader()
        writer.writerows(rows)
    return str(path)


def _result(tmp_path, record, rows, **kwargs):
    tmp_path.mkdir(exist_ok=True)
    _table(tmp_path / 'values.tsv', rows)
    return api.MeasureResult('contacts', record, {}, {}, kwargs.pop('jobs', {}), tmp_path, **kwargs)


RECORD = {
    'name': 'contacts', 'per': 'sample',
    'summary': {'table': 'summary', 'columns': ['region', 'signal', 'background', 'show']},
    'outputs': {'summary': {'file': 'summary.tsv', 'id_columns': ['region']}},
    'readings': {'main': {'column': 'signal', 'where': {'show': 'yes'}, 'answers': 'signal'},
                 'beside': [{'column': 'background', 'where': {'show': 'yes'}, 'answers': 'background',
                             'differs_by': 'normalization'}]},
}


@pytest.mark.parametrize(('flags', 'where'), [(('no', 'yes'), None), (('no', 'no'), {'region': 'expanded'})])
def test_expanded_key_keeps_both_samples_if_triggered_or_requested(tmp_path, flags, where):
    rows = [{'sample': sample, 'region': region, 'signal': value, 'background': value + .5, 'show': show}
            for sample, expanded, flag in zip(('wt', 'ko'), (1.5, 1.6), flags)
            for region, value, show in [('core', 1, 'yes'), ('expanded', expanded, flag)]]
    result = _result(tmp_path, RECORD, rows)
    ds = SimpleNamespace(samples=lambda: [SimpleNamespace(name=s, condition=s) for s in ('wt', 'ko')])
    _, groups = comparison._keyed_values(result, 'signal', where, None, ds, 'wt', ['ko'], None)
    key = (('region', 'expanded'),)
    assert groups[key] == {'wt': 1.5, 'ko': 1.6}
    beside = RECORD['readings']['beside'][0]
    by, _ = comparison._key_values(result, beside, 'background', key, where, groups[key])
    assert by == {'wt': 2, 'ko': 2.1}



def test_single_key_can_report_an_ambiguous_beside_table(tmp_path):
    scoped = {'region': 'only'}
    record = {**RECORD, 'readings': {
        'main': {'column': 'signal', 'answers': 'signal'},
        'beside': [{'column': 'background', 'table': 'parts', 'answers': 'background',
                    'differs_by': 'normalization'}]},
        'outputs': {**RECORD['outputs'], 'parts': {'file': 'parts.tsv'}}}
    jobs = {}
    for sample in ('wt', 'ko'):
        path = _table(tmp_path / f'{sample}.tsv', [{'part': 'autosomes', 'background': 1},
                                                   {'part': 'X', 'background': 2}])
        jobs[sample] = SimpleNamespace(label=sample, error='', tables={'parts': path})
    result = _result(tmp_path / 'result', record,
                     [{'sample': s, 'signal': v, **scoped} for s, v in [('wt', 1), ('ko', 2)]], jobs=jobs)
    out = api.CompareResult(None, [], {'value': 'signal'})
    comparison._compare_beside(api.run_job, out, result, None, 'signal', {}, None)
    assert 'parts.tsv' in out.not_compared['background']
    assert not out.beside



def test_the_page_limit_retry_preserves_the_comparison_options(tmp_path, monkeypatch):
    import hicrun
    from test_compare_yardstick_and_pairs import _registry
    from hicrun.run import JobResult

    ds = _registry(tmp_path)
    rows = [{'sample': sample.name, 'region': f'region-{i}', 'signal': 2 if sample.condition == 'wt' else 8,
             'show': 'yes'} for sample in ds.samples() for i in range(comparison.COMPARE_PAGE_ROWS + 1)]
    result = _result(tmp_path / 'result', RECORD, rows)
    calls = []

    def compare_job(measure, label, recipe, inputs, params, refs, **kwargs):
        from math import log2
        calls.append((params, inputs))
        values = {row['condition']: row['value'] for row in inputs['rows']}
        effect = log2(values['ko'] / values['wt']) if params['effect_kind'] == 'log2_ratio' else values['ko'] - values['wt']
        comparison = _table(tmp_path / 'comparison.tsv', [{'contrast': 'ko vs wt', 'effect': effect, 'primary': 'True'}])
        units = _table(tmp_path / 'units.tsv', inputs['rows'])
        return JobResult(label, tmp_path, {'comparison': comparison, 'units': units}, {}, {}, [], 0, False)

    monkeypatch.setattr(api, 'run_job', compare_job)
    monkeypatch.setattr(api.config, 'work', lambda: tmp_path / 'work')
    options = dict(reference='wt', conditions=['ko'], effect_kind='log2_ratio', units='samples',
                   strata=None, within='batch', samples=ds.samples(), label='retry')
    with pytest.raises(api.MeasureError) as error:
        hicrun.compare(result, ds, **options)
    call = str(error.value).split('`')[1]
    retry = eval(call, {'hic': hicrun, 'result': result, 'ds': ds})
    assert float(retry.rows[0]['effect']) == 2
    assert retry.design['unit_source'] == 'samples' and retry.design['within'] == 'batch'
    assert retry.design['strata_field'] == 'batch' and calls[0][0]['within']
    assert retry.folder.name.startswith('retry-')
    with pytest.raises(api.MeasureError) as error:
        hicrun.compare(result, ds, **{**options, 'within': None})
    call = str(error.value).split('`')[1]
    unstratified = eval(call, {'hic': hicrun, 'result': result, 'ds': ds})
    assert unstratified.design['strata_field'] is None



def test_either_trans_share_compares_the_other_by_its_table_keys(tmp_path):
    record = {**RECORD,
              'outputs': {**RECORD['outputs'], 'endpoints': {'id_columns': ['region'], 'file': 'endpoints.tsv'},
                          'long': {'id_columns': ['region', 'band'], 'file': 'long.tsv'}},
              'readings': {
                  'main': {'column': 'signal', 'answers': 'signal'},
                  'also': [{'column': 'trans_fraction', 'table': 'endpoints', 'answers': 'over all contacts'}],
                  'beside': [{'column': 'trans_over_long_cis', 'table': 'long', 'where': {'band': 'long'},
                              'of': 'trans_fraction', 'differs_by': 'denominator', 'answers': 'over long cis'}]}}
    jobs = {}
    for sample, all_share, long_share in [('wt', .2, .5), ('ko', .3, .4)]:
        endpoints = _table(tmp_path / f'{sample}-all.tsv',
                           [{'region': 'x', 'trans_fraction': all_share}, {'region': 'y', 'trans_fraction': .9}])
        long = _table(tmp_path / f'{sample}-long.tsv',
                      [{'region': 'x', 'band': 'long', 'trans_over_long_cis': long_share},
                       {'region': 'x', 'band': 'short', 'trans_over_long_cis': .9}])
        jobs[sample] = SimpleNamespace(label=sample, error='', tables={'endpoints': endpoints, 'long': long})
    result = _result(tmp_path / 'result', record, [{'sample': 'wt', 'region': 'x', 'signal': 1}], jobs=jobs)
    ds = SimpleNamespace(samples=lambda: [SimpleNamespace(name=s, condition=s) for s in ('wt', 'ko')])
    expected = {'trans_fraction': {'wt': .2, 'ko': .3}, 'trans_over_long_cis': {'wt': .5, 'ko': .4}}
    for main, side in [('trans_fraction', 'trans_over_long_cis'), ('trans_over_long_cis', 'trans_fraction')]:
        _, groups = comparison._keyed_values(result, main, {'region': 'x'}, None, ds, 'wt', ['ko'], None)
        (key, actual), = groups.items()
        assert actual == expected[main]
        page = api.CompareResult(None, [], {'value': main})
        reruns, *_ = comparison._compare_beside_plan(page, result, main, keyed=True)
        (_, reading, differs, source, column, _), = reruns
        assert differs == 'denominator' and column == side
        by, _ = comparison._key_values(source, reading, column, key)
        assert by == expected[side]



def test_equal_depth_uses_projected_means_and_names_first_draw_readings(tmp_path):
    from hicrun import maps
    from hicrun import result as rs

    record = {**RECORD, 'primary_depth': 'equal_depth',
              'outputs': {**RECORD['outputs'], 'parts': {'file': 'parts.tsv', 'id_columns': ['region']}},
              'readings': {**RECORD['readings'],
                           'beside': [*RECORD['readings']['beside'],
                                      {'column': 'contrast', 'table': 'parts', 'answers': 'local contrast',
                                       'differs_by': 'background'}],
                           'across': [{'column': 'signal', 'table': 'parts', 'by': 'width', 'at': 1,
                                       'of': {'column': 'signal', 'where': {'show': 'yes'}}, 'answers': 'by width'}]}}

    def rows(s, b):
        return [{'sample': sample, 'region': region, 'signal': v, 'background': w, 'show': 'yes'}
                for sample, v, w in [('wt', 1, 1), ('ko', s, b)] for region in ('core', 'wide')]

    def branch(name, draw_rows, difference):
        jobs = {}
        for sample, contrast in [('wt', 1), ('ko', 1 + difference)]:
            part = _table(tmp_path / f'{name}-{sample}.tsv',
                          [{'region': 'core', 'width': 1, 'contrast': contrast, 'signal': contrast}])
            jobs[sample] = SimpleNamespace(label=sample, error='', tables={'parts': part})
        return _result(tmp_path / name, record, draw_rows, jobs=jobs)

    full = rows(1.1, 1)
    draw1, draw2 = rows(1.3, .8), rows(.9, 1.4)
    branches = [branch('draw1', draw1, -.2), branch('draw2', draw2, .4)]
    maps.merge_equal(full, [draw1, draw2], RECORD['summary']['columns'], id_columns=['region'])
    values = _result(tmp_path / 'result', record, full, equal_depth=branches)
    out = api.CompareResult(None, [], {'value': 'signal_equal_depth'})
    planned, across_source, _, across = comparison._compare_beside_plan(out, values, 'signal_equal_depth', keyed=True, multiple=True)
    key = (('region', 'core'),)
    effects = {}
    for name, reading, _, source, column, _ in planned:
        by, _ = comparison._key_values(source, reading, column, key)
        effects[name] = by['ko'] - by['wt']
    assert effects['background at equal depth'] == pytest.approx(.1)
    assert effects['contrast at equal depth (draw 1 of 2)'] == pytest.approx(-.2)
    assert across_source is branches[0] and across[0]['_depth_draw'] == 'draw 1 of 2'

    readings = rs.readings(record, full, [], equal=(draw1, list(branches[0].jobs.values())), draws=2)
    items = {item['column']: item for item in readings if item['role'] != 'across' and item.get('depth') == 'equal'}
    assert items['signal']['projection'] and items['background']['projection']
    for c in ('signal', 'background'):
        assert [float(v) for key, v in items[c]['rows'] if ('sample', 'ko') in key] == pytest.approx([1.1, 1.1])
    assert items['contrast']['depth_draw'] == 'draw 1 of 2'
    assert min(float(v) for _, v in items['contrast']['rows']) == pytest.approx(.8)


def test_a_key_blank_on_every_row_is_one_key_and_blank_on_some_is_refused(tmp_path):
    record = {'name': 'contacts', 'per': 'sample', 'summary': {'table': 'summary', 'columns': ['region', 'signal']},
              'outputs': {'summary': {'file': 'summary.tsv', 'id_columns': ['region']}},
              'readings': {'main': {'column': 'signal', 'answers': 'signal'}}}
    ds = SimpleNamespace(samples=lambda: [SimpleNamespace(name=s, condition=s) for s in ('wt', 'ko')])
    blank = _result(tmp_path / 'blank', record, [{'sample': 'wt', 'region': '', 'signal': 1},
                                                  {'sample': 'ko', 'region': '', 'signal': 2}])
    _, groups = comparison._keyed_values(blank, 'signal', None, None, ds, 'wt', ['ko'], None)
    assert groups == {(): {'wt': 1, 'ko': 2}}
    some = _result(tmp_path / 'some', record, [{'sample': 'wt', 'region': 'a', 'signal': 1},
                                                {'sample': 'ko', 'region': '', 'signal': 2}])
    with pytest.raises(api.MeasureError, match='empty declared row key'):
        comparison._keyed_values(some, 'signal', None, None, ds, 'wt', ['ko'], None)
