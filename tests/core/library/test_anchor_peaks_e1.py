"""E1 (4b): anchor peaks and loop sets. `all` is computed beside `any` (anchor_peak_rules), the union of the peaks of every
condition is an option, a gained loop set (called in B, not in A) and loop length classes are values the caller gives, and a
class check walks every measure that reads the fixed positions. Synthetic tables; the operators are called directly."""
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
import yaml

from hicagent.schema import StepInput
from tests.core.library.test_motif_orientation import COORDS, orientation_run, write
from tests.helpers.library import SET, context, defaults, operator_module, shipped

BEDPE = ['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2']
BIN = 10000
CORE = Path(SET)


# ---- anchor_peak_rules: any is the primary, all beside --------------------------------------------------------

def beside(tmp_path, **params):
    from tests.core.library import test_motif_orientation as t
    out = {}
    original = shipped().operators['loop_anchor_motifs'].run

    def run(ctx, inputs, p):
        result = original(ctx, inputs, p)
        out['result'] = result
        return result

    shipped().operators['loop_anchor_motifs'].run = run
    try:
        row, loops = orientation_run(tmp_path, **params)
    finally:
        shipped().operators['loop_anchor_motifs'].run = original
    return row, loops, pd.read_parquet(out['result'].files['summary_by_rule'])


def test_all_is_computed_beside_any_and_the_primary_table_is_the_one_any_alone_gives(tmp_path):
    only, only_loops = orientation_run(tmp_path / 'only', peak_rule='any')
    both, both_loops, by_rule = beside(tmp_path / 'both', peak_rules=['any', 'all'])
    assert both.drop(labels=['peak_rule']).equals(only.drop(labels=['peak_rule'])) or both.equals(only)
    assert both.peak_rule == 'any' and both_loops.equals(only_loops)
    # the beside table is what peak_rule=all alone gives
    alone, alone_loops = orientation_run(tmp_path / 'alone', peak_rule='all')
    [row] = by_rule.to_dict('records')
    assert row['peak_rule'] == 'all'
    for column in ('n_loops', 'n_peak_eligible', 'n_oriented', 'n_convergent', 'frac_convergent', 'p_convergent_binomial', 'p_floor'):
        assert row[column] == pytest.approx(alone[column])
    assert (row['n_peak_eligible'], row['n_oriented']) == (4, 4)      # one loop's left anchor has CTCF but no SMC3 peak


def test_all_first_makes_all_the_primary_and_any_the_beside_row(tmp_path):
    row, loops, by_rule = beside(tmp_path, peak_rules=['all', 'any'])
    assert row.peak_rule == 'all' and (row.n_peak_eligible, row.n_oriented) == (4, 4)
    assert set(loops.peak_rule) == {'all'} and by_rule.peak_rule.tolist() == ['any'] and by_rule.n_oriented.iat[0] == 5


def test_one_rule_writes_an_empty_beside_table_and_an_unknown_rule_is_refused(tmp_path):
    row, _, by_rule = beside(tmp_path, peak_rules=['any'])
    assert by_rule.empty and row.peak_rule == 'any'
    with pytest.raises(ValueError, match='unknown peak_rule'):
        orientation_run(tmp_path / 'bad', peak_rules=['some'])


def test_the_floor_and_the_eligible_n_are_on_every_row(tmp_path):
    row, _ = orientation_run(tmp_path, peak_rule='all')
    assert row.p_floor == pytest.approx(0.25 ** row.n_oriented) and row.n_peak_eligible >= row.n_oriented
    assert row.not_evaluable == ''


# ---- union of the peaks of every condition ---------------------------------------------------------------------

