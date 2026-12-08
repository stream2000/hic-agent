"""compare prints the batch facts compare.py hands back: with one shared batch, the comparison of all units beside the
primary one (its differs_by, its own p and floor) and the design line saying where each side lies; with no shared batch
(the batches separate the conditions) a design problem, and no primary row. The job is faked with the rows and facts the
recipe writes; the rule itself is the recipe's, checked in the asset set (tests/references/check_compare.py).
Synthetic registry only."""
import yaml

import hicrun
from hicrun import api
from hicrun.result import P_COLUMNS, compared_row
from hicrun.run import JobResult

COLS = ['contrast', 'scope', 'test', 'design', 'primary', 'n_reference', 'n_condition', 'effect', 'p', 'p_floor',
        'p_greater', 'p_less', 'p_floor_one_sided', 'exact', 'q_bh', 'differs_by', 'values']


def _setup(tmp_path, monkeypatch, rows, batches):
    samples = {}
    for name, cond, batch in (('w1', 'WT', 'B1'), ('w2', 'WT', 'B2'), ('w3', 'WT', 'B2'), ('k1', 'KO', 'B2'),
                              ('k2', 'KO', 'B2')):
        (tmp_path / f'{name}.mcool').write_text('m')
        samples[name] = {'condition': cond, 'unit': name, 'batch': batch,
                         'files': {'mcool': {'path': str(tmp_path / f'{name}.mcool'), 'resolutions': {5000: {}}}}}
    reg = tmp_path / 'd.yaml'
    reg.write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'hg38', 'samples': samples}))

    def run_job(measure, label, recipe, inputs, params, refs, cores=1, context=None):
        folder = tmp_path / 'cmp' / label
        folder.mkdir(parents=True, exist_ok=True)
        lines = ['\t'.join(COLS)] + ['\t'.join(str(r.get(c, '')) for c in COLS) for r in rows]
        (folder / 'comparison.tsv').write_text('\n'.join(lines) + '\n')
        (folder / 'units.tsv').write_text('unit\tvalue\n')
        return JobResult(label, folder, {'comparison': str(folder / 'comparison.tsv'), 'units': str(folder / 'units.tsv')},
                         {}, {'batches': batches}, [], 0, False)
    monkeypatch.setattr(api, 'run_job', run_job)
    monkeypatch.setattr(api.config, 'work', lambda: tmp_path / 'work')
    return hicrun.dataset(str(reg))


def test_one_shared_batch_prints_all_units_beside_the_primary_row(tmp_path, monkeypatch):
    rows = [{'contrast': 'KO vs WT', 'scope': 'stratum B2', 'design': 'unpaired', 'primary': 'True', 'n_reference': 2,
             'n_condition': 2, 'test': 'exact rank-sum (Mann-Whitney) over units within batch B2', 'effect': 0.3,
             'p': 0.333333, 'p_floor': 0.333333, 'exact': 'True', 'q_bh': 0.333333},
            {'contrast': 'KO vs WT', 'scope': 'all units (3 vs 2), batch not controlled', 'design': 'all_units',
             'primary': 'False', 'n_reference': 3, 'n_condition': 2, 'effect': -0.1, 'p': 0.2, 'p_floor': 0.2,
             'test': 'exact rank-sum (Mann-Whitney) over all units, batch not controlled', 'exact': 'True',
             'differs_by': 'reference units (batch B2 only, or every batch)',
             'values': '{"reference": [1.0, 2.0, 3.0], "condition": [1.5, 2.5]}'}]
    batches = {'KO vs WT': {'field': 'batch', 'compared': 'KO', 'reference': ['B1', 'B2'], 'condition': ['B2'],
                            'shared': ['B2'], 'rule': 'one shared', 'tested': '2 vs 2 (stratum B2)'}}
    out = hicrun.compare({'w1': 1, 'w2': 2, 'w3': 3, 'k1': 4, 'k2': 5}, _setup(tmp_path, monkeypatch, rows, batches),
                         reference='WT')
    assert 'KO vs WT: KO in batch B2 only, WT in batch B1, B2 (the primary test reads 2 vs 2 (stratum B2))' in out.text
    line = next(x for x in out.text.splitlines() if x.startswith('| KO vs WT, all units (3 vs 2), batch not controlled'))
    assert 'minimum p 0.2' in line and 'differs by reference units (batch B2 only, or every batch)' in line, line
    assert 'opposite sign to stratum B2' in line, line
    # the row beside reads its units against the reference range as the primary row does (each unit inside it here)
    assert 'values: reference WT 1, 2, 3 (range 1 to 3); KO 1.5 inside it, 2.5 inside it' in line, line
    assert not [p for p in out.problems if p['object'] == 'batch and condition'], out.problems


