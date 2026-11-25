"""compartment_axis=e1_unless_off_axis: keep E1 unless it is off-axis (|rho| < floor) and another vector clears it by the margin.

The pilot rows are the Q01 EC-r2 orientation table (judging-ec Q01 FACTS.md, R1; the dev-lead addendum): the swapped fetal rows
had E1 clearly on-axis and a small gain, the 9Y chr10 rescue had E1 at 0.02. The numbers are hand arithmetic on the rule, not a
tuning: a difference of floor (0.1) on a floor of 0.1."""
import numpy as np
import pandas as pd
import pytest

from tests.core.library.test_compartment import BIN, axis_map, call_compartments
from tests.helpers.library import context, operator_module, shipped, table_input

eigs = operator_module('eigs_cis')
PILOT_KEPT = [  # (sample, chr, E1 |rho|, chosen E2 |rho|)
    ('E70_1', '2', 0.279, 0.368), ('E70_1', '7', 0.222, 0.341), ('E70_1', '18', 0.185, 0.220), ('E70_2', '9', 0.196, 0.199),
    ('E70_2', '2', 0.259, 0.355), ('E70_2', '7', 0.217, 0.306), ('E70_2', '18', 0.150, 0.238)]
PILOT_TAKEN = [('9Y_1', '10', 0.021, 0.304), ('9Y_2', '10', 0.012, 0.310)]
# Q01 EC-r3b (R3 judge J1, orientation.tsv L95, L251, L377, L503): E1 just above the floor and clearly dominated by E2
R3_DOMINATED = [('9Y_1', '10', 0.1174, 0.5389), ('9Y_2', 'X', 0.2365, 0.775), ('9Y_2', 'X', 0.2425, 0.780)]


@pytest.mark.parametrize('sample,chrom,e1,e2', PILOT_KEPT)
def test_a_pilot_row_with_e1_on_axis_keeps_e1_where_strongest_swapped_it(sample, chrom, e1, e2):
    rho = np.array([e1, e2, 0.05])
    assert eigs.choose_axis(rho, 'gc') == (1, 'strongest_rho')                      # what the old default did
    assert eigs.choose_axis(rho, 'e1_unless_off_axis') == (0, 'e1_on_axis')
    assert eigs.choose_axis(rho, 'E1') == (0, 'first_in_eigenvalue_order')


@pytest.mark.parametrize('sample,chrom,e1,e2', PILOT_TAKEN)
def test_a_pilot_row_with_e1_off_axis_takes_the_alternative(sample, chrom, e1, e2):
    rho = np.array([e1, e2, 0.05])
    best, reason = eigs.choose_axis(rho, 'e1_unless_off_axis')
    assert (best, reason) == (1, 'e1_off_axis_taken')
    note = eigs.axis_note(reason, rho, best)
    assert note == f'axis E2 taken: E1 |rho| {e1:.3g} < floor 0.1 (E2 {e2:.3g}, margin 0.1)'


def test_floor_and_margin_boundaries_by_hand():
    rule = lambda *rho: eigs.choose_axis(np.array(rho), 'e1_unless_off_axis')
    assert rule(0.1, 0.19, 0.0) == (0, 'e1_on_axis')                      # at the floor E1 is on-axis (rho >= floor) unless another vector dominates it
    assert rule(0.1, 0.9, 0.0) == (1, 'e1_dominated_taken')               # ... as 0.9 does (the dominance clause, below)
    assert rule(0.099, 0.9, 0.0) == (1, 'e1_off_axis_taken')            # just under it, a far better vector
    assert rule(0.099, 0.198, 0.0) == (0, 'e1_off_axis_kept')           # gain 0.099 < margin 0.1: near tie, E1 stays
    assert rule(0.099, 0.2, 0.0) == (1, 'e1_off_axis_taken')            # gain 0.101
    assert rule(0.02, 0.09, 0.05) == (0, 'e1_off_axis_kept')            # no vector reaches the floor: E1 stays, and says so
    assert rule(0.03, 0.25, 0.4) == (2, 'e1_off_axis_taken')            # several clear it: the strongest of them
    assert rule(0.03, 0.4, 0.4) == (1, 'e1_off_axis_taken')             # a tie among alternatives: the lower rank
    assert rule(np.nan, 0.9, 0.9) == (0, 'e1_not_evaluable')            # nothing to judge E1 by
    assert rule(0.01, np.nan, 0.3) == (2, 'e1_off_axis_taken')          # an undefined alternative is not a candidate
    # the floor and the margin are parameters of the rule, and the rule reads them
    assert eigs.choose_axis(np.array([0.3, 0.9, 0.0]), 'e1_unless_off_axis', floor=0.5, margin=0.1) == (1, 'e1_off_axis_taken')
    assert eigs.choose_axis(np.array([0.03, 0.12, 0.0]), 'e1_unless_off_axis', floor=0.1, margin=0.05) == (1, 'e1_off_axis_taken')


