"""C-LIB-6 the synthetic fixture set is what it claims: tests/fixtures/synth is the manifest's bytes, its coolers and special weights
read as they should, and the planted truth (compartment states, a flipped region, TAD boundaries, weakened boundaries in the
treatment) is recovered by the real cooltools computations."""
import hashlib
import importlib.util
import os

import cooler
import cooltools
import h5py
import numpy as np
import pandas as pd
import pysam
import pytest
import yaml
from threadpoolctl import threadpool_limits

from tests.helpers.library import ROOT, SYNTH, SYNTH1

SPEC = importlib.util.spec_from_file_location('synth_generator', ROOT / 'scripts/synth/make_synth.py')
GEN = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GEN)


def test_the_synthetic_set_matches_its_manifest_reads_through_its_special_weights_and_gives_back_its_planted_truth():
    truth = yaml.safe_load((SYNTH / 'truth.yaml').read_text())
    assert sum(map(len, truth['treatment']['weakened_boundaries'].values())) == 17 and sum(map(len, truth['tad_boundaries'].values())) == 34
    with pysam.FastaFile(str(SYNTH1 / 'synth1.fa')) as fasta:
        assert dict(zip(fasta.references, fasta.lengths)) == GEN.CHROMS
        for chrom, intervals in truth['compartments'].items():
            for interval in intervals:
                seq = fasta.fetch(chrom, interval['start'], interval['end'])
                assert abs((seq.count('G') + seq.count('C')) / len(seq) - (0.55 if interval['state'] == 'A' else 0.38)) < 0.015
    manifest = pd.read_csv(SYNTH / 'MANIFEST.tsv', sep='\t')
    # the maps and tables stay in tests/fixtures/synth; the reference files of synth1 are in the test set synth (paths relative to SYNTH)
    on_disk = {p.name for p in SYNTH.iterdir() if p.is_file()} - {'MANIFEST.tsv'}
    on_disk |= {os.path.relpath(p, SYNTH) for p in SYNTH1.iterdir() if p.is_file()}
    assert set(manifest.filename) == on_disk
    assert sum((SYNTH / name).stat().st_size for name in on_disk) <= 30_000_000
    for row in manifest.itertuples():
        data = (SYNTH / row.filename).read_bytes()
        assert len(data) == row.size_bytes and hashlib.sha256(data).hexdigest() == row.sha256
    # coolers and special weights: the two resolutions, finite weights, a KR/VC-only file, a soft-linked weight, two named weights
    for path in sorted(SYNTH.glob('*.mcool')):
        assert set(cooler.fileops.list_coolers(str(path))) == {'/resolutions/50000', '/resolutions/100000'}
        for res in GEN.RESOLUTIONS:
            clr = cooler.Cooler(f'{path}::/resolutions/{res}')
            assert clr.binsize == res and clr.info['genome-assembly'] == 'synth1' and np.isfinite(clr.bins()[:].weight).all()
    regular = cooler.Cooler(f'{SYNTH}/ctrl_rep1.mcool::/resolutions/50000')
    noweight = cooler.Cooler(str(SYNTH / 'ctrl_rep1.noweight.cool'))
    assert 'weight' not in noweight.bins()[:] and {'KR', 'VC', 'VC_SQRT'} <= set(noweight.bins()[:].columns)
    np.testing.assert_array_equal(noweight.bins()[:].KR, regular.bins()[:].weight)
    pd.testing.assert_frame_equal(noweight.pixels()[:], regular.pixels()[:])
    linked = cooler.Cooler(str(SYNTH / 'ctrl_merged.softlink.cool'))
    with h5py.File(SYNTH / 'ctrl_merged.softlink.cool') as h:
        assert isinstance(h['bins'].get('weight', getlink=True), h5py.SoftLink)
    np.testing.assert_array_equal(linked.bins()[:].weight, linked.bins()[:].weight_merged)
    assert np.isfinite(linked.matrix(balance='weight')[:]).all()
    view = pd.read_csv(SYNTH1 / 'arms.tsv', sep='\t')
    for res in GEN.RESOLUTIONS:
        multi = cooler.Cooler(f'{SYNTH}/ctrl_rep1.multiweight.mcool::/resolutions/{res}')
        original = cooler.Cooler(f'{SYNTH}/ctrl_rep1.mcool::/resolutions/{res}')
        assert multi.bins()[:].columns[4] == 'VC'
        pd.testing.assert_frame_equal(multi.pixels()[:], original.pixels()[:])
        np.testing.assert_array_equal(multi.bins()[:].weight, original.bins()[:].weight)
    # the planted truth through the real computations
    computed = {}
    with threadpool_limits(limits=1):
        for sample in GEN.SAMPLES:
            clr = cooler.Cooler(f'{SYNTH / (sample + ".mcool")}::/resolutions/100000')
            _, vec = GEN.eigs_cis(clr, view_df=view, phasing_track=GEN.gc_track(SYNTH1, clr.bins()[:]))
            fine = cooler.Cooler(f'{SYNTH / (sample + ".mcool")}::/resolutions/50000')
            computed[sample] = (vec, cooltools.insulation(fine, [500_000], threshold=0.5, nproc=1))
        multi = cooler.Cooler(f'{SYNTH}/ctrl_rep1.multiweight.mcool::/resolutions/100000')
        _, named = GEN.eigs_cis(multi, view_df=view, phasing_track=GEN.gc_track(SYNTH1, multi.bins()[:]), clr_weight_name='weight')
    np.testing.assert_array_equal(named.E1, computed['ctrl_rep1'][0].E1)                                   # a weight chosen by name gives the same vectors
    spec = GEN.truth_spec()
    for sample, (vec, ins) in computed.items():
        target = np.concatenate([GEN.states(chrom, vec.loc[vec.chrom == chrom, 'start'].to_numpy(), spec, sample.startswith('treat')) for chrom in GEN.CHROMS])
        assert np.mean(np.sign(vec.E1) == target) >= 0.9, sample
        saved = pd.read_csv(SYNTH / f'{sample}.eigs.cis.vecs.tsv', sep='\t')
        np.testing.assert_allclose(saved[['E1', 'E2', 'E3']], vec[['E1', 'E2', 'E3']], atol=1e-10)
        old = pd.read_csv(SYNTH / f'{sample}.eigen.cis.vecs.tsv', sep='\t')
        np.testing.assert_allclose(old.E1, saved.E1 * np.where(saved.chrom == 'chrB', -1, 1))
        strong = ins.loc[ins['is_boundary_500000']]
        matches = [any(abs(strong.loc[strong.chrom == chrom, 'start'] - boundary) <= 50_000) for chrom, boundaries in spec['tad_boundaries'].items() for boundary in boundaries]
        assert np.mean(matches) >= 0.8, (sample, np.mean(matches))
        saved = pd.read_csv(SYNTH / f'{sample}.insulation.w500000.bedgraph', sep='\t', skiprows=1, header=None)
        np.testing.assert_allclose(saved.iloc[:, 3], ins['log2_insulation_score_500000'], atol=1e-10, equal_nan=True)
        assert len(pd.read_csv(SYNTH / f'{sample}.boundaries.w500000.strong.bed', sep='\t', header=None)) == len(strong)
    ctrl, treat = computed['ctrl_rep1'][0], computed['treat_rep1'][0]
    flip = (ctrl.chrom == 'chrA') & (ctrl.start >= 10_000_000) & (ctrl.start < 12_000_000)
    assert (ctrl.loc[flip, 'E1'] < 0).all() and (computed['treat_rep1'][0].loc[flip, 'E1'] > 0).all() and (computed['treat_rep2'][0].loc[flip, 'E1'] > 0).all()
    mean = lambda names: sum(computed[s][1]['log2_insulation_score_500000'] for s in names) / len(names)
    delta, bins = mean(['treat_rep1', 'treat_rep2']) - mean(['ctrl_rep1', 'ctrl_rep2']), computed['ctrl_rep1'][1]
    for chrom, boundaries in spec['treatment']['weakened_boundaries'].items():
        for boundary in boundaries:
            assert delta.loc[(bins.chrom == chrom) & (bins.start == boundary)].item() > 0, (chrom, boundary)   # the planted weakening is read at each locus
