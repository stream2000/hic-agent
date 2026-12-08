"""compare prints what compare.py hands back: with one map a condition in each batch, the difference between the batches
at the reference (the yardstick) beside the change in each batch; with pair_by on a table with one row per sample and
chromosome (or chromosome pair), the change paired by key with its median, signs and interval, said as within-map. The
compare job is faked with the recipe's summaries (facts) and columns; the numbers themselves are the recipe's, checked
in the asset set (tests/references/check_compare.py). The core reads the paired table (one spelling per chromosome,
refusals) and sends its rows. Synthetic registry only."""
import csv
from types import SimpleNamespace

import pytest
import yaml

import hicrun
from hicrun import api
from hicrun.run import JobResult


def _registry(tmp_path):
    samples = {}
    for cond in ('wt', 'ko'):
        for enzyme in ('E1', 'E2'):
            name = f'{cond}_{enzyme}'
            (tmp_path / f'{name}.mcool').write_text('m')
            samples[name] = {'condition': cond, 'unit': f'{cond}_line', 'batch': enzyme,
                             'files': {'mcool': {'path': str(tmp_path / f'{name}.mcool'), 'resolutions': {5000: {}}}}}
    reg = tmp_path / 'd.yaml'
    reg.write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'hg38', 'samples': samples}))
    return hicrun.dataset(str(reg))


@pytest.fixture
def fake_job(tmp_path, monkeypatch):
    """compare's job faked: one test row with the columns and facts a test sets (what compare.py writes), and the paired
    table when pair_by is given; `sent` keeps each call's inputs."""
    job = SimpleNamespace(sent=[], params=[], facts={}, columns={})

    def run_job(measure, label, recipe, inputs, params, refs, cores=1, context=None):
        job.sent.append(inputs)
        job.params.append(params)
        folder = tmp_path / 'cmp' / f'{label}-{len(job.sent)}'
        folder.mkdir(parents=True)
        cols = {'contrast': 'ko vs wt', 'test': 'no test', 'primary': 'True', 'effect': '0.02', 'p': '', 'p_floor': '',
                'q_bh': '', **job.columns}
        (folder / 'comparison.tsv').write_text('\t'.join(cols) + '\n' + '\t'.join(map(str, cols.values())) + '\n')
        (folder / 'units.tsv').write_text('unit\tvalue\n')
        tables = {'comparison': str(folder / 'comparison.tsv'), 'units': str(folder / 'units.tsv')}
        if params.get('pair_by'):
            paired = folder / f'paired_{"_".join(params["pair_by"])}.tsv'
            paired.write_text('\t'.join(['contrast', *params['pair_by'], 'change', 'stratum_changes']) + '\n')
            tables['paired'] = str(paired)
        return JobResult(label, folder, tables, {}, dict(job.facts), [], 0, False)

    monkeypatch.setattr(api, 'run_job', run_job)
    monkeypatch.setattr(api.config, 'work', lambda: tmp_path / 'work')
    return job


def _table(path, rows):
    with open(path, 'w', newline='') as h:
        w = csv.DictWriter(h, fieldnames=list(rows[0]), delimiter='\t')
        w.writeheader()
        w.writerows(rows)
    return str(path)


def _yardstick(larger, effects=(0.031, 0.032), reference=(0.149, 0.167), spread=0.018):
    return {'ko vs wt': {'field': 'batch', 'reference': dict(zip(('E1', 'E2'), reference)),
                         'effects': dict(zip(('E1', 'E2'), effects)), 'spread': spread, 'larger': larger, 'of': 2}}


def _chrom_rows():
    rows = []
    for i in range(1, 7):
        for enzyme in ('E1', 'E2'):
            rows.append({'sample': f'wt_{enzyme}', 'chrom': f'chr{i}', 'share': 0.10 + 0.01 * i})
            rows.append({'sample': f'ko_{enzyme}', 'chrom': f'chr{i}', 'share': 0.13 + 0.01 * i})
    return rows


