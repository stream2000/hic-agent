"""A fixed TAD set and the reference maps a boundary plan reads (coverage wave Q07). The registered TAD set records the
samples its domains were called on (reference_members: the merged control map). The family's reference input held that merged
map beside the replicates it was merged from, so tad_endpoints compared {C1, C2, CM} with the set's {CM} and refused at the end
of a 40 minute run ("TAD reference_members must match the caller-pooled reference members"). The reference input now takes
one map per condition like the pool does, and a TAD set called on other maps than the plan reads is refused when the
plan is made, naming both lists."""
from copy import deepcopy

from tests.helpers.engine import toy_workspace

PARAMS = dict(bin_size=50000, classification_mode='replicate_vote', tad_sets=['fixed'],
              factor_groups={'treatment': ['Treatment']},
              class_rules=[{'label': 'weakened', 'when': {'factor': 'treatment', 'op': 'gt'}}])


def with_merged_control(raw):
    """CM: a registered merged map of Control (the toy's C1 file), beside C1 and C2."""
    raw['samples']['CM'] = dict(deepcopy(raw['samples']['C1']), replicate=None, map_kind='merged')


def tad_set(tmp_path, members):
    bed = tmp_path / 'fixed.bed'
    bed.write_text('chrA\t50000\t250000\n')
    return dict(fixed=dict(path=str(bed), type='tad_set', adapter='boundary_table',
                           declare=dict(assembly='synth1', coordinate_system='0-based half-open',
                                        reference_members=members, source='synthetic domains',
                                        condition='Control', cell='toy', role='fixed_reference_domains')))


def endpoint_maps(plan):
    """The sample names the plan's tad_endpoints step takes as reference_matrix."""
    return sorted(plan['receipt']['how']['samples']['reference_matrices'])


def test_a_tad_set_called_on_the_merged_control_reads_the_merged_map_not_its_replicates(tmp_path):
    ws = toy_workspace(tmp_path, with_merged_control)
    plan = ws.explain(query='boundary-replicate-vote-enrichment', params=PARAMS, external_sets=tad_set(tmp_path, ['CM']))
    assert plan['status'] == 'ready', (plan['receipt'].get('errors'), [r for r in plan['decisions'] if r['required']])
    assert 'tad_endpoints(' in '\n'.join(plan['receipt']['plan'])
    assert endpoint_maps(plan) == ['CM']        # not ['C1', 'C2', 'CM']: the same reads once


def test_a_tad_set_called_on_other_maps_than_the_plan_reads_is_refused_when_the_plan_is_made(tmp_path):
    ws = toy_workspace(tmp_path, with_merged_control)
    # the set was called on the replicates; the default reference is the merged map standing for them
    plan = ws.explain(query='boundary-replicate-vote-enrichment', params=PARAMS,
                      external_sets=tad_set(tmp_path, ['C1', 'C2']))
    errors = plan['receipt']['errors']
    assert plan['status'] != 'ready' and [e for e in errors if 'reference_members' in e['what']]
    hint = ' '.join(e.get('hint', '') for e in errors)
    assert "reference_members ['C1', 'C2']" in hint and "plan reads are ['CM']" in hint and 'exclude_samples' in hint

    # leaving the merged map out of the analysis (the hint's fix) reads the replicates the set was called on
    fixed = ws.explain(query='boundary-replicate-vote-enrichment', params=dict(PARAMS, exclude_samples=['CM']),
                       external_sets=tad_set(tmp_path, ['C1', 'C2']))
    assert fixed['status'] == 'ready', fixed['receipt'].get('errors')
    assert endpoint_maps(fixed) == ['C1', 'C2']


def test_a_tad_set_with_no_reference_members_is_refused_when_the_plan_is_made(tmp_path):
    ws = toy_workspace(tmp_path, with_merged_control)
    plan = ws.explain(query='boundary-replicate-vote-enrichment', params=PARAMS, external_sets=tad_set(tmp_path, []))
    hint = ' '.join(e.get('hint', '') for e in plan['receipt']['errors'])
    assert plan['status'] != 'ready' and 'declares reference_members none' in hint
