"""When a call raises a problem, and how it is counted, carried and recorded: a problem is raised only where it can
change the reading (one unit a side, a resolution finer than the map, trans readings on cis-only weights, a p over
libraries, depth a measure does not say why it leaves alone); a declared problem counts its rows; a problem carried
from an input points to the input's result unless this call recounts it; every problem of the run is in
<work>/PROBLEMS.md once, from <work>/.problems.json, whatever the order the calls end in, nothing cut. Synthetic rows
and faked jobs only."""
import json
import multiprocessing
import statistics
from types import SimpleNamespace

import pytest
import yaml

import hicrun
from hicrun import api, measure_findings, measure_page, cli, config, design, maps, page, result as rs, runlog
from hicrun.run import JobResult

from test_given_sets import _two_maps
from test_result_file import _fake, _record, _registry


def _up_down(tmp_path, monkeypatch, off):
    ds = _registry(tmp_path)
    up = _record('up', ['off'], problems=[{'kind': 'left out', 'when': 'off > 0', 'object': 'arms', 'count': 'off',
                                           'means': 'the axis may not be the A/B pattern there',
                                           'action': 'axis=gc takes the GC axis'}])
    down = _record('down', ['s', 'off'], inputs={'map': 'the map', 'track': 'a track'},
                   problems=[{'kind': 'left out', 'when': 'off > 0', 'object': 'arms', 'count': 'off',
                              'means': 'the axis may not be the A/B pattern there', 'action': 'axis=gc'}])
    _fake(tmp_path, monkeypatch, {'up': up, 'down': down}, lambda m, l: {'off': off(m, l), 's': 2})
    return ds


def _no_unit_registry(tmp_path, n):
    samples = {}
    for i, cond in enumerate(['wt'] * n + ['ko'] * n):
        name = f'{cond}{i}'
        (tmp_path / f'{name}.mcool').write_text('m')
        samples[name] = {'condition': cond, 'files': {'mcool': {'path': str(tmp_path / f'{name}.mcool'),
                                                                 'resolutions': {5000: {}}}}}
    reg = tmp_path / 'd.yaml'
    reg.write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'hg38', 'samples': samples}))
    return hicrun.dataset(str(reg))


def _compare_job(tmp_path, monkeypatch, with_p):
    def fake_run_job(measure, label, recipe, inputs, params, refs, cores=1, context=None):
        rows = inputs['rows']
        mean = lambda c: statistics.mean(r['value'] for r in rows if r['condition'] == c)
        folder = tmp_path / 'cmp' / label
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'comparison.tsv').write_text(
            'contrast\ttest\tprimary\tn_reference\tn_condition\teffect\tp\tp_floor\tq_bh\n'
            f'ko vs wt\t{"rank_sum" if with_p else "no test (n <= 2 on a side)"}\tTrue\t2\t2\t'
            f'{mean("ko") - mean("wt")}\t{"0.1" if with_p else ""}\t0.1\t{"0.1" if with_p else ""}\n')
        (folder / 'units.tsv').write_text('unit\tvalue\n')
        return JobResult(label, folder, {'comparison': str(folder / 'comparison.tsv'), 'units': str(folder / 'units.tsv')},
                         {}, {}, [], 0, False)
    monkeypatch.setattr(api, 'run_job', fake_run_job)


# ------------------------------------------------------------------------------------------ when a problem is raised

def test_a_p_over_genes_with_one_unit_a_side_is_a_design_problem_and_two_units_a_side_none(tmp_path, monkeypatch):
    record = _record('genes', ['p', 'effect'], p_counts={'p': 'genes'})
    _fake(tmp_path, monkeypatch, {'genes': record}, lambda m, l: {'p': 0.01, 'effect': 0.3})
    one, two = tmp_path / 'one', tmp_path / 'two'
    one.mkdir()
    two.mkdir()
    assert [x for x in hicrun.measure('genes', _registry(one, n=1)).problems if x['kind'] == 'design']
    assert not [x for x in hicrun.measure('genes', _registry(two)).problems if x['kind'] == 'design']
    # the same rule on the design module: one sample a side gives one problem, two a side none
    samples = lambda n: [SimpleNamespace(condition=c, name=f'{c}{i}', unit_for=lambda units, u=f'{c}{i}': u, record={})
                         for c in ('wt', 'ko') for i in range(n)]
    rec = {'summary': {'columns': ['p_genes']}, 'p_counts': {'p_genes': 'genes'}}
    assert len(design.measure_problems(rec, 'm', samples(1), 'registry')) == 1
    assert design.measure_problems(rec, 'm', samples(2), 'registry') == []