def test_union_reads_the_factors_peaks_of_every_condition_where_reference_reads_one(tmp_path):
    # SMC3 was assayed in both conditions but each call lists one anchor: no condition alone has both factors at both anchors.
    peaks = pd.DataFrame([('chrT', 1010, 1060, 'C', 'CTCF'), ('chrT', 2010, 2060, 'C', 'CTCF'), ('chrT', 1000, 1090, 'C', 'SMC3'),
                          ('chrT', 2000, 2090, 'T', 'SMC3')], columns=COORDS + ['condition', 'definition'])
    sites = pd.DataFrame([('chrT', 1020, 1039, '+', 10.0), ('chrT', 2020, 2039, '-', 11.0)], columns=COORDS + ['strand', 'score'])
    motifs = write(tmp_path / 'motifs/coordinates.parquet', sites[COORDS])
    write(tmp_path / 'motifs/annotations.parquet', sites[['strand', 'score']])
    loops = write(tmp_path / 'loops.parquet', pd.DataFrame([('chrT', 1000, 1100, 'chrT', 2000, 2100)], columns=BEDPE))
    combined = write(tmp_path / 'peaks.parquet', peaks)

    def run(peaks_from):
        out = shipped().operators['loop_anchor_motifs'].run(context(tmp_path / peaks_from, 'out'), {
            'loops': [StepInput('l', 'loop_set', loops, None, {})], 'peaks': [StepInput('p', 'peak_set', combined, None, {})],
            'motifs': [StepInput('m', 'motif_set', motifs, None, {})]},
            dict(reference_condition='C', flank_bins=0, rule='unanimous', peak_rule='all', peaks_from=peaks_from,
                 score_column='score', strand_column='strand', random_draws=5, random_seed=0, depth_seed=None))
        return pd.read_parquet(out.files['summary']).iloc[0]

    assert (run('reference').n_peak_eligible, run('reference').n_oriented) == (0, 0)
    union = run('union')
    assert (union.n_peak_eligible, union.n_oriented, union.n_convergent) == (1, 1, 1) and union.peaks_condition == 'union'
    assert union.n_peaks == 4     # CTCF's two peaks and SMC3's two peaks, each factor merged on its own


def test_union_merges_overlapping_peaks_of_one_factor_and_keeps_factors_apart():
    module = operator_module('loop_anchor_motifs')
    combined = pd.DataFrame([('chrT', 100, 200, 'C', 'CTCF: reproducible'), ('chrT', 150, 300, 'T', 'CTCF: reproducible'),
                             ('chrT', 120, 180, 'C', 'SMC3'), ('chrT', 120, 180, 'T', 'SMC3')],
                            columns=COORDS + ['condition', 'definition'])
    union = module.union_peaks(combined)
    assert sorted(map(tuple, union[COORDS + ['definition']].values.tolist())) == [
        ('chrT', 100, 300, 'CTCF'), ('chrT', 120, 180, 'SMC3')]


# ---- distance classes in the orientation summary -----------------------------------------------------------------

def test_distance_classes_add_a_row_per_class_beside_the_whole_set(tmp_path):
    row, loops = orientation_run(tmp_path, distance_classes=[[0, 1500], [1500, -1]], distance_class_tolerance_bp=50000)
    summary = pd.read_parquet(next(Path(tmp_path).glob('out/**/summary.parquet')))
    by = summary.set_index('loop_set')
    whole = by.loc['fixed'] if 'fixed' in by.index else summary.iloc[0]
    assert summary.distance_class.tolist().count('') == 1 and whole.n_loops == 5
    short, long_ = summary[summary.distance_class.eq('0bp-1500bp')].iloc[0], summary[summary.distance_class.eq('>=1500bp')].iloc[0]
    assert (short.n_loops, long_.n_loops) == (2, 3)
    assert short.loop_set.endswith('[0bp-1500bp]') and loops.distance_class.tolist() == ['0bp-1500bp', '>=1500bp', '0bp-1500bp', '>=1500bp', '>=1500bp']


# ---- fixed_loops: gained sets and classes ---------------------------------------------------------------------------

def loops_of(*pairs, width=BIN):
    return pd.DataFrame([('chr1', a, a + width, 'chr1', b, b + width) for a, b in pairs], columns=BEDPE)


