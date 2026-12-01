"""compare with one map a condition in each batch: the difference between the batches at the reference is printed as
the yardstick beside the change in each batch. compare(pair_by='chrom') on a table with one row per sample and
chromosome: the change paired by chromosome inside each batch, its median, signs and an interval over chromosome
draws, said as within-map. The compare job is faked (the core lines read the input rows); synthetic registry only."""
import csv
import statistics

import pytest
import yaml

import hicrun
from hicrun import api, blocks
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
    seen = []

    def run_job(measure, label, recipe, inputs, params, refs, cores=1, context=None):
        seen.append(inputs['rows'])
        rows = inputs['rows']
        mean = lambda c: statistics.mean(r['value'] for r in rows if r['condition'] == c)
        folder = tmp_path / 'cmp' / f'{label}-{len(seen)}'
        folder.mkdir(parents=True)
        (folder / 'comparison.tsv').write_text('contrast\ttest\tprimary\teffect\tp\tp_floor\tq_bh\n'
                                               f'ko vs wt\tno test\tTrue\t{mean("ko") - mean("wt")}\t\t\t\n')
        (folder / 'units.tsv').write_text('unit\tvalue\n')
        return JobResult(label, folder, {'comparison': str(folder / 'comparison.tsv'),
                                         'units': str(folder / 'units.tsv')}, {}, {}, [], 0, False)

    monkeypatch.setattr(api, 'run_job', run_job)
    monkeypatch.setattr(api.config, 'work', lambda: tmp_path / 'work')
    return seen


def _table(path, rows):
    with open(path, 'w', newline='') as h:
        w = csv.DictWriter(h, fieldnames=list(rows[0]), delimiter='\t')
        w.writeheader()
        w.writerows(rows)
    return str(path)


def test_one_map_a_condition_per_batch_prints_the_batch_difference_beside_the_change(tmp_path, fake_job):
    ds = _registry(tmp_path)
    share = {'wt_E1': 0.149, 'wt_E2': 0.167, 'ko_E1': 0.180, 'ko_E2': 0.199}
    out = hicrun.compare(share, ds, value='share_2', reference='wt')
    y = out.yardstick['ko vs wt']
    assert y['spread'] == pytest.approx(0.018) and (y['larger'], y['of']) == (2, 2)
    line = next(l for l in out.text.splitlines() if 'difference between batch at wt' in l)
    assert line.strip() == ('larger than the difference between batch at wt (0.018): yes in 2 of 2 (the change by '
                            'batch: E1 0.031, E2 0.032; wt by batch: E1 0.149, E2 0.167)')
    assert 'difference between batch at wt' in (out.folder / 'CARD.md').read_text()
    # the table an agent's script copies carries it too; a change larger than it in a stratum is no problem
    row = next(csv.DictReader(open(out.folder / 'comparison.tsv'), delimiter='\t'))
    assert (row['strata_difference_at_reference'], row['strata_larger']) == ('0.018', '2 of 2')
    assert out.rows[0]['strata_larger'] == '2 of 2' and not out.problems


def test_a_change_within_the_batch_difference_is_counted_as_not_larger(tmp_path, fake_job):
    ds = _registry(tmp_path)
    out = hicrun.compare({'wt_E1': 0.10, 'wt_E2': 0.20, 'ko_E1': 0.15, 'ko_E2': 0.21}, ds, value='v', reference='wt')
    assert (out.yardstick['ko vs wt']['larger'], out.yardstick['ko vs wt']['of']) == (0, 2)
    # larger in no stratum: a problem, so it reaches the run log line and a script reading the status
    (p,) = out.problems
    assert (p['kind'], p['object'], p['n'], p['of']) == ('validity', 'difference between batch', 1, 1)
    assert 'larger than the difference between batch at wt in no batch' in p['text']
    assert 'larger than the difference between batch at wt (0.1): no in 0 of 2' in out.text


