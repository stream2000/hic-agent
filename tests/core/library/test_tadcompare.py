"""The raw condition pool selects replicate matrices and adds only their counts."""
import cooler
import numpy as np

from tests.helpers.library import context, matrix_input, shipped, write_cooler


def test_tadcompare_pool_sums_raw_counts_of_its_own_condition(tmp_path):
    matrices = []
    for condition, sample, count in [('A', 'a1', 2), ('B', 'b1', 13), ('A', 'a2', 3)]:
        def counts(i, j, bins):
            return np.full(len(i), count)

        path = write_cooler(tmp_path / f'{sample}.cool', {'chrA': 3}, counts, internal=False)
        matrices.append(matrix_input(path, sample=sample, condition=condition, internal=False))
    operator = shipped().operators['merge_replicates'].methods['condition']
    defaults = {name: spec['default'] for name, spec in operator.spec['params'].items() if 'default' in spec}
    out = operator.run(context(tmp_path, 'pool'), {'matrices': matrices}, {**defaults, 'condition': 'A'})
    merged = cooler.Cooler(str(out.files['matrix']))
    np.testing.assert_array_equal(merged.matrix(balance=False)[:], np.full((3, 3), 5))
    assert out.facts['matrix']['members'] == ['a1', 'a2']
    assert 'weight' not in merged.bins().columns
