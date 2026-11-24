"""4b lane E4 (NL-3c, P11): the side option "one group against all the others, controls included". comparison_groups=['@others']
is every value of the registry's grouping column that the treated side does not name and that still holds a sample once the
reference map is set apart; the record says so (`others_side`). Synthetic registries only."""
from hicagent.compiler import OTHERS_SIDE

from tests.core.engine.test_registry_sides import lab_dataset, sides, write_dataset


def test_the_others_side_is_every_group_the_treated_side_does_not_name_with_the_controls_in_it(tmp_path):
    ds = lab_dataset(tmp_path)
    record, supplied, errors, needs, generated = sides(ds, treated_groups=['cohesin_and_loaders'], comparison_groups=[OTHERS_SIDE],
                                                      reference_samples=['R'])
    assert not errors and not needs, (errors, needs)
    assert record['others_side'] is True
    held = record['registered']
    named = {v for v in held if v != 'cohesin_and_loaders' and held[v]}
    assert set(supplied['comparison_groups']) == named - {'reference'}   # the reference group is only the set-apart map
    side = next(iter(record['comparison'].values()))
    assert {'C1', 'C2', 'CM', 'U1', 'X1'} <= set(side) and 'R' not in side and not {'T1', 'T2', 'TM'} & set(side)
    assert 'interval_samples' not in supplied      # retired with the native route (NL-3c 2): the sides are the script's groups
    assert set(sum(supplied['groups'].values(), [])) == set(side) | {'T1', 'T2', 'TM'}


def test_an_explicit_comparison_side_is_unchanged_and_the_others_side_needs_a_treated_side(tmp_path):
    ds = lab_dataset(tmp_path)
    record, supplied, errors, needs, generated = sides(ds, treated_groups=['cohesin_and_loaders'], comparison_groups=['others'],
                                                      reference_samples=['R'])
    assert not errors and 'others_side' not in record
    assert list(record['comparison']) == ['others']
    record, supplied, errors, needs, generated = sides(ds, comparison_groups=[OTHERS_SIDE])
    assert any(e['what'] == 'the other side is missing' for e in errors)


def test_the_others_side_names_a_group_that_is_the_treated_side_and_never_puts_it_on_both(tmp_path):
    ds = lab_dataset(tmp_path)
    record, supplied, errors, needs, generated = sides(
        ds, treated_groups=['cohesin_and_loaders', 'cohesin_unloaders'], comparison_groups=[OTHERS_SIDE], reference_samples=['R'])
    assert not errors
    assert not set(supplied['treated_groups']) & set(supplied['comparison_groups'])
    assert 'cohesin_unloaders' not in supplied['comparison_groups']
