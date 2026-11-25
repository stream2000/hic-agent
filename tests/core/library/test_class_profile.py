"""class_profile (4b lane SUBC; Q15 L48 / L49): classes named from the data's own marks, never from a paper's calls.

Synthetic partitions with planted mark enrichments, run through the real chain (class_comparison one-versus-rest against the
genome-wide median, association_null overlap against a circular shift at a fixed seed, class_profile): the median ratios, the
rank-sum q (Benjamini-Hochberg, hand arithmetic), the overlap directions and the names match what was planted; two classes the marks
do not tell apart stay `unassigned`; a mark of another cell line is flagged `reference_line`; a missing NAD set leaves B2 and B3
unassigned with that reason."""
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepInput
from tests.helpers.library import context, defaults, operator_module, shipped

SIZE = 30_000_000
BIN = 100_000
REF = {'assembly': 'synth1', 'chroms': [['chr1', SIZE]]}
CLASSES = ['C1', 'C2', 'C3', 'C4', 'C5']
SIDES = {'C1': 'B', 'C2': 'B', 'C3': 'B', 'C4': 'A', 'C5': 'A'}


def partition(seed=1):
    """300 bins of 100 kb on one chromosome, 60 per class, in a fixed random order."""
    rng = np.random.default_rng(seed)
    label = np.array(CLASSES * 60)
    rng.shuffle(label)
    start = np.arange(300) * BIN
    return pd.DataFrame({'chrom': 'chr1', 'start': start, 'end': start + BIN, 'interval_class': label})


def signal_values(frame, planted, seed=2):
    """10 (or planted['_base']) plus the planted shift of each class plus unit-normal noise; positive unless a base says otherwise."""
    rng = np.random.default_rng(seed)
    shift = frame['interval_class'].map(planted).fillna(0.0).to_numpy()
    return planted.get('_base', 10.0) + shift + rng.normal(0, 1.0 if '_base' not in planted else 0.3, len(frame))


def means_table(signals):
    """The bin_signal interval table for {signal name: planted shift per class}."""
    part = partition()
    rows = []
    for k, (name, planted) in enumerate(signals.items()):
        rows.append(part.assign(sample=name, condition='ctl', signal=name, signal_unit='u', signal_normalization='n',
                                interval_sample='S', value=signal_values(part, planted, seed=10 + k), covered_bp=BIN)
                    [['sample', 'condition', 'signal', 'signal_unit', 'signal_normalization', 'interval_sample', 'chrom', 'start', 'end',
                      'interval_class', 'value', 'covered_bp']])
    return pd.concat(rows, ignore_index=True)


def write(tmp_path, name, frame, kind='metric_table', **facts):
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / f'{name}.parquet'
    frame.to_parquet(path)
    return StepInput(name, kind, path, None, facts)


def compare_rest(tmp_path, means):
    module = operator_module('class_comparison')
    ctx = context(tmp_path, 'cc')
    params = defaults(shipped(), 'class_comparison', value_column='value', value_name='signal', class_column='interval_class', one_vs_rest=True,
                      by=['sample', 'condition', 'signal', 'signal_unit', 'signal_normalization', 'interval_sample'],
                      reference_strata=['signal', 'signal_unit', 'signal_normalization', 'interval_sample'], reference_condition=None,
                      reference_scope='own_all', result_key='genome_median')
    out = module.run(ctx, {'table': [write(tmp_path, 'means', means)]}, params)
    return pd.read_parquet(out.files['comparison'])


def overlap_null(tmp_path, sets, B=400):
    """association_null overlap_bases of the class partition against each annotation set {name: (frame, facts)}."""
    module = operator_module('association_null')
    ctx = context(tmp_path, 'null', references={'synth1': {'chromsizes_lengths': {'chr1': SIZE}}})
    part = partition()
    segments = write(tmp_path, 'segments', part.rename(columns={'interval_class': 'name'}).assign(sample='S', fit=''), kind='domain_set',
                     reference=REF, sample='S')
    annotations = [write(tmp_path, name, frame, kind='peak_set', reference=REF, **facts) for name, (frame, facts) in sets.items()]
    params = defaults(shipped(), 'association_null', statistic='overlap_bases', class_column='name', B=B, seed=0, result_key='interval_class_enrichment')
    out = module.run(ctx, {'observed': [segments], 'against': annotations}, params)
    return pd.read_parquet(out.files['association'])


