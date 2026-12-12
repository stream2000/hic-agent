"""The call's result file (RESULT.md) is rendered from structure kept where it is found: the measure's declared
readings (main and beside as rows of one section, a sign that differs from the main reading's an inline fact), its
declared problems, its auto rules (the choice, and a validity problem when the rule fell back), problems carried from
an input, and compare's beside readings. A malformed definition field is refused by name. None of it changes a job."""
import csv
import json
import statistics

import pytest
import yaml

import hicrun
from types import SimpleNamespace

from hicrun import api, config, maps, result as rs, runlog
import importlib

describe_mod = importlib.import_module('hicrun.describe')
from hicrun.data import Sample
from hicrun.run import JobResult


def _registry(tmp_path, n=2):
    samples = {}
    for i, cond in enumerate(['wt'] * n + ['ko'] * n):
        name = f'{cond}{i}'
        (tmp_path / f'{name}.mcool').write_text('m')
        samples[name] = {'condition': cond, 'unit': name,
                         'files': {'mcool': {'path': str(tmp_path / f'{name}.mcool'), 'resolutions': {5000: {}}}}}
    reg = tmp_path / 'd.yaml'
    reg.write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'hg38', 'samples': samples}))
    return hicrun.dataset(str(reg))


def _map_depth_record():
    """Distinct cutoffs so tests can tell the asset's rule from a built-in number."""
    return {'name': 'map_depth', 'recipe': 'map_depth.py', 'parameters': {
        'min_contacts': {'default': 723, 'type': 'int', 'level': 'locked'},
        'min_fraction': {'default': 0.625, 'type': 'float', 'level': 'locked'}}}


def _fake(tmp_path, monkeypatch, records, summary, facts=None, tables=None):
    """Fake jobs: summary(measure, label) gives the summary row, facts(measure, label) the facts, tables(measure,
    label) {table: [rows]} more tables. Returns the jobs seen."""
    seen = []

    def fake_run_many(jobs, cores_per_job=1):
        out = []
        for j in jobs:
            seen.append(j)
            folder = tmp_path / 'jobs' / f'{j["measure"]}-{j["label"]}-{len(seen)}'
            folder.mkdir(parents=True)
            if j['measure'] == 'map_depth':
                (folder / 'depth.tsv').write_text('total_contacts\tcis_contacts\tcis_share\tmap_resolution_bp\n'
                                                  '100\t100\t1\t5000\n')
                (folder / 'chroms.tsv').write_text('chrom\tcis_contacts\nchr1\t100\n')
                out.append(JobResult(j['label'], folder, {'depth': str(folder / 'depth.tsv'),
                                                          'chroms': str(folder / 'chroms.tsv')}, {}, {}, [], 0, False))
                continue
            paths = {}
            for name, rows in {'summary': [{'sample': j['label'], **summary(j['measure'], j['label'])}],
                               **((tables or (lambda m, l: {}))(j['measure'], j['label']))}.items():
                p = folder / f'{name}.tsv'
                with p.open('w', newline='') as h:
                    w = csv.DictWriter(h, fieldnames=list(rows[0]), delimiter='\t')
                    w.writeheader()
                    w.writerows(rows)
                paths[name] = str(p)
            out.append(JobResult(j['label'], folder, paths, {}, (facts or (lambda m, l: {}))(j['measure'], j['label']),
                                 [], 0, False))
        return out

    records = {**records, 'map_depth': _map_depth_record()}
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', records[name]))
    monkeypatch.setattr(maps, '_map_uris', lambda ds, samples, res, convert, draw=None, carried=False: (
        {s.name: f'{tmp_path}/{s.name}.mcool::/resolutions/5000' for s in samples}, [], []))
    monkeypatch.setattr(api, 'run_many', fake_run_many)
    monkeypatch.setattr(Sample, 'weight_notes', lambda self, *a, **k: [])
    monkeypatch.setattr(config, 'work', lambda: tmp_path / 'work')
    return seen


def _record(name, columns, **extra):
    return {'name': name, 'recipe': f'{name}.py', 'per': 'sample', '_path': f'{name}.yaml',
            'inputs': {'map': 'the map', 'track': 'optional: a track'},
            'parameters': {'resolution': {'default': 5000, 'type': 'int', 'level': 'question', 'source': 's'},
                           **extra.pop('parameters', {})},
            'summary': {'table': 'summary', 'columns': columns}, 'outputs': {'summary': {'file': 'summary.tsv'}}, **extra}