def loop_obj(tmp_path, name, frame, **facts):
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / f'{name}.parquet'
    frame.to_parquet(path)
    return SimpleNamespace(path=path, facts=facts, object_id=name, type='loop_set')


def fixed(tmp_path, sets, exclude=(), **params):
    ctx = SimpleNamespace(staging=tmp_path / 'staging', nproc=1)
    out = operator_module('fixed_loops').run(ctx, {'sets': sets, 'exclude': list(exclude)},
                                             defaults(shipped(), 'fixed_loops', bin_size=BIN, **params))
    return pd.read_parquet(out.files['loops']), out


def test_gained_loops_are_the_loops_of_the_other_conditions_that_match_no_fixed_loop(tmp_path):
    control = loop_obj(tmp_path, 'control', loops_of((100000, 500000), (200000, 800000)), sample='c1', condition='Control')
    treated = loop_obj(tmp_path, 'treated', loops_of((100000, 500000), (300000, 900000), (305000, 905000)), sample='t1', condition='Treated')
    fixed_set = loop_obj(tmp_path, 'fixed', loops_of((100000, 500000), (200000, 800000)), sample='fixed')
    table, out = fixed(tmp_path, [control, treated], [fixed_set], leave_out_condition='Control')
    # the control's own loops and the treated loop that is a fixed loop leave; the two treated loops within one bin are one
    assert list(zip(table.start1, table.start2)) == [(300000, 900000)]
    assert out.facts['loops']['derivation']['method'].startswith('gained loops') and out.facts['loops']['derivation']['n_excluded'] == 1
    assert out.facts['loops']['sample'] == 'gained' and out.stats['n_loops'] == 1


def test_gained_conditions_name_the_conditions_read_and_no_switch_changes_nothing(tmp_path):
    control = loop_obj(tmp_path, 'control', loops_of((100000, 500000)), sample='c1', condition='Control')
    a = loop_obj(tmp_path, 'a', loops_of((300000, 900000)), sample='a1', condition='A')
    b = loop_obj(tmp_path, 'b', loops_of((600000, 1200000)), sample='b1', condition='B')
    fixed_set = loop_obj(tmp_path, 'fixed', loops_of((100000, 500000)), sample='fixed')
    table, _ = fixed(tmp_path / 'a', [control, a, b], [fixed_set], include_conditions=['B'])
    assert list(table.start1) == [600000]
    plain, out = fixed(tmp_path / 'plain', [control, a, b])
    assert len(plain) == 3 and 'distance_class' not in plain and 'excluded_sets' not in out.facts['loops']['derivation']


def test_distance_classes_keep_and_label_loops_by_length(tmp_path):
    one = loop_obj(tmp_path, 'one', loops_of((100000, 400000), (100000, 700000), (100000, 1000000), (100000, 1500000)), sample='s')
    table, out = fixed(tmp_path, [one], distance_classes=[300000, 600000])
    assert dict(zip(table.start2 - table.start1, table.distance_class)) == {300000: '300kb', 600000: '600kb'}
    assert out.stats['distance_classes'] == {'300kb': 1, '600kb': 1}
    with pytest.raises(ValueError, match='cannot parse'):
        fixed(tmp_path / 'bad', [one], distance_classes=['near'])


def test_parse_distance_classes_reads_scalars_intervals_and_open_ends():
    parse = operator_module('fixed_loops').parse_distance_classes
    assert parse([300000], 50000) == [('300kb', 250000, 350000)]
    assert [c[0] for c in parse(['250kb-350kb', '600kb+', '>=1Mb', [0, 1500]], 0)] == ['250kb-350kb', '>=600kb', '>=1Mb', '0bp-1500bp']
    with pytest.raises(ValueError, match='non-negative'):
        parse([300000], -1)


# ---- the class: a measure reading the fixed positions has a gained-set reading or a stated reason ----------------------