def test_replicates_inside_a_batch_give_no_yardstick(tmp_path, fake_job, monkeypatch):
    ds = _registry(tmp_path)
    rows = [{'sample': s, 'value': v, 'condition': c, 'unit': u, 'stratum': 'E1'}
            for s, v, c, u in [('a', 1, 'wt', 'w1'), ('b', 2, 'wt', 'w2'), ('c', 3, 'ko', 'k1'), ('d', 4, 'ko', 'k1')]]
    rows += [{**r, 'sample': r['sample'] + '2', 'stratum': 'E2'} for r in rows]
    assert api._yardsticks(rows, 'wt', ['ko'], 'difference', 'batch') == {}
    assert api._yardsticks(rows[:4], 'wt', ['ko'], 'difference', None) == {}


def test_pair_by_chrom_pairs_the_chromosomes_inside_each_batch(tmp_path, fake_job):
    ds = _registry(tmp_path)
    rows = []
    for i in range(1, 7):
        for enzyme, shift in (('E1', 0.0), ('E2', 0.02)):
            rows.append({'sample': f'wt_{enzyme}', 'chrom': f'chr{i}', 'share': 0.10 + 0.01 * i + shift})
            rows.append({'sample': f'ko_{enzyme}', 'chrom': f'chr{i}',
                         'share': 0.10 + 0.01 * i + shift + (0.03 if i != 6 else -0.01)})
    out = hicrun.compare(_table(tmp_path / 'chroms.tsv', rows), ds, value='share', reference='wt', pair_by='chrom')
    x = out.paired['ko vs wt']
    assert (x['n'], x['higher'], x['lower']) == (6, 5, 1) and x['median'] == pytest.approx(0.03)
    assert x['interval'] == blocks.mean_interval(x['keys']) and x['interval'][0] > 0
    assert set(x['strata']) == {'E1', 'E2'}
    # the sample value of the main test is the mean over its chromosomes
    sent = {r['sample']: r['value'] for r in fake_job[-1]}
    assert sent['wt_E1'] == pytest.approx(statistics.mean(0.10 + 0.01 * i for i in range(1, 7)))
    line = next(l for l in out.text.splitlines() if 'paired by chrom' in l).strip()
    assert line.startswith('paired by chrom (6 chrom values, the change inside each batch first, then averaged): '
                           'median change 0.03, mean 0.0233')
    assert '5 higher, 1 lower; in each batch: E1 median 0.03 (5 higher, 1 lower)' in line
    assert line.endswith('within-map: chromosomes of one map paired, not biological replicates')
    table = (out.folder / 'paired_chrom.tsv').read_text().splitlines()
    assert table[0] == 'contrast\tchrom\tchange\tstratum_changes' and table[1].startswith('ko vs wt\tchr1\t0.03')
    assert 'paired_chrom.tsv' in out.text
    row = next(csv.DictReader(open(out.folder / 'comparison.tsv'), delimiter='\t'))
    assert (row['paired_by'], row['paired_n'], row['paired_higher'], row['paired_lower']) == ('chrom', '6', '5', '1')
    assert row['paired_interval'] == 'chrom draws' and float(row['paired_low']) == pytest.approx(x['interval'][0], abs=1e-3)