def test_readings_main_and_beside_and_a_declared_problem(tmp_path, monkeypatch, capsys):
    ds = _registry(tmp_path)
    record = _record('frac', ['A', 'A_without', 'off_axis'],
                     readings={'main': {'column': 'A', 'answers': 'share of A bins'},
                               'beside': [{'column': 'A_without', 'answers': 'the same without flagged'}]},
                     problems=[{'kind': 'validity', 'when': 'off_axis > 0', 'object': 'arms', 'count': 'off_axis',
                                'means': 'E1 may not be the A/B pattern there', 'action': 'axis=gc'}])
    off = {'wt0': 3, 'wt1': 0, 'ko2': 5, 'ko3': 0}
    _fake(tmp_path, monkeypatch, {'frac': record},
          lambda m, l: {'A': 0.4, 'A_without': 0.38, 'off_axis': off[l]})
    r = hicrun.measure('frac', ds)
    assert [x['role'] for x in r.readings] == ['main', 'beside']
    assert [v for _, v in r.readings[0]['rows']] == ['0.4'] * 4
    declared = [p for p in r.problems if p['kind'] == 'validity']
    assert len(declared) == 1 and (declared[0]['n'], declared[0]['of']) == (2, 4)
    assert declared[0]['items'][0] == 'ko2' and declared[0]['action'] == 'axis=gc'


def test_a_criterion_the_job_computed_reaches_the_result_once_with_its_numbers_merged(tmp_path, monkeypatch):
    """A job's `on_these_data` sentences are on the result page once (not again under an `also` reading); sentences
    that differ only in their numbers are one, the number as its range."""
    ds = _registry(tmp_path)
    record = _record('frac', ['A', 'A_without'],
                     readings={'main': {'column': 'A', 'answers': 'share of A bins'},
                               'also': [{'column': 'A_without', 'answers': 'another comparison'}]})
    said = {'wt0': ['the two readings agree.', 'only wt0 is coarse.', 'share 94.9% of the total.'],
            'wt1': ['the two readings agree.', 'share 94.6% of the total.'],
            'ko2': ['the two readings agree.', 'share 94.8% of the total.'], 'ko3': ['the two readings agree.']}
    _fake(tmp_path, monkeypatch, {'frac': record}, lambda m, l: {'A': 0.4, 'A_without': 0.38},
          facts=lambda m, l: {'on_these_data': said[l]})
    text = hicrun.measure('frac', ds).text
    assert text.count('the two readings agree.') == 1 and text.count('only wt0 is coarse.') == 1
    assert 'share 94.6 to 94.9% of the total.' in text and '94.8%' not in text


def test_a_change_of_the_other_sign_in_a_beside_reading_is_an_inline_fact_not_a_problem(tmp_path, monkeypatch):
    """Two rows of the other sign, with nothing to judge a direction by: the beside row says so in its third column
    and names the rows; no problem, no fork, nothing in the heading."""
    ds = _registry(tmp_path, n=1)
    record = _record('profile', ['center'], per='sample',
                     outputs={'summary': {'file': 'summary.tsv'}, 'contrast': {'file': 'contrast.tsv'}},
                     readings={'change': True,
                               'main': {'table': 'contrast', 'column': 'change', 'where': {'reading': 'vs_flanks'}},
                               'beside': [{'table': 'contrast', 'column': 'change', 'where': {'reading': 'center'},
                                           'answers': 'against the genome', 'differs_by': 'background'}]})
    _fake(tmp_path, monkeypatch, {'profile': record}, lambda m, l: {'center': 1},
          tables=lambda m, l: {'contrast': [{'set': 's', 'reading': 'vs_flanks', 'change': 0.09},
                                            {'set': 's', 'reading': 'center', 'change': -0.05}]})
    r = hicrun.measure('profile', ds)
    assert [p['object'] for p in r.problems] == ['one unit a condition']      # one map a condition: no other problem
    (row,) = [x for x in r.text.splitlines() if 'reading=center' in x and 'opposite sign' in x]
    assert 'ko1, wt0' in row
    assert (r.folder / 'sign_differs.tsv').exists()