def test_one_unit_a_condition_is_one_design_gate_merged_over_the_steps_that_raise_it():
    (g,) = design.one_unit_problems({'wt': ['a'], 'ko': ['b'], 'dko': ['c', 'd']})
    assert (g['kind'], g['object'], g['items'], g['n'], g['of']) == ('design', 'one unit a condition', ['wt', 'ko'], 2, 3)
    assert not design.one_unit_problems({'wt': ['a', 'b'], 'ko': ['c', 'd']}) and not design.one_unit_problems({'wt': ['a']})
    merged = rs.merge([{**g, 'from': [f'step {k}']} for k in ('depth', 'variance')])
    assert len(merged) == 1 and merged[0]['from'] == ['step depth', 'step variance']


def test_a_resolution_finer_than_the_map_is_a_problem_naming_each_map_and_the_unknown(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=1)
    record = _record('frac', ['A'], readings={'main': {'column': 'A', 'answers': 'a'}})
    _fake(tmp_path, monkeypatch, {'frac': record}, lambda m, l: {'A': 1.0})
    (p,) = [x for x in hicrun.measure('frac', ds, resolution=1000).problems if x['kind'] == 'resolution']
    assert (p['n'], p['of']) == (2, 2) and 'per-bin criterion for local features' in p['text']
    assert 'aggregate readings' in p['means']
    assert not [x for x in hicrun.measure('frac', ds, resolution=5000).problems if x['kind'] == 'resolution']
    finer, _ = maps.depth_status({'a': {'map_resolution_bp': ''}, 'b': {'map_resolution_bp': 5000}}, 1000, ['a', 'b'])
    assert finer == ['a', 'b']        # an unknown resolution is listed


def test_resolution_uses_the_depth_jobs_cutoffs_on_the_card_and_in_the_gate(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=1)
    seen = _fake(tmp_path, monkeypatch, {'frac': _record('frac', ['A'])}, lambda m, l: {'A': 1})
    result = hicrun.measure('frac', ds, resolution=1000)
    params = next(j['params'] for j in seen if j['measure'] == 'map_depth')
    labels = list(result.depth)
    for label, diff in zip(labels, (-0.001, 0)):
        result.depth[label].update(map_resolution_bp='', finest_examined_bp=5000,
                                   fraction_enough_at_finest_examined=params['min_fraction'] + diff)
    problem = maps.resolution_problem(result.depth, labels, 1000, 'd')
    assert problem['items'] == labels[:1] and problem['n'] == 1
    for text in (result.depth_line, problem['text']):
        assert f"{params['min_contacts']:,}" in text and f"{params['min_fraction'] * 100:g} %" in text


def test_homolog_rows_are_the_same_on_depth_and_downstream_calls(tmp_path):
    rows = {'a': 0, 'b': 13}
    jobs = {}
    for label, count in rows.items():
        path = tmp_path / f'{label}.tsv'
        path.write_text(f'homolog_contigs\thomolog_contacts\tlayer_bp\nX1,X2\t{count}\t5000\n')
        jobs[label] = SimpleNamespace(error=None, tables={'depth': path})
    jobs['failed'] = SimpleNamespace(error='no map')
    result = SimpleNamespace(record={}, readings=[], depth={}, jobs=jobs, name='map_depth',
                             dataset=SimpleNamespace(path=tmp_path / 'd.yaml'))
    direct, _, _ = measure_page.records(result, [])
    result.name = 'downstream'
    result.depth = {k: maps.depth_rows(j) for k, j in jobs.items()}
    downstream, _, _ = measure_page.records(result, [])
    assert direct == downstream and len(direct) == 2
    assert str(result.dataset.path) in direct[0]['value'] and str(result.dataset.path) not in direct[1]['value']