# found by the walk below and fixed by E1
FIXED = {'anchor_motif_orientation'}
# found and left open (E1 wires the gained set into the orientation only; strength at a gained set is its own package)
OPEN = {
    'loop_strength': 'loop_strength reads the control fixed loops only; Wutz 2017 Fig. 9D-E reads strength at the gained 300/600 kb loops. '
                     'Needs the gained set as a second `positions` of loop-strength-change (the card task owns its summary rows).',
    'loop_recovery': 'the recovered fraction of the strength of the fixed loops (same fragment as loop_strength): a gained-set reading comes with loop_strength.',
    'loop_apa': 'APA at the fixed loops only; the same second `positions` as loop_strength.',
    'loop_strength_by_anchor_peaks': 'groups the fixed loops by anchor peaks; a gained-set grouping is a second `positions`.',
    'loop_anchor_pair_contacts': 'contacts of anchor pairs of the fixed set; no gained-set reading yet.',
}
# walked and not members: they read the fixed positions but the gained set is not their question
NOT_MEMBERS = {
    'loop_count_change': 'counts loops called on each condition\'s merged map; the gained loops are what it counts, not a set it reads',
}


def reading_fixed_positions():
    fragments = {}
    for path in (CORE / 'fragments').glob('*/fragment.yaml'):
        spec = yaml.safe_load(path.read_text())
        fragments[spec['name']] = spec
    found = {}
    for path in sorted((CORE / 'measures').glob('*.yaml')):
        measure = yaml.safe_load(path.read_text())
        fragment = fragments.get(measure.get('fragment'))
        if fragment and (fragment.get('inputs') or {}).get('positions', {}).get('type') == 'loop_set':
            found[measure['measure']] = measure
    return found


def test_every_measure_reading_the_fixed_positions_has_a_gained_set_reading_or_a_stated_reason():
    found = reading_fixed_positions()
    unknown = sorted(set(found) - FIXED - set(OPEN) - set(NOT_MEMBERS))
    assert not unknown, f'{unknown} read the fixed loop positions: give them a gained-set reading (gained_loops) or list them with a reason'
    stale = sorted((FIXED | set(OPEN) | set(NOT_MEMBERS)) - set(found))
    assert not stale, f'{stale} no longer read the fixed positions: remove them from the lists'
    for name in FIXED:
        parameters = found[name].get('parameters') or {}
        assert 'gained_loops' in parameters and 'loop_distance_classes' in parameters, name


# ---- NL-3a: the context rule for anchor_peak_rules (built beside; the default flip is its own commit) ---------------------

COHESIN = 'SMC3,RAD21,SMC1A,STAG1,STAG2'


def peak_rule(sets, peak_sets, reference='Control', groups=('CTCF', COHESIN)):
    from tests.helpers.library import rule_module
    return rule_module('peaks.anchor_rules').anchor_rules(
        list(groups), {'params': {'peak_sets': peak_sets, 'reference_condition': reference},
                       'inputs': {'registered_peak_factors': sets}})['value']


def test_the_rule_gives_all_beside_any_only_when_the_reference_has_both_a_ctcf_and_a_cohesin_peak_set():
    sets = {'ctcf': dict(condition='Control', factor='CTCF'), 'smc3': dict(condition='Control', factor='smc3'),
            'rad21_t': dict(condition='Treated', factor='RAD21'), 'h3k27ac': dict(condition='Control', factor='H3K27ac'),
            'unnamed': dict(condition='Control', factor=None)}
    assert peak_rule(sets, ['ctcf', 'smc3']) == ['all', 'any']
    assert peak_rule(sets, ['ctcf']) == ['any']                                  # one peak set: any and all are the same
    assert peak_rule(sets, ['ctcf', 'h3k27ac']) == ['any']                       # two sets, but no cohesin subunit
    assert peak_rule(sets, ['ctcf', 'rad21_t']) == ['any']                       # the cohesin set is another condition's
    assert peak_rule(sets, ['ctcf', 'unnamed']) == ['any']                       # no declared factor counts for no group
    assert peak_rule(sets, ['smc3'], groups=('CTCF',)) == ['any']                # a rule string with one group is not applied
    assert peak_rule(sets, [], reference='Control') == ['any']