PAIRED_CHROM = {'ko vs wt': {
    'n': 6, 'median': 0.03, 'mean': 0.023333, 'higher': 5, 'lower': 1, 'change': 0.023333, 'interval': [0.01, 0.03, 6],
    'interval_kind': 'chrom draws', 'pair_by': 'chrom', 'field': 'batch',
    'strata': {'E1': {'n': 6, 'median': 0.03, 'mean': 0.023333, 'higher': 5, 'lower': 1},
               'E2': {'n': 6, 'median': 0.03, 'mean': 0.023333, 'higher': 5, 'lower': 1}}}}


def test_one_map_a_condition_per_batch_prints_the_batch_difference_beside_the_change(tmp_path, fake_job):
    ds = _registry(tmp_path)
    fake_job.facts = {'yardstick': _yardstick(2)}
    fake_job.columns = {'strata_difference_at_reference': '0.018', 'strata_larger': '2 of 2'}
    out = hicrun.compare({'wt_E1': 0.149, 'wt_E2': 0.167, 'ko_E1': 0.180, 'ko_E2': 0.199}, ds, value='share_2',
                         reference='wt')
    assert out.yardstick == fake_job.facts['yardstick']
    row = next(l for l in out.text.splitlines() if l.startswith('| ko vs wt |'))      # the test row's third column
    assert row.endswith('| larger than the difference between batch at wt (0.018): yes in 2 of 2 (the change by '
                        'batch: E1 0.031, E2 0.032; wt by batch: E1 0.149, E2 0.167) |')
    assert 'difference between batch at wt' in (out.folder / 'CARD.md').read_text()
    # the table an agent's script copies is the recipe's, with the columns; a change larger in a stratum is no problem
    row = next(csv.DictReader(open(out.folder / 'comparison.tsv'), delimiter='\t'))
    assert (row['strata_difference_at_reference'], row['strata_larger']) == ('0.018', '2 of 2')
    assert out.rows[0]['strata_larger'] == '2 of 2' and [p['object'] for p in out.problems] == ['one unit a condition']
    # the rows sent: one per compared sample, its value, condition, unit and stratum
    assert {r['sample']: (r['value'], r['stratum']) for r in fake_job.sent[-1]['rows']}['ko_E2'] == (0.199, 'E2')


def test_a_change_within_the_batch_difference_is_counted_as_not_larger(tmp_path, fake_job):
    ds = _registry(tmp_path)
    fake_job.facts = {'yardstick': _yardstick(0, effects=(0.05, 0.01), reference=(0.1, 0.2), spread=0.1)}
    out = hicrun.compare({'wt_E1': 0.10, 'wt_E2': 0.20, 'ko_E1': 0.15, 'ko_E2': 0.21}, ds, value='v', reference='wt')
    # larger in no stratum: a problem, so it reaches the run log line and a script reading the status
    (p,) = [x for x in out.problems if x['kind'] == 'validity']
    assert (p['kind'], p['object'], p['n'], p['of']) == ('validity', 'difference between batch', 1, 1)
    assert 'larger than the difference between batch at wt in no batch' in p['text']
    assert 'larger than the difference between batch at wt (0.1): no in 0 of 2' in out.text