def test_an_auto_rule_is_a_choice_with_what_it_chose(tmp_path, monkeypatch):
    ds = _registry(tmp_path)
    auto = {'rule': 'per arm the vector that follows genes best', 'source': 's', 'needs': ['genes']}
    record = _record('eig', ['A'], inputs={'map': 'the map', 'genes': 'optional: genes'},
                     parameters={'axis': {'default': 'auto', 'choices': ['auto', 'E1', 'gc'], 'level': 'convention',
                                          'source': 's', 'auto': auto, 'decision': 'the A/B axis'}})
    rs.check_record(record)
    facts = {'wt0': {'axis': {'chosen': {'E1': 40, 'E2': 2}, 'of': 'arms', 'table': 'axes.tsv'}},
             'wt1': {'axis': {'chosen': {'E1': 42}, 'of': 'arms', 'table': 'axes.tsv'}},
             'ko2': {'axis': {'chosen': {'E1': 42}, 'of': 'arms'}},
             'ko3': {'axis': {'chosen': {'E1': 42}, 'of': 'arms'}}}
    seen = _fake(tmp_path, monkeypatch, {'eig': record}, lambda m, l: {'A': 0.4},
                 facts=lambda m, l: {'choices': facts[l]} if m == 'eig' else {})
    r = hicrun.measure('eig', ds)
    (rule,) = [c for c in r.choices if c['param'] == 'axis']
    assert rule['how'] == 'rule' and 'E2 in 2' in rule['text'] and rs.is_decision(rule)
    assert all(j['params']['axis'] == 'auto' for j in seen if j['measure'] == 'eig')      # the job key is unchanged


def test_a_reading_summary_names_every_condition_and_up_to_eight_rows_every_row():
    """The reading's value on the page: every condition of the call appears with its value (a condition in the middle
    of the range is not left out), and a reading of up to eight rows names each row."""
    value = lambda rows: rs.reading_value(rs.readings({'name': 'm', 'readings': {'main': {'column': 'v', 'answers': 'x'}}},
                                                      rows, [])[0])[0]
    stages = ['Fib', 'Spg', 'LZ', 'PD', 'RS', 'Sperm']
    line = value([{'condition': c, 'v': v} for c, v in zip(stages, [0.194, 0.15, 0.09, 0.118, 0.0659, 0.0362])])
    assert all(c in line for c in stages) and all(str(v) in line for v in (0.194, 0.09, 0.0362))
    rows = [{'condition': c, 'sample': f'{c}_{i}', 'v': v} for c, n in (('WT', 5), ('KO', 2), ('DKO', 2))
            for i, v in zip(range(n), [2.34, 2.6, 2.7, 2.84, 3.01])]
    assert all(c in value(rows) for c in ('WT', 'KO', 'DKO'))
    sites = [{'condition': c, 'sample': f'{c}_{i}', 'site_set': site, 'v': base + i}
             for c in ('WT', 'KO') for site, base in [('A', 1), ('B', 21)] for i in range(4)]
    line = value(sites)
    assert line.count('1 to 4 (4 rows') == line.count('21 to 24 (4 rows') == 2
    assert line.count('site_set=A') == line.count('site_set=B') == 2
    seven = [{'analysis': a, 'v': v} for a, v in zip('abcdefg', [0.39, 0.14, -0.005, 0.2, 0.3, 0.1, -0.2])]
    assert all(f'analysis={a}' in value(seven) for a in 'abcdefg')


def _fake_compare_job(tmp_path, monkeypatch, ci=None):
    """compare's job faked: the effect is the difference of the condition means; `ci` {value: (low, high)} adds its
    interval to the row."""
    calls = []

    def fake_run_job(measure, label, recipe, inputs, params, refs, cores=1, context=None):
        calls.append(params['value_name'])
        rows = inputs['rows']
        mean = lambda c: statistics.mean(r['value'] for r in rows if r['condition'] == c)
        folder = tmp_path / 'cmp' / f'{label}-{len(calls)}'
        folder.mkdir(parents=True)
        low, high = (ci or {}).get(params['value_name'], ('', ''))
        (folder / 'comparison.tsv').write_text('contrast\ttest\tprimary\teffect\tp\tp_floor\tq_bh\tci_low\tci_high\n'
                                               f'ko vs wt\trank_sum\tTrue\t{mean("ko") - mean("wt")}\t0.1\t0.1\t0.1'
                                               f'\t{low}\t{high}\n')
        (folder / 'units.tsv').write_text('unit\tvalue\n')
        return JobResult(label, folder, {'comparison': str(folder / 'comparison.tsv'), 'units': str(folder / 'units.tsv')},
                         {}, {}, [], 0, False)

    monkeypatch.setattr(api, 'run_job', fake_run_job)
    return calls


