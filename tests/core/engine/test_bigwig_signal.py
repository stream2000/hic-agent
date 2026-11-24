"""A bigWig declared as a signal track (adapter signal_bigwig): only its header is read at import (names renamed to the
matrices' spelling, lengths kept), the file itself is the track's payload, a moved file keeps its identity and resolves
at the new path, a file that is not a bigWig is refused at declaration; bin_signal asks the image for the bins under the
file's own chromosome names, once per track and bin grid. pyBigWig is not in the test environment: the image call is a
stand-in transport here, and the numbers are checked against the stored pyBigWig reference
(coverage-wave/fix/owners/bigwig-adapter/reference/)."""
import struct
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from hicagent.checks import run_check
from hicagent.importing import bigwig_chroms, declare_sets
from hicagent.schema import StepContext, StepInput
from hicagent.workspace.store import Store
from tests.helpers.engine import toy_workspace
from tests.helpers.external_sets import declaration, prepare, registry, run_file
from tests.helpers.library import shipped


def write_bigwig(path, chroms, order='<'):
    """A bigWig with a header and a one-leaf chromosome B+ tree and no data (bbiFile layout, Kent et al. 2010)."""
    key = max(len(c) for c in chroms)
    tree = struct.pack(order + 'IIIIQQ', 0x78CA8C91, len(chroms), key, 8, len(chroms), 0)
    tree += struct.pack(order + 'BBH', 1, 0, len(chroms))
    tree += b''.join(c.encode().ljust(key, b'\0') + struct.pack(order + 'II', i, n) for i, (c, n) in enumerate(chroms.items()))
    head = struct.pack(order + 'IHHQQQHHQQIQ', 0x888FFC26, 4, 0, 64, 64 + len(tree), 64 + len(tree), 0, 0, 0, 0, 0, 0)
    path.write_bytes(head + tree)
    return path


def signal_declaration(path):
    record = declaration(path, 'signal_track', 'signal_bigwig')
    record['options'] = {}
    record['declare'].update(coordinate_system='0-based-half-open', sample='H3K4me3_6h', signal_unit='fold change',
                             signal_normalization='as deposited', source='GEO bigWig')
    return record