def test_pair_by_chrom_prints_the_change_paired_inside_each_batch(tmp_path, fake_job):
    ds = _registry(tmp_path)
    fake_job.facts = {'paired': PAIRED_CHROM}
    out = hicrun.compare(_table(tmp_path / 'chroms.tsv', _chrom_rows()), ds, value='share', reference='wt',
                         pair_by='chrom')
    assert out.paired == PAIRED_CHROM
    # the core sends the table's rows; compare.py makes each sample's value from them
    sent = fake_job.sent[-1]
    assert {r['value'] for r in sent['rows']} == {None} and len(sent['pairs']) == 24
    assert sent['pairs'][0] == {'sample': 'wt_E1', 'key': ['chr1'], 'value': pytest.approx(0.11), 'weight': 1.0}
    line = next(l for l in out.text.splitlines() if l.startswith('| ko vs wt |'))      # the test row's third column
    assert ('| paired by chrom (6 chrom values, the change inside each batch first, then averaged): median change 0.03, '
            'mean 0.0233 (95% over chrom draws 0.01 to 0.03); 5 higher, 1 lower; in each batch: E1 median 0.03 (5 '
            'higher, 1 lower)') in line
    assert line.endswith('within-map: chromosomes of one map paired, not biological replicates |')
    assert (out.folder / 'paired_chrom.tsv').read_text().startswith('contrast\tchrom\tchange\tstratum_changes')
    assert 'paired_chrom.tsv' in out.text


def test_the_paired_line_carries_the_yardstick_next_to_its_interval(tmp_path, fake_job):
    # the paired interval is within one map; an agent copied it without the yardstick on the line above: the yardstick's
    # answer now follows the interval on the same line (and in the card)
    ds = _registry(tmp_path)
    fake_job.facts = {'paired': PAIRED_CHROM, 'yardstick': _yardstick(1, effects=(0.023, 0.033), reference=(0.135, 0.165),
                                                                      spread=0.03)}
    out = hicrun.compare(_table(tmp_path / 'chroms.tsv', _chrom_rows()), ds, value='share', reference='wt',
                         pair_by='chrom')
    line = next(l for l in out.text.splitlines() if 'paired by chrom' in l).strip()
    assert ('(95% over chrom draws ' in line and '); larger than the difference between batch at wt (0.03): in part, in '
            '1 of 2 (this interval is within one map and does not hold that difference); ' in line)
    assert line.index('larger than the difference') < line.index('higher,')
    assert 'in part, in 1 of 2 (this interval is within one map' in (out.folder / 'CARD.md').read_text()
    # in part is no problem (none in no stratum)
    assert not [p for p in out.problems if p['kind'] == 'validity']


def test_pair_by_two_columns_prints_the_delete_one_chromosome_jackknife(tmp_path, fake_job):
    # one row per chromosome pair (trans contacts), weighted by pixels: the core sends each row with its weight
    ds = _registry(tmp_path)
    rows = [{'sample': s, 'chrom1': 'chr1', 'chrom2': 'chr2', 'oe': 0.8, 'n_pixels': 107} for s in ('wt_E1', 'ko_E1')]
    fake_job.facts = {'paired': {'ko vs wt': {
        'n': 21, 'chromosomes': 7, 'change': 0.0181, 'median': 0.0157, 'mean': 0.0154, 'higher': 20, 'lower': 0,
        'interval': [0.0062, 0.0301, 7], 'interval_kind': 'delete-one-chromosome jackknife', 'left_out': [0.0151, 0.0212],
        'pair_by': 'chrom1, chrom2', 'field': None, 'strata': {}}}}
    out = hicrun.compare(_table(tmp_path / 'pairs.tsv', rows), ds, value='oe', reference='wt', samples=['wt_E1', 'ko_E1'],
                         pair_by=('chrom1', 'chrom2'), weight='n_pixels', effect_kind='log2_ratio')
    assert fake_job.sent[-1]['pairs'][0] == {'sample': 'wt_E1', 'key': ['chr1', 'chr2'], 'value': 0.8, 'weight': 107.0}
    line = next(l for l in out.text.splitlines() if l.startswith('| ko vs wt |'))      # the test row's third column
    assert ('| paired by chromosome pair (21 pairs of 7 chromosomes): change 0.0181 (95% delete-one-chromosome jackknife '
            '0.0062 to 0.0301; with one chromosome left out 0.0151 to 0.0212); 20 pairs higher, 0 lower') in line
    head = (out.folder / 'paired_chrom1_chrom2.tsv').read_text().splitlines()[0]
    assert head == 'contrast\tchrom1\tchrom2\tchange\tstratum_changes'