def test_compare_reruns_the_readings_declared_beside_and_points_to_the_others(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=3)
    record = _record('frac', ['A', 'B', 'C'], readings={'main': {'column': 'A', 'answers': 'a'},
                                                        'beside': [{'column': 'B', 'answers': 'b', 'differs_by': 'x'},
                                                                   {'column': 'C', 'answers': 'something else'}]})
    values = {'wt0': (1, 5, 9), 'wt1': (1, 5, 9), 'wt2': (1, 5, 9), 'ko3': (2, 4, 1), 'ko4': (2, 4, 1), 'ko5': (2, 4, 1)}
    _fake(tmp_path, monkeypatch, {'frac': record}, lambda m, l: dict(zip('ABC', values[l])))
    calls = _fake_compare_job(tmp_path, monkeypatch)
    frac = hicrun.measure('frac', ds)
    out = hicrun.compare(frac, ds, reference='wt')
    assert calls == ['A', 'B'] and out.design['value'] == 'A' and set(out.beside) == {'B'}
    assert not out.problems and out.text.count('opposite sign to A') == 1          # a sign is a fact, not a fork
    # C is not compared (no differs_by): its row gives the call that compares it
    (hint,) = [x for x in out.text.splitlines() if x.startswith('| C |')]
    assert "value='C'" in hint and out.result_path.read_text() == out.text


def test_compare_reads_a_beside_reading_of_another_reading_from_its_table_rows(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=3)
    record = _record('reg', ['inside', 'outside'],
                     outputs={'summary': {'file': 'summary.tsv'}, 'bands': {'file': 'bands.tsv'}},
                     readings={'main': {'column': 'inside', 'answers': 'a'},
                               'beside': [{'column': 'outside', 'answers': 'pooled'},
                                          {'column': 'rate', 'table': 'bands', 'where': {'low_bp': 0}, 'of': 'outside',
                                           'answers': 'near', 'differs_by': 'pooled or split by distance'}]})
    rs.check_record(record)
    up = lambda l: l.startswith('ko')
    _fake(tmp_path, monkeypatch, {'reg': record}, lambda m, l: {'inside': 2 if up(l) else 1, 'outside': 5 if up(l) else 6},
          tables=lambda m, l: {'bands': [{'low_bp': 0, 'rate': 3 if up(l) else 2}, {'low_bp': 100, 'rate': 1}]})
    calls = _fake_compare_job(tmp_path, monkeypatch)
    reg = hicrun.measure('reg', ds)
    assert not reg.problems
    main = hicrun.compare(reg, ds, reference='wt')
    assert calls == ['inside'] and not main.beside
    # neither is a second reading of `inside`: a hint each; a reading with a row filter gets no call that would fail
    hints = {x.split(' | ')[0]: x for x in main.text.splitlines() if x.startswith('| ') and 'not compared' in x}
    assert set(hints) == {'| outside', '| rate rows low_bp=0'}
    assert "value='outside'" in hints['| outside'] and 'compare(' not in hints['| rate rows low_bp=0']
    assert 'bands.tsv' in hints['| rate rows low_bp=0']
    out = hicrun.compare(reg, ds, value='outside', reference='wt')
    assert calls[1:] == ['outside', 'rate'] and set(out.beside) == {'rate rows low_bp=0'} and not out.problems
    assert 'opposite sign to outside' in out.text


