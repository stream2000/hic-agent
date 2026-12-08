"""How a problem is worded: a declared problem says its condition in words, a word fact its words and a number fact
its range; the generic problems carry their facts (each map's resolution, unconverged chromosome counts) and an action
the agent can take; the first clause of an answers text stops outside parentheses; one row a condition lists every
condition in the call's order. Synthetic rows only; nothing here enters a job."""
from types import SimpleNamespace

import hicrun
from hicrun import api, design, maps, page, result as rs

from test_result_file import _fake, _record, _registry


# -------------------------------------------------------------------------------------- 1-4: a fork's wording


# ---------------------------------------------------------------------------------------- conditions in order

def _ranked(rows, record=None):
    record = record or {'name': 'm', 'readings': {'main': {'column': 'v', 'answers': 'x'}}}
    return rs.reading_value(rs.readings(record, rows, [])[0])[0]


def test_one_row_a_condition_lists_every_condition_in_the_calls_order():
    stages = ['Fib', 'Spg', 'LZ', 'PD', 'RS', 'Sperm']
    rows = [{'condition': c, 'v': v} for c, v in zip(stages, [0.194, 0.15, 0.09, 0.118, 0.0659, 0.0362])]
    line = _ranked(rows)
    assert "by condition in the call's order: condition=Fib 0.194, condition=Spg 0.15, condition=LZ 0.09" in line
    assert 'condition=Sperm 0.0362' in line and 'highest' not in line
    # several rows a condition (two chromosomes each): each condition in the call's order, its rows by name
    twice = [{'condition': c, 'chrom': k, 'v': v} for c in stages[:3] for k, v in (('chr1', 0.1), ('chr2', 0.2))]
    line = _ranked(twice)
    assert "by condition in the call's order: Fib chrom=chr1 0.1, chrom=chr2 0.2; Spg" in line and 'highest' not in line


def test_samples_of_several_conditions_are_listed_by_condition_not_by_their_two_ends():
    # 13 maps of 3 conditions (Q01, Q11 pages listed only the two highest and two lowest: a condition in the middle
    # never appeared): every condition, its maps by name up to three, else their range and count
    rows = [{'condition': c, 'sample': f'{c}_{i}', 'v': v} for c, n in (('WT', 5), ('KO', 2), ('DKO', 2))
            for i, v in zip(range(n), [2.34, 2.6, 2.7, 2.84, 3.01])]
    line = _ranked(rows)
    # a condition of more rows keeps the rows at the ends of its range by name (one run lost 'NPC Xi DXZ4' from the
    # range 'NPC 0.409 to 1.31 (18 rows)'; the two-ends summary had named it)
    assert line.startswith("9 rows; by condition in the call's order: WT 2.34 to 3.01 (5 rows; lowest WT_0 2.34, "
                           "WT_1 2.6; highest WT_4 3.01, WT_3 2.84); KO KO_0 2.34, KO_1 2.6")
    assert 'DKO DKO_0 2.34' in line
    # a sample stays named inside its condition when another column (its batch) alone would tell the condition's own
    # rows apart (one run printed 'ΔPDS5A batch=B1 2.09, batch=B2 1.83'; the 12-06 page named PDS5AKO_G1_rep2)
    batches = [{'batch': b, 'condition': c, 'sample': f'{c}_{b}{i}', 'v': v}
               for c, spec in (('WT', (('B1', 2), ('B2', 2))), ('KO', (('B1', 1), ('B2', 1))))
               for b, n in spec for i, v in zip(range(n), [2.1, 2.5])]
    line = _ranked(batches)
    assert 'KO batch=B1 KO_B10 2.1, batch=B2 KO_B20 2.1' in line and 'condition=' not in line
    # a part every row of a condition names alike is said once after it, the samples stay (one run: 'ΔHDAC8 batch=B1
    # HDAC8KO_G1_rep1 2.92, batch=B1 HDAC8KO_G1_rep2 2.73'); so are the parts both rows at an end of a range share
    shared = [{'batch': b, 'condition': c, 'sample': f'{c}_{i}', 'v': v}
              for c, spec in (('WT', ('B1', 'B1', 'B2', 'B2', 'B2')), ('KO', ('B1', 'B1')), ('DKO', ('B1', 'B2')))
              for i, (b, v) in enumerate(zip(spec, [3.01, 2.84, 2.6, 2.34, 2.5]))]
    line = _ranked(shared)
    assert ('WT 2.34 to 3.01 (5 rows; lowest batch=B2: WT_3 2.34, WT_4 2.5; highest batch=B1: WT_0 3.01, WT_1 2.84); '
            'KO batch=B1: KO_0 3.01, KO_1 2.84; DKO batch=B1 DKO_0 3.01, batch=B2 DKO_1 2.84') in line