def test_aggregate_measures_keep_depth_line_without_raising_the_per_bin_resolution_problem(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=1)
    agg = _record('agg', ['A'], readings={'main': {'column': 'A', 'answers': 'a'}}, resolution_scope='aggregate')
    per_bin = _record('loc', ['A'], readings={'main': {'column': 'A', 'answers': 'a'}}, resolution_scope='per_bin')
    down = {'name': 'down', '_path': 'down.yaml', 'per': 'group', 'recipe': 'r.py', 'image': 'i',
            'inputs': {'tracks': 'per-sample tracks'},
            'outputs': {'summary': {'file': 'summary.tsv', 'columns': {'A': 'a'}}},
            'summary': {'table': 'summary', 'columns': ['A']}, 'parameters': {},
            'readings': {'main': {'column': 'A', 'answers': 'a'}}}
    _fake(tmp_path, monkeypatch, {'agg': agg, 'loc': per_bin, 'down': down}, lambda m, l: {'A': 1.0})
    r_agg = hicrun.measure('agg', ds, resolution=1000)
    assert not [x for x in r_agg.problems if x['kind'] == 'resolution']
    assert 'per-bin map resolution' in r_agg.depth_line and 'aggregate reading' in r_agg.depth_line
    r_down_agg = hicrun.measure('down', ds, tracks=r_agg)
    assert not [x for x in r_down_agg.problems if x['kind'] == 'resolution']
    assert 'aggregate reading' in r_down_agg.depth_line
    r_loc = hicrun.measure('loc', ds, resolution=1000)
    assert len([x for x in r_loc.problems if x['kind'] == 'resolution']) == 1
    r_down_loc = hicrun.measure('down', ds, tracks=r_loc)
    assert len([x for x in r_down_loc.problems if x['kind'] == 'resolution']) == 1
    with pytest.raises(rs.AssetError, match='resolution_scope'):
        rs.check_record({'name': 'bad', 'resolution_scope': 'other'})


def test_aggregate_windows_are_counted_without_a_resolution_gate(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=1)
    record = _record('pile', ['A', 'windows'], readings={'main': {'column': 'A', 'answers': 'a'}},
                     resolution_scope='aggregate', pools='windows')
    _fake(tmp_path, monkeypatch, {'pile': record}, lambda m, l: {'A': 1, 'windows': 12 if l.startswith('wt') else 25})
    result = hicrun.measure('pile', ds, resolution=1000)
    assert '12 to 25 windows per row (windows)' in result.text
    assert 'per-bin rule' not in result.text and 'Each value pools' not in result.text
    assert not any(p['kind'] == 'resolution' for p in result.problems)
    assert 'Depth:' not in result.text and 'aggregate reading' in (result.folder / 'CARD.md').read_text()


def test_beside_input_requires_a_known_input_and_complete_companion_rules():
    rule = {'measure': 'fixed', 'column': 'other', 'answers': 'fixed', 'given_answers': 'own'}
    spec = {'input': 'track', 'inherit': [], 'params': ['resolution'], 'sources': {'own': rule}}
    record = _record('strength', ['A'], readings={'main': {'column': 'A', 'answers': 'a'}}, beside_input=spec)
    rs.check_record(record)
    for change in ({'input': 'missing'}, {'params': ['typo']}, {'inherit': 'resolution'}, {'when': 'x'},
                   {'sources': {}}, {'sources': {'own': {}}}, {'sources': {'own': dict(rule, series='yes')}},
                   {'sources': {'own': dict(rule, column='A')}}):
        with pytest.raises(rs.AssetError, match='beside_input'):
            rs.check_record(dict(record, beside_input={**spec, **change}))


def test_the_resolution_at_full_and_at_equal_depth_is_one_problem(tmp_path, monkeypatch):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 50})
    r = api.measure('calls', ds, samples=['a', 'b'], resolution=1000)
    assert r.equal_depth
    res = [p for p in r.problems if p['kind'] == 'resolution']
    assert len(res) == 1 and 'the equal-depth branch' not in res[0]['from'] and (res[0]['n'], res[0]['of']) == (2, 2)