def nad_set(classes):
    part = partition()
    keep = part.loc[part['interval_class'].isin(classes), ['chrom', 'start', 'end']].reset_index(drop=True)
    return keep.assign(strength=1.0, evaluable=True)


def mapping_table(sides=SIDES):
    return pd.DataFrame({'sample': 'S', 'condition': 'GM12878', 'class': list(sides), 'side': list(sides.values())})


def signal_input(tmp_path, name, **facts):
    return write(tmp_path, 'sig-' + name, pd.DataFrame({'chrom': ['chr1'], 'start': [0], 'end': [1], 'value': [1.0]}), kind='signal_track',
                 sample=name, condition='ctl', **facts)


def profile_run(tmp_path, signals, sets=None, sides=SIDES, a_marks=True, **changes):
    """Everything class_profile reads, built from planted shifts: {signal: (planted shifts, declared facts)}."""
    means = means_table({name: planted for name, (planted, _) in signals.items()})
    tests = compare_rest(tmp_path, means)
    inputs = {'tests': [write(tmp_path, 'tests', tests)], 'means': [write(tmp_path, 'means2', means)],
              'mapping': [write(tmp_path, 'mapping', mapping_table(sides))],
              'segments': [write(tmp_path, 'seg', partition(), kind='domain_set', sample='S', condition='GM12878')],
              'signals': [signal_input(tmp_path, name, **facts) for name, (_, facts) in signals.items()]}
    if sets:
        inputs['nulls'] = [write(tmp_path, 'nulls', overlap_null(tmp_path, sets), kind='spatial_null')]
        inputs['annotations'] = [write(tmp_path, 'ann-' + n, f, kind='peak_set', **facts) for n, (f, facts) in sets.items()]
    module = operator_module('class_profile')
    out = module.run(context(tmp_path, 'cp'), inputs, defaults(shipped(), 'class_profile', **changes))
    return {k: pd.read_parquet(v) for k, v in out.files.items()}, tests


MARKS = {
    'H3K27me3': ({'C1': 3.0}, {'cell': 'GM12878'}),
    'H3K36me3': ({'C1': -3.0, 'C4': 3.0, 'C5': 3.0}, {'cell': 'GM12878'}),
    'H3K9me3': ({'C5': 3.0}, {'cell': 'GM12878'}),
    'RepliSeq G2 S2 test': ({'C5': 3.0}, {'cell': 'GM12878'}),
}
NAD = {'untreated': (nad_set(['C2']), {'cell': 'HeLa', 'condition': 'untreated', 'role': 'nucleolus-associated domains'})}


def test_bh_matches_hand_arithmetic():
    op = operator_module('class_profile')
    # sorted p 0.005 0.01 0.03 0.04 -> p * 4 / rank = 0.02 0.02 0.04 0.04 (already monotone from the right)
    assert op.bh([0.01, 0.04, 0.03, 0.005]) == pytest.approx([0.02, 0.04, 0.04, 0.02])
    # sorted 0.001 0.03 0.04, n = 3: 0.003, 0.03*3/2 = 0.045, 0.04*3/3 = 0.04; the running minimum from the right caps 0.045 at 0.04
    assert op.bh([0.001, 0.04, 0.03]) == pytest.approx([0.003, 0.04, 0.04])
    got = op.bh([0.2, np.nan, 0.01])
    assert got[0] == pytest.approx(0.2) and np.isnan(got[1]) and got[2] == pytest.approx(0.02)


