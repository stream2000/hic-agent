"""compare with the batch facts compare.py hands back: with one shared batch, the comparison of all units beside the
primary one; with no shared batch (the batches separate the conditions) a design problem, and no p read from a row that
is not primary; a second reading declared a fork opens one only where the two conclude differently. The job is faked with the rows and facts the
recipe writes; the rule itself is the recipe's, checked in the asset set (tests/references/check_compare.py).
Synthetic registry only."""
import pytest
import yaml

import hicrun
from hicrun import api, compare_page
from hicrun.result import P_COLUMNS, compared_row, problems_page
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
    line = next(x for x in out.text.splitlines() if x.startswith('| KO vs WT, all units (3 vs 2), batch not controlled'))
    assert 'opposite sign to stratum B2' in line, line                  # the row beside, with its sign as a fact
    assert not [p for p in out.problems if p['object'] == 'batch and condition'], out.problems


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
    assert 'KO2' in gate['action']                    # the samples of the same batch to compare with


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


def test_strata_summary_counts_each_keyed_contrast_and_preserves_earlier_lines():
    above = _cmp(B_A=(0.4, (0.3, 0.5)), C_A=(0.5, (0.4, 0.6)))
    for y in above.yardstick.values():
        y['larger'] = 2
    out = _cmp()
    out.by_key = {(('part', 'left'),): above, (('part', 'right'),): _cmp(B_A=(0.1, (0.1, 0.1)))}
    page = problems_page([{'call': 1, 'name': 'earlier', 'strata': ['saved reading']},
                          {'call': 2, 'name': 'score', 'strata': compare_page.strata_lines(out)}])
    assert 'in all strata: 2, in some: 0, in none: 1.' in page.split('- Call 1')[0]
    assert 'Earlier contrasts without recorded counts: 1.' in page and 'Call 1 earlier: saved reading' in page
    assert page.count('Call 2 score: part=left') == 2 and 'Call 2 score: part=right' in page


def _forks(main, other, declared=True):
    main.beside['m2'] = other
    main.differs_by['m2'] = 'denominator'
    if declared:
        main.choose_by['m2'] = 'which denominator the question asks for'
    recs, forks = compare_page.records(main, 'm1')
    by_key = {r['key']: r for r in recs}
    return [(f['by'], [by_key[k]['conclusion'] for k in f['readings']]) for f in forks], by_key, forks


def test_comparison_card_counts_the_same_forks_as_the_result(tmp_path):
    main, side = _cmp(B_A=(0.3, (0.3, 0.2))), _cmp(B_A=(0.1, (0.5, -0.4)))
    main.folder, side.folder = tmp_path, tmp_path / 'side'
    main.design.update(conditions=['B'], units={'A': ['a'], 'B': ['b']}, strata_field='batch', pairs=[])
    _forks(main, side)
    compare_page.write(main, 'm1', None)
    assert main.status == '0 problems, 1 open fork'
    assert main.status in main.card().splitlines()[0] and main.status in main.text.splitlines()[0]
    assert main.forks[0]['id'] == 'F1'


def test_a_second_denominator_declared_a_fork_opens_one_where_the_two_read_a_contrast_differently():
    # the second denominator falls in one stratum where the first rises in both
    got, by_key, forks = _forks(_cmp(B_A=(0.3, (0.3, 0.2))), _cmp(B_A=(0.1, (0.5, -0.4))))
    assert got == [('m1 or m2, B vs A', ['higher (batch S1 higher, S2 higher)', 'higher (batch S1 higher, S2 lower)'])]
    assert forks[0]['choose_by'] == 'which denominator the question asks for'
    side = by_key[forks[0]['readings'][1]]
    assert side['label'] == 'm2, B vs A' and 'differs by denominator' in side['basis']
    # alike in every stratum: the two stand side by side, no fork
    assert _forks(_cmp(B_A=(0.3, (0.3, 0.2))), _cmp(B_A=(0.1, (0.5, 0.1))))[0] == []
    # no change against a change is a different reading; a value missing on one side is not
    assert _forks(_cmp(B_A=(0.3, (0.3, 0.2))), _cmp(B_A=(0, (0.5, 0.1))))[0][0][1] == [
        'higher (batch S1 higher, S2 higher)', 'unchanged (batch S1 higher, S2 higher)']
    assert _forks(_cmp(B_A=(0.3, (0.3, 0.2))), _cmp(B_A=(0.1, (0.5, None))))[0] == []
    # a beside reading not declared a fork opens none, whatever its sign
    assert _forks(_cmp(B_A=(0.3, (0.3, 0.2))), _cmp(B_A=(-0.1, (-0.5, -0.1))), declared=False)[0] == []


def test_beside_agreement_requires_each_estimate_inside_the_other_interval():
    main = _cmp(B_A=(0.3, (0.3, 0.3)))
    side = _cmp(B_A=(0.2, (0.2, 0.2)))
    main.rows[0].update(ci_low=.18, ci_high=.38)
    side.rows[0].update(ci_low=-.12, ci_high=.36)

    def row():
        _, readings, _ = _forks(main, side, declared=False)
        return next(r for r in readings.values() if r['section'] == 'beside')

    assert 'CI -0.12 to 0.36' in row()['value'] and 'agree within intervals' in row()['basis']
    side.rows[0]['ci_high'] = .23  # intervals overlap, but the main estimate lies above this one
    assert row()['basis'] == 'same sign'
    side.rows[0]['ci_high'] = None
    assert row()['basis'] == 'same sign' and 'CI' not in row()['value']


