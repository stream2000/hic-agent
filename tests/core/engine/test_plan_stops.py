"""C-COMP-4: a plan computes what was asked and stops in the quantity's own words when the inputs do not meet its needs.

The depth rule is asked only of measures that declare one and agrees with the registry; a named measure is computed or
stops saying what to give; a composition without a default control still computes what needs none. The notes-verbs
check is a `render.py --check` rule (library self-check), not a test here. Synthetic toy registry."""
from pathlib import Path

import pytest
import yaml

from tests.helpers.engine import one_sample, render_module, toy_workspace


from tests.helpers.library import SET, rule_module, shipped  # the library tree: core + lab + the test set
QUERIES = ('compartment-stratified-domains', 'boundary-multifactor-enrichment', 'reference-drf-segments',
           'time-course-endpoints', 'structure-change-recovery', 'treatment-factor-comparison')


_render = render_module


# the engine names no parameter of any reading: each verdict declares which parameters hold what (rules/hic.py KINDS);
# these toy names are not any shipped measure's
SECOND_BASELINE = {'kind': 'second_baseline', 'baseline': 'first_cond', 'compared': 'later_cond', 'when': 'later_on',
                   'what': 'the first condition {baseline} against the later one {compared}'}
ORDERED = {'kind': 'ordered_steps', 'order': 'series'}


def _rule(monkeypatch, depths, values, sources=None, asked=None):
    from hicagent import depth_rule
    monkeypatch.setattr(depth_rule, 'cis_contacts', lambda dataset, store, samples, b, c, bases: {s: depths[s] for s in samples})
    query = {'depth_rule': {'loop_depth_seeds': {'loop_strength': {'sensitive': False}, 'loop_count_change': {'sensitive': True}}}}
    values = {'reference_condition': 'C', 'bin_size': 10000, 'chroms': ['chr1'], 'depth_seeds': [0],
              'loop_depth_seeds': [0], **({'measures': asked} if asked else {}), **values}
    groups = {'C': ['c1', 'c2'], 'T': ['t1', 't2']}
    plan = depth_rule.depth_plan(query, None, None, values, dict(sources or {}), groups, library=shipped())
    return plan['loop_depth_seeds'], values['loop_depth_seeds']


def test_same_depth_is_opt_in_and_gap_hints_require_a_sensitive_measure(monkeypatch):
    covered = {'c1': 100, 'c2': 200, 't1': 150, 't2': 120}      # within 2.0x covers cross up to 1.67x
    apart = {'c1': 100, 'c2': 110, 't1': 300, 't2': 280}       # cross 3.0x, within 1.1x
    p, seeds = _rule(monkeypatch, covered, {})
    assert seeds == [] and p['covered'] and p['measures']['loop_count_change']['reads'] == 'full depth'
    p, seeds = _rule(monkeypatch, apart, {})
    assert seeds == [] and not p['covered'] and p['hint']
    p, seeds = _rule(monkeypatch, apart, {'loop_depth_seeds': [0, 1, 2]}, {'loop_depth_seeds': 'caller'})
    assert seeds == [0, 1, 2] and p['hint'] is None
    assert {m: (x['sensitive'], x['reads'], x['branch']) for m, x in p['measures'].items()} == {
        'loop_strength': (False, 'full depth', 'main'), 'loop_count_change': (True, 'same depth', 'depth')}
    # only a measure not declared sensitive asked: not computed
    p, seeds = _rule(monkeypatch, apart, {}, asked=['loop_strength'])
    assert seeds == [] and p['hint'] is None
    p, seeds = _rule(monkeypatch, {**apart, 't1': None}, {})
    assert seeds == [] and p['hint'] is None and 't1' in p['why']
    # An explicit opt-out suppresses the recommendation.
    p, seeds = _rule(monkeypatch, apart, {'depth_seeds': [], 'loop_depth_seeds': []}, {'depth_seeds': 'caller'})
    assert seeds == [] and p['measures']['loop_count_change']['branch'] == 'main'
    # one reference replicate: no ratio to cover with
    from hicagent import depth_rule
    assert depth_rule.ratios({'c1': 1, 't1': 2}, {'C': ['c1'], 'T': ['t1']}, 'C') == ([], [2.0])