def test_cis_only_weights_are_a_choice_for_a_cis_measure_and_a_problem_for_a_trans_one(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=1)
    cis = _record('frac', ['A'], readings={'main': {'column': 'A', 'answers': 'a'}})
    trans = _record('tr', ['trans_share'], readings={'main': {'column': 'trans_share', 'answers': 'trans over all'}},
                    balanced_trans=True)
    _fake(tmp_path, monkeypatch, {'frac': cis, 'tr': trans}, lambda m, l: {'A': 1.0, 'trans_share': 0.2})
    weight = rs.problem('balance', 'genome-wide balancing', 'Genome-wide ICE did not converge for wt0, ko1 at 5 kb.',
                        'cis readings are balanced', 'another resolution= may converge', items=['wt0', 'ko1'])
    monkeypatch.setattr(maps, '_map_uris', lambda ds, samples, res, convert, draw=None, carried=False: (
        {s.name: f'{tmp_path}/{s.name}.mcool::/resolutions/5000' for s in samples}, [], [dict(weight)]))
    assert not rs.reads_balanced_trans(cis, {}) and rs.reads_balanced_trans(trans, {})
    # declared on some calls only: the conditions on its parameters, one holding is enough
    some = {'name': 'e', 'parameters': {'axis': {}, 'weight': {}},
            'balanced_trans': ['axis == trans and weight != NONE']}
    rs.check_record(some)
    assert rs.reads_balanced_trans(some, {'axis': 'trans', 'weight': 'weight'})
    assert not rs.reads_balanced_trans(some, {'axis': 'trans', 'weight': 'NONE'})
    assert not rs.reads_balanced_trans(some, {'axis': 'E1', 'weight': 'weight'})
    r = hicrun.measure('frac', ds, resolution=5000)
    assert not [p for p in r.problems if p['object'] == 'genome-wide balancing']
    assert any('wt0, ko1' in c['text'] for c in r.choices)
    t = hicrun.measure('tr', ds, resolution=5000)
    assert [p for p in t.problems if p['object'] == 'genome-wide balancing']


def test_compare_reports_units_only_when_a_p_rests_on_them_and_the_caller_left_units(tmp_path, monkeypatch):
    ds = _no_unit_registry(tmp_path, 2)
    record = _record('frac', ['A'], readings={'main': {'column': 'A', 'answers': 'a'}})
    _fake(tmp_path, monkeypatch, {'frac': record}, lambda m, l: {'A': 2 if l.startswith('ko') else 1})
    frac = hicrun.measure('frac', ds)
    units = lambda out: [p for p in out.problems if p['kind'] == 'design' and p['object'] == 'units']
    _compare_job(tmp_path, monkeypatch, with_p=False)
    assert not units(hicrun.compare(frac, ds, reference='wt', label='nop'))           # no p: nothing to overstate
    _compare_job(tmp_path, monkeypatch, with_p=True)
    first = hicrun.compare(frac, ds, reference='wt')
    (p,) = units(first)
    assert not rs.pointer(p)
    # a later comparison of the run points to the first one's result; its card keeps it whole
    later = hicrun.compare(frac, ds, reference='wt', label='later')
    (q,) = units(later)
    assert rs.pointer(q) and q['via'][0]['result'] == str(first.result_path)
    assert p['text'] in (later.folder / 'CARD.md').read_text()
    (again,) = units(hicrun.compare(frac, ds, reference='wt'))      # the same comparison never points to itself
    assert not rs.pointer(again)
    pooled = hicrun.compare(frac, ds, reference='wt', units='pooled', label='pooled')
    assert not units(pooled) and [c for c in pooled.choices if c['param'] == 'units']


def test_depth_on_a_measure_that_says_why_it_is_off_is_a_choice_not_a_problem(tmp_path, monkeypatch):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 50})
    record = api.catalog.get('calls')[1]
    record['depth_sensitive'] = {'draws': 0, 'source': 's', 'why_off': 'a ratio at fixed positions'}
    result = api.measure('calls', ds, samples=['a', 'b'])
    assert not [p for p in result.problems if p['kind'] == 'depth'] and not result.equal_depth
    assert len([c for c in result.choices if c['param'] == 'depth_draws']) == 1
    del record['depth_sensitive']['why_off']                        # no reason given: a problem
    again = api.measure('calls', ds, samples=['a', 'b'], label='again')
    assert [p for p in again.problems if p['kind'] == 'depth']