def test_the_primary_row_says_where_its_units_lie_on_the_row_beside_when_that_differs(tmp_path, monkeypatch):
    # one question's runs: the primary row (batch B2 only) had both units above the B2 WT range, the row beside (every WT unit)
    # both inside the wider range; 5/5 runs read the primary row alone. The primary row now carries both positions.
    rows = [{'contrast': 'KO vs WT', 'scope': 'stratum B2', 'design': 'unpaired', 'primary': 'True', 'n_reference': 2,
             'n_condition': 2, 'test': 'exact rank-sum (Mann-Whitney) over units within batch B2', 'effect': 0.3,
             'p': 0.333333, 'p_floor': 0.333333, 'exact': 'True', 'q_bh': 0.333333,
             'values': '{"reference": [2.0, 2.5], "condition": [2.7, 2.8]}'},
            {'contrast': 'KO vs WT', 'scope': 'all units (3 vs 2), batch not controlled', 'design': 'all_units',
             'primary': 'False', 'n_reference': 3, 'n_condition': 2, 'effect': 0.1, 'p': 0.8, 'p_floor': 0.2,
             'test': 'exact rank-sum (Mann-Whitney) over all units, batch not controlled', 'exact': 'True',
             'differs_by': 'reference units (batch B2 only, or every batch)',
             'values': '{"reference": [2.0, 2.5, 3.0], "condition": [2.7, 2.8]}'}]
    batches = {'KO vs WT': {'field': 'batch', 'compared': 'KO', 'reference': ['B1', 'B2'], 'condition': ['B2'],
                            'shared': ['B2'], 'rule': 'one shared', 'tested': '2 vs 2 (stratum B2)'}}
    out = hicrun.compare({'w1': 3, 'w2': 2, 'w3': 2.5, 'k1': 2.7, 'k2': 2.8},
                         _setup(tmp_path, monkeypatch, rows, batches), reference='WT')
    line = next(x for x in out.text.splitlines() if x.startswith('| KO vs WT |'))
    third = line.rstrip(' |').rsplit(' | ', 1)[-1]
    # in the primary row's cell, before its values: both positions, each with its range
    lead = third.split('values:')[0]
    assert all(x in lead for x in ('above', '(2 to 2.5)', 'inside', '(2 to 3; the row below)')), third
    # alike on both rows: nothing added (the first test of this file)


def test_no_shared_batch_is_a_design_problem(tmp_path, monkeypatch):
    rows = [{'contrast': 'KO vs WT', 'scope': 'all units', 'design': 'unpaired', 'primary': '', 'n_reference': 1,
             'n_condition': 2, 'effect': 0.3, 'p': 0.666667, 'p_floor': 0.666667,
             'test': 'exact rank-sum (Mann-Whitney) over units (descriptive: batch separates the conditions)'}]
    batches = {'KO vs WT': {'field': 'batch', 'compared': 'KO', 'reference': ['B1'], 'condition': ['B2'],
                            'shared': [], 'rule': 'separated', 'same_batch': ['KO2'], 'tested': 'no primary test'}}
    out = hicrun.compare({'w1': 1, 'k1': 4, 'k2': 5}, _setup(tmp_path, monkeypatch, rows, batches), reference='WT',
                         samples=['w1', 'k1', 'k2'])
    (gate,) = [p for p in out.problems if p['object'] == 'batch and condition']
    assert gate['kind'] == 'design' and gate['items'] == ['KO vs WT'], gate
    assert 'KO vs WT (KO in batch B2, WT in B1)' in gate['text'] and 'none is primary' in gate['text'], gate
    assert gate['action'].startswith('compare inside a batch that holds both conditions (KO with KO2)'), gate
    assert 'descriptive: batch separates the conditions' in out.text and 'q ' not in out.text.split('## Result')[1]
    assert 'KO vs WT: KO in batch B2 only, WT in batch B1 only (no row is primary).' in out.text


