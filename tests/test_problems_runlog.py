"""What the agent reads of a call's problems: the run log line names each problem by kind and object (a carried one
marked with the call it comes from); a problem carried from an input is one line in RESULT.md pointing to the input's
result file, unless this call changed its counts; a problem is raised only where it changes the reading (compare's
units with no p or with units= given, depth on a measure that says why depth leaves it alone); a beside reading with no
value is not printed."""
import json
import statistics

import yaml

import hicrun
from hicrun import api, page, result as rs, runlog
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


def test_a_carried_problem_is_one_line_pointing_to_the_input_and_the_run_log_names_it(tmp_path, monkeypatch, capsys):
    ds = _up_down(tmp_path, monkeypatch, lambda m, l: 1 if m == 'up' else 0)
    e1 = hicrun.measure('up', ds)
    s = hicrun.measure('down', ds, track=e1)
    p = [x for x in s.problems if x['object'] == 'arms']
    assert len(p) == 1 and rs.pointer(p[0]) and p[0]['via'][0]['entry'] == 1
    section = s.text.split('## Problems\n', 1)[1].split('\n\n', 1)[0]
    assert section.splitlines() == [
        f'1. Left out (arms, 4 of 4 samples: ko2, ko3, wt0, wt1): the same problem as in its input, written in full '
        f'there (run log line 1, {e1.result_path}).']
    assert 'axis=gc' not in s.text and 'axis=gc' in e1.text          # the full text stays in the input's file
    lines = runlog.entries()
    assert lines[0]['status'] == '1 problem' and lines[0]['problems'] == 'left out: arms 4/4 samples'
    assert lines[1]['status'] == '1 problem' and lines[1]['problems'] == 'left out: arms 4/4 samples, from call 1'
    assert lines[1]['result'] == str(s.result_path)
    # a call on that call's result points to the same file, where the problem is in full
    t = hicrun.measure('down', ds, track=s, label='again')
    assert [x['via'][0]['result'] for x in t.problems] == [str(e1.result_path)]
    assert runlog.entries()[2]['problems'] == 'left out: arms 4/4 samples, from call 1'


def test_a_carried_problem_this_call_also_finds_or_recounts_is_written_in_full(tmp_path, monkeypatch):
    ds = _up_down(tmp_path, monkeypatch, lambda m, l: 1 if m == 'up' and l.startswith('wt') else 1 if m == 'down' else 0)
    e1 = hicrun.measure('up', ds)
    s = hicrun.measure('down', ds, track=e1)
    p = [x for x in s.problems if x['object'] == 'arms']
    assert len(p) == 1 and not rs.pointer(p[0]) and p[0]['n'] == 4           # 2 there, 4 here: the new count in full
    assert '   -> axis=gc' in s.text and 'written in full there' not in s.text
    assert 'From this call and input track (up).' in (s.folder / 'CARD.md').read_text()      # its sources, for people
    assert runlog.entries()[1]['problems'] == 'left out: arms 4/4 samples'      # found here: no from


def test_the_run_log_line_cuts_long_problems_and_old_lines_still_parse(tmp_path):
    many = [rs.problem('validity', f'object number {i} with a long name', 't') for i in range(12)]
    runlog.write('measure', 'm', page.status(many, []), tmp_path / 'a' / 'RESULT.md', work=tmp_path, problems=many)
    (tmp_path / 'RUNLOG.md').open('a').write(f'2. 10:00:00 measure old: 3 problems — {tmp_path}/b/RESULT.md\n')
    lines = runlog.entries(tmp_path)
    assert lines[0]['status'] == '12 problems' and lines[0]['problems'].endswith('more')
    assert len(lines[0]['problems']) < rs.RUNLOG_PROBLEMS + 20 and lines[0]['result'] == str(tmp_path / 'a' / 'RESULT.md')
    assert (lines[1]['status'], lines[1]['problems']) == ('3 problems', '')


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
    assert '   -> axis=gc takes the GC axis' in out.text and 'written in full there' not in out.text
    assert [x['problems'] for x in runlog.entries()] == ['left out: arms 4/4 samples']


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


def test_compare_reports_units_only_when_a_p_rests_on_them_and_the_caller_left_units(tmp_path, monkeypatch):
    ds = _no_unit_registry(tmp_path, 2)
    record = _record('frac', ['A'], readings={'main': {'column': 'A', 'answers': 'a'}})
    _fake(tmp_path, monkeypatch, {'frac': record}, lambda m, l: {'A': 2 if l.startswith('ko') else 1})
    frac = hicrun.measure('frac', ds)
    units = lambda out: [p for p in out.problems if p['kind'] == 'design' and p['object'] == 'units']
    _compare_job(tmp_path, monkeypatch, with_p=False)
    assert not units(hicrun.compare(frac, ds, reference='wt', label='nop'))           # no p: nothing to overstate
    _compare_job(tmp_path, monkeypatch, with_p=True)
    assert units(hicrun.compare(frac, ds, reference='wt', label='p'))                 # a p over libraries
    pooled = hicrun.compare(frac, ds, reference='wt', units='pooled', label='pooled')
    assert not units(pooled) and "units='pooled'" not in pooled.text.split('## Choices')[0]
    assert [c['text'] for c in pooled.choices if c['param'] == 'units'][0].startswith(
        "units = 'pooled' (your change; default 'registry'); n counts ")


