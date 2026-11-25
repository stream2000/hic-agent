"""TADCompare per donor pair (TADP): the pair design, the shares of every pair, their median and spread over the pairs, the
consistency of each boundary, the strength-change and position classes kept apart, the unpaired fallback, and the class check
that every fragment pooling replicates by condition is accounted for."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from hicagent.schema import StepInput
from tests.helpers.library import REPO, context, operator_module, table_input

SET = Path(REPO) / 'sets' / 'core'


def matrix(sample, condition):
    return StepInput(f'matrix-{sample}', 'matrix', Path('/nowhere.cool'), None, {'sample': sample, 'condition': condition})


# ---- the design: a donor pair is a compared sample and its one control ----

def test_each_compared_sample_is_paired_with_its_declared_control_and_nothing_is_guessed_from_names(tmp_path):
    run = operator_module('tadcompare_pair_design').run
    reference = [matrix(s, 'Ctl') for s in ('c1', 'c2', 'c3')]
    treated = [matrix(s, 'Trt') for s in ('t1', 't2', 't3')]
    pairs = {'t1': ['c2'], 't2': 'c3', 't3': ['c1']}                     # not the order of the names
    out = run(context(tmp_path, 'a'), {'reference': reference, 'treatment': treated},
              {'reference_condition': 'Ctl', 'pairs': pairs, 'pair_by': 'registry'})
    design = pd.read_csv(out.files['design'], sep='\t', keep_default_na=False)
    assert list(design.status) == ['paired'] * 3
    assert list(zip(design.sample_b, design.sample_a)) == [('t1', 'c2'), ('t2', 'c3'), ('t3', 'c1')]
    assert set(design.condition_a) == {'Ctl'} and set(design.condition_b) == {'Trt'} and set(design.pair_by) == {'registry'}
    assert out.stats['n_pairs'] == 3 and out.stats['n_conditions_not_paired'] == 0


def test_a_condition_with_a_missing_shared_or_double_control_has_no_pairs_and_says_why(tmp_path):
    rows = operator_module('tadcompare_pair_design').design_rows
    reference = {'c1': 'Ctl', 'c2': 'Ctl', 'c3': 'Ctl'}
    # no declared pairs at all
    none = pd.DataFrame(rows(reference, {}, {'t1': 'Trt', 't2': 'Trt'}, 'registry'))
    assert set(none.status) == {'not_paired'} and all('no declared control' in r for r in none.reason)
    assert set(none.sample_a) == {''} and set(none.pair) == {''}
    # one control shared by two samples of a condition breaks the whole condition, the other condition stays paired
    shared = pd.DataFrame(rows(reference, {'t1': 'c1', 't2': 'c1', 'u1': 'c2', 'u2': 'c3'},
                               {'t1': 'Trt', 't2': 'Trt', 'u1': 'Other', 'u2': 'Other'}, 'registry'))
    assert dict(zip(shared.sample_b, shared.status)) == {'t1': 'not_paired', 't2': 'not_paired', 'u1': 'paired', 'u2': 'paired'}
    assert 'control c1 is shared by t1, t2' in shared.reason.iloc[0]
    # a sample with two controls is not a pair (TADCompare compares one map with one map)
    double = pd.DataFrame(rows(reference, {'t1': ['c1', 'c2'], 't2': 'c3'}, {'t1': 'Trt', 't2': 'Trt'}, 'registry'))
    assert set(double.status) == {'not_paired'} and 'more than one declared control (c1, c2)' in double.reason.iloc[0]
    # a declared control that is not among the selected control samples is no control
    outside = pd.DataFrame(rows(reference, {'t1': 'zz'}, {'t1': 'Trt'}, 'registry'))
    assert outside.status.iloc[0] == 'not_paired'


# ---- the shares of the pairs and their summary over the pairs, against hand arithmetic ----

def rows_of(pair, types, start=100000):
    """Boundary rows of one pair: types[i] at the bin start + i * 100000 ('' is the package's NA label)."""
    return [dict(pair=pair, sample_a='c' + pair[1:], sample_b=pair, condition_a='Ctl', condition_b='Trt', chrom='c1',
                 Boundary=str(start + 100000 * i), Type=t, Differential='', Enriched_In='', Gap_Score='', TAD_Score1='',
                 TAD_Score2='') for i, t in enumerate(types)]


def at(pair, kind_by_bin):
    return [dict(rows_of(pair, [t])[0], Boundary=str(b)) for b, t in kind_by_bin.items()]


ND, SC, SH, SP, CX = 'Non-Differential', 'Strength Change', 'Shifted', 'Split', 'Complex'
BOUNDARIES = pd.DataFrame(
    at('P1', {100000: '', 200000: ND, 300000: ND, 400000: ND, 500000: ND, 600000: ND, 700000: ND, 800000: SC, 900000: SH, 1000000: SH})
    + at('P2', {100000: '', 200000: ND, 300000: ND, 400000: ND, 500000: ND, 600000: ND, 700000: SC, 800000: SC, 900000: SP, 1000000: CX})
    + at('P3', {100000: '', 200000: ND, 300000: ND, 400000: SC, 800000: SC}))
DESIGN = pd.DataFrame([dict(condition_a='Ctl', sample_a=f'c{k}', condition_b='Trt', sample_b=f'P{k}', pair=f'P{k}', status='paired',
                            reason='', pair_by='registry') for k in (1, 2, 3)]
                      + [dict(condition_a='Ctl', sample_a='', condition_b='Other', sample_b=s, pair='', status='not_paired',
                              reason='the condition is not paired: no declared control among the selected control samples',
                              pair_by='registry') for s in ('u1', 'u2')])


def summarised(tmp_path):
    module = operator_module('tadcompare_pair_summary')
    paths = {}
    for name, frame in (('boundaries', BOUNDARIES), ('design', DESIGN)):
        paths[name] = tmp_path / f'{name}.tsv'
        frame.to_csv(paths[name], sep='\t', index=False)
    out = module.run(context(tmp_path, 'sum'), {'boundaries': [table_input(paths['boundaries'])], 'design': [table_input(paths['design'])]}, {})
    return {name: pd.read_parquet(path) for name, path in out.files.items()}


def test_the_share_of_every_class_in_every_pair_is_its_rows_over_the_rows_of_the_pair(tmp_path):
    shares = summarised(tmp_path)['shares']
    table = shares[shares.level == 'type'].pivot(index='pair', columns='class', values='share')
    # P1: 10 rows = 1 unclassified, 6 stable, 1 strength change, 2 shifted; P2: 10 rows; P3: 5 rows
    assert table.loc['P1'].to_dict() == pytest.approx({ND: .6, SC: .1, SH: .2, SP: 0, CX: 0, 'Merge': 0, 'unclassified': .1})
    assert table.loc['P2'].to_dict() == pytest.approx({ND: .5, SC: .2, SH: 0, SP: .1, CX: .1, 'Merge': 0, 'unclassified': .1})
    assert table.loc['P3'].to_dict() == pytest.approx({ND: .4, SC: .4, SH: 0, SP: 0, CX: 0, 'Merge': 0, 'unclassified': .2})
    counts = shares[(shares.level == 'type') & (shares.pair == 'P3')].set_index('class').Count
    assert counts[SC] == 2 and counts['unclassified'] == 1 and set(shares[shares.pair == 'P3'].n_boundaries) == {5}
    assert shares[shares.level == 'type'].groupby('pair').share.sum().round(12).tolist() == [1, 1, 1]


def test_strength_change_is_never_counted_with_the_position_classes(tmp_path):
    shares = summarised(tmp_path)['shares']
    group = shares[shares.level == 'group'].pivot(index='pair', columns='class', values='share')
    assert group['strength_change'].tolist() == pytest.approx([.1, .2, .4])        # Strength Change only
    assert group['position_change'].tolist() == pytest.approx([.2, .2, 0])         # Shifted + Split + Complex + Merge only
    assert group['stable'].tolist() == pytest.approx([.6, .5, .4])
    assert group['changed'].tolist() == pytest.approx([.3, .4, .4])
    assert (group['changed'] - group['position_change'] - group['strength_change']).abs().max() < 1e-12
    # a Shifted pair of rows is position change even when both boundary scores are high: the package's Type decides, not a score
    members = operator_module('tadcompare_pair_summary').GROUPS
    assert 'Strength Change' not in members['position_change'] and set(members['position_change']) == {CX, 'Merge', SH, SP}


def test_the_median_range_quartiles_and_mean_over_the_pairs_are_the_hand_values(tmp_path):
    summary = summarised(tmp_path)['summary']
    trt = summary[summary.condition_b == 'Trt'].set_index(['level', 'class'])
    sc = trt.loc[('type', SC)]            # shares .1, .2, .4
    assert (sc.n_pairs, sc.n_pairs_designed) == (3, 3)
    assert sc.median_share == pytest.approx(.2) and (sc.share_min, sc.share_max) == pytest.approx((.1, .4))
    assert (sc.share_q1, sc.share_q3) == pytest.approx((.15, .3)) and sc.mean_share == pytest.approx(.7 / 3)
    assert sc.median_count == 2 and sc.reason == ''    # counts 1, 2, 2
    nd = trt.loc[('type', ND)]            # .6, .5, .4 over 10, 10, 5 rows: counts 6, 5, 2
    assert nd.median_share == pytest.approx(.5) and (nd.share_q1, nd.share_q3) == pytest.approx((.45, .55)) and nd.median_count == 5
    shifted = trt.loc[('type', SH)]       # .2, 0, 0: a class a pair does not hold is 0, not missing
    assert shifted.median_share == 0 and shifted.share_max == pytest.approx(.2) and shifted.n_pairs == 3
    position = trt.loc[('group', 'position_change')]   # .2, .2, 0
    assert position.median_share == pytest.approx(.2) and position.mean_share == pytest.approx(.4 / 3)
    assert (position.share_min, position.share_q1, position.share_q3) == pytest.approx((0, .1, .2))
    assert trt.loc[('group', 'changed')].median_share == pytest.approx(.4)


def test_a_boundary_is_given_the_number_of_pairs_that_agree_on_its_class(tmp_path):
    out = summarised(tmp_path)
    boundary = out['consistency'].set_index('Boundary')
    assert len(boundary) == 10 and set(boundary.n_pairs) == {3}
    # 100000 unclassified in all three; 400000 stable, stable, strength change; 500000 stable in only the two pairs that return it
    assert boundary.loc[100000, ['n_pairs_called', 'modal_class', 'n_pairs_modal', 'same_class_in_every_pair']].tolist() == [3, 'unclassified', 3, 'yes']
    assert boundary.loc[400000, ['n_pairs_called', 'modal_class', 'n_pairs_modal', 'modal_tied']].tolist() == [3, ND, 2, 'no']
    assert boundary.loc[400000, 'class_counts'] == f'{ND}:2;{SC}:1'
    assert boundary.loc[500000, ['n_pairs_called', 'n_pairs_modal', 'same_class_in_every_pair']].tolist() == [2, 2, 'no']
    # a tie goes to the first class alphabetically and says so; the rows of one boundary in two pairs with two classes
    assert boundary.loc[700000, ['modal_class', 'n_pairs_modal', 'modal_tied']].tolist() == [ND, 1, 'yes']
    assert boundary.loc[1000000, ['modal_class', 'modal_tied']].tolist() == [CX, 'yes']
    assert boundary.loc[800000, ['modal_class', 'same_class_in_every_pair']].tolist() == [SC, 'yes']
    both = out['consistency_summary']
    everything = both[both.modal_class == 'all'].set_index('n_pairs_same_class')
    assert everything.n_boundaries.tolist() == [3, 3, 4] and everything.share_of_class.tolist() == pytest.approx([.3, .3, .4])
    assert everything.same_class_in_every_pair.tolist() == ['no', 'no', 'yes'] and set(everything.n_boundaries_of_class) == {10}
    stable = both[both.modal_class == ND].set_index('n_pairs_same_class')
    assert stable.n_boundaries.tolist() == [1, 3, 2] and set(stable.n_boundaries_of_class) == {6}


def test_a_comparison_whose_samples_are_not_paired_has_no_numbers_and_says_the_pooled_result_is_the_only_reading(tmp_path):
    summary = summarised(tmp_path)['summary']
    other = summary[summary.condition_b == 'Other']
    assert len(other) and other.median_share.isna().all() and set(other.n_pairs) == {0} and set(other.n_pairs_designed) == {0}
    assert all('per-pair route not run: the condition is not paired' in r and 'pooled-condition result is the only reading' in r
               for r in other.reason)
    boundary = summarised(tmp_path)['consistency']
    assert 'Other' not in set(boundary.condition_b)               # no boundary rows for a condition without pairs


def test_one_pair_gives_its_own_share_and_says_there_is_no_spread(tmp_path):
    module = operator_module('tadcompare_pair_summary')
    one = DESIGN[DESIGN.pair.isin(['P1', ''])].iloc[:1]
    counts, summary, boundary, consistency = module.summarise(BOUNDARIES, one)
    sc = summary[(summary.level == 'type') & (summary['class'] == SC)].iloc[0]
    assert sc.n_pairs == 1 and sc.median_share == sc.share_min == sc.share_max == pytest.approx(.1)
    assert 'one donor pair' in sc.reason and set(boundary.same_class_in_every_pair) == {'yes'}


def test_a_pair_that_returns_no_boundary_has_no_share_and_the_summary_counts_the_pairs_that_do(tmp_path):
    module = operator_module('tadcompare_pair_summary')
    counts, summary, boundary, consistency = module.summarise(BOUNDARIES[BOUNDARIES.pair != 'P3'], DESIGN.iloc[:3])
    assert counts[counts.pair == 'P3'].share.isna().all()
    sc = summary[(summary.level == 'type') & (summary['class'] == SC)].iloc[0]
    assert (sc.n_pairs, sc.n_pairs_designed) == (2, 3) and sc.median_share == pytest.approx(.15)
    assert '1 of 3 pairs returned no boundary' in sc.reason


# ---- the measure reads the per-pair route first and the pooled route beside ----

def measure():
    return yaml.safe_load((SET / 'measures' / 'tadcompare_boundary_classes.yaml').read_text())


def test_the_pooled_limit_is_a_card_line_that_names_the_consequence():
    limits = [x for x in measure()['limits'] if x.get('card')]
    assert any(x['text'].startswith('condition maps are pooled; the donor pairing and the replicate spread are not used') for x in limits)


def test_the_per_pair_rows_are_the_primary_and_the_pooled_rows_are_the_named_beside_reading():
    m = measure()
    rows = m['summary']['rows']
    primary = [r for r in rows if not r.get('reading') and not r.get('beside')]
    assert primary and all(r['table'] in ('tadcompare/pair_type_summary.tsv', 'tadcompare/consistency_summary.tsv') for r in primary)
    pooled = [r for r in rows if r.get('reading') == 'condition_handling:pooled_condition']
    assert pooled and {r['table'] for r in pooled} == {'tadcompare/type_counts.tsv'}
    options = {o['name']: o for o in m['readings']['condition_handling']['options']}
    assert options['per_donor_pair'].get('default') and options['pooled_condition']['computed'] == 'beside'
    # the strength-change group and the position group are separate rows of the card
    labelled = {r['by'][-1] for r in rows if r['table'] == 'tadcompare/pair_type_summary.tsv'}
    assert labelled == {'class'}


def test_insulation_differential_points_to_the_boundary_change_classes():
    says = yaml.safe_load((SET / 'measures' / 'insulation_differential.yaml').read_text())['says']
    assert 'tadcompare_boundary_classes' in says


# ---- the class: a pooled-condition method used where the design is paired ----

POOLED_OPERATORS = {'merge_replicates', 'condition_boundaries', 'condition_merged_loops', 'condition_region_maps'}
# fragment -> (status, why). per_pair: a per-pair route runs beside the pooled one. The others pool replicates of a condition
# and are listed with why they are not members of the class that this lane fixes (only tadcompare is fixed here).
POOLED_CONDITION_FRAGMENTS = {
    'tadcompare': ('per_pair', 'fixed by TADP: tadcompare_pair_design / tadcompare_pairs / tadcompare_pair_summary run beside the pooled maps'),
    'condition-merged-loops': ('open', 'loops are called on each condition\'s pooled map (HICCUPS), then measured per sample; a per-pair loop call is a separate design'),
    'domain-family': ('open', 'domains are called on the control pool and, for condition-specific domains, on each condition''s own pooled map (condition_boundaries); the per-sample reading beside it is per_boundary / per_domain'),
    'reference-loops': ('control_only', 'the control pool calls the fixed loop positions; every sample is measured at them'),
    'pooled-reference': ('control_only', 'the pooled control map, the reference of fixed positions and of the E1 sign'),
    'qc-pool': ('not_a_comparison', 'merges the replicates a user confirmed as one library; no compared condition'),
    'correlation-maps': ('display', 'one Pearson map per condition for viewing; no class or count is compared'),
    'correlation-maps-juicer': ('display', 'one Pearson map per sample from the .hic files'),
    'region-maps': ('display', 'one contact map per condition and their log2 ratio for viewing'),
}


def steps_of(steps):
    for step in steps or []:
        yield step
        yield from steps_of(step.get('steps'))


def test_every_fragment_that_pools_replicates_by_condition_is_listed_with_its_status():
    found = {}
    for path in sorted((SET / 'fragments').glob('*/fragment.yaml')):
        doc = yaml.safe_load(path.read_text())
        used = {s.get('operator') for s in steps_of(doc.get('steps'))} & POOLED_OPERATORS
        if used:
            found[doc['name']] = used
    assert set(found) == set(POOLED_CONDITION_FRAGMENTS), (
        'a fragment pools replicates by condition: add it to POOLED_CONDITION_FRAGMENTS with its status (per_pair when a per-pair '
        f'route runs beside the pooled maps, else why it is not a member): {sorted(set(found) ^ set(POOLED_CONDITION_FRAGMENTS))}')
    for name, (status, why) in POOLED_CONDITION_FRAGMENTS.items():
        assert why and status in {'per_pair', 'open', 'control_only', 'not_a_comparison', 'display'}, name


def test_the_fragment_that_compares_conditions_by_the_package_runs_the_per_pair_route_beside_the_pooled_one():
    doc = yaml.safe_load((SET / 'fragments' / 'tadcompare' / 'fragment.yaml').read_text())
    operators = [s.get('operator') for s in steps_of(doc['steps'])]
    assert {'merge_replicates', 'tadcompare_boundaries', 'tadcompare_pair_design', 'tadcompare_pairs', 'tadcompare_pair_summary'} <= set(operators)
    assert set(doc['parameters']) >= {'paired_controls', 'pair_by'}


def test_the_design_is_one_plain_tsv_because_the_r_script_of_the_pair_run_reads_it_as_it_is(tmp_path):
    spec = yaml.safe_load((SET / 'operators' / 'tadcompare_pair_design.yaml').read_text())['operators']['tadcompare_pair_design']
    assert spec['outputs']['design']['files'] == ['result/tadcompare/pair_design.tsv']
    out = operator_module('tadcompare_pair_design').run(
        context(tmp_path, 'd'), {'reference': [matrix('c1', 'Ctl')], 'treatment': [matrix('t1', 'Trt')]},
        {'reference_condition': 'Ctl', 'pairs': {'t1': ['c1']}, 'pair_by': 'registry'})
    assert Path(out.files['design']).suffix == '.tsv' and Path(out.files['design']).read_text().startswith('condition_a\tsample_a')