def test_the_mark_of_a_track_is_read_from_its_name_and_role():
    op = operator_module('class_profile')
    assert op.feature_of('wgEncodeBroadHistoneGm12878H3k27me3StdAln_2Reps') == 'h3k27me3'
    assert op.feature_of('H3K9me3') == 'h3k9me3'
    assert op.feature_of('wgEncodeUwRepliSeqGm12878S2PctSignalRep1') == 'repli_s2'
    assert op.feature_of('wgEncodeUwRepliSeqGm12878G1bPctSignalRep1') == 'repli_g1b'
    assert op.feature_of('x', 'nucleolus-associated domains') == 'nad'
    assert op.feature_of('lamin', 'lamina association') == 'lamina'
    assert op.feature_of('untreated') is None


def test_provenance_is_the_declared_cell_against_the_cell_of_the_classes():
    op = operator_module('class_profile')
    assert op.provenance('GM12878', ['GM12878', 'S']) == 'same_cell'
    assert op.provenance('Gm12878 cells', ['GM12878']) == 'same_cell'
    assert op.provenance('HeLa', ['GM12878', 'S']) == 'reference_line'
    assert op.provenance('not declared', ['GM12878']) == 'cell_not_declared'
    assert op.provenance(None, ['GM12878']) == 'cell_not_declared'


def test_planted_marks_name_the_classes_and_the_nad_comes_with_its_cell(tmp_path):
    result, tests = profile_run(tmp_path, MARKS, NAD)
    names = result['names'].set_index('class')
    assert names.loc['C1', 'name'] == 'B1' and names.loc['C2', 'name'] == 'B2' and names.loc['C3', 'name'] == 'B3'
    assert names.loc['C5', 'name'] == 'A2' and names.loc['C4', 'name'] == 'A1'
    # B2 and B3 come from the NAD set of another cell line; B1 from the sample's own marks
    assert names.loc['C2', 'evidence_provenance'] == 'reference_line' and 'HeLa' in names.loc['C2', 'evidence']
    assert names.loc['C3', 'evidence_provenance'] == 'reference_line'
    assert names.loc['C1', 'evidence_provenance'] == 'same_cell' and names.loc['C5', 'evidence_provenance'] == 'same_cell'
    profile = result['profile']
    nad = profile[profile.feature.eq('nad')].set_index('class')
    assert nad.loc['C2', 'direction'] == 'up' and nad.loc['C2', 'estimate'] > 3
    assert nad.loc['C3', 'direction'] == 'down' and nad.loc['C3', 'estimate'] == 0
    assert set(nad.provenance) == {'reference_line'} and set(nad.track_cell) == {'HeLa'}
    # the median ratio is the class median over the genome-wide median, by hand from the planted table
    means = means_table({n: p for n, (p, _) in MARKS.items()})
    k27 = means[means.signal.eq('H3K27me3')]
    ratio = k27[k27.interval_class.eq('C1')].value.median() / k27.value.median()
    row = profile[profile.track.eq('H3K27me3') & profile['class'].eq('C1')].iloc[0]
    assert row.estimate == pytest.approx(ratio) and row.direction == 'up'
    # the rank-sum p is the class-versus-rest test of class_comparison, and q is BH over class x mark of the partition
    op = operator_module('class_profile')
    sig = profile[profile.track_kind.eq('signal')]
    assert sig.q.to_numpy() == pytest.approx(op.bh(tests.set_index(['signal', 'class_a']).loc[list(zip(sig.track, sig['class'])), 'p'].to_numpy()))
    assert (sig.q >= sig.p - 1e-12).all()


