"""The `design` rule (stage 3, DESIGN-IMPL section 3): the design of each comparison a summary makes, read from the registry's
condition, paired_control and cohort and the bound selection parameters. A toy registry only. `cohort` is an own sample field
the engine reads (not an "other fact" the pages only show). Outcomes: the design, the strata, the pairs and the floor."""
from math import comb
from types import SimpleNamespace

import yaml

from hicagent.dataset import Dataset
from hicagent.planner import rules
from tests.helpers.engine import shipped_rules


def registry(tmp_path, samples):
    """samples: {name: (condition, extra fields)}; every sample has a cooler file so the registry loads."""
    raw = tmp_path / 'raw.mcool'
    raw.write_bytes(b'x')
    res = {'chromsizes': {'chr1': 100000}, 'weight_columns': ['weight']}
    files = {'mcool': {'path': str(raw), 'sha256': 'a' * 64, 'size': 1, 'mtime_ns': raw.stat().st_mtime_ns,
                       'resolutions': {25000: res}}}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump({'assembly': 'hg38', 'samples': {
        name: {'condition': condition, 'replicate': 1, 'files': files, **extra} for name, (condition, extra) in samples.items()}}))
    return Dataset('toy', tmp_path)


LIBRARY = SimpleNamespace(rules=shipped_rules())


def design(data, **values):
    values.setdefault('reference_condition', 'N')
    values.setdefault('conditions', [c for c in data.conditions if c != values['reference_condition']])
    return rules.apply_design(LIBRARY, data, values)


def by(value):
    return {(c['reference'], c['condition']): c for c in value['comparisons']}


def cohorts(tmp_path):
    """Normal: n1 n2 (cohort 1), n3 (cohort 2); tumour: t1 t2 t3 (cohort 1), t4 t5 (cohort 2); a cell line without a cohort."""
    return registry(tmp_path, {
        'n1': ('N', {'cohort': 1}), 'n2': ('N', {'cohort': 1}), 'n3': ('N', {'cohort': 2}),
        't1': ('T', {'cohort': 1}), 't2': ('T', {'cohort': 1}), 't3': ('T', {'cohort': 1}), 't4': ('T', {'cohort': 2}),
        't5': ('T', {'cohort': 2}), 'c1': ('L', {})})


def test_cohort_is_an_own_sample_field_the_engine_reads_and_no_longer_an_other_fact(tmp_path):
    data = cohorts(tmp_path)
    assert data.other_facts() == []
    shown = registry(tmp_path, {'a': ('N', {'study_cohort': 1})})
    assert shown.other_facts() == ['study_cohort: 1 (a)']       # a registry that has not renamed it keeps it as a fact people read


def test_the_samples_cohorts_make_the_strata_and_the_floor_is_the_stratified_one(tmp_path):
    row = by(design(cohorts(tmp_path), conditions=['T']))[('N', 'T')]
    assert row['design'] == 'replicated' and (row['n_ref'], row['n_cond']) == (3, 5)
    assert row['strata'] == {'n1': '1', 'n2': '1', 'n3': '2', 't1': '1', 't2': '1', 't3': '1', 't4': '2', 't5': '2'}
    assert row['floor'] == 2 / (comb(5, 2) * comb(3, 1))
    assert 'pairs' not in row


def test_a_comparison_whose_samples_show_one_cohort_is_not_stratified_and_a_sample_with_none_is_left_out_of_the_map(tmp_path):
    data = registry(tmp_path, {'a': ('N', {'cohort': 1}), 'b': ('N', {'cohort': 1}), 'c': ('T', {'cohort': 1}),
                               'd': ('T', {'cohort': 1}), 'e': ('T', {})})
    row = by(design(data))[('N', 'T')]
    assert 'strata' not in row and row['floor'] == 2 / comb(5, 2)
    data = registry(tmp_path, {'a': ('N', {'cohort': 1}), 'b': ('N', {'cohort': 2}), 'c': ('T', {'cohort': 1}),
                               'd': ('T', {})})
    row = by(design(data))[('N', 'T')]
    assert row['strata'] == {'a': '1', 'b': '2', 'c': '1'}         # d is the unstratified one: the operator flags it


def test_a_registry_without_a_cohort_gives_replicated_comparisons_with_the_plain_floor(tmp_path):
    data = registry(tmp_path, {'a': ('N', {}), 'b': ('N', {}), 'c': ('T', {}), 'd': ('T', {}), 'e': ('T', {})})
    value = design(data)
    assert value == {'comparisons': [dict(reference='N', condition='T', design='replicated', n_ref=2, n_cond=3,
                                          floor=2 / comb(5, 2))]}