def test_a_reading_of_up_to_eight_rows_lists_every_row():
    # feature_association by=analysis with 7 rows dropped the control row from a two-ends summary
    rows = [{'analysis': a, 'v': v} for a, v in zip('abcdefg', [0.39, 0.14, -0.005, 0.2, 0.3, 0.1, -0.2])]
    line = _ranked(rows)
    assert 'analysis=c -0.005' in line and 'highest' not in line
    many = [{'analysis': f'a{i}', 'v': i} for i in range(12)]
    assert 'highest' in _ranked(many)


# ------------------------------------------------------------------------------------------- 7-11: generic problems

def test_the_design_problem_names_within_map_evidence_and_no_order():
    samples = [SimpleNamespace(condition=c, name=f'{c}{i}', unit_for=lambda units, u=f'{c}{i}': u, record={})
               for c, n in (('wt', 2), ('ko', 1)) for i in range(n)]
    record = {'summary': {'columns': ['p_genes']}, 'p_counts': {'p_genes': 'genes'}}
    (p,) = design.measure_problems(record, 'm', samples, 'registry')
    assert 'lead with' not in p['action'] and 'do not give this p' not in p['action']
    assert 'within-map evidence' in p['action'] and 'replicates_are_the_unit' in p['action']
    assert 'one unit on a side' in p['means'] and 'from two units a side' in p['action']
    # two units a side: compare tests over them (2 vs 2 gives 1/3), so no design problem
    two = [SimpleNamespace(condition=c, name=f'{c}{i}', unit_for=lambda units, u=f'{c}{i}': u, record={})
           for c in ('wt', 'ko') for i in range(2)]
    assert design.measure_problems(record, 'm', two, 'registry') == []


def test_the_resolution_problem_names_each_maps_resolution_and_the_unknown(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=1)
    record = _record('frac', ['A'], readings={'main': {'column': 'A', 'answers': 'a'}})
    _fake(tmp_path, monkeypatch, {'frac': record}, lambda m, l: {'A': 1.0})
    r = hicrun.measure('frac', ds, resolution=1000)
    (p,) = [x for x in r.problems if x['kind'] == 'resolution']
    assert 'finer than the map resolution of 2 of 2 maps (' in p['text'] and '5 kb' in p['text']
    assert p['action'].startswith('a coarser resolution= at or above 5 kb reads every map within it')
    # at the map resolution itself: no problem
    assert not [x for x in hicrun.measure('frac', ds, resolution=5000).problems if x['kind'] == 'resolution']
    finer, _ = maps.depth_status({'a': {'map_resolution_bp': ''}, 'b': {'map_resolution_bp': 5000}}, 1000, ['a', 'b'])
    assert finer == ['a', 'b']        # an unknown resolution is listed (and said not known, not finer)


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
    assert any('weights: cis-only ICE for wt0, ko1' in c['text'] and 'cis readings unaffected' in c['text']
               for c in r.choices)
    t = hicrun.measure('tr', ds, resolution=5000)
    assert [p for p in t.problems if p['object'] == 'genome-wide balancing']


def test_a_units_field_problem_asks_for_what_the_agent_can_give():
    src = ' '.join(open(design.__file__).read().replace('"\n', '').split())
    assert "units='pooled'; say which unit each p counts" in src
    assert "'fill the field in the '" not in open(design.__file__).read()


def test_a_declared_problem_with_no_count_is_said_in_words_with_its_source():
    record = {'name': 'm', 'problems': [{'kind': 'validity', 'object': 'reach', 'when': 'band_high_bp > 1000000',
                                         'means': 'x', 'action': 'y', 'when_source': '1 Mb: no source'}]}
    rs.check_record(record)
    (p,) = rs.declared_problems(record, [{'sample': 'a', 'band_high_bp': 2e6}, {'sample': 'b', 'band_high_bp': 5}])
    assert p['text'].startswith('reach: band_high_bp above 1000000 (1 Mb: no source) in 1 of 2 samples')
    # no when_source: the words alone; an empty when_source is refused
    del record['problems'][0]['when_source']
    (q,) = rs.declared_problems(record, [{'sample': 'a', 'band_high_bp': 2e6}])
    assert q['text'].startswith('reach: band_high_bp above 1000000 in 1 of 1 samples')
    record['problems'][0]['when_source'] = ' '
    try:
        rs.check_record(record)
        raise AssertionError('an empty when_source was accepted')
    except rs.AssetError as e:
        assert 'when_source' in str(e)