def test_the_order_of_the_contrasts_opens_one_fork_over_the_contrasts_both_read():
    main = _cmp(B_A=(0.3, (0.3, 0.3)), C_A=(0.5, (0.5, 0.5)), D_A=(0.1, (0.1, 0.1)))
    got = _forks(main, _cmp(B_A=(0.4, (0.4, 0.4)), C_A=(0.2, (0.2, 0.2)), D_A=(0.05, (0.05, 0.05))))[0]
    assert got == [('m1 or m2, order of the contrasts', ['C vs A > B vs A > D vs A', 'B vs A > C vs A > D vs A'])]
    # a contrast one side has no value for is left out of the order, not read as a reversal
    main = _cmp(B_A=(0.3, (0.3, 0.3)), C_A=(0.5, (0.5, 0.5)))
    assert _forks(main, _cmp(B_A=(0.4, (0.4, 0.4)), C_A=(None, (None, None))))[0] == []



def _stats(path, cis, dups=1000):
    """A pairtools dedup stats file: 100 000 pairs, `cis` of the 80 000 deduplicated ones in cis."""
    path.write_text(''.join(f'{k}\t{v}\n' for k, v in (
        ('total', 100000), ('total_unmapped', 9000), ('total_mapped', 91000), ('total_dups', dups),
        ('total_nodups', 80000), ('cis', cis), ('trans', 80000 - cis), ('cis_1kb+', cis - 5000))))
    return {'path': str(path)}


def test_registered_pipeline_qc_that_sets_the_conditions_apart_is_a_design_problem(tmp_path, monkeypatch):
    """12-11: a P(s) shift between conditions was read without the cis-share and valid-pair difference the QC showed.
    The page follows from the registry alone: the same call says the same whatever was run before."""
    rows = [{'contrast': 'KO vs WT', 'scope': 'all units', 'design': 'unpaired', 'primary': 'True', 'n_reference': 3,
             'n_condition': 2, 'effect': 0.3, 'p': 0.2, 'p_floor': 0.1, 'test': 'exact rank-sum'}]
    values = {'w1': 1, 'w2': 2, 'w3': 3, 'k1': 4, 'k2': 5}
    ds = _setup(tmp_path, monkeypatch, rows, {})
    assert not [p for p in hicrun.compare(values, ds, reference='WT').problems
                if p['object'] == 'library composition and condition']                   # no pipeline QC: nothing
    reg = tmp_path / 'd.yaml'
    record = yaml.safe_load(reg.read_text())
    for name, cis in (('w1', 72000), ('w2', 72300), ('w3', 71800), ('k1', 64000), ('k2', 64400)):
        record['samples'][name]['alignment_stats'] = _stats(tmp_path / f'{name}.stats.txt', cis)
    reg.write_text(yaml.safe_dump(record))
    out = hicrun.compare(values, hicrun.dataset(str(reg)), reference='WT')
    (gate,) = [p for p in out.problems if p['object'] == 'library composition and condition']
    assert gate['kind'] == 'design' and gate['items'] == ['KO']
    assert 'pairs_cis_fraction WT 0.9 (0.897-0.904), KO 0.802 (0.8-0.805)' in gate['text'], gate['text']
    assert 'differ by 0.0925 in a share, the farthest of one condition by 0.00625' in gate['text']
    assert 'valid_pairs WT 75,000 (75,000-75,000), KO 75,000 (75,000-75,000)' in gate['text']
    for name, cis in (('k1', 72100), ('k2', 71900)):           # the same libraries on both sides: nothing
        record['samples'][name]['alignment_stats'] = _stats(tmp_path / f'{name}.stats.txt', cis)
    reg.write_text(yaml.safe_dump(record))
    assert not [p for p in hicrun.compare(values, hicrun.dataset(str(reg)), reference='WT').problems
                if p['object'] == 'library composition and condition']

def test_comparison_runs_the_declared_rule_and_refuses_a_missing_one(tmp_path, monkeypatch):
    from hicrun import catalog, config
    rows = [{'contrast': 'KO vs WT', 'scope': 'all units', 'design': 'unpaired', 'primary': 'True',
             'n_reference': 3, 'n_condition': 2, 'effect': 0.3, 'p': 0.2, 'test': 'exact rank-sum'}]
    ds = _setup(tmp_path, monkeypatch, rows, {})
    values = {'w1': 1, 'w2': 2, 'w3': 3, 'k1': 4, 'k2': 5}
    rules = tmp_path / 'rules'
    rules.mkdir()
    monkeypatch.setattr(config, 'assets', lambda: tmp_path)
    spec = {'comparison_check': 'coverage', 'parameters': {'minimum': {'default': 6}}}
    monkeypatch.setattr(catalog, 'measures', lambda: {'diagnostic': spec})
    with pytest.raises(hicrun.MeasureError, match='coverage.py'):
        hicrun.compare(values, ds, reference='WT')
    (rules / 'coverage.py').write_text("""
from hicrun import problem

def check(design, compared, parameters):
    if len(compared) < parameters['minimum']['default']:
        return [problem('design', 'coverage', design['reference'], n=len(compared))]
    return []
""")
    out = hicrun.compare(values, ds, reference='WT')
    gate, = [p for p in out.problems if p['object'] == 'coverage']
    assert gate['n'] == 5 and gate['text'] == 'WT'