def test_weight_needs_pair_by(tmp_path, fake_job):
    ds = _registry(tmp_path)
    with pytest.raises(api.MeasureError, match='give pair_by too'):
        hicrun.compare({'wt_E1': 1, 'ko_E1': 2}, ds, reference='wt', weight='n')


def test_pair_by_refuses_a_table_with_two_rows_of_one_key_and_a_measure_result(tmp_path, fake_job):
    ds = _registry(tmp_path)
    rows = [{'sample': 'wt_E1', 'chrom': 'chr1', 'share': 1}, {'sample': 'wt_E1', 'chrom': 'chr1', 'share': 2}]
    with pytest.raises(api.MeasureError, match='one row per sample and chrom'):
        hicrun.compare(_table(tmp_path / 't.tsv', rows), ds, value='share', reference='wt', pair_by='chrom')
    with pytest.raises(api.MeasureError, match='not a MeasureResult or a dict'):
        hicrun.compare({'wt_E1': 1}, ds, reference='wt', pair_by='chrom')


def test_compare_reads_a_named_column_from_a_group_job_summary(tmp_path, fake_job):
    ds = _registry(tmp_path)
    values = {sample.name: i for i, sample in enumerate(ds.samples(), 1)}
    summary = _table(tmp_path / 'summary.tsv', [
        {'sample': sample, 'center': -pooled, 'center_pooled': pooled} for sample, pooled in values.items()
    ])
    job = JobResult('group', tmp_path, {'summary': summary}, {}, {}, [], 0, False)
    spec = {'summary': {'table': 'summary', 'columns': ['center']}}
    result = api.MeasureResult('profile', spec, {}, {}, {'group': job}, tmp_path, ds, per='group')
    _table(result.values_path, [{'sample': sample, 'center': -pooled} for sample, pooled in values.items()])

    out = hicrun.compare(result, ds, value='center_pooled', reference='wt')
    assert out.design['value'] == 'center_pooled'
    assert {row['sample']: row['value'] for row in fake_job.sent[-1]['rows']} == values

    with pytest.raises(api.MeasureError):
        hicrun.compare(result, ds, value='absent', reference='wt')

    _table(tmp_path / 'summary.tsv', [
        {'sample': sample, 'center_pooled': pooled, 'set': name}
        for sample, pooled in values.items() for name in ('a', 'b')
    ])
    with pytest.raises(api.MeasureError):
        hicrun.compare(result, ds, value='center_pooled', reference='wt')


@pytest.mark.parametrize('pair_by', ['chrom', ('chrom1', 'chrom2')])
def test_compare_pairs_chromosome_aliases_across_samples(tmp_path, fake_job, pair_by):
    ds = _registry(tmp_path)
    cols = (pair_by,) if isinstance(pair_by, str) else pair_by
    rows = [{'sample': sample, **{c: f'{prefix}{i}' for i, c in enumerate(cols, 1)}, 'score': score}
            for sample, prefix, score in [('wt_E1', 'chr', 1), ('ko_E1', '', 2)]]
    path = tmp_path / 'scores.tsv'
    hicrun.compare(_table(path, rows), ds, value='score', reference='wt', pair_by=pair_by)
    # one spelling per chromosome for every sample (the prefixed one), so compare.py pairs them
    assert [p['key'] for p in fake_job.sent[-1]['pairs']] == [[f'chr{i}' for i in range(1, len(cols) + 1)]] * 2

    with pytest.raises(api.MeasureError):
        hicrun.compare(_table(path, [*rows, dict(rows[0], **{cols[0]: '1'})]), ds,
                       value='score', reference='wt', pair_by=pair_by)