def test_coverage_is_checked_on_the_pairs_each_measure_compares(monkeypatch):
    # review 11-15 #8, flows #4: the rule looked only at the reference replicates and reference x other. Two treated
    # conditions each near the control in depth can differ from each other (recovery, a time-course step), and a
    # condition's own replicates can differ more than any other replicate pair (the agreement rule's outlier)
    from hicagent import depth_rule
    depths = {'c1': 100, 'c2': 120, 't1': 118, 't2': 120, 'w1': 100, 'w2': 102, 'x1': 100, 'x2': 200}
    monkeypatch.setattr(depth_rule, 'cis_contacts', lambda dataset, store, samples, b, c, bases: {s: depths[s] for s in samples})
    groups = {'C': ['c1', 'c2'], 'T': ['t1', 't2'], 'W': ['w1', 'w2']}
    rule = {'compartment_depth_seeds': {'strength': {'sensitive': True, 'basis': None},
                                        'recovery': {'sensitive': True, 'basis': None, 'compares': [SECOND_BASELINE]},
                                        'course': {'sensitive': True, 'basis': None, 'compares': [ORDERED]}}}

    def plan(asked, extra=None, groups=groups):
        values = {'reference_condition': 'C', 'bin_size': 10000, 'chroms': ['chr1'], 'compartment_depth_seeds': [],
                  'measures': asked, 'later_on': ['enabled'], 'first_cond': 'T', 'later_cond': 'W',
                  'series': ['C', 'T', 'W'], **(extra or {})}
        return depth_rule.depth_plan({'depth_rule': rule}, None, None, values, {}, groups, library=shipped())['compartment_depth_seeds']
    # against the control every pair is within the control replicates' 1.2x: the reference comparison is covered
    assert plan(['strength'])['seeds'] == [] and plan(['strength'])['measures']['strength']['branch'] == 'main'
    # T against W differs up to 1.2x, beyond the T replicates (1.02x): the recovery and the step T -> W are not covered
    for asked in (['recovery'], ['course']):
        p = plan(asked)
        assert p['seeds'] == [] and p['hint'] and p['measures'][asked[0]]['branch'] == 'main', asked
    # recovery off, no condition order: their extra pairs are not compared
    assert plan(['recovery', 'course'], {'later_on': [], 'series': []})['seeds'] == []
    # the agreement rule: X's replicates 2x apart, the other replicate pairs at most 1.2x
    rule['compartment_depth_seeds']['agreement'] = {'sensitive': True, 'basis': None, 'compares': ['replicates']}
    p = plan(['agreement'], groups={**groups, 'X': ['x1', 'x2']})
    assert p['hint'] and p['measures']['agreement']['branch'] == 'main' and p['measures']['agreement']['covered'] is False
    assert plan(['agreement'])['measures']['agreement']['covered'] is False  # C 1.2x beyond T 1.02x, W 1.02x
    even = {'C': ['c1', 'c2'], 'T': ['t1', 't2'], 'X': ['c1', 'c2']}
    assert plan(['agreement'], groups=even)['measures']['agreement']['covered'] is True


def test_a_single_sample_time_course_is_covered_by_the_control_replicates_not_beaten_by_an_empty_baseline(monkeypatch):
    # lead 11-16: time points with one sample each have no replicate pair, and an empty baseline was read as "every
    # ratio goes beyond it": a 1.02x depth difference started the three seeds (429 of 977 steps of the six-sample run)
    from hicagent import depth_rule
    depths = {'c1': 100, 'c2': 130, 'c3': 110, 'a': 105, 'b': 107, 'd': 300}
    monkeypatch.setattr(depth_rule, 'cis_contacts', lambda dataset, store, samples, b, c, bases: {s: depths[s] for s in samples})
    rule = {'compartment_depth_seeds': {'strength': {'sensitive': True, 'basis': None, 'compares': [ORDERED]}}}

    def plan(groups, order, reference='C'):
        values = {'reference_condition': reference, 'bin_size': 10000, 'chroms': ['chr1'], 'compartment_depth_seeds': [],
                  'measures': ['strength'], 'series': order}
        return depth_rule.depth_plan({'depth_rule': rule}, None, None, values, {}, groups, library=shipped())['compartment_depth_seeds']
    groups = {'C': ['c1', 'c2', 'c3'], 'A': ['a'], 'B': ['b']}
    p = plan(groups, ['C', 'A', 'B'])
    steps = {c['what']: c for c in p['measures']['strength']['compared'] if 'step' in c['what']}
    # the step A -> B (1.02x) is set against the control replicates (up to 1.3x): covered, no seeds
    assert p['seeds'] == [] and steps['the time-course step A -> B']['within'] == 1.3
    assert steps['the time-course step A -> B']['covered'] is True and p['measures']['strength']['branch'] == 'main'
    assert 'control' not in p['why'] and 'any replicate pair (none)' not in p['measures']['strength']['reason']
    # a step that really is deeper than the control replicates ever differ still triggers the branch
    p = plan({**groups, 'D': ['d']}, ['C', 'A', 'B', 'D'])
    assert p['seeds'] == [] and p['hint'] and p['measures']['strength']['branch'] == 'main'
    # A measured gap without any replicate pair starts draws. Coverage still has no baseline.
    p = plan({'C': ['c1'], 'A': ['a'], 'B': ['b']}, ['C', 'A', 'B'])
    assert p['seeds'] == depth_rule.SEEDS and p['measures']['strength']['branch'] == 'depth'
    assert all(c['covered'] is None for c in p['measures']['strength']['compared'])