def test_two_classes_the_marks_do_not_tell_apart_stay_unassigned(tmp_path):
    # C4 and C5 differ in no mark: A1 and A2 are not forced; and C2 and C3 both have the same NAD profile
    flat = {k: v for k, v in MARKS.items() if k not in ('H3K9me3', 'RepliSeq G2 S2 test')}
    flat['H3K9me3'] = ({}, {'cell': 'GM12878'})
    flat['RepliSeq G2 S2 test'] = ({}, {'cell': 'GM12878'})
    result, _ = profile_run(tmp_path, flat, {'untreated': (nad_set(['C2', 'C3']), NAD['untreated'][1])})
    names = result['names'].set_index('class')
    assert names.loc['C4', 'name'] == '' and names.loc['C5', 'name'] == ''
    assert 'separates A1 from A2' in names.loc['C4', 'name_reason'] and set(names.loc[['C4', 'C5'], 'name_status']) == {'unassigned'}
    # both NAD-enriched classes match B2: neither takes it
    assert names.loc['C2', 'name'] == '' and names.loc['C3', 'name'] == ''
    assert 'both match B2' in names.loc['C2', 'name_reason']
    assert names.loc['C1', 'name'] == 'B1'


def test_without_a_nad_set_b2_and_b3_stay_unassigned_and_say_what_is_missing(tmp_path):
    result, _ = profile_run(tmp_path, MARKS, None)
    names = result['names'].set_index('class')
    assert names.loc['C1', 'name'] == 'B1'
    for cls in ('C2', 'C3'):
        assert names.loc[cls, 'name'] == '' and 'nad' in names.loc[cls, 'name_reason']


def test_a_class_with_no_side_or_a_lone_a_class_is_not_named(tmp_path):
    sides = {**SIDES, 'C5': ''}
    result, _ = profile_run(tmp_path, MARKS, NAD, sides=sides)
    names = result['names'].set_index('class')
    assert names.loc['C5', 'name'] == '' and 'no A or B side' in names.loc['C5', 'name_reason']
    assert names.loc['C4', 'name'] == '' and '1 classes are on the A side' in names.loc['C4', 'name_reason']


def test_a_mark_of_another_cell_is_flagged_in_every_row_it_appears(tmp_path):
    marks = {**MARKS, 'Lamin AC log ratio': ({'C2': 2.0, 'C3': 2.0}, {'cell': 'Father skin fibroblasts', 'role': 'lamina association'})}
    result, _ = profile_run(tmp_path, marks, NAD)
    profile = result['profile']
    lamin = profile[profile.feature.eq('lamina')]
    assert set(lamin.provenance) == {'reference_line'} and set(lamin.track_cell) == {'Father skin fibroblasts'}
    assert set(profile[profile.track.eq('H3K9me3')].provenance) == {'same_cell'}
    # a track that declares no cell is its own state, not silently the sample's
    marks = {**MARKS, 'H3K27me3': ({'C1': 3.0}, {})}
    result, _ = profile_run(tmp_path, marks, NAD)
    assert set(result['profile'][result['profile'].track.eq('H3K27me3')].provenance) == {'cell_not_declared'}
    assert result['names'].set_index('class').loc['C1', 'evidence_provenance'] == 'cell_not_declared'


def test_a_class_with_a_reference_name_is_read_under_both_labels():
    op = operator_module('class_profile')
    rows = pd.DataFrame({'class': ['C1', 'C2', 'C3'], 'side': ['A', 'B', None], 'name': ['Ref1', '', None]})
    assert op.sides_of(rows) == {'C1': 'A', 'C2': 'B', 'C3': '', 'Ref1': 'A'}
    assert op.sides_of(rows[['class', 'side']]) == {'C1': 'A', 'C2': 'B', 'C3': ''}


# ---- a signed track is not a ratio scale ---------------------------------------------------------------------------------------

LAMINA = {'_base': -0.5, 'C1': 0.8}          # a log-ratio track: the genome-wide median is below zero, C1 sits above it


def lamina_profile(tmp_path, planted, **facts):
    result, _ = profile_run(tmp_path, {'lamina': (planted, {'cell': 'Father skin fibroblasts', **facts})})
    return result['profile'].set_index('class')