def test_the_batch_facts_of_a_contrast_say_what_is_left_out_and_what_the_test_reads(tmp_path, monkeypatch):
    rows = [{'contrast': 'KO vs WT', 'scope': 'all strata (B1, B2)', 'design': 'strata', 'primary': 'True',
             'n_reference': 2, 'n_condition': 2, 'test': 'van Elteren stratified rank-sum', 'effect': 0.3, 'p': 0.5}]
    batches = {'KO vs WT': {'field': 'batch', 'compared': 'KO', 'reference': ['B1', 'B2'], 'condition': ['B1', 'B2'],
                            'shared': ['B1', 'B2'], 'across': ['w3'], 'unregistered': {'condition': ['k9']},
                            'pairs_across': 2, 'tested': '2 vs 2 (all strata (B1, B2))'}}
    out = hicrun.compare({'w1': 1, 'w2': 2, 'w3': 3, 'k1': 4, 'k2': 5}, _setup(tmp_path, monkeypatch, rows, batches),
                         reference='WT')
    line = next(x for x in out.text.splitlines() if x.startswith('Design:'))
    assert ('KO vs WT: KO in batch B1, B2 where registered, WT in batch B1, B2, w3 with libraries in more than one '
            'batch, left out of the batch test, no batch for 1 condition unit(s) (k9), 2 registered pair(s) with their '
            'libraries in different batch values, beside the test (the primary test reads 2 vs 2 (all strata (B1, '
            'B2)))') in line, line


def test_a_query_reads_p_only_from_a_primary_row(tmp_path, monkeypatch):
    rows = [{'contrast': 'KO vs WT', 'scope': 'all units', 'design': 'unpaired', 'primary': '', 'n_reference': 4,
             'n_condition': 4, 'effect': 1.0, 'p': 0.0286, 'p_greater': 0.0143, 'p_floor': 0.0286,
             'test': 'exact rank-sum (Mann-Whitney) over units (descriptive: batch separates the conditions)'}]
    batches = {'KO vs WT': {'field': 'batch', 'compared': 'KO', 'reference': ['B1'], 'condition': ['B2'],
                            'shared': [], 'rule': 'separated', 'tested': 'no primary test'}}
    out = hicrun.compare({'w1': 1, 'k1': 4, 'k2': 5}, _setup(tmp_path, monkeypatch, rows, batches), reference='WT',
                         samples=['w1', 'k1', 'k2'])
    row = compared_row(out, 'KO')
    assert row['effect'] and not [k for k in P_COLUMNS if row.get(k) not in ('', None)], row
    out.rows[0]['primary'] = 'True'
    assert compared_row(out, 'KO')['p'] and compared_row(out, 'WT') == {} and compared_row(None, 'KO') == {}


def test_the_strata_field_is_one_with_two_values_before_one_registered_for_some_samples_only():
    from types import SimpleNamespace
    from hicrun.data import Dataset
    def s(**f):
        return SimpleNamespace(stratum=lambda key: f.get(key, ''))
    pick = lambda samples: Dataset.stratum_field(None, samples)
    assert pick([s(cohort='1', batch='B1'), s(batch='B2')]) == 'batch'          # two values first
    assert pick([s(cohort='1', batch='B1'), s(batch='B1')]) == 'cohort'         # else one value, some with none
    assert pick([s(batch='B1'), s(batch='B1')]) is None