def test_the_operator_defaults_are_the_constants_and_say_their_source():
    spec = shipped().operators['compartment_call'].spec['params']
    assert spec['axis_floor']['default'] == eigs.AXIS_FLOOR == 0.1 and spec['axis_margin']['default'] == eigs.AXIS_MARGIN == 0.1
    assert 'quality.yaml' in spec['axis_floor']['basis'] and 'library choice' in spec['axis_margin']['basis']
    assert 'e1_unless_off_axis' in eigs.AXES and 'gc' in eigs.AXES and 'E1' in eigs.AXES   # nothing lost: strongest stays named


def test_operator_on_a_map_whose_e1_is_above_the_floor_keeps_it_unless_dominated_and_the_table_reads_by_rank(tmp_path):
    lib = shipped()
    path = axis_map(tmp_path / 'axis.mcool')                          # E1 |rho| with GC 0.113, E2 0.898 (chrA, whole chromosome)
    kept = call_compartments(lib, tmp_path, path, 'kept', method='cooltools', axis='e1_unless_off_axis', axis_dominance=100.0)   # no dominance clause
    dominated = call_compartments(lib, tmp_path, path, 'dominated', method='cooltools', axis='e1_unless_off_axis')              # the default: 0.898 is 7.9 times 0.113
    strongest = call_compartments(lib, tmp_path, path, 'strongest', method='cooltools', axis='gc')
    plain = call_compartments(lib, tmp_path, path, 'plain', method='cooltools', axis='E1')
    assert kept.facts['track']['eigvec_index'] == {'chrA': 1} and strongest.facts['track']['eigvec_index'] == {'chrA': 2}
    assert dominated.facts['track']['eigvec_index'] == {'chrA': 2}
    said = dominated.facts['track']['axis_choice']['chrA']
    assert said['reason'] == 'e1_dominated_taken' and said['note'].startswith('axis E2 taken: E1 |rho| 0.113 is dominated by E2 0.898')
    np.testing.assert_allclose(pd.read_parquet(kept.files['track']).E1, pd.read_parquet(plain.files['track']).E1, equal_nan=True)
    assert kept.facts['track']['axis'] == 'e1_unless_off_axis' and kept.facts['track']['axis_candidates'] == 3
    choice = kept.facts['track']['axis_choice']['chrA']
    assert choice['chosen'] == 1 and choice['reason'] == 'e1_on_axis' and choice['note'] is None
    assert 0.1 <= choice['abs_rho']['E1'] < 0.2 and choice['abs_rho']['E2'] > 0.8
    # the same map, the floor raised above E1's rho: E1 is now off-axis and the far stronger E2 is taken, with the sentence
    raised = call_compartments(lib, tmp_path, path, 'raised', method='cooltools', axis='e1_unless_off_axis', axis_floor=0.2)
    assert raised.facts['track']['eigvec_index'] == {'chrA': 2}
    note = raised.facts['track']['axis_choice']['chrA']['note']
    assert note.startswith('axis E2 taken: E1 |rho| 0.113 < floor 0.2 (E2 0.898') and raised.stats['axis_notes'] == {'chrA': note}
    # the orientation table: real ranks, the chosen index, why; no column holds "the chosen" under the name of a rank
    for done, index, reason in ((kept, 1, 'e1_on_axis'), (raised, 2, 'e1_off_axis_taken'), (strongest, 2, 'strongest_rho'),
                                (dominated, 2, 'e1_dominated_taken')):
        track = table_input(done.files['track'], 'pc1_track', 'track', **{**done.facts['track'], 'condition': 'Control'})
        output = lib.operators['compartment_orientation'].run(context(tmp_path, 'o' + reason), {'tracks': [track]}, {'depth_seed': None})
        [row] = pd.read_parquet(output.files['orientation']).itertuples(index=False)
        assert (row.chosen_index, row.axis_reason, row.orientation_track) == (index, reason, 'gc')
        assert (row.abs_rho_e1, row.abs_rho_e2, row.abs_rho_e3) == pytest.approx(
            tuple(choice['abs_rho'][k] for k in ('E1', 'E2', 'E3')), abs=1e-12)     # the same three numbers, whatever was taken
        assert row.abs_rho_chosen == pytest.approx(choice['abs_rho'][f'E{index}'], abs=1e-12)
        assert row.strongest_index == 2 and row.e2_stronger                      # what axis=gc would take, beside what was taken
        assert (row.axis_note is None) == (reason == 'e1_on_axis')