def test_every_template_s_depth_rule_says_what_the_registry_says():
    # the hand-written templates (boundary-survey, loop-call, multi-condition-loop-apa) carry their depth rule as text:
    # a registry change to depth_sensitive must reach them, or their plan decides on an old declaration
    render = _render()
    measures = render.registry()
    # (a measure read along condition_order in that template also compares adjacent steps: compares has course)
    stale = {(path.parent.name, m): (v, render.depth_declared(measures[m]))
             for path in sorted((SET / 'queries').glob('*/query.yaml'))
             for listed in (yaml.safe_load(path.read_text()).get('depth_rule') or {}).values()
             for m, v in listed.items() if v not in (render.depth_declared(measures[m]),
                                                     render.depth_declared(measures[m], course=True))}
    assert not stale, stale


def no_default_control(raw):
    del raw['defaults']['reference_condition']


@pytest.fixture
def one(tmp_path):
    return toy_workspace(tmp_path, one_sample)


def test_one_sample_stops_a_comparison_query_in_its_quantitys_terms(one):
    out = one.run('treatment-factor-comparison', plan_only=True)
    assert out['status'] == 'needs_input'
    assert out['errors'] and all(e['where'].startswith('measures.') and e['got'] == 1 for e in out['errors'])


def test_one_sample_never_stops_a_shipped_query_on_a_step_count(one):
    for name in QUERIES:
        out = one.run(name, plan_only=True)
        assert out['status'] in ('plan', 'needs_input'), name
        assert not [e for e in out['errors'] if e['where'].startswith('steps.')], (name, out['errors'])


def test_one_sample_composition_computes_what_it_can_and_names_what_it_switches_off(one):
    out = one.compose(['reference_pc1', 'compartment_sign'], plan_only=True)
    assert out['status'] == 'completed', out['errors']
    assert not any('downsample_matrix' in step for step in out['plan'])
    stopped = one.compose(['loop_count_per_sample', 'decay_slope'], plan_only=True)
    assert stopped['status'] == 'needs_input'
    assert {e['where'] for e in stopped['errors']} >= {'measures.loop_count_per_sample', 'measures.decay_slope'}


@pytest.mark.parametrize('measure,status', [('decay_slope', 'completed'), ('compartment_domain_reference', 'needs_input'),
                                            ('registered_tad_count', 'needs_input'), ('library_batches', 'completed')])
def test_a_named_measure_is_computed_or_stops_saying_what_to_give(tmp_path, measure, status):
    out = toy_workspace(tmp_path).compose([measure], plan_only=True)
    assert out['status'] == status
    if status == 'needs_input':
        assert out['errors'] or out['needs'] or out['preconditions'], out
    else:
        assert out['plan'] and out['how']['steps']['total']


def test_a_composition_without_the_default_control_still_computes_what_needs_none(tmp_path):
    ws = toy_workspace(tmp_path, no_default_control)
    free = ws.compose(['sample_grouping'], plan_only=True)
    assert free['status'] == 'completed' and free['how']['steps']['total'], free['errors']
    needs = ws.compose(['loop_strength'], plan_only=True)
    assert needs['status'] == 'needs_input'