def test_pileup_depth_is_a_reading_at_any_ratio_and_only_without_a_draw(tmp_path, monkeypatch):
    spec = {'draws': 0, 'source': 's', 'reading': 'noise shifts the crossing'}
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 127, 'b': 10, 'c': 10, 'd': 11}, depth_sensitive=spec)
    for sample, high, ratio in [('a', 127, '12.7'), ('d', 11, '1.1'), ('c', 10, '1')]:
        full = api.measure('calls', ds, samples=[sample, 'b'])
        assert not [p for p in full.problems if p['kind'] == 'depth'] and not full.equal_depth
        assert f'10 (b) to {high} ({sample}) cis contacts ({ratio}×)' in full.text
        assert 'noise shifts the crossing' in full.text and 'depth_draws=1 redoes it at equal depth' in full.text
    spec['why_off'] = 'fixed positions'
    full = api.measure('calls', ds, samples=['a', 'b'])
    assert 'depth_draws=0 [fixed positions]' in full.text
    assert 'depth range' in full.text and not [p for p in full.problems if p['kind'] == 'depth']
    drawn = api.measure('calls', ds, samples=['a', 'b'], depth_draws=1)
    assert drawn.equal_depth and 'depth range' not in drawn.text and 'depth range' not in drawn.equal_depth[0].text


def test_depth_past_the_ratio_a_measure_checks_from_is_a_choice_the_data_decide(tmp_path, monkeypatch):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 380, 'b': 100})
    record = api.catalog.get('calls')[1]
    record['depth_sensitive'] = {'draws': 0, 'source': 's', 'check': {'ratio': 2, 'source': 'calibration'}}
    result = api.measure('calls', ds, samples=['a', 'b'])
    assert not [p for p in result.problems if p['kind'] == 'depth'] and not result.equal_depth
    (choice,) = [c for c in result.choices if c['param'] == 'depth_draws']
    assert choice['how'] == 'data' and rs.is_decision(choice) and '3.8' in choice['text']
    record['depth_sensitive']['check']['ratio'] = 4                 # under the ratio: nothing, and no problem
    under = api.measure('calls', ds, samples=['a', 'b'], label='under')
    assert not [c for c in under.choices if c['param'] == 'depth_draws']
    assert not [p for p in under.problems if p['kind'] == 'depth']
    record['depth_sensitive']['check'] = {'ratio': 2, 'facts': {'grouping': 'own'}, 'source': 'c'}
    other = api.measure('calls', ds, samples=['a', 'b'], label='other')   # no job says grouping own
    assert not [c for c in other.choices if c['param'] == 'depth_draws']


def test_a_query_depth_parameter_with_a_check_is_a_choice_only_when_the_data_put_full_depth_in_question(tmp_path,
                                                                                                         monkeypatch):
    ds = _registry(tmp_path)
    _fake(tmp_path, monkeypatch, {'e1': _record('e1', ['x'])}, lambda m, l: {'x': 1})
    spec = {'depth_draws': {'default': 0, 'choices': [0, 1], 'level': 'convention', 'source': 's',
                            'check': {'ratio': 2, 'rerun': 1, 'source': 'calibration'}}}
    get = api.catalog.get
    monkeypatch.setattr(api.catalog, 'get', lambda n: ('query', {'name': n, 'code': 'q.py', 'parameters': spec})
                        if n == 'q' else get(n))
    code = tmp_path / 'q.py'
    monkeypatch.setattr(api.catalog, 'query_code', lambda r: code)

    def run(ratio, **params):
        code.write_text("def run(hic, ds, params, folder):\n    e1 = hic.measure('e1', ds)\n"
                        "    return hic.QueryResult('q', folder, {'e1': e1}, readings=[hic.reading('r', '1', "
                        f"section='s', key='r')], depth={{'ratio': {ratio}, 'what': 'median cis contacts'}})\n")
        return [c for c in api.query('q', ds, **params).choices if c['param'] == 'depth_draws' and c['how'] == 'data']
    assert len(run(3.78)) == 1
    assert not run(1.5) and not run(3.78, depth_draws=1)


# -------------------------------------------------------------------------------------- what a problem counts