def test_compare_takes_every_reading_beside_the_compared_one_with_what_each_differs_by(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=3)
    record = _record('loops', ['scaled', 'oe', 'scaled_near', 'oe_near', 'other'],
                     readings={'main': {'column': 'scaled', 'answers': 'a'},
                               'beside': [{'column': 'oe', 'answers': 'b', 'differs_by': 'background'},
                                          {'column': 'scaled_near', 'answers': 'c', 'differs_by': 'distance'},
                                          {'column': 'oe_near', 'answers': 'd', 'differs_by': 'distance', 'of': 'oe'},
                                          {'column': 'other', 'answers': 'e'}]})
    rs.check_record(record)
    up = lambda l: l.startswith('ko')
    _fake(tmp_path, monkeypatch, {'loops': record},
          lambda m, l: {'scaled': 2 if up(l) else 1, 'oe': 1 if up(l) else 2, 'scaled_near': 3 if up(l) else 1,
                        'oe_near': 1 if up(l) else 3, 'other': 5})
    calls = _fake_compare_job(tmp_path, monkeypatch)
    res = hicrun.measure('loops', ds)
    out = hicrun.compare(res, ds, value='oe', reference='wt')
    assert calls == ['oe', 'scaled', 'scaled_near', 'oe_near'] and set(out.beside) == {'scaled', 'scaled_near', 'oe_near'}
    assert out.differs_by == {'scaled': 'background', 'scaled_near': 'background; distance', 'oe_near': 'distance'}
    assert not out.problems
    rows = {x.split(',')[0][2:]: x.rstrip(' |').rsplit(' | ', 1)[1] for x in out.text.splitlines()
            if x.startswith('| ') and ', ko vs wt |' in x}
    assert rows == {'scaled (differs by background)': 'opposite sign to oe',
                    'scaled_near (differs by background; distance)': 'opposite sign to oe',
                    'oe_near (differs by distance)': 'same sign'}
    assert '| other | not compared' in out.text


def test_a_malformed_definition_field_is_refused_by_name():
    base = _record('m', ['A'])
    for bad, field in ((dict(readings={'main': {'answers': 'x'}}), 'readings.main'),
                       (dict(primary_depth='equal'), 'primary_depth'),
                       (dict(comparison_check='../other'), 'comparison_check'),
                       (dict(problems=[{'kind': 'validity', 'when': 'A >> 1', 'object': 'o', 'means': 'm',
                                        'action': 'a'}]), 'problems[0].when'),
                       (dict(parameters={'axis': {'default': 'auto', 'auto': {'rule': 'r', 'needs': ['contrast']}}}),
                        'parameters.axis.auto.needs'),
                       (dict(readings={'main': {'column': 'A'}, 'beside': [{'column': 'B', 'of': 'Z', 'differs_by': 'x'}]}),
                        'readings.beside[0].of'),
                       (dict(readings={'main': {'column': 'A'}, 'beside': [{'column': 'B', 'of': 'A'}]}),
                        'readings.beside[0].of'),
                       (dict(readings={'main': {'column': 'A'}, 'beside': [
                           {'column': 'B', 'of': 'C', 'differs_by': 'x'}, {'column': 'C', 'of': 'B', 'differs_by': 'y'}]}),
                        'comes back to itself')):
        with pytest.raises(rs.AssetError, match=field.replace('[', r'\[').replace(']', r'\]')):
            rs.check_record({**base, **bad, 'parameters': {**base['parameters'], **bad.get('parameters', {})}})
    assert rs.check_record(dict(base, readings={'main': {'column': 'A'}})) is not None


def test_the_definition_page_lists_decisions_and_readings(monkeypatch):
    record = _record('eig', ['A'], inputs={'map': 'm', 'genes': 'optional: g'},
                     readings={'main': {'column': 'A', 'answers': 'share of A'},
                               'beside': [{'column': 'B', 'answers': 'other', 'differs_by': 'flagged'}]},
                     robust='old sentence',
                     parameters={'axis': {'default': 'auto', 'auto': {'rule': 'follows genes', 'needs': ['genes'],
                                                                      'fallback': 'E1'}, 'decision': 'the A/B axis'}})
    record['title'] = 'E'
    monkeypatch.setattr(describe_mod.catalog, 'get', lambda name: ('measure', record))
    page = describe_mod.describe('eig', detail=True)
    assert 'follows genes' in page and 'the A/B axis' in page and 'share of A' in page and 'other' in page


def test_a_decision_a_job_could_not_read_says_so_on_its_choices_line():
    from hicrun import result as rs

    class Job:
        def __init__(self, facts):
            self.facts = facts

    record = {'name': 'feature_association', 'parameters': {
        'baseline_column': {'default': 'reference_mean', 'decision': 'Whether the starting value is held fixed.'}}}
    missing = {'not_read': {'baseline_column': "x has no column 'reference_mean'"}}
    every = rs.param_choices(record, {'baseline_column': 'reference_mean'}, {}, {}, [], jobs=[Job(missing), Job(missing)])
    assert every[0]['not_read'] == "x has no column 'reference_mean'"
    some = rs.param_choices(record, {'baseline_column': 'reference_mean'}, {}, {}, [], jobs=[Job(missing), Job({})])
    assert some[0]['not_read'] and '1 of 2' in some[0]['text']
    read = rs.param_choices(record, {'baseline_column': 'reference_mean'}, {}, {}, [], jobs=[Job({})])
    assert 'not read' not in read[0]['text'] and 'not_read' not in read[0]