def test_an_object_without_the_per_rank_record_is_mapped_back_to_its_ranks(tmp_path):
    """Tracks made before axis_choice existed: slot E1 = the vector taken, slot E2 = the one that took its place."""
    orientation = operator_module('compartment_orientation')
    run = orientation.by_rank
    assert run(None, 2, {'E1': 0.9, 'E2': 0.1})[0] == {'E1': 0.1, 'E2': 0.9, 'E3': None}
    assert run(None, 1, {'E1': 0.4, 'E2': 0.2})[0] == {'E1': 0.4, 'E2': 0.2, 'E3': None}
    ranks, reason, note = run(None, 3, {'E1': 0.7, 'E2': 0.2})
    assert ranks == {'E1': None, 'E2': 0.2, 'E3': 0.7} and reason == 'not_recorded' and note is None


def test_the_pc1_orientation_check_prints_the_axis_that_was_taken_and_why():
    """A switch reaches the card: the check's summary names the region, the sample and the sentence ("axis E2 taken: E1 |rho| ... < floor")."""
    from types import SimpleNamespace

    from hicagent.checks import run_check
    lib = shipped()
    rho = np.array([0.021, 0.304, 0.05])
    best, reason = eigs.choose_axis(rho, 'e1_unless_off_axis')
    note = eigs.axis_note(reason, rho, best)
    fields = {'sample': '9Y_1', 'axis': 'e1_unless_off_axis', 'axis_candidates': 3, 'correlation_metric': 'spearman',
              'gene_density_correlation': {'10': {'E1': 0.304, 'E2': 0.021}, '1': {'E1': 0.25, 'E2': 0.15}},
              'eigvec_index': {'10': 2, '1': 1},
              'axis_choice': {'10': {'chosen': 2, 'reason': reason, 'abs_rho': {'E1': 0.021, 'E2': 0.304, 'E3': 0.05}, 'note': note},
                              '1': {'chosen': 1, 'reason': 'e1_on_axis', 'abs_rho': {'E1': 0.25, 'E2': 0.15, 'E3': 0.1}, 'note': None}}}
    store = SimpleNamespace(get=lambda oid: {'facts': {k: {'value': v, 'source': 'engine'} for k, v in fields.items()}})
    result = run_check(lib, 'pc1_orientation', {'track': ['t']}, {}, store)
    assert 'axis E2 taken: E1 |rho| 0.021 < floor 0.1 (E2 0.304, margin 0.1)' in result['summary']
    assert '10: axis E2 taken' in result['summary'] and 'E2 in 10' in result['summary']


@pytest.mark.parametrize('sample,chrom,e1,e2', R3_DOMINATED)
def test_an_e1_above_the_floor_that_another_vector_dominates_is_replaced_and_says_why(sample, chrom, e1, e2):
    rho = np.array([e1, e2, 0.05])
    best, reason = eigs.choose_axis(rho, 'e1_unless_off_axis')
    assert (best, reason) == (1, 'e1_dominated_taken')                       # E1 >= floor 0.1 (on-axis under the old rule), E2 >= 2 x E1
    assert e1 >= eigs.AXIS_FLOOR and e2 >= 2 * e1 and e2 - e1 >= eigs.AXIS_MARGIN
    assert eigs.axis_note(reason, rho, best) == (f'axis E2 taken: E1 |rho| {e1:.3g} is dominated by E2 {e2:.3g} '
                                                 '(at least 2 times E1 and 0.1 above it)')
    assert eigs.choose_axis(rho, 'E1') == (0, 'first_in_eigenvalue_order') and eigs.choose_axis(rho, 'gc')[0] == 1   # named options unchanged