def _cmp(**contrasts):
    """A comparison of reference A: {contrast name: (effect, (effect in stratum S1, in S2))} (names and numbers made
    up)."""
    rows, y = [], {}
    for name, (effect, by) in contrasts.items():
        c = name.replace('_', ' vs ')
        rows.append({'contrast': c, 'scope': 'all strata', 'design': 'strata', 'primary': 'True', 'n_reference': 2,
                     'n_condition': 2, 'test': 'van Elteren stratified rank-sum', 'effect': effect, 'p': 0.5,
                     'p_floor': 0.5, 'exact': 'True', 'q_bh': 0.5})
        y[c] = {'field': 'batch', 'effects': dict(zip(('S1', 'S2'), by)), 'spread': 0.2, 'larger': 0, 'of': 2,
                'reference': {'S1': 1.0, 'S2': 1.5}}
    return api.CompareResult(folder=None, rows=rows, design={'reference': 'A'}, yardstick=y)


def _forks(main, other, declared=True):
    main.beside['m2'] = other
    main.differs_by['m2'] = 'denominator'
    if declared:
        main.choose_by['m2'] = 'which denominator the question asks for'
    recs, forks = api._compare_records(main, 'm1')
    by_key = {r['key']: r for r in recs}
    return [(f['by'], [by_key[k]['conclusion'] for k in f['readings']]) for f in forks], by_key, forks


def test_a_second_denominator_declared_a_fork_opens_one_where_the_two_read_a_contrast_differently():
    # the second denominator falls in one stratum where the first rises in both
    got, by_key, forks = _forks(_cmp(B_A=(0.3, (0.3, 0.2))), _cmp(B_A=(0.1, (0.5, -0.4))))
    assert got == [('m1 or m2, B vs A', ['higher (batch S1 higher, S2 higher)', 'higher (batch S1 higher, S2 lower)'])]
    assert forks[0]['choose_by'] == 'which denominator the question asks for'
    # the change by stratum is in the row of the second denominator, beside its effect
    assert 'by batch: S1 0.5, S2 -0.4' in by_key[forks[0]['readings'][1]]['value']
    # alike in every stratum: the two stand side by side, no fork
    assert _forks(_cmp(B_A=(0.3, (0.3, 0.2))), _cmp(B_A=(0.1, (0.5, 0.1))))[0] == []
    # no change against a change is a different reading; a value missing on one side is not
    assert _forks(_cmp(B_A=(0.3, (0.3, 0.2))), _cmp(B_A=(0, (0.5, 0.1))))[0][0][1] == [
        'higher (batch S1 higher, S2 higher)', 'unchanged (batch S1 higher, S2 higher)']
    assert _forks(_cmp(B_A=(0.3, (0.3, 0.2))), _cmp(B_A=(0.1, (0.5, None))))[0] == []
    # a beside reading not declared a fork opens none, whatever its sign
    assert _forks(_cmp(B_A=(0.3, (0.3, 0.2))), _cmp(B_A=(-0.1, (-0.5, -0.1))), declared=False)[0] == []


def test_the_order_of_the_contrasts_opens_one_fork_over_the_contrasts_both_read():
    main = _cmp(B_A=(0.3, (0.3, 0.3)), C_A=(0.5, (0.5, 0.5)), D_A=(0.1, (0.1, 0.1)))
    got = _forks(main, _cmp(B_A=(0.4, (0.4, 0.4)), C_A=(0.2, (0.2, 0.2)), D_A=(0.05, (0.05, 0.05))))[0]
    assert got == [('m1 or m2, order of the contrasts', ['C vs A > B vs A > D vs A', 'B vs A > C vs A > D vs A'])]
    # a contrast one side has no value for is left out of the order, not read as a reversal
    main = _cmp(B_A=(0.3, (0.3, 0.3)), C_A=(0.5, (0.5, 0.5)))
    assert _forks(main, _cmp(B_A=(0.4, (0.4, 0.4)), C_A=(None, (None, None))))[0] == []