@pytest.mark.parametrize('exact, mode', [(True, 'exact'), (False, 'Monte Carlo')])
def test_compare_presents_permutation_tails_by_design(tmp_path, exact, mode):
    # A recipe row carries separate tails and floors. The runtime presents those fields and the actual mode.
    common = dict(contrast='ko vs wt', scope='all', exact=exact, n_reference=2, n_condition=2, effect=1)
    rows = [dict(common, test='rank-sum', design='unpaired', p='0.333333', p_floor='0.333333',
                 p_less='1', p_greater='0.166667', p_floor_one_sided='0.166667', primary=False),
            dict(common, test='sign-flip', design='pairs', p='0.5', p_floor='0.5',
                 p_less='1', p_greater='0.25', p_floor_one_sided='0.25', primary=True,
                 p_parametric='0.007', parametric_test='paired t-test')]
    design = dict(reference='wt', conditions=['ko'], units={'wt': ['w1', 'w2'], 'ko': ['k1', 'k2']},
                  strata_field=None, pairs=[], within=None, level=None)
    out = api.CompareResult(tmp_path, rows, design)
    api._compare_card(tmp_path, 'score', design, rows, out)
    for page in (api._compare_text(out, 'score', None), out.card()):
        for row in rows:
            line = next(line for line in page.splitlines() if row['test'] in line and 'two-sided p' in line)
            assert all(label in line for label in (mode, 'one-sided p', 'two-sided p'))
            assert line.count('floor' if not exact else 'minimum p') == 2
        assert '(parametric p' in page and rows[1]['parametric_test'] in page


def _stages(tmp_path, stages=('early', 'mid', 'late')):
    samples = {}
    for i, cond in enumerate(stages):
        for rep in ('r1', 'r2'):
            name = f'{cond}_{rep}'
            (tmp_path / f'{name}.mcool').write_text('m')
            samples[name] = {'condition': cond, 'unit': name, 'stage_order': i + 1,
                             'files': {'mcool': {'path': str(tmp_path / f'{name}.mcool'), 'resolutions': {5000: {}}}}}
    reg = tmp_path / 'stages.yaml'
    reg.write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'hg38', 'samples': samples,
                                   'series': {'time': 'stage_order'}}))
    return hicrun.dataset(str(reg))


ORDER = {'field': 'stage_order', 'levels': ['early', 'mid', 'late'], 'strata_field': None,
         'trend': {'p': 0.0222, 'p_less': 1.0, 'p_greater': 0.0111, 'p_floor': 0.0222, 'p_floor_one_sided': 0.0111,
                   'exact': True, 'effect': 1.0, 'statistic': 12, 'n_assignments': 90, 'test': 'Jonckheere-Terpstra'},
         'steps': [{'step': 'early to mid', 'effect': 0.1, 'by_stratum': {}},
                   {'step': 'mid to late', 'effect': 0.3, 'by_stratum': {}}],
         'largest': {'step': 'mid to late'}}


def test_conditions_the_registry_orders_get_the_trend_and_the_steps(tmp_path, fake_job):
    """Three or more compared conditions with one series time each: compare sends their order to the recipe and
    prints the trend and the steps it hands back; two conditions, or a time shared by two of them, send none."""
    ds = _stages(tmp_path)
    fake_job.facts = {'order': ORDER}
    values = {f'{c}_{r}': v + d for c, v in (('early', 1.0), ('mid', 1.1), ('late', 1.4)) for r, d in (('r1', 0), ('r2', .01))}
    out = hicrun.compare(values, ds, value='v', reference='early')
    assert fake_job.params[-1]['order'] == {'field': 'stage_order', 'levels': ['early', 'mid', 'late']}
    assert out.order == ORDER
    assert any('trend over stage_order' in l for l in out.text.splitlines())
    fake_job.facts = {}
    hicrun.compare({k: v for k, v in values.items() if not k.startswith('late')}, ds, value='v', reference='early')
    assert 'order' not in fake_job.params[-1]