def test_a_signed_track_reports_the_median_difference_in_its_own_units_never_a_ratio(tmp_path):
    """Q15: the fibroblast lamin log-ratio track has a negative genome-wide median, so the class median over it was 1.48 for a class
    the rank-sum put below it. The estimate on such a track is the class median minus the genome-wide median, in the track units."""
    profile = lamina_profile(tmp_path, LAMINA)
    means = means_table({'lamina': LAMINA})
    genome, c1 = means.value.median(), means[means.interval_class.eq('C1')].value.median()
    row = profile.loc['C1']
    assert genome < 0 < c1 - genome
    assert row.estimate == pytest.approx(c1 - genome) and row.estimate_kind.startswith('median difference') and row.direction == 'up'
    assert row.estimate_unit == 'track units'
    assert 'ratio' not in set(profile.estimate_kind.str.split().str[1])                  # no class of the track is called a ratio
    other = profile.loc['C3']
    assert other.estimate == pytest.approx(means[means.interval_class.eq('C3')].value.median() - genome)


def test_the_form_comes_from_the_declared_unit_or_the_values_not_from_the_name(tmp_path):
    # a declared log unit on an all-positive track: a difference, in that unit
    positive = {'C1': 3.0}
    row = lamina_profile(tmp_path / 'declared', positive, signal_unit='log2 ratio').loc['C1']
    assert row.estimate_kind.startswith('median difference') and row.estimate_unit == 'log2 ratio'
    # the name says log-ratio, the unit does not and every value is positive: still a ratio
    result, _ = profile_run(tmp_path / 'named', {'lamina log-ratio': (positive, {'cell': 'X'})})
    row = result['profile'].set_index('class').loc['C1']
    assert row.estimate_kind == 'median ratio to the genome-wide median' and row.estimate_unit == 'ratio'
    # no declaration, a track with values below zero but a positive median: read from the values
    some_negative = {'_base': 0.1, 'C1': 0.8}
    row = lamina_profile(tmp_path / 'values', some_negative).loc['C1']
    assert row.estimate_kind.startswith('median difference')


def test_the_card_keeps_ratio_rows_and_difference_rows_apart_and_delivers_the_unit():
    import yaml
    from pathlib import Path
    from tests.helpers.library import REPO
    spec = yaml.safe_load((Path(REPO) / 'sets' / 'core' / 'measures' / 'subcompartment_profile.yaml').read_text())
    rows = [r for r in spec['summary']['rows'] if r['table'] == 'class_profile/profile.tsv' and r.get('value') == 'estimate'
            and r['where'].get('track_kind') == ['signal']]
    kinds = {tuple(r['where']['estimate_kind']): r['label'] for r in rows}
    assert set(kinds) == {('median ratio to the genome-wide median',), ('median difference from the genome-wide median, in the track units',)}
    assert all('ratio' not in label for kind, label in kinds.items() if kind[0].startswith('median difference'))
    delivered = next(d for d in spec['delivers'] if d['table'] == 'class_profile/profile.tsv')
    assert {'estimate_kind', 'estimate_unit'} <= set(delivered['columns'])


def test_a_class_with_no_object_is_a_pair_row_without_a_value_and_names_nothing():
    """The below-minimum case of `min_n: {objects_per_class: 1}` (the min_n class lint): A-side class C5 has no finite object on the mark,
    so the pair row keeps its n (0), has no AUC and no p, and calls no direction; the class with objects is not dropped."""
    module = operator_module('class_profile')
    rows = pd.DataFrame({'interval_sample': 'S1', 'signal': 'h3k9me3', 'interval_class': ['C4'] * 5 + ['C5'] * 2,
                         'value': [1.0, 2.0, 3.0, 4.0, 5.0, np.nan, np.nan]})
    table = module.pair_tests(rows, {'C4', 'C5'}, 0.05, {'h3k9me3': {'role': 'h3k9me3'}})
    assert len(table) == 1
    row = table.iloc[0]
    assert (row['n_x'], row['n_y']) == (5, 0) and np.isnan(row['auc_x_above_y']) and np.isnan(row['p'])
    assert row['higher'] == ''