def test_the_paired_line_carries_the_yardstick_next_to_its_interval(tmp_path, fake_job):
    # the paired interval is within one map; an agent copied it without the yardstick on the line above: the yardstick's
    # answer now follows the interval on the same line (and in the card)
    ds = _registry(tmp_path)
    rows = []
    for i in range(1, 7):
        for enzyme, wt_shift, ko_shift in (('E1', 0.0, 0.0), ('E2', 0.03, 0.01)):
            rows.append({'sample': f'wt_{enzyme}', 'chrom': f'chr{i}', 'share': 0.10 + 0.01 * i + wt_shift})
            rows.append({'sample': f'ko_{enzyme}', 'chrom': f'chr{i}',
                         'share': 0.10 + 0.01 * i + wt_shift + ko_shift + (0.03 if i != 6 else -0.01)})
    out = hicrun.compare(_table(tmp_path / 'chroms.tsv', rows), ds, value='share', reference='wt', pair_by='chrom')
    y = out.yardstick['ko vs wt']
    assert (y['larger'], y['of']) == (1, 2) and y['spread'] == pytest.approx(0.03)
    line = next(l for l in out.text.splitlines() if 'paired by chrom' in l).strip()
    assert ('(95% over chrom draws ' in line and '); larger than the difference between batch at wt (0.03): in part, in '
            '1 of 2 (this interval is within one map and does not hold that difference); ' in line)
    assert line.index('larger than the difference') < line.index('higher,')
    assert 'in part, in 1 of 2 (this interval is within one map' in (out.folder / 'CARD.md').read_text()
    # in part is no problem (none in no stratum)
    assert not [p for p in out.problems if p['kind'] == 'validity']


def test_pair_by_two_columns_gives_the_delete_one_chromosome_jackknife_of_the_weighted_change(tmp_path, fake_job):
    # one row per chromosome pair (trans contacts), weighted by pixels: the sample value is the pixel-weighted mean,
    # and the interval leaves each chromosome and all its pairs out of both maps (Q-style hand-written jackknife)
    import itertools
    import math
    ds = _registry(tmp_path)
    chroms = [f'chr{i}' for i in range(1, 8)]
    rows = []
    for k, (a, b) in enumerate(itertools.combinations(chroms, 2)):
        for s, f in (('wt_E1', 1.0), ('ko_E1', 1.10 + 0.03 * math.sin(k))):
            rows.append({'sample': s, 'chrom1': a, 'chrom2': b, 'oe': 0.8 + 0.01 * k * f, 'n_pixels': 100 + 7 * k})
    out = hicrun.compare(_table(tmp_path / 'pairs.tsv', rows), ds, value='oe', reference='wt', samples=['wt_E1', 'ko_E1'],
                         pair_by=('chrom1', 'chrom2'), weight='n_pixels', effect_kind='log2_ratio')
    x = out.paired['ko vs wt']

    def pooled(sample, leave=None):
        keep = [r for r in rows if r['sample'] == sample and leave not in (r['chrom1'], r['chrom2'])]
        return sum(r['oe'] * r['n_pixels'] for r in keep) / sum(r['n_pixels'] for r in keep)
    full = math.log2(pooled('ko_E1') / pooled('wt_E1'))
    left = [math.log2(pooled('ko_E1', c) / pooled('wt_E1', c)) for c in chroms]
    n, m = len(left), sum(left) / len(left)
    half = 2.446912 * math.sqrt(   # t(0.975, 6), scipy.stats.t.ppf
        (n - 1) / n * sum((v - m) ** 2 for v in left))
    assert (x['n'], x['chromosomes']) == (21, 7) and x['change'] == pytest.approx(full)
    assert x['interval'][:2] == pytest.approx((full - half, full + half))
    assert x['left_out'] == pytest.approx((min(left), max(left)))
    sent = {r['sample']: r['value'] for r in fake_job[-1]}
    assert sent['wt_E1'] == pytest.approx(pooled('wt_E1'))
    line = next(l for l in out.text.splitlines() if 'paired by chromosome pair' in l).strip()
    assert line.startswith('paired by chromosome pair (21 pairs of 7 chromosomes): change ')
    assert '95% delete-one-chromosome jackknife' in line and 'with one chromosome left out' in line
    head = (out.folder / 'paired_chrom1_chrom2.tsv').read_text().splitlines()[0]
    assert head == 'contrast\tchrom1\tchrom2\tchange\tstratum_changes'
    row = next(csv.DictReader(open(out.folder / 'comparison.tsv'), delimiter='\t'))
    assert row['paired_interval'] == 'delete-one-chromosome jackknife' and row['paired_by'] == 'chrom1, chrom2'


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