def test_a_declared_problem_prints_its_facts_on_the_rows_where_it_holds(tmp_path, monkeypatch):
    ds = _registry(tmp_path)
    record = _record('eig', ['A', 'off', 'gap'],
                     problems=[{'kind': 'validity', 'when': 'off > 0', 'object': 'regions', 'count': 'off',
                                'facts': ['gap'], 'means': 'the axis matters there', 'action': 'axis=genes'}])
    row = {'wt0': (3, 0.02), 'wt1': (0, 0.9), 'ko2': (5, 0.41), 'ko3': (0, 0.8)}
    _fake(tmp_path, monkeypatch, {'eig': record}, lambda m, l: {'A': 0.4, 'off': row[l][0], 'gap': row[l][1]})
    p = [x for x in hicrun.measure('eig', ds).problems if x['kind'] == 'validity'][0]
    assert 'gap 0.02 to 0.41.' in p['text'] and '0.9' not in p['text']     # wt1, ko3: the condition does not hold
    with pytest.raises(rs.AssetError, match=r'problems\[0\]\.facts'):
        rs.check_record(dict(record, problems=[dict(record['problems'][0], facts=['nope'])]))


def _range_row(p, ref, cond):
    return {'contrast': 'ko vs wt', 'p': p, 'values': json.dumps({'reference': ref, 'condition': cond})}


@pytest.mark.parametrize('p', ['', '0.333333'])
def test_comparison_shows_unit_values_against_the_reference_range_even_with_p(p):
    ref, cond = [0.641, 0.788], [0.759, 0.9]
    text = rs.reference_range_text(_range_row(p, ref, cond), 'wt')
    assert all(str(value) in text for value in [*ref, *cond])
    assert 'inside' in text and 'above' in text
    text = rs.reference_range_text(_range_row(p, [1.0], [0.5, 1.0]), 'wt')
    assert 'below' in text and 'equal' in text
    assert not rs.reference_range_text({'contrast': 'ko vs wt', 'p': p}, 'wt')


def _depth_record(main, methods=()):
    return {'name': 'm', 'per': 'group', 'methods': list(methods),
            'outputs': {t: {'file': f'{t}.tsv', 'columns': {}} for t in ('summary', 'items')},
            'summary': {'table': 'summary', 'columns': []},
            'readings': {'change': True, 'main': {'answers': 'main', **main}}}


def test_a_depth_dependent_measure_reads_its_main_at_equal_depth_with_full_depth_beside():
    full = [{'sample': 'group', 'contrast': 'k vs w', 'd': 190, 'd_low': 150, 'd_high': 230}]
    drawn = [{'sample': 'x-equal-depth-s0', 'contrast': 'k vs w', 'd': 120, 'd_low': 90, 'd_high': 150}]
    jobs = [SimpleNamespace(label='group', error='', tables={})]
    eq = [SimpleNamespace(label='x-equal-depth-s0', error='', tables={})]
    record = {**_depth_record({'column': 'd'}), 'primary_depth': 'equal_depth'}
    items = rs.readings(record, full, jobs, equal=(drawn, eq))
    assert items[0]['rows'][0][1] == 120 and items[0]['depth'] == 'equal'
    assert items[-1]['name'] == 'd at full depth' and items[-1]['depth'] == 'full'
    plain = rs.readings(_depth_record({'column': 'd'}, methods=[rs.DEPTH_NOTE]), full, jobs, equal=(drawn, eq))
    assert plain[0]['rows'][0][1] == 190 and plain[-1]['name'] == 'd at equal depth'


def test_the_run_log_header_is_written_once(tmp_path):
    p = tmp_path / 'RUNLOG.md'
    runlog._start(p)
    with p.open('a') as h:            # a second call opened before the first wrote: its position is 0, the file is not
        runlog._start(p)
        h.write('1 line\n')
    runlog._start(p)
    assert p.read_text().count('# Run log') == 1