def test_a_declared_problem_counts_the_rows_it_holds_on_and_an_empty_when_source_is_refused():
    record = {'name': 'm', 'problems': [{'kind': 'validity', 'object': 'reach', 'when': 'band_high_bp > 1000000',
                                         'means': 'x', 'action': 'y', 'when_source': '1 Mb: no source'}]}
    rs.check_record(record)
    (p,) = rs.declared_problems(record, [{'sample': 'a', 'band_high_bp': 2e6}, {'sample': 'b', 'band_high_bp': 5}])
    assert (p['n'], p['of'], p['items']) == (1, 2, ['a']) and '1 Mb: no source' in p['text']
    record['problems'][0]['when_source'] = ' '
    with pytest.raises(rs.AssetError, match='when_source'):
        rs.check_record(record)


def test_method_flags_of_many_samples_are_one_problem_counting_samples(tmp_path):
    class Job:
        notes, error, tables = [], '', {}

        def __init__(self, label, z):
            self.label = label
            self.facts = {'method_flags': {'objects_not_independent': [f'off-centre null (perm_z_mean {z}): check the axis']}}

    record = {'name': 'm', 'summary': {'columns': ['p']}}
    jobs = {s: Job(s, z) for s, z in (('a', '-1.72'), ('b', '-1.10'), ('c', '+1.40'))}
    result = api.MeasureResult('m', record, {}, {}, jobs, tmp_path)
    measure_findings.collect(result, [], [], [], {}, {}, [], None, [], {}, 0, 'registry')
    flag = [p for p in result.problems if p['kind'] == 'validity']
    assert len(flag) == 1 and (flag[0]['n'], flag[0]['of'], flag[0]['unit']) == (3, 3, 'samples')


# ------------------------------------------------------------------------------------ carried from an input

def test_a_carried_problem_points_to_the_input_and_the_run_log_names_where_it_comes_from(tmp_path, monkeypatch):
    ds = _up_down(tmp_path, monkeypatch, lambda m, l: 1 if m == 'up' else 0)
    e1 = hicrun.measure('up', ds)
    s = hicrun.measure('down', ds, track=e1)
    p = [x for x in s.problems if x['object'] == 'arms']
    assert len(p) == 1 and rs.pointer(p[0]) and p[0]['via'][0]['entry'] == 1 and p[0]['n'] == 4
    assert 'axis=gc' not in s.text and 'axis=gc' in e1.text          # the full text stays in the input's file
    lines = runlog.entries()
    assert lines[0]['problems'] == 'left out: arms 4/4 samples'
    assert lines[1]['problems'] == 'left out: arms 4/4 samples, from call 1' and lines[1]['result'] == str(s.result_path)
    # a call on that call's result points to the same file, where the problem is in full
    t = hicrun.measure('down', ds, track=s, label='again')
    assert [x['via'][0]['result'] for x in t.problems] == [str(e1.result_path)]


def test_a_carried_problem_this_call_also_finds_or_recounts_is_written_in_full(tmp_path, monkeypatch):
    ds = _up_down(tmp_path, monkeypatch, lambda m, l: 1 if m == 'up' and l.startswith('wt') else 1 if m == 'down' else 0)
    e1 = hicrun.measure('up', ds)
    s = hicrun.measure('down', ds, track=e1)
    p = [x for x in s.problems if x['object'] == 'arms']
    assert len(p) == 1 and not rs.pointer(p[0]) and p[0]['n'] == 4           # 2 there, 4 here: the new count in full
    assert 'axis=gc' in s.text
    assert runlog.entries()[1]['problems'] == 'left out: arms 4/4 samples'      # found here: no from


def test_a_query_writes_its_steps_problems_in_full(tmp_path, monkeypatch):
    ds = _up_down(tmp_path, monkeypatch, lambda m, l: 1 if m == 'up' else 0)
    code = tmp_path / 'q.py'
    code.write_text('def run(hic, ds, params, folder):\n'
                    "    e1 = hic.measure('up', ds)\n"
                    "    s = hic.measure('down', ds, track=e1)\n"
                    "    return hic.QueryResult('q', folder, {'e1': e1, 's': s}, readings=[hic.reading('part', 1)])\n")
    get = api.catalog.get
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('query', {'name': 'q', 'code': 'q.py', 'parameters': {}})
                        if name == 'q' else get(name))
    monkeypatch.setattr(api.catalog, 'query_code', lambda r: code)
    out = api.query('q', ds)
    assert 'axis=gc takes the GC axis' in out.text
    assert [x['problems'] for x in runlog.entries()] == ['left out: arms 4/4 samples']


