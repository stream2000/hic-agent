"""The call's result file (RESULT.md) is rendered from structure kept where it is found: the measure's declared
readings (main and beside, with a sign check for changes), its declared problems, its auto rules (the choice, and a
validity problem when the rule fell back), problems carried from an input, and compare's beside readings. A malformed
definition field is refused by name. None of it changes a job."""
import csv
import json
import statistics
from pathlib import Path

import pytest
import yaml

import hicrun
from hicrun import api, config, result as rs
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

    records = {**records, 'map_depth': {'name': 'map_depth', 'recipe': 'map_depth.py', 'parameters': {}}}
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', records[name]))
    monkeypatch.setattr(api, '_map_uris', lambda ds, samples, res, draw=None, carried=False: (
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
    assert 'Main: A' in r.text and 'Beside: A_without' in r.text


def test_a_criterion_the_job_computed_is_printed_under_the_main_reading(tmp_path, monkeypatch):
    ds = _registry(tmp_path)
    record = _record('frac', ['A', 'A_without'],
                     readings={'main': {'column': 'A', 'answers': 'share of A bins'},
                               'beside': [{'column': 'A_without', 'answers': 'the same without flagged'}]})
    said = {'wt0': ['the two readings agree.', 'only wt0 is coarse.', 'share 94.9% of the total.'],
            'wt1': ['the two readings agree.', 'share 94.6% of the total.'],
            'ko2': ['the two readings agree.', 'share 94.8% of the total.'], 'ko3': ['the two readings agree.']}
    _fake(tmp_path, monkeypatch, {'frac': record}, lambda m, l: {'A': 0.4, 'A_without': 0.38},
          facts=lambda m, l: {'on_these_data': said[l]})
    lines = hicrun.measure('frac', ds).text.splitlines()
    main = next(i for i, x in enumerate(lines) if x.startswith('Main: A'))
    assert lines[main + 1] == 'On these data: the two readings agree.'
    # sentences that differ only in their numbers are one, the number as its range over the jobs that wrote it
    share = next(x for x in lines if x.startswith('On these data') and 'share' in x)
    assert share.startswith('On these data (') and share.endswith('): share 94.6 to 94.9% of the total.')
    assert sorted(share[len('On these data ('):share.index(')')].split(', ')) == ['ko2', 'wt0', 'wt1']
    assert set(lines[main + 2:main + 4]) == {'On these data (wt0): only wt0 is coarse.', share}
    assert lines[main + 4].startswith('Beside: A_without')


def test_a_criterion_is_printed_once_under_the_main_reading_not_under_an_also_reading(tmp_path, monkeypatch):
    ds = _registry(tmp_path)
    record = _record('frac', ['A', 'A_without'],
                     readings={'main': {'column': 'A', 'answers': 'share of A bins'},
                               'also': [{'column': 'A_without', 'answers': 'another comparison'}]})
    _fake(tmp_path, monkeypatch, {'frac': record}, lambda m, l: {'A': 0.4, 'A_without': 0.38},
          facts=lambda m, l: {'on_these_data': ['the two readings agree.']})
    assert hicrun.measure('frac', ds).text.count('On these data: the two readings agree.') == 1


def test_a_change_of_the_other_sign_in_a_beside_reading_is_a_problem(tmp_path, monkeypatch):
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
    flips = [p for p in r.problems if p['kind'] == 'depends on choice']
    assert len(flips) == 1 and (flips[0]['n'], flips[0]['of']) == (2, 2)     # one row per sample, both flipped
    assert 'until then a sign here is no direction under either reading' in flips[0]['action']   # no spread


def test_an_auto_rule_is_a_choice_and_its_fallback_a_validity_problem(tmp_path, monkeypatch):
    ds = _registry(tmp_path)
    auto = {'rule': 'per arm the vector that follows genes best', 'source': 's', 'needs': ['genes'], 'fallback': 'E1'}
    record = _record('eig', ['A'], inputs={'map': 'the map', 'genes': 'optional: genes'},
                     parameters={'axis': {'default': 'auto', 'choices': ['auto', 'E1', 'gc'], 'level': 'convention',
                                          'source': 's', 'auto': auto, 'decision': 'the A/B axis'}})
    rs.check_record(record)
    facts = {'wt0': {'axis': {'chosen': {'E1': 40, 'E2': 2}, 'of': 'arms', 'table': 'axes.tsv'}},
             'wt1': {'axis': {'chosen': {'E1': 42}, 'of': 'arms', 'table': 'axes.tsv'}},
             'ko2': {'axis': {'chosen': 'E1', 'fallback': True, 'reason': 'no gene table'}},
             'ko3': {'axis': {'chosen': {'E1': 42}, 'of': 'arms'}}}
    seen = _fake(tmp_path, monkeypatch, {'eig': record}, lambda m, l: {'A': 0.4},
                 facts=lambda m, l: {'choices': facts[l]} if m == 'eig' else {})
    r = hicrun.measure('eig', ds)
    rule = [c for c in r.choices if c['param'] == 'axis']
    assert {c['how'] for c in rule} == {'fallback', 'rule'}
    assert any('E2 in 2' in c['text'] for c in rule)
    fallback = [p for p in r.problems if p['kind'] == 'validity' and p['object'] == 'axis']
    assert len(fallback) == 1 and fallback[0]['items'] == ['ko2'] and 'genes=' in fallback[0]['action']
    assert all(j['params']['axis'] == 'auto' for j in seen if j['measure'] == 'eig')      # the job key is unchanged


def test_problems_follow_the_input_and_merge_by_kind_and_object(tmp_path, monkeypatch):
    ds = _registry(tmp_path)
    up = _record('up', ['off'], problems=[{'kind': 'validity', 'when': 'off > 0', 'object': 'arms', 'count': 'off',
                                           'means': 'm', 'action': 'axis=gc'}])
    down = _record('down', ['s'], inputs={'map': 'the map', 'track': 'a track'})
    _fake(tmp_path, monkeypatch, {'up': up, 'down': down}, lambda m, l: {'off': 1, 's': 2})
    e1 = hicrun.measure('up', ds)
    s = hicrun.measure('down', ds, track=e1)
    carried = [p for p in s.problems if p['object'] == 'arms']
    assert len(carried) == 1 and carried[0]['from'] == ['input track (up)']
    assert carried[0]['n'] == 4 and 'From input track (up)' in s.text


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


def test_compare_takes_the_main_reading_and_compares_its_forks_only(tmp_path, monkeypatch):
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
    flips = [p for p in out.problems if p['kind'] == 'depends on choice']
    assert len(flips) == 1 and flips[0]['object'] == 'B'                 # C has the other sign too, but is no fork
    assert 'beside B (differs by x)' in out.text and 'beside C' not in out.text
    assert 'Other readings' not in out.text and out.result_path.read_text() == out.text   # no line for non-forks


def test_compare_reads_a_fork_of_another_reading_from_its_table_rows(tmp_path, monkeypatch):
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
    assert not [p for p in reg.problems if p['kind'] == 'depends on choice']
    main = hicrun.compare(reg, ds, reference='wt')
    assert calls == ['inside'] and not main.beside and 'outside' not in main.text
    out = hicrun.compare(reg, ds, value='outside', reference='wt')
    assert calls[1:] == ['outside', 'rate'] and set(out.beside) == {'rate rows low_bp=0'}
    flips = [p for p in out.problems if p['kind'] == 'depends on choice']
    assert len(flips) == 1 and 'pooled or split by distance' in flips[0]['means']
    assert 'beside rate rows low_bp=0 (differs by pooled or split by distance)' in out.text


def test_compare_takes_the_whole_fork_tree_with_the_choices_on_the_way(tmp_path, monkeypatch):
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
    flips = {p['object'] for p in out.problems if p['kind'] == 'depends on choice'}
    assert flips == {'scaled', 'scaled_near'} and 'other' not in out.text.split('## Result')[1]


def test_a_malformed_definition_field_is_refused_by_name():
    base = _record('m', ['A'])
    for bad, field in ((dict(readings={'main': {'answers': 'x'}}), 'readings.main'),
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
    assert 'Decisions in this measure' in page and 'follows genes' in page and 'the A/B axis' in page
    assert 'Main reading: A' in page and 'Read beside it: B' in page and 'old sentence' not in page


def test_short_and_readable_values_a_label_and_one_finding_per_form():
    from hicrun import result as rs
    # a parameter with no default that the call sets is listed, with "default None"
    record = {'name': 'm', 'parameters': {'flank_bp': {'default': None}, 'resolution': {'default': None}}}
    changed = {'flank_bp': {'default': None, 'value': 500000}, 'resolution': {'default': None, 'value': 5000}}
    choices = rs.param_choices(record, {'flank_bp': 500000, 'resolution': 5000}, changed,
                               {'flank_bp': 500000, 'resolution': 5000}, [])
    assert [c['text'] for c in choices] == ['flank_bp = 500000 (your value; default None)',
                                            'resolution = 5000 (your value; default None)']
    # rows of one job are told apart by the columns that differ between them, not by the job's name
    keys = [(('job', 'group'), ('set', 'A'), ('reading', 'center')), (('job', 'group'), ('set', 'B'), ('reading', 'center'))]
    assert list(rs._labels(keys).values()) == ['set=A', 'set=B']
    assert list(rs._labels([(('job', 's1'),), (('job', 's2'),)]).values()) == ['s1', 's2']
    # one finding per sample that differs only in its numbers: one text with each number's range
    merged = rs.same_text_merged(['null off centre (perm_z_mean A-to-B -1.72) on chr7', 'null off centre (perm_z_mean '
                                  'A-to-B -1.10) on chr7', 'another finding'])
    assert merged == ['null off centre (perm_z_mean A-to-B -1.72 to -1.10) on chr7', 'another finding']



def test_a_decision_a_job_could_not_read_says_so_on_its_choices_line():
    from hicrun import result as rs

    class Job:
        def __init__(self, facts):
            self.facts = facts

    record = {'name': 'feature_association', 'parameters': {
        'baseline_column': {'default': 'reference_mean', 'decision': 'Whether the starting value is held fixed.'}}}
    missing = {'not_read': {'baseline_column': "x has no column 'reference_mean'"}}
    every = rs.param_choices(record, {'baseline_column': 'reference_mean'}, {}, {}, [], jobs=[Job(missing), Job(missing)])
    assert every[0]['text'].endswith("(default; a decision: hic describe feature_association --detail); not read: x has "
                                     "no column 'reference_mean'")
    assert every[0]['not_read'] == "x has no column 'reference_mean'"
    some = rs.param_choices(record, {'baseline_column': 'reference_mean'}, {}, {}, [], jobs=[Job(missing), Job({})])
    assert some[0]['text'].endswith("not read: x has no column 'reference_mean' (in 1 of 2 jobs)")
    read = rs.param_choices(record, {'baseline_column': 'reference_mean'}, {}, {}, [], jobs=[Job({})])
    assert 'not read' not in read[0]['text'] and 'not_read' not in read[0]

def test_method_flags_of_many_samples_are_one_problem_counting_samples(tmp_path):
    class Job:
        notes, error, tables = [], '', {}

        def __init__(self, label, z):
            self.label = label
            self.facts = {'method_flags': {'objects_not_independent': [f'off-centre null (perm_z_mean {z}): check the axis']}}

    record = {'name': 'm', 'summary': {'columns': ['p']}}
    jobs = {s: Job(s, z) for s, z in (('a', '-1.72'), ('b', '-1.10'), ('c', '+1.40'))}
    result = api.MeasureResult('m', record, {}, {}, jobs, tmp_path)
    api._findings(result, [], [], [], {}, {}, {}, [], None, [], {}, 0, 'registry')
    flag = [p for p in result.problems if p['kind'] == 'validity']
    assert len(flag) == 1 and (flag[0]['n'], flag[0]['of'], flag[0]['unit']) == (3, 3, 'samples')
    assert flag[0]['text'] == 'off-centre null (perm_z_mean -1.72 to +1.40): check the axis.'


def test_a_comparison_with_two_units_a_side_says_where_each_value_lies_against_the_reference_range(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=2)
    record = _record('frac', ['A'], readings={'main': {'column': 'A', 'answers': 'a'}})
    values = {'wt0': 0.641, 'wt1': 0.788, 'ko2': 0.759, 'ko3': 0.9}
    _fake(tmp_path, monkeypatch, {'frac': record}, lambda m, l: {'A': values[l]})

    def fake_run_job(measure, label, recipe, inputs, params, refs, cores=1, context=None):
        rows = inputs['rows']
        side = lambda c: [r['value'] for r in rows if r['condition'] == c]
        folder = tmp_path / 'cmp'
        folder.mkdir(parents=True, exist_ok=True)
        vals = json.dumps({'reference': side('wt'), 'condition': side('ko')}).replace('"', '""')
        (folder / 'comparison.tsv').write_text(
            'contrast\ttest\tprimary\tn_reference\tn_condition\teffect\tp\tp_floor\tq_bh\tvalues\n'
            f'ko vs wt\tno test (n <= 2 on a side)\tTrue\t2\t2\t0.115\t\t0.333\t\t"{vals}"\n')
        (folder / 'units.tsv').write_text('unit\tvalue\n')
        return JobResult(label, folder, {'comparison': str(folder / 'comparison.tsv'), 'units': str(folder / 'units.tsv')},
                         {}, {}, [], 0, False)

    monkeypatch.setattr(api, 'run_job', fake_run_job)
    out = hicrun.compare(hicrun.measure('frac', ds), ds, reference='wt')
    assert ('  values: reference wt 0.641, 0.788 (range 0.641 to 0.788); ko 0.759 inside it, 0.9 above it'
            in out.text.splitlines())


def test_a_declared_problem_prints_its_facts_on_the_rows_where_it_holds(tmp_path, monkeypatch):
    ds = _registry(tmp_path)
    record = _record('eig', ['A', 'off', 'gap'],
                     problems=[{'kind': 'depends on choice', 'when': 'off > 0', 'object': 'regions', 'count': 'off',
                                'facts': ['gap'], 'means': 'the axis matters there', 'action': 'axis=genes'}])
    row = {'wt0': (3, 0.02), 'wt1': (0, 0.9), 'ko2': (5, 0.41), 'ko3': (0, 0.8)}
    _fake(tmp_path, monkeypatch, {'eig': record}, lambda m, l: {'A': 0.4, 'off': row[l][0], 'gap': row[l][1]})
    p = [x for x in hicrun.measure('eig', ds).problems if x['kind'] == 'depends on choice'][0]
    assert 'gap 0.02 to 0.41.' in p['text'] and '0.9' not in p['text']     # wt1, ko3: the condition does not hold
    with pytest.raises(rs.AssetError, match=r'problems\[0\]\.facts'):
        rs.check_record(dict(record, problems=[dict(record['problems'][0], facts=['nope'])]))


def _range_row(p, ref, cond):
    return {'contrast': 'ko vs wt', 'p': p, 'values': json.dumps({'reference': ref, 'condition': cond})}


def test_a_comparison_without_a_test_places_each_value_against_the_reference_range():
    assert rs.reference_range_text(_range_row('', [0.641, 0.788], [0.759, 0.9]), 'wt') == (
        'values: reference wt 0.641, 0.788 (range 0.641 to 0.788); ko 0.759 inside it, 0.9 above it')
    assert rs.reference_range_text(_range_row('', [1.0], [0.5, 1.0]), 'wt') == (
        'values: reference wt 1 (one unit: no range); ko 0.5 below it, 1 equal to it')
    assert rs.reference_range_text(_range_row('0.04', [1.0, 2.0], [3.0, 4.0]), 'wt') == ''
    assert rs.reference_range_text({'contrast': 'ko vs wt', 'p': ''}, 'wt') == ''


@pytest.mark.parametrize('text', ['a\tb\n1\t2\n', 'a\tb\n1\t2', 'a\tb\n\n1\t\n\t2\n', 'a\tb\n"x\ty"\t2\n',
                                  'a\tb\r\n1\t2\r\n', 'a\n\n'])
def test_item_tables_read_as_csv_reads_them(tmp_path, text):
    """The fast tab split gives the rows csv.reader gives, and falls back to it on quotes and carriage returns."""
    import csv
    from hicrun import result as rs
    path = tmp_path / 't.tsv'
    path.write_text(text, newline='')
    with open(path, newline='') as handle:
        assert list(rs._tsv_rows(path)) == list(csv.reader(handle, delimiter='\t'))
