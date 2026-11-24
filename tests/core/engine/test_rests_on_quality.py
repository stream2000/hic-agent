"""The interim card line of quality (DESIGN-QUALITY §3.3, commit Q-d): "Rests on k of n <units> (<fact>: <criterion>); not
established: <unit value>, …", read from the receipt's `quality` check rows of the requirements that reached the measure. The
record is the engine's (hicagent.quality.row_record); the card computes nothing."""
from hicagent.quality import rests_on_quality_line
from tests.core.engine.test_rests_on import cards, line_of, strength_card  # noqa: F401


def record(requirement, fact, criterion, units, k, failing, measures=('m',), consequence='unchecked', tag=''):
    return {'check': 'quality', 'result': 'unchecked' if failing else 'pass', 'key': requirement + str(k),
            'quality': {'requirement': requirement, 'fact': fact, 'criterion': criterion, 'consequence': consequence, 'units': units,
                        'n': k + len(failing), 'k': k, 'measures': list(measures), 'steps': ['s'], 'not_established': failing,
                        'met': [f'{tag}ok {i}' for i in range(k)]}}


def weak(unit, rho, basis='GC'):
    sample, _, region = unit.partition(' ')
    return {'unit': unit, 'result': 'unchecked', 'reason': '', 'measured': {'rho': rho, 'basis': basis, 'region': region, 'sample': sample}}


ORIENTATION = ('orientation', 'orientation', {'min_abs_rho': 0.1}, 'oriented units')


def test_the_line_names_k_of_n_the_criterion_and_each_unit_that_is_not_established_with_its_value():
    rows = [record(*ORIENTATION, 29, [weak('9Y_1 chr10', 0.017), weak('9Y_2 chr10', 0.027), weak('9Y_2 chrX', 0.063)])]
    assert rests_on_quality_line(rows, 'm') == [
        'Rests on 29 of 32 oriented units (orientation: |ρ| ≥ 0.1 with GC); not established: 9Y_1 chr10 ρ 0.017, '
        '9Y_2 chr10 ρ 0.027, 9Y_2 chrX ρ 0.063']


def test_orientation_is_always_said_the_other_facts_only_when_a_unit_fails_and_a_measure_the_row_did_not_reach_has_no_line():
    ok = record(*ORIENTATION, 32, [])
    assert rests_on_quality_line([ok], 'm') == ['Rests on 32 of 32 oriented units (orientation: |ρ| ≥ 0.1)']
    assert rests_on_quality_line([ok], 'other') == []
    weights = record('converged', 'converged', {'value': True}, 'balanced maps', 4, [])
    assert rests_on_quality_line([weights], 'm') == []
    bad = record('converged', 'converged', {'value': True}, 'balanced maps', 1,
                 [{'unit': f'C{i} weight', 'result': 'unchecked', 'reason': '', 'measured': {'value': False}} for i in range(10)])
    line, = rests_on_quality_line([bad], 'm')
    assert line.startswith('Rests on 1 of 11 balanced maps (converged); not established: C0 weight, C1 weight') and line.endswith('and 2 more')


def test_the_units_not_established_are_named_in_the_same_order_whatever_order_the_rows_gave_them():
    a = record(*ORIENTATION, 1, [weak('S2 chr1', 0.01), weak('S1 chr2', 0.02), weak('S1 chr1', 0.03)])
    b = record(*ORIENTATION, 1, [weak('S1 chr1', 0.03), weak('S1 chr2', 0.02), weak('S2 chr1', 0.01)])
    assert rests_on_quality_line([a], 'm') == rests_on_quality_line([b], 'm')
    assert 'not established: S1 chr1 ρ 0.03, S1 chr2 ρ 0.02, S2 chr1 ρ 0.01' in rests_on_quality_line([a], 'm')[0]


def test_units_whose_correlation_is_undefined_are_one_clause_by_region_and_the_weak_ones_keep_their_values():
    undefined = [weak(f'S{i} {region}', None) for i in range(14) for region in ('chr21_p', 'chr22_p')] + [weak('S3 chr3_q', None)]
    rows = [record(*ORIENTATION, 580, [weak('S1 chr19_q', 0.0983), *undefined])]
    line, = rests_on_quality_line(rows, 'm')
    assert line == ('Rests on 580 of 610 oriented units (orientation: |ρ| ≥ 0.1 with GC); not established: S1 chr19_q ρ 0.0983; '
                    'ρ undefined (too few bins): chr21_p, chr22_p in 14 samples; chr3_q in 1 sample')
    only, = rests_on_quality_line([record(*ORIENTATION, 3, [weak('S1 chr21_p', None)])], 'm')
    assert only == 'Rests on 3 of 4 oriented units (orientation: |ρ| ≥ 0.1 with GC); ρ undefined (too few bins): chr21_p in 1 sample'


def test_a_refuse_row_is_a_coverage_row_not_a_line_and_the_same_unit_in_two_rows_is_named_once():
    refuse = record('finite_table', 'finite_fraction', {'above': 0}, 'bins with a value', 0, [weak('S1', None)], consequence='refuse')
    assert rests_on_quality_line([refuse], 'm') == []
    a, b = (record(*ORIENTATION, 3, [weak('S1 chr1', 0.01)], tag='a'), record(*ORIENTATION, 2, [weak('S1 chr1', 0.01)], tag='b'))
    assert rests_on_quality_line([a, b], 'm') == [
        'Rests on 5 of 6 oriented units (orientation: |ρ| ≥ 0.1 with GC); not established: S1 chr1 ρ 0.01']


def test_the_card_of_a_measure_carries_the_line_under_its_readings(tmp_path):
    import hicagent.quality  # noqa: F401
    row = record(*ORIENTATION, 2, [weak('a chr1', 0.02)], measures=('compartment_strength',))
    card = strength_card_with_checks(tmp_path, [row])
    assert line_of(card, 'Rests on 2 of 3 oriented units') == (
        'Rests on 2 of 3 oriented units (orientation: |ρ| ≥ 0.1 with GC); not established: a chr1 ρ 0.02')


def strength_card_with_checks(tmp_path, checks):
    import tests.core.engine.test_rests_on as base
    original = base.cards.cards
    seen = {}

    def with_checks(receipt, *args, **kwargs):
        receipt['checks'] = checks
        seen['receipt'] = receipt
        return original(receipt, *args, **kwargs)
    base.cards.cards = with_checks
    try:
        return base.strength_card(tmp_path, own=15)
    finally:
        base.cards.cards = original


def test_a_run_over_maps_that_did_not_converge_says_so_on_the_card_of_every_measure_that_reads_them_and_the_run_goes_on(tmp_path):
    """End to end on the toy registry: the plan places the `converged` row on the weight readers, the run records the units on
    the receipt's check row with the measures it reached, and the card of compartment_strength says k of n and names the maps."""
    import json
    from tests.core.engine.test_quality_requires import weighted_workspace
    result = weighted_workspace(tmp_path, converged=False).compose(['compartment_strength'], params={'chroms': ['chrA']})
    assert result['status'] == 'completed', result.get('errors')
    receipt = json.loads(open(result['receipt_path']).read())          # the reply keeps a row's line; the receipt keeps its units
    rows = [c['quality'] for c in receipt['checks'] if c.get('quality') and c['quality']['requirement'] == 'converged']
    assert rows and 'compartment_strength' in rows[0]['measures'] and rows[0]['k'] == 0 and rows[0]['not_established']
    text = json.dumps(result, default=str)
    assert 'Rests on 0 of 4 balanced maps (converged); not established: C1 weight' in text