def test_depth_on_a_measure_that_says_why_it_is_off_is_a_choice_not_a_problem(tmp_path, monkeypatch):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 50})
    record = api.catalog.get('calls')[1]
    record['depth_sensitive'] = {'draws': 0, 'source': 's', 'why_off': 'a ratio at fixed positions'}
    result = api.measure('calls', ds, samples=['a', 'b'])
    assert not [p for p in result.problems if p['kind'] == 'depth'] and not result.equal_depth
    line = [c['text'] for c in result.choices if c['param'] == 'depth_draws']
    assert len(line) == 1 and 'because a ratio at fixed positions' in line[0] and 'depth_draws=1' in line[0]
    del record['depth_sensitive']['why_off']                        # no reason given: still a problem
    again = api.measure('calls', ds, samples=['a', 'b'], label='again')
    assert [p for p in again.problems if p['kind'] == 'depth']


def test_depth_past_the_ratio_a_measure_checks_from_is_a_choice_the_data_decide(tmp_path, monkeypatch):
    """depth_sensitive `check: {ratio, facts}`: at or over the ratio, on jobs whose facts are the ones named, the
    Choices line prints the ratio and the call that reads at equal depth (default, the data decide), listed among the
    decisions; under it, or on other facts, nothing, and never a depth problem."""
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 380, 'b': 100})
    record = api.catalog.get('calls')[1]
    record['depth_sensitive'] = {'draws': 0, 'source': 's', 'check': {'ratio': 2, 'source': 'calibration'}}
    result = api.measure('calls', ds, samples=['a', 'b'])
    assert not [p for p in result.problems if p['kind'] == 'depth'] and not result.equal_depth
    choice = [c for c in result.choices if c['param'] == 'depth_draws']
    assert len(choice) == 1 and choice[0]['how'] == 'data' and rs.is_decision(choice[0])
    assert ('depth_draws=0 [maps differ in depth: 3.8×; rerun with depth_draws=1 to read at equal depth] '
            '(default, the data decide)') in result.text.split('## Choices', 1)[1]
    assert 'hic describe calls --detail' in choice[0]['text'] and 'at or over the 2× ' in choice[0]['text']
    record['depth_sensitive']['check']['ratio'] = 4                 # under the ratio: nothing, and no problem
    under = api.measure('calls', ds, samples=['a', 'b'], label='under')
    assert not [c for c in under.choices if c['param'] == 'depth_draws']
    assert not [p for p in under.problems if p['kind'] == 'depth']
    record['depth_sensitive']['check'] = {'ratio': 2, 'facts': {'grouping': 'own'}, 'source': 'c'}
    other = api.measure('calls', ds, samples=['a', 'b'], label='other')   # no job says grouping own
    assert not [c for c in other.choices if c['param'] == 'depth_draws']


def test_a_query_depth_parameter_with_a_check_says_when_the_data_put_full_depth_in_question(tmp_path, monkeypatch):
    """A query parameter with `check: {ratio, rerun}` left at a full-depth value, and QueryResult.depth at or over the
    ratio: one Choices entry for it (the data decide; the caller's own value keeps its fact too); under it, none; at
    the value that reads equal depth, none."""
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
                        f"section='s', key='r')], depth={{'ratio': {ratio}, 'what': 'median cis contacts, IAA over UT'}})\n")
        return api.query('q', ds, **params)
    out = run(3.78)
    line = out.text.split('## Choices\n', 1)[1].split('\n', 1)[0]
    assert line == ('depth_draws=0 [maps differ in depth: 3.8× (median cis contacts, IAA over UT); rerun with '
                    'depth_draws=1 to read at equal depth] (default, the data decide)')
    assert 'depth_draws = 0 (default; the data decide): the compared maps differ 3.8× in depth' in out.report()
    assert '## Choices' not in run(1.5).text
    assert 'differ in depth' not in run(3.78, depth_draws=1).text


def test_a_measure_p_over_genes_with_one_unit_a_side_says_what_can_be_done(tmp_path, monkeypatch):
    """One unit on a side: the p over genes is no test of the conditions (a design gate); from two units a side compare
    tests over units, so no gate."""
    record = _record('genes', ['p', 'effect'], p_counts={'p': 'genes'})
    _fake(tmp_path, monkeypatch, {'genes': record}, lambda m, l: {'p': 0.01, 'effect': 0.3})
    one, two = tmp_path / 'one', tmp_path / 'two'
    one.mkdir()
    two.mkdir()
    p = [x for x in hicrun.measure('genes', _registry(one, n=1)).problems if x['kind'] == 'design'][0]
    assert 'not that the conditions differ' in p['means'] and p['action'].startswith("give the effect with each sample's value")
    assert not [x for x in hicrun.measure('genes', _registry(two)).problems if x['kind'] == 'design']


def test_a_beside_reading_with_no_value_is_not_printed(tmp_path, monkeypatch):
    ds = _registry(tmp_path)
    record = _record('frac', ['A', 'A_consensus', 'A_size'],
                     readings={'main': {'column': 'A', 'answers': 'a'},
                               'beside': [{'column': 'A_consensus', 'answers': 'b', 'differs_by': 'class rule'},
                                          {'column': 'A_size', 'answers': 'c'}]})
    _fake(tmp_path, monkeypatch, {'frac': record}, lambda m, l: {'A': 0.4, 'A_consensus': '', 'A_size': 0.1})
    r = hicrun.measure('frac', ds)
    assert '| A (main: a) |' in r.text and '| A_size (c) |' in r.text and 'A_consensus' not in r.text.split('## More')[0]
