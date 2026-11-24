"""The pc1_orientation check does not let a vanishing correlation orient an axis: below the declared minimum |ρ| the unit is
`unchecked` with the reason (never `pass`), at or above it the check is as before, and a strong negative on a supplied axis is
still a mismatch. Synthetic correlations only."""
from types import SimpleNamespace

import pytest

from hicagent.checks import run_check
from tests.helpers.library import shipped

CHECK = 'pc1_orientation'


def judged(regions, axis=None, candidates=1, key='gc_correlation'):
    facts = {key: {name: {'E1': rho, 'E2': None} for name, rho in regions.items()}, 'correlation_metric': 'spearman',
             'axis_candidates': candidates, **({'axis': axis} if axis else {})}
    store = SimpleNamespace(get=lambda oid: {'facts': {k: {'value': v, 'source': 'engine'} for k, v in facts.items()}})
    return run_check(shipped(), CHECK, {'track': ['t']}, {}, store)


def results(row):
    return {v['unit'].split(' × ')[1]: v['result'] for v in row['verdicts']}


def test_the_minimum_is_declared_with_a_library_source():
    declared = shipped().checks[CHECK].manifest['thresholds']['min_abs_rho']
    assert 0 < declared['value'] < 0.3 and set(declared['source']) == {'library'}


@pytest.mark.parametrize('axis, candidates', [(None, 1), (None, 3), ('external', 1)])
def test_strong_positive_passes_and_near_zero_is_unchecked_with_its_reason(axis, candidates):
    row = judged({'strong': 0.55, 'weak': 0.017, 'zero': 0.0}, axis, candidates)
    assert results(row) == {'strong': 'pass', 'weak': 'unchecked', 'zero': 'unchecked'}
    weak = next(v for v in row['verdicts'] if v['unit'].endswith('weak'))
    assert 'minimum' in weak['reason'] and '0.017' in weak['reason'] and weak['measured']['E1'] == 0.017   # the number stays on the row
    assert row['result'] == 'pass' and 'not checked' in row['line'] and row['hint'] == ''                  # said, no stop


def test_a_track_with_only_weak_correlations_is_unchecked_as_a_whole_not_pass():
    row = judged({'a': 0.03, 'b': 0.06})
    assert row['result'] == 'unchecked' and 'pass' not in results(row).values()


def test_the_minimum_is_a_magnitude_so_a_weak_negative_on_a_supplied_axis_is_unchecked_and_a_strong_one_still_mismatches():
    row = judged({'weak_negative': -0.04, 'strong_negative': -0.4}, axis='external')
    assert results(row) == {'weak_negative': 'unchecked', 'strong_negative': 'mismatch'}
    assert row['result'] == 'mismatch' and row['hint']


def test_a_correlation_at_the_minimum_orients():
    minimum = shipped().checks[CHECK].manifest['thresholds']['min_abs_rho']['value']
    assert results(judged({'edge': minimum, 'below': minimum * 0.99})) == {'edge': 'pass', 'below': 'unchecked'}


def test_gene_density_orientation_has_the_same_minimum():
    row = judged({'chr1': 0.02, 'chr2': 0.5}, key='gene_density_correlation')
    assert results(row) == {'chr1': 'unchecked', 'chr2': 'pass'} and 'gene density' in row['verdicts'][0]['reason']