def test_the_fetal_rows_that_must_stay_on_e1_have_ratios_below_two_and_stay():
    ratios = [e2 / e1 for _, _, e1, e2 in PILOT_KEPT]
    assert max(ratios) < 2 and min(ratios) >= 0.99                                        # 1.32, 1.54, 1.19, 1.02, 1.37, 1.41, 1.59
    assert eigs.choose_axis(np.array([0.368, 0.279, 0.0]), 'e1_unless_off_axis') == (0, 'e1_on_axis')   # the lead's example, E1 the larger
    assert eigs.choose_axis(np.array([0.279, 0.368, 0.0]), 'e1_unless_off_axis') == (0, 'e1_on_axis')   # 0.368 against 0.279: 1.32
    assert eigs.choose_axis(np.array([0.222, 0.341, 0.0]), 'e1_unless_off_axis') == (0, 'e1_on_axis')   # 1.54
    for _, _, e1, e2 in PILOT_TAKEN:                                                                     # the off-axis rescues are still floor rescues
        assert eigs.choose_axis(np.array([e1, e2, 0.0]), 'e1_unless_off_axis')[1] == 'e1_off_axis_taken'


def test_dominance_boundaries_by_hand_and_the_margin_still_applies():
    rule = lambda *rho, **kw: eigs.choose_axis(np.array(rho), 'e1_unless_off_axis', **kw)
    assert rule(0.2, 0.4, 0.0) == (1, 'e1_dominated_taken')            # exactly twice, 0.2 above
    assert rule(0.2, 0.399, 0.0) == (0, 'e1_on_axis')                  # just under twice
    assert rule(0.15, 0.3, 0.0) == (1, 'e1_dominated_taken')           # twice, and exactly the margin 0.15 > 0.1 above
    assert rule(0.06, 0.2, 0.0) == (1, 'e1_off_axis_taken')            # below the floor: the floor clause answers first, as before
    assert rule(0.06, 0.12, 0.0) == (0, 'e1_off_axis_kept')            # 2.0 times but only 0.06 above: the margin holds on both clauses
    assert rule(0.1, 0.19, 0.0) == (0, 'e1_on_axis')                   # 1.9 times: stays
    assert rule(0.1, 0.2, 0.0) == (1, 'e1_dominated_taken')            # 2.0 times and 0.1 above (floating point: 0.2 - 0.1 >= 0.1)
    assert rule(0.1, 0.2, 0.0, margin=0.15) == (0, 'e1_on_axis')       # the margin is read by the clause: 0.1 above is not 0.15
    assert rule(0.2, 0.5, 0.6) == (2, 'e1_dominated_taken')            # several dominate: the strongest
    assert rule(0.2, 0.5, 0.5) == (1, 'e1_dominated_taken')            # a tie: the lower rank
    assert rule(0.2, 0.5, 0.0, dominance=3) == (0, 'e1_on_axis')       # the ratio is a parameter, and the rule reads it
    assert rule(0.2, 0.5, 0.0, dominance=2.5) == (1, 'e1_dominated_taken')
    assert rule(np.nan, 0.9, 0.9) == (0, 'e1_not_evaluable')           # nothing to judge E1 by


def test_the_dominance_ratio_is_a_declared_parameter_with_its_source():
    spec = shipped().operators['compartment_call'].spec['params']
    assert spec['axis_dominance']['default'] == eigs.AXIS_DOMINANCE == 2.0
    basis = spec['axis_dominance']['basis']
    assert 'library choice' in basis and '1.54' in basis and '0.539' in basis
    assert 'axis_dominance' in eigs.AXIS_RULES['e1_unless_off_axis']