def test_the_run_log_line_cuts_a_long_problem_list(tmp_path):
    many = [rs.problem('validity', f'object number {i} with a long name', 't') for i in range(12)]
    runlog.write('measure', 'm', page.status(many, []), tmp_path / 'a' / 'RESULT.md', work=tmp_path, problems=many)
    (line,) = runlog.entries(tmp_path)
    assert line['status'] == '12 problems' and len(line['problems']) < rs.RUNLOG_PROBLEMS + 20
    assert line['result'] == str(tmp_path / 'a' / 'RESULT.md')


# ------------------------------------------------------------------------------- the run's problems page

def _page(work=None):
    return runlog.problems_path(work).read_text()


def _section(text, title):
    return text.split(f'## {title}', 1)[1].split('\n## ', 1)[0]


def test_a_problem_carried_from_an_input_is_one_problem_of_the_run_and_hic_problems_prints_the_page(tmp_path,
                                                                                                       monkeypatch, capsys):
    ds = _up_down(tmp_path, monkeypatch, lambda m, l: 1 if m == 'up' else 0)
    e1 = hicrun.measure('up', ds)
    hicrun.measure('down', ds, track=e1)
    text = _page()
    assert text.count('axis=gc takes the GC axis') == 1 and str(e1.result_path) in text
    store = json.loads((config.work() / runlog.PROBLEMS_STORE).read_text())
    assert [c['call'] for c in store['calls']] == [1, 2]
    assert store['calls'][1]['problems'][0]['carried'] is True and store['calls'][0]['problems'][0]['carried'] is False
    capsys.readouterr()
    assert cli.main(['problems']) == 0 and capsys.readouterr().out == text


def _write_one(work, i):
    runlog.write('measure', f'm{i}', '1 problem', f'/w/m{i}/RESULT.md', work=work,
                 problems=[rs.problem('validity', f'note{i}', f'Found {i}.', measure=f'm{i}')])


def test_calls_ended_side_by_side_are_all_in_the_page_and_the_run_log(tmp_path):
    work = tmp_path / 'hic'
    ctx = multiprocessing.get_context('fork')
    procs = [ctx.Process(target=_write_one, args=(work, i)) for i in range(8)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()
    assert all(p.exitcode == 0 for p in procs)
    text = _page(work)
    assert all(f'Found {i}.' in text for i in range(8))
    assert sorted(c['call'] for c in runlog.calls_of(work)) == list(range(1, 9))
    assert [e['number'] for e in runlog.entries(work)] == list(range(1, 9))


def test_nothing_is_cut_from_the_page(tmp_path):
    work = tmp_path / 'hic'
    many = [rs.problem('validity', f'note{i:02d}', f'Found {i}.', items=[f'r{i}_{j}' for j in range(12)],
                       measure='m') for i in range(20)]
    runlog.write('measure', 'm', '20 problems', '/w/m/RESULT.md', work=work, problems=many)
    text = _page(work)
    assert all(f'Found {i}.' in text and f'r{i}_11' in text for i in range(20))


def test_a_decision_at_its_default_is_on_the_page_and_a_plain_default_is_not(tmp_path):
    work = tmp_path / 'hic'
    record = {'name': 'fa', 'parameters': {
        'baseline_column': {'default': 'reference_mean', 'decision': 'Objects that start high change more.'},
        'share_bins': {'default': 5},
        'y_column': {'default': None, 'decision': 'Which y is read.'}}}
    params = {'baseline_column': 'reference_mean', 'share_bins': 5, 'y_column': 'y', 'strata': 'auto'}
    choices = rs.param_choices(record, params, {'y_column': {'value': 'y', 'default': None}}, {'y_column': 'y'},
                               ['strata = auto -> stratum'])
    assert {'baseline_column', 'y_column'} <= {c['param'] for c in choices} and 'share_bins' not in {c['param'] for c in choices}
    runlog.write('measure', 'fa', 'ok', '/w/fa/RESULT.md', work=work, choices=choices)
    dec = _section(_page(work), 'Decisions your claims rest on')
    assert 'baseline_column' in dec and 'y_column' in dec and 'share_bins' not in dec and 'strata' not in dec
