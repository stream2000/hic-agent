"""An input set with no sample fact is named by its content, never by its object id (no-ids-in-content REPORT: the
fallbacks left in interval_relations' result key, combine_peaks, loop_list_check and compartment_transitions). The
same file under two object ids gives the same names and files, and no file or name holds the id."""
from pathlib import Path

import pandas as pd

from assets.operators import combine_peaks, compartment_transitions, interval_relations, loop_list_check
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import defaults, shipped


def files(root):
    """{relative path: bytes} of every file under root."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(Path(root).rglob('*')) if p.is_file()}


def twice(tmp_path, kind, frame, facts, run):
    """run(ctx, obj) on one file as two objects with different ids: (outputs of each, the ids)."""
    path = tmp_path / 'set.parquet'
    frame.to_parquet(path)
    outs = []
    for oid in ('set-0123456789ab', 'set-ba9876543210'):
        ctx = StepContext(tmp_path / oid / 'staging', tmp_path / oid / 'tmp', 1, {}, 'test')
        ctx.staging.mkdir(parents=True)
        ctx.tmp.mkdir(parents=True)
        outs.append(run(ctx, StepInput(oid, kind, path, None, dict(facts))))
    return outs


def no_ids(*values):
    text = ' '.join(map(str, values))
    return '0123456789ab' not in text and 'ba9876543210' not in text


def test_a_pc1_track_of_no_sample_names_its_transitions_by_content(tmp_path):
    track = pd.DataFrame({'chrom': 'chrA', 'start': [0, 100, 200, 300], 'end': [100, 200, 300, 400], 'E1': [1., -1., -.5, .4]})
    params = defaults(shipped(), 'compartment_transitions', result_key=None, chroms=[])

    def run(ctx, obj):
        compartment_transitions.run(ctx, {'track': [obj]}, params)
        return files(ctx.staging)
    one, two = twice(tmp_path, 'pc1_track', track, {'condition': 'Control'}, run)
    assert one == two and one and no_ids(list(one), *one.values())


def test_relations_with_a_result_key_and_right_sets_of_no_sample_are_keyed_by_content(tmp_path):
    left_path = tmp_path / 'left.parquet'
    pd.DataFrame({'chrom': ['chrA', 'chrA'], 'start': [100, 200], 'end': [120, 220]}).to_parquet(left_path)
    left = StepInput('left-set', 'boundary_set', left_path, None, {'sample': 'L', 'condition': 'Control', 'reference': {'assembly': 'test'}})
    right = pd.DataFrame({'chrom': ['chrA'], 'start': [110], 'end': [130]})
    sizes = tmp_path / 'chromsizes.tsv'
    sizes.write_text('chrA\t1000\n')

    def run(ctx, obj):
        ctx = StepContext(ctx.staging, ctx.tmp, 1, {'test': {'chromsizes': str(sizes)}}, 'test')
        interval_relations.run(ctx, {'left': [left], 'right': [obj]},
                               {'operation': 'overlap', 'tolerance_bp': 0, 'min_overlap_bp': 1, 'flank_bp': 0, 'result_key': 'peaks'})
        return sorted(str(p.relative_to(ctx.staging)) for p in (ctx.staging / 'result/interval_relations').rglob('*'))
    one, two = twice(tmp_path, 'peak_set', right, {'condition': 'Control', 'reference': {'assembly': 'test'}}, run)
    assert one == two and one and no_ids(one)


def test_a_peak_series_and_a_loop_list_with_no_name_are_named_by_content(tmp_path):
    peaks = pd.DataFrame({'chrom': ['chrA'], 'start': [100], 'end': [200]})
    names = twice(tmp_path, 'peak_set', peaks, {'condition': 'Control'}, lambda ctx, obj: combine_peaks.label_of([obj], set()))
    assert names[0] == names[1] and no_ids(names)
    loops = pd.DataFrame({'chrom1': ['chrA'], 'start1': [0], 'end1': [100], 'chrom2': ['chrA'], 'start2': [500], 'end2': [600]})
    (tmp_path / 'loops').mkdir()
    names = twice(tmp_path / 'loops', 'loop_set', loops, {'condition': 'Control'},
                  lambda ctx, obj: loop_list_check.lists_of({'sets': [obj]})[0]['name'])
    assert names[0] == names[1] and no_ids(names)