def test_the_extra_pairs_come_from_the_declaration_not_from_parameter_names_in_the_engine():
    # a toy verdict naming its own parameters gets the pairs the declaration says; the same data under other names is
    # the same pairs; an entry the rule cannot read is refused, not ignored
    depth_rule = rule_module('depth_seeds')
    groups = {'C': ['c1', 'c2'], 'T': ['t1', 't2'], 'W': ['w1']}
    values = {'first_cond': 'T', 'later_cond': 'W', 'later_on': ['enabled'], 'series': ['C', 'T', 'W']}
    got = depth_rule.pairs(groups, 'C', values, [SECOND_BASELINE, ORDERED])
    assert [what for what, *_ in got] == ['reference', 'the first condition T against the later one W',
                                         'the time-course step C -> T', 'the time-course step T -> W']
    assert got[1][1:] == ([('t1', 't2')], [('t1', 'w1'), ('t2', 'w1')])
    renamed = {'kind': 'second_baseline', 'baseline': 'x', 'compared': 'y', 'when': 'z', 'what': SECOND_BASELINE['what']}
    other = depth_rule.pairs(groups, 'C', {'x': 'T', 'y': 'W', 'z': True, 'o': ['C', 'T', 'W']},
                             [{'kind': 'ordered_steps', 'order': 'o'}, renamed])
    assert other == got
    # the lab names the engine used to know mean nothing without a declaration
    assert depth_rule.pairs(groups, 'C', {'recovery': ['enabled'], 'treated_condition': 'T', 'recovery_condition': 'W',
                                          'condition_order': ['C', 'T', 'W']}, []) == got[:1]
    # switch off or a condition missing: no extra pair
    assert depth_rule.pairs(groups, 'C', {**values, 'later_on': []}, [SECOND_BASELINE]) == got[:1]
    assert depth_rule.pairs(groups, 'C', {**values, 'later_cond': 'Z'}, [SECOND_BASELINE]) == got[:1]
    for bad in ('recovery', {'kind': 'second_baseline', 'baseline': 'a'}, {'kind': 'nope'}, {**ORDERED, 'extra': 1}):
        with pytest.raises(ValueError, match='depth_rule compares'):
            depth_rule.declared({'compares': [bad]})


def test_the_depth_ratio_a_page_prints_is_the_ratio_of_the_stored_sums_and_a_bound_only_when_no_ratio_can_be_read():
    """Q13: three .hic maps with cis matrix sums 6.20 / 2.73 / 8.55 M (a real ratio of 3.1x) printed "at least 1.13x", the lower
    bound S/2..S. The ratio of two stored sums is read; a stored sum against a cooler count has no ratio, and says it is a bound."""
    hic = rule_module('depth_seeds')
    sums = {'wt': 6.20e6, 'ko1': 2.73e6, 'ko2': 8.55e6}
    stored = dict.fromkeys(sums, 'stored .hic cis matrix sum')
    [c] = hic.coverage(sums, [('reference', [], [('wt', 'ko1'), ('ko2', 'ko1')])], stored)
    gap = hic._no_baseline_gap(c)
    assert 'differ by 3.1x (the ratio of the stored .hic cis matrix sums)' in gap and 'at least' not in gap
    assert c['cross'] < 1.6 and c['cross_value'] == pytest.approx(8.55 / 2.73)           # the bound stays in the receipt
    [c] = hic.coverage(sums, [('reference', [('wt', 'ko1')], [('ko2', 'ko1')])], stored)
    assert hic._beyond(c) == ('the cross-condition depth ratios (up to 3.1x, the ratio of the stored .hic cis matrix sums) go beyond '
                              'those between the reference replicates (up to 2.3x, the ratio of the stored .hic cis matrix sums)')
    # a cooler's cis count against a stored sum: no ratio, a bound said as one
    mixed = {'wt': 'raw cis contacts', 'ko1': 'stored .hic cis matrix sum'}
    [c] = hic.coverage({'wt': 3.0e6, 'ko1': 2.73e6}, [('reference', [], [('wt', 'ko1')])], mixed)
    assert c['cross_value'] is None
    [c] = hic.coverage({'wt': 9.0e6, 'ko1': 2.73e6}, [('reference', [], [('wt', 'ko1')])], mixed)
    assert hic._no_baseline_gap(c) == ('for reference, compared depths differ by at least 3.30x (a bound from the stored .hic '
                                       'cis matrix sums) and there is no replicate pair to measure depth variation')
    # cooler counts: unchanged wording
    [c] = hic.coverage({'wt': 600, 'ko1': 200}, [('reference', [], [('wt', 'ko1')])], {})
    assert hic._no_baseline_gap(c) == 'for reference, compared depths differ by 3.00x and there is no replicate pair to measure depth variation'