WORD_FACT_RECORD = {'name': 'm', 'problems': [{'kind': 'design', 'when': 'n_with_p == 0', 'object': 'contrasts',
                                     'facts': ['test', 'n_boundaries'], 'means': 'no boundary was tested',
                                     'action': 'give design='}]}


def test_the_first_clause_of_answers_stops_outside_parentheses():
    assert rs.first_clause('where P(s) peaks (prominence beside it: near 1 is noise). The curve moves') == \
        'where P(s) peaks (prominence beside it: near 1 is noise)'
    assert rs.first_clause('share of objects; with the rest') == 'share of objects'
    assert rs.first_clause('') == '' and rs.first_clause('one sentence.') == 'one sentence'


def test_a_word_fact_prints_its_words_and_a_number_fact_its_range():
    rows = [{'condition': 'A', 'test': 'none (units unknown)', 'n_with_p': 0, 'n_boundaries': 2000},
            {'condition': 'B', 'test': 'none (units unknown)', 'n_with_p': 0, 'n_boundaries': 2370},
            {'condition': 'C', 'test': 'rank_sum_units', 'n_with_p': 2370, 'n_boundaries': 2370}]
    (p,) = rs.declared_problems(WORD_FACT_RECORD, rows)
    line = '\n'.join(page.gate_lines([p], [], full=True))
    assert 'contrasts: n_with_p is 0 in 2 of 3 rows' in line          # the when said in words
    assert 'test none (units unknown);' in line and 'n_boundaries 2e+03 to 2.37e+03' in line
    assert 'no value' not in line


def test_one_unit_a_condition_is_one_design_gate_from_the_registered_design():
    # whatever reading a step compares or orders: one map a condition is a difference between these maps; every step of
    # a query raises it, and the page merges it into one gate naming the steps
    (g,) = design.one_unit_problems({'wt': ['a'], 'ko': ['b'], 'dko': ['c', 'd']})
    assert (g['kind'], g['object'], g['items'], g['n'], g['of']) == ('design', 'one unit a condition', ['wt', 'ko'], 2, 3)
    assert 'difference between these maps' in g['means'] and 'biological replicates' in g['means'] and 'dko 2' in g['text']
    assert not design.one_unit_problems({'wt': ['a', 'b'], 'ko': ['c', 'd']}) and not design.one_unit_problems({'wt': ['a']})
    merged = rs.merge([{**g, 'from': [f'step {k}']} for k in ('depth', 'variance')])
    assert len(merged) == 1 and merged[0]['from'] == ['step depth', 'step variance']


def test_a_gate_prints_what_it_means_in_full_and_its_sources_only_in_the_report():
    p = rs.problem('design', 'x', 'Two maps.', 'one clause; a second clause. A second sentence', 'say so',
                   source='step a (m)')
    (head, action) = page.gate_lines([p], [])
    assert head.endswith('Two maps. One clause; a second clause. A second sentence.') and action == '   -> say so'
    assert page.gate_lines([p], [], full=True)[2] == '   From step a (m).'


def test_the_choices_line_prints_the_depth_a_default_decision_turns_on():
    # Q11 (12-06): loop_strength over maps 12.7x apart in depth printed 'depth_draws=0 (default, a decision)'; the
    # ratio was only in REPORT.md and 33/41 runs read the equal-depth code. The line now carries it.
    choices = [{'param': 'center_window', 'value': 3, 'how': 'default'},
               {'param': 'depth_draws', 'value': 0, 'how': 'default',
                'fact': 'maps differ in depth: depth ratio 12.7, cis contacts 1.45e+07 a to 1.84e+08 b'}]
    assert page.choices_line(choices) == ('center_window=3, depth_draws=0 [maps differ in depth: depth ratio 12.7, cis '
                                          'contacts 1.45e+07 a to 1.84e+08 b] (default, a decision)')