def test_every_treated_sample_with_one_declared_control_makes_the_comparison_paired(tmp_path):
    data = registry(tmp_path, {'c1': ('N', {}), 'c2': ('N', {}), 'c3': ('N', {}),
                               't1': ('T', {'paired_control': 'c1'}), 't2': ('T', {'paired_control': 'c2'}),
                               't3': ('T', {'paired_control': 'c3'})})
    paired = {'t1': ['c1'], 't2': ['c2'], 't3': ['c3']}
    row = by(design(data, paired_controls=paired))[('N', 'T')]
    assert row['design'] == 'paired' and row['pairs'] == [['t1', 'c1'], ['t2', 'c2'], ['t3', 'c3']] and row['floor'] == 2 / 8
    # one treated sample without a control, a sample with two controls, a control serving two samples: replicated
    for bad in ({'t1': ['c1'], 't2': ['c2']}, {**paired, 't3': ['c1', 'c3']}, {**paired, 't3': ['c1']}):
        got = by(design(data, paired_controls=bad))[('N', 'T')]
        assert got['design'] == 'replicated' and 'pairs' not in got and got['floor'] == 2 / comb(6, 3)
    assert by(design(data))[('N', 'T')]['design'] == 'replicated'      # no pairing bound: nothing declared


def test_consecutive_conditions_of_the_order_are_time_steps_and_the_steps_are_listed(tmp_path):
    data = registry(tmp_path, {'a': ('0h', {}), 'b': ('0h', {}), 'c': ('2h', {}), 'd': ('2h', {}), 'e': ('6h', {}),
                               'f': ('6h', {})})
    value = design(data, reference_condition='0h', conditions=['2h', '6h'], condition_order=['0h', '2h', '6h'])
    got = by(value)
    assert got[('0h', '2h')]['design'] == 'time_step' and got[('0h', '6h')]['design'] == 'replicated'
    assert value['steps'] == [{'from': '0h', 'to': '2h'}, {'from': '2h', 'to': '6h'}]
    assert 'steps' not in design(data, reference_condition='0h', conditions=['2h'])


def test_between_conditions_are_compared_in_the_order_given_each_pair_once_and_never_paired(tmp_path):
    data = registry(tmp_path, {'c1': ('N', {}), 'c2': ('N', {}), 'a1': ('A', {'paired_control': 'c1'}),
                               'a2': ('A', {'paired_control': 'c2'}), 'b1': ('B', {}), 'b2': ('B', {})})
    value = design(data, conditions=['A', 'B'], between_conditions=['A', 'B'], paired_controls={'a1': ['c1'], 'a2': ['c2']})
    got = by(value)
    assert list(got) == [('N', 'A'), ('N', 'B'), ('A', 'B')]
    assert got[('N', 'A')]['design'] == 'paired' and got[('N', 'B')]['design'] == 'replicated'
    assert got[('A', 'B')]['design'] == 'replicated' and 'pairs' not in got[('A', 'B')]


def test_exclude_samples_and_the_callers_groups_change_the_counts_and_an_empty_side_has_no_floor(tmp_path):
    data = cohorts(tmp_path)
    row = by(design(data, conditions=['T'], exclude_samples=['t5', 'n3']))[('N', 'T')]
    assert (row['n_ref'], row['n_cond']) == (2, 4) and set(row['strata']) == {'n1', 'n2', 't1', 't2', 't3', 't4'}
    row = by(design(data, conditions=['T'], groups={'N': ['n1'], 'T': ['t1', 't2']}))[('N', 'T')]
    assert (row['n_ref'], row['n_cond']) == (1, 2) and row['floor'] == 2 / comb(3, 1)
    row = by(design(data, conditions=['T'], exclude_samples=['n1', 'n2', 'n3']))[('N', 'T')]
    assert row['n_ref'] == 0 and row['floor'] is None


def test_the_rule_is_plain_data_in_and_out_and_declares_what_it_reads(tmp_path):
    import json
    found = rules.table(LIBRARY)['design']
    assert found['by'] == 'request' and 'comparison_samples' in found['reads']['inputs']
    assert 'paired_controls' in found['reads']['params']
    value = design(cohorts(tmp_path), conditions=['T'])
    assert json.loads(json.dumps(value)) == value
    given = dict(params={}, inputs={'comparison_samples': {'groups': {'N': ['a'], 'T': ['b']}, 'facts': {}}})
    assert found['fn']([], dict(given, params={'reference_condition': 'N', 'conditions': ['T']}))['value']['comparisons'][0][
        'design'] == 'replicated'


def test_comparison_test_is_a_vocabulary_concept_with_the_four_tests_and_a_default():
    from tests.helpers.library_tree import library_tree
    concept = yaml.safe_load((library_tree() / 'vocabulary' / 'concepts' / 'comparison_test.yaml').read_text())
    assert concept['choices'] == ['default', 'replicate_permutation', 'rank_sum_positions', 'rank_sum_samples']
    assert concept['defaults'] == {'default': 'default'}