def test_compose_provide_resolves_a_signal_set_and_refuses_an_unsupported_mapping(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = toy_workspace(tmp_path)
    track = write_bigwig(tmp_path / 'track.bw', {'chrA': 20_000_000})
    external = signal_declaration(track)
    external['declare']['assembly'] = 'synth1'
    slot = 'oci_association_signals'
    args = dict(measures=['oci_feature_association'], params={'signal_track': 'registered'},
                external_sets={'accessibility': external}, plan_only=True)

    rejected = ws.compose(**args, provide={slot: {'external_set': 'accessibility'}})
    assert rejected['status'] == 'needs_input'
    assert any(error['where'] == f'provide.{slot}' for error in rejected['errors'])

    plan = ws.compose(**args, provide={slot: 'accessibility'})
    assert plan['status'] == 'completed', plan['errors']
    assert plan['plan_inputs'][slot] == [external['declare']['sample']]


def test_compose_refuses_a_bigwig_set_as_the_signal_track_parameter(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = toy_workspace(tmp_path)
    track = write_bigwig(tmp_path / 'track.bw', {'chrA': 20_000_000})
    external = signal_declaration(track)
    external['declare']['assembly'] = 'synth1'
    args = dict(measures=['oci_feature_association'], external_sets={'accessibility': external}, plan_only=True)

    rejected = ws.compose(**args, params={'signal_track': 'accessibility'})
    assert rejected['status'] == 'needs_input'
    error = next(error for error in rejected['errors'] if error['where'] == 'params.signal_track')
    assert set(error['options']) == {'registered', 'gc', 'at', 'cpg_oe'}

    plan = ws.compose(**args, params={'signal_track': 'registered', 'signal_sets': ['accessibility']})
    assert plan['status'] == 'completed', plan['errors']
    assert plan['plan_inputs']['oci_association_signals'] == [external['declare']['sample']]


def test_one_repair_recipe_restores_the_whole_signal_series(tmp_path, monkeypatch):
    dataset, _ = registry(tmp_path)
    store = Store(tmp_path / 'workspace')
    paths = {name: write_bigwig(tmp_path / f'{name}.bw', {'chr1': 100000})
             for name in ('early', 'middle', 'late')}
    declarations = {name: signal_declaration(path) for name, path in paths.items()}
    for declaration in declarations.values():
        del declaration['declare']['sample']
        del declaration['declare']['coordinate_system']
    hashes = []
    from hicagent.schema import file_facts

    hash_file = file_facts.file_digest

    def record_hash(path, stat):
        hashes.append(path)
        return hash_file(path, stat)

    monkeypatch.setattr(file_facts, 'file_digest', record_hash)
    imported, errors = declare_sets(declarations, dataset, store)
    assert not imported
    (example,) = [error['example'] for error in errors if 'example' in error]
    assert not hashes
    (template,) = example.values()
    repaired = {name: {**template, **record, 'declare': {
        **template['declare'], **record['declare'], 'sample': name,
    }} for name, record in declarations.items()}
    imported, errors = declare_sets(repaired, dataset, store)
    assert not errors
    assert {row['name'] for row in imported} == paths.keys()
    assert set(hashes) == set(paths.values())


def test_imported_interval_bounds_and_bigwig_lengths_check_against_maps(tmp_path):
    dataset, _ = registry(tmp_path)
    store = Store(tmp_path / 'workspace')
    matrix = dataset.matrix('Control_1', 25000, store)
    bed = tmp_path / 'peaks.bed'
    bed.write_text('1\t20000\t100002\n1\t30000\t40000\n')
    loops = tmp_path / 'loops.bedpe'
    loops.write_text('1\t0\t100\t2\t40000\t50000\n')
    off_axis = tmp_path / 'off-axis.bed'
    off_axis.write_text('chr2\t20000\t30000\n')
    off_axis_signal = write_bigwig(tmp_path / 'off-axis.bw', {'chr2': 100000})
    matching = write_bigwig(tmp_path / 'matching.bw', {'1': 100000})
    differing = write_bigwig(tmp_path / 'differing.bw', {'1': 20000})
    imported, errors = declare_sets({
        'peaks': declaration(bed, 'peak_set', 'peak_bed'),
        'loops': declaration(loops),
        'off_axis': declaration(off_axis, 'peak_set', 'peak_bed'),
        'off_axis_signal': signal_declaration(off_axis_signal),
        'matching': signal_declaration(matching),
        'differing': signal_declaration(differing),
    }, dataset, store)
    assert not errors
    ids = {row['name']: row['object_id'] for row in imported}

    def check(*objects):
        return run_check(shipped(), 'reference_consistent', {'inputs': list(objects)}, {}, store)['result']

    assert check(matrix, ids['peaks'], ids['matching']) == 'pass'
    assert check(matrix, ids['differing']) == 'mismatch'
    assert check(ids['peaks'], ids['differing']) == 'mismatch'
    assert check(ids['peaks'], ids['loops']) == 'unchecked'
    assert check(matrix, ids['off_axis']) == 'unchecked'
    assert check(matrix, ids['off_axis_signal']) == 'mismatch'
    # a lower bound is the furthest start + 1 (an end past the chromosome end is tolerated, as bedClip clips it)
    assert dict(store.resolve(ids['loops']).facts['reference']['chroms']) == {'chr1': 1, '2': 40001}


@pytest.mark.parametrize(('length', 'expected'), [(100000, 'pass'), (20000, 'mismatch')])
def test_undeclared_bigwig_header_lengths_are_checked_against_the_matrix(tmp_path, length, expected):
    dataset, _ = registry(tmp_path)
    store = Store(tmp_path / 'workspace')
    matrix = dataset.matrix('Control_1', 25000, store)
    track = write_bigwig(tmp_path / 'track.bw', {'1': length})
    record = signal_declaration(track)
    del record['declare']['assembly']
    imported, errors = declare_sets({'track': record}, dataset, store)
    assert not errors
    oid = imported[0]['object_id']

    row = run_check(shipped(), 'reference_consistent', {'inputs': [matrix, oid]}, {}, store)
    assert row['result'] == expected, row['line']
    [(result, measured)] = [(v['result'], v['measured']) for v in row['verdicts']]
    assert (result, measured) == (expected, [100000, length])


def test_a_track_mitochondrial_length_differing_from_the_maps_is_said_not_stopped(tmp_path):
    # hg19 chrM (16,571 bp) against an rCRS MT (16,569 bp): another mitochondrial sequence, not another nuclear assembly
    dataset, _ = registry(tmp_path)
    store = Store(tmp_path / 'workspace')
    ucsc = write_bigwig(tmp_path / 'ucsc.bw', {'chrM': 16571, '1': 100000})
    rcrs = write_bigwig(tmp_path / 'rcrs.bw', {'MT': 16569, '1': 100000})
    imported, errors = declare_sets({'ucsc': signal_declaration(ucsc), 'rcrs': signal_declaration(rcrs)}, dataset, store)
    assert not errors
    ids = [row['object_id'] for row in imported]
    row = run_check(shipped(), 'reference_consistent', {'inputs': ids}, {}, store)
    assert row['result'] == 'pass'
    assert {v['result'] for v in row['verdicts'] if v['unit'].endswith(('chrM', 'MT', 'chrM / MT', 'MT / chrM'))} == {'unchecked'}


def test_a_bigwig_is_registered_by_its_header_and_resolves_to_the_file_where_it_now_is(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert bigwig_chroms(write_bigwig(tmp_path / 'big.bw', {'1': 7, 'X': 9}, order='>')) == {'1': 7, 'X': 9}
    ws = prepare(tmp_path, type_='signal_track')
    (tmp_path / 'count.py').write_text('''import pandas as pd
from hicagent.schema import StepOutput
from assets.operators._common import write_table

def run(ctx, inputs, params):
    obj = inputs['source'][0]
    frame = pd.DataFrame({'rows': [len(obj.facts['chrom_lengths'])], 'path': [str(obj.path)]})
    return StepOutput(files={'counts': write_table(ctx, 'counts.parquet', frame, tsv=True)}, facts={'counts': {}}, stats={})
''')
    source = write_bigwig(tmp_path / 'track.bw', {'1': 100000, 'chrUn_gl000220': 500})
    first = run_file(ws, tmp_path, source, signal_declaration(source))
    assert first['status'] == 'completed', first
    oid = first['external_sets'][0]['object_id']
    identity = ws.store.get(oid)
    # the matrices spell chr1: the header's 1 is renamed, with both lengths known; the contig keeps its name
    assert identity['facts']['chrom_lengths']['value'] == {'chr1': 100000, 'chrUn_gl000220': 500}
    assert identity['facts']['derivation']['value']['chrom_renamed'] == {'1': 'chr1'}
    assert ws.store.resolve(oid).path == source and identity['content']['files'] == []
    # an operator that reads the fact external_set gets the name the set was declared under (bin_signal's fallback name)
    from hicagent import compiler, executor
    with monkeypatch.context() as patch:
        patch.setattr(compiler, 'reuse_key_parts', lambda *a: (None, {}))
        given, _, _, _ = executor._inputs(ws.library(), ws.store, {'spec': {'reads_facts': {'signals': ['sample', 'external_set']}}},
                                       {'signals': [oid]})
    assert given['signals'][0].facts == {'sample': 'H3K4me3_6h', 'external_set': 'supplied'}
    moved = tmp_path / 'elsewhere' / 'renamed.bw'
    moved.parent.mkdir()
    source.rename(moved)
    again = run_file(ws, tmp_path, moved, signal_declaration(moved))
    assert again['status'] == 'completed' and again['external_sets'][0]['object_id'] == oid
    assert ws.store.resolve(oid).path == moved and again['how']['steps']['reused'] == 1

    text = tmp_path / 'not.bw'
    text.write_text('chr1\t0\t10\t1.5\n')
    record = signal_declaration(text)
    del record['declare']['sample']      # (a missing signal_unit is recorded as not declared: test_ifull_b2)
    refused = run_file(ws, tmp_path, text, record)
    wheres = {e['where']: e['what'] for e in refused['errors']}
    assert wheres['external_sets.supplied.declare.sample'] == 'required processed-signal declaration'
    assert wheres['external_sets.supplied.path'].startswith('cannot read bigWig: not a bigWig file')


def test_bin_signal_reads_a_bigwig_at_the_bins_under_the_files_own_names_once_per_grid(tmp_path):
    calls = []

    def image(name, fields, read, log_name=None):
        bins = pd.read_csv(fields['bins'], sep='\t', header=None, names=['chrom', 'start', 'end'])
        calls.append((name, bins.chrom.tolist(), Path(fields['bigwig']).resolve() in [Path(p) for p in read]))
        # stand-in for pyBigWig: the bin start as the mean, a bin on a chromosome the file lacks uncovered
        rows = [('nan', 0) if c != '21' else (repr(s / 1000), e - s) for c, s, e in bins.itertuples(index=False)]
        Path(fields['out']).write_text(''.join(f'{v}\t{n}\n' for v, n in rows))
        return tmp_path / 'log', []

    bw = write_bigwig(tmp_path / 'signal.bw', {'21': 300})
    bins = pd.DataFrame({'chrom': ['chr21', 'chr21', 'chr22'], 'start': [0, 100, 0], 'end': [100, 200, 100],
                         'E1': [0.5, -0.2, 0.1]})
    tracks = []
    for sample in ('A', 'B'):
        bins.to_parquet(tmp_path / f'{sample}.parquet')
        tracks.append(StepInput(f'pc1-{sample}', 'pc1_track', tmp_path / f'{sample}.parquet', None,
                                {'sample': sample, 'condition': 'Ctl', 'reference': {'assembly': 'hg19'},
                                 'binning': {'bin_size': 100}}))
    signal = StepInput('sig', 'signal_track', bw, None,
                       {'sample': 'H3K4me3', 'condition': 'Ctl', 'assembly': 'hg19', 'coordinate_system': '0-based-half-open',
                        'signal_format': 'bigwig', 'chrom_lengths': {'chr21': 300},
                        'derivation': {'chrom_renamed': {'21': 'chr21'}}})
    op = shipped().operators['bin_signal']
    staging, work = tmp_path / 'out', tmp_path / 'work'
    staging.mkdir(), work.mkdir()
    ctx = StepContext(staging, work, 1, {}, 'test', op.container.bind(staging, work).with_transport(image))
    out = pd.read_parquet(op.run(ctx, {'tracks': tracks, 'signals': [signal]}, {}).files['bins'])
    assert calls == [('stats', ['21', '21', 'chr22'], True)]          # one call for the two tracks' identical bins
    a = out[out['sample'].eq('A')].reset_index(drop=True)
    np.testing.assert_array_equal(a.value.to_numpy(float), [0.0, 0.1, np.nan])
    assert a.covered_bp.tolist() == [100, 100, 0] and a.chrom.tolist() == ['chr21', 'chr21', 'chr22']
    assert len(out) == 6 and set(out.signal) == {'H3K4me3'}
