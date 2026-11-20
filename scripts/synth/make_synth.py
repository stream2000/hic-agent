#!/usr/bin/env python3
"""Deterministic synth1 fixtures; no real data or hicagent imports required.

The cooler fixtures and truth.yaml go to --out (tests/fixtures/synth). The reference files of the assembly synth1 (synth1.fa
with .fai/.gzi, chromsizes.tsv, arms.tsv, gc.<resolution>.parquet) go to --reference-out
(tests/asset-sets/synth/references/synth1, the test-only asset set `synth`). MANIFEST.tsv lists both, paths relative to --out.
synth1.fa is BGZF compressed (with .fai/.gzi), to keep 36 Mb below 30 MB.
Coordinates are zero-based half-open. Use pysam/bioframe to read the FASTA.
HDF5 bytes may vary with creation timestamps; MANIFEST hashes actual bytes.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
from unittest.mock import patch
import scipy.sparse.linalg

import bioframe
import cooler
import cooltools
import h5py
import numpy as np
import pandas as pd
import pysam
import yaml
from threadpoolctl import threadpool_limits

CHROMS = {'chrA': 20_000_000, 'chrB': 16_000_000}
RESOLUTIONS = (50_000, 100_000)
SAMPLES = {'ctrl_rep1': 101, 'ctrl_rep2': 102, 'treat_rep1': 201, 'treat_rep2': 202}


def eigs_cis(*args, **kwargs):
    """Fixed ARPACK start vector; default SciPy starts are randomized."""
    original = scipy.sparse.linalg.eigsh
    def deterministic(matrix, *a, **kw):
        kw.setdefault('v0', np.linspace(1.0, 2.0, matrix.shape[0]))
        return original(matrix, *a, **kw)
    with patch('scipy.sparse.linalg.eigsh', deterministic):
        return cooltools.eigs_cis(*args, **kwargs)


def coarsen_bins_pandas3(old_bins, chromsizes, factor):
    """cooler 0.9.3's groupby.apply drops chrom on pandas 3; same bin algorithm."""
    chunks = []
    for chrom, group in old_bins.groupby('chrom', observed=True, sort=False):
        block = group[['chrom', 'start']].iloc[::factor].copy()
        ends = group['end'].iloc[factor-1::factor].to_numpy()
        if len(ends) < len(block):
            ends = np.r_[ends, chromsizes[chrom]]
        block['end'] = ends
        chunks.append(block)
    return pd.concat(chunks, ignore_index=True)


def truth_spec():
    compartments = {}
    for chrom, length in CHROMS.items():
        edges = list(range(0, length + 1, 2_000_000))
        if chrom == 'chrB':
            edges[3] = 5_500_000
        compartments[chrom] = [dict(start=a, end=b, state='A' if i % 2 == 0 else 'B')
                               for i, (a, b) in enumerate(zip(edges[:-1], edges[1:]))]
    return dict(assembly='synth1', coordinate_system='0-based half-open', chromsizes=CHROMS,
                fasta_encoding='BGZF; pysam.FastaFile or bioframe.load_fasta',
                compartments=compartments, tad_size=1_000_000,
                tad_boundaries={c: list(range(1_000_000, n, 1_000_000)) for c, n in CHROMS.items()},
                treatment=dict(compartment_flip=dict(chrom='chrA', start=10_000_000, end=12_000_000,
                                                     before='B', after='A'),
                               weakened_boundaries={c: ([1_000_000] if c == 'chrB' else [])
                                                    + list(range(2_000_000, n, 2_000_000))
                                                    for c, n in CHROMS.items()},
                               tad_barrier_reduction=0.5),
                model=dict(distance='800 / (1 + distance_bins)^0.8', compartment_same=2.8,
                           compartment_different=0.35, tad_within=6.0,
                           tad_cross_strong=1.0, tad_cross_weak=3.0, insulation_strength_threshold=0.5,
                           trans_mean=2.0, seeds=SAMPLES, fasta_seed=7301))


def states(chrom, starts, truth, treatment=False):
    result = np.empty(len(starts), dtype=np.int8)
    for interval in truth['compartments'][chrom]:
        result[(starts >= interval['start']) & (starts < interval['end'])] = 1 if interval['state'] == 'A' else -1
    flip = truth['treatment']['compartment_flip']
    if treatment and chrom == flip['chrom']:
        result[(starts >= flip['start']) & (starts < flip['end'])] = 1
    return result


def make_reference(out, reference, truth):
    reference.mkdir(parents=True, exist_ok=True)
    pd.Series(CHROMS).to_csv(reference / 'chromsizes.tsv', sep='\t', header=False)
    pd.DataFrame([('chrA', 0, 8_000_000, 'chrA_p'), ('chrA', 8_000_000, 20_000_000, 'chrA_q'),
                  ('chrB', 0, 16_000_000, 'chrB')], columns=['chrom', 'start', 'end', 'name']).to_csv(
                      reference / 'arms.tsv', sep='\t', index=False)
    (out / 'truth.yaml').write_text(yaml.safe_dump(truth, sort_keys=False))
    rng = np.random.default_rng(7301)
    alphabet = np.frombuffer(b'ACGT', dtype='S1')
    with pysam.BGZFile(str(reference / 'synth1.fa'), 'wb') as fasta:
        for chrom in CHROMS:
            fasta.write(f'>{chrom}\n'.encode())
            for interval in truth['compartments'][chrom]:
                # Noise is per 50 kb bin, not a single constant across each compartment.
                for _ in range(interval['start'], interval['end'], 50_000):
                    gc = np.clip((0.55 if interval['state'] == 'A' else 0.38) + rng.normal(0, 0.015), 0.3, 0.65)
                    seq = alphabet[rng.choice(4, 50_000, p=[(1-gc)/2, gc/2, gc/2, (1-gc)/2])].tobytes()
                    fasta.write(b'\n'.join(seq[i:i+100] for i in range(0, len(seq), 100)) + b'\n')
    pysam.faidx(str(reference / 'synth1.fa'))


def gc_track(reference, bins):
    with pysam.FastaFile(str(reference / 'synth1.fa')) as fasta:
        values = []
        for row in bins.itertuples():
            seq = fasta.fetch(row.chrom, row.start, row.end)
            values.append((seq.count('G') + seq.count('C')) / len(seq))
    return bins[['chrom', 'start', 'end']].assign(GC=values)


def write_engine_gc(reference):
    """GC parquets registered for synth1 in tests/asset-sets/synth/references/assemblies/synth1.yaml (engine GC; same convention
    as the hg38 tracks: bioframe.frac_gc(mapped_only=True)). Added by the lead, 2026-11-11."""
    fasta = bioframe.load_fasta(str(reference / 'synth1.fa'))
    for res in RESOLUTIONS:
        bins = bioframe.binnify(pd.Series(CHROMS), res)
        gc = bioframe.frac_gc(bins, fasta, mapped_only=True)
        gc[['chrom', 'start', 'end', 'GC']].to_parquet(reference / f'gc.{res}.parquet', index=False)


def pixels_for(bins, seed, truth, treatment):
    rng = np.random.default_rng(seed)
    i, j = np.triu_indices(len(bins))
    chrom = bins.chrom.to_numpy().astype(str)
    pos = bins.start.to_numpy()
    labels = np.concatenate([states(c, bins.loc[bins.chrom == c, 'start'].to_numpy(), truth, treatment) for c in CHROMS])
    same_chrom = chrom[i] == chrom[j]
    distance = (pos[j] - pos[i]) / 50_000
    means = np.full(len(i), 2.0)
    ci, cj = i[same_chrom], j[same_chrom]
    tad_i, tad_j = pos[ci] // 1_000_000, pos[cj] // 1_000_000
    tad = np.where(tad_i == tad_j, 6.0, 1.0)
    if treatment:
        # Across 17 of 34 boundaries, halve barrier contrast: 6/1 -> 6/3.
        weak = np.zeros(len(ci), dtype=bool)
        for c, boundaries in truth['treatment']['weakened_boundaries'].items():
            weak |= ((chrom[ci] == c) & (tad_j == tad_i + 1)
                     & np.isin(tad_j * 1_000_000, boundaries))
        tad[weak] = 3.0
    means[same_chrom] = (800 / (1 + distance[same_chrom]) ** 0.8
                        * np.where(labels[ci] == labels[cj], 2.8, 0.35) * tad)
    counts = rng.poisson(means)
    keep = counts > 0
    return pd.DataFrame(dict(bin1_id=i[keep], bin2_id=j[keep], count=counts[keep]))


def balance(uri):
    _, stats = cooler.balance_cooler(cooler.Cooler(uri), store=True, mad_max=0, cis_only=True,
                                    min_nnz=0, tol=1e-4, max_iters=1000)
    if not np.all(stats['converged']):
        raise RuntimeError(f'Balance failed: {uri}')


def write_tables(out, reference, sample, truth):
    view = pd.read_csv(reference / 'arms.tsv', sep='\t')
    clr = cooler.Cooler(f'{out / (sample + ".mcool")}::/resolutions/100000')
    gc = gc_track(reference, clr.bins()[:])
    _, vecs = eigs_cis(clr, view_df=view, phasing_track=gc, n_eigs=3)
    vecs[['chrom', 'start', 'end', 'weight', 'E1', 'E2', 'E3']].to_csv(
        out / f'{sample}.eigs.cis.vecs.tsv', sep='\t', index=False, float_format='%.12g')
    old = vecs[['chrom', 'start', 'end', 'E1', 'E2', 'E3']].copy()
    old.loc[old.chrom == 'chrB', 'E1'] *= -1
    old.to_csv(out / f'{sample}.eigen.cis.vecs.tsv', sep='\t', index=False, float_format='%.12g')
    clr50 = cooler.Cooler(f'{out / (sample + ".mcool")}::/resolutions/50000')
    ins = cooltools.insulation(clr50, [500_000], threshold=0.5, verbose=False, nproc=1)
    score = 'log2_insulation_score_500000'
    with (out / f'{sample}.insulation.w500000.bedgraph').open('w') as handle:
        handle.write(f'track type=bedGraph name="{sample} insulation 500kb"\n')
        ins[['chrom', 'start', 'end', score]].to_csv(handle, sep='\t', index=False, header=False,
                                                    na_rep='nan', float_format='%.12g')
    strong = ins[ins['is_boundary_500000']].copy()
    strong['strong'] = 'strong'
    strong[['chrom', 'start', 'end', 'strong', 'boundary_strength_500000']].to_csv(
        out / f'{sample}.boundaries.w500000.strong.bed', sep='\t', index=False, header=False,
        float_format='%.12g')
    rng = np.random.default_rng(SAMPLES[sample] + 1000)
    blocks = []
    for chrom, length in CHROMS.items():
        edges = [0] + truth['tad_boundaries'][chrom] + [length]
        shifted = [0] + [x + int(rng.integers(-1, 2)) * 50_000 for x in edges[1:-1]] + [length]
        blocks.extend((chrom, a, b, f'TAD{k+1}') for k, (a, b) in enumerate(zip(shifted[:-1], shifted[1:])))
    pd.DataFrame(blocks).to_csv(out / f'{sample}.arrowhead_blocks.bed', sep='\t', header=False, index=False)
    return vecs, ins


def make_special(out):
    src = out / 'ctrl_rep1.mcool'
    target = out / 'ctrl_rep1.multiweight.mcool'
    shutil.copyfile(src, target)
    with h5py.File(target, 'r+') as h:
        for res in RESOLUTIONS:
            bins = h[f'resolutions/{res}/bins']
            n = len(bins['start'])
            # Cooler sorts dataset names alphabetically; its resulting order is
            # chrom,start,end,KR,VC,VC_SQRT,weight. VC remains the fifth column.
            for name, values in [('KR', np.linspace(1, 2, n)), ('VC', np.linspace(2, 3, n)),
                                 ('VC_SQRT', np.linspace(3, 4, n))]:
                bins.create_dataset(name, data=values)
    clr = cooler.Cooler(f'{src}::/resolutions/50000')
    for name in ['ctrl_rep1.noweight.cool', 'ctrl_merged.softlink.cool']:
        # Identical pixels inherit the already converged reference balance.
        with h5py.File(src, 'r') as source, h5py.File(out / name, 'w') as target_file:
            group = source['resolutions/50000']
            target_file.attrs.update(group.attrs)
            for key in group:
                source.copy(group[key], target_file, name=key)
    with h5py.File(out / 'ctrl_rep1.noweight.cool', 'r+') as h:
        bins = h['bins']
        weights = bins['weight'][:]
        del bins['weight']
        for name, values in [('KR', weights), ('VC', np.full(len(weights), 2.0)),
                             ('VC_SQRT', np.full(len(weights), np.sqrt(2)))]:
            bins.create_dataset(name, data=values)
        bins['KR'].attrs['divisive_weights'] = False
    with h5py.File(out / 'ctrl_merged.softlink.cool', 'r+') as h:
        h.move('bins/weight', 'bins/weight_merged')
        h['bins/weight'] = h5py.SoftLink('/bins/weight_merged')
    assert np.isfinite(cooler.Cooler(str(out / 'ctrl_merged.softlink.cool')).bins()[:].weight).all()


def generate(out, reference):
    out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    truth = truth_spec()
    make_reference(out, reference, truth)
    bins = bioframe.binnify(pd.Series(CHROMS), 50_000)
    metrics = {}
    for sample, seed in SAMPLES.items():
        base = out / f'.{sample}.base.cool'
        cooler.create_cooler(str(base), bins, pixels_for(bins, seed, truth, sample.startswith('treat')),
                             ordered=True, assembly='synth1')
        (out / f'{sample}.mcool').unlink(missing_ok=True)
        with patch('cooler.reduce.CoolerCoarsener.coarsen_bins', staticmethod(coarsen_bins_pandas3)):
            cooler.zoomify_cooler(str(base), str(out / f'{sample}.mcool'), RESOLUTIONS,
                                  chunksize=1_000_000, nproc=1, assembly='synth1')
        base.unlink()
        for res in RESOLUTIONS:
            balance(f'{out / (sample + ".mcool")}::/resolutions/{res}')
        vecs, ins = write_tables(out, reference, sample, truth)
        labels = np.concatenate([states(c, vecs.loc[vecs.chrom == c, 'start'].to_numpy(), truth,
                                        sample.startswith('treat')) for c in CHROMS])
        agreement = float(np.mean(np.sign(vecs.E1) == labels))
        strong = ins[ins['is_boundary_500000']]
        hits = [any(abs(strong.loc[strong.chrom == c, 'start'] - b) <= 50_000)
                for c, boundaries in truth['tad_boundaries'].items() for b in boundaries]
        metrics[sample] = dict(e1_truth_agreement=agreement, boundary_recall=float(np.mean(hits)),
                               detected_boundaries=len(strong))
        print(sample, metrics[sample], flush=True)
    make_special(out)
    write_engine_gc(reference)
    (out / 'METRICS.json').write_text(json.dumps(metrics, indent=2) + '\n')
    files = sorted([p for p in out.iterdir() if p.is_file() and p.name != 'MANIFEST.tsv'] +
                   [p for p in reference.iterdir() if p.is_file()], key=lambda p: os.path.relpath(p, out))
    with (out / 'MANIFEST.tsv').open('w') as handle:
        handle.write('filename\tsha256\tsize_bytes\n')
        for path in files:
            handle.write(f'{os.path.relpath(path, out)}\t{hashlib.sha256(path.read_bytes()).hexdigest()}\t{path.stat().st_size}\n')
    total = sum(p.stat().st_size for p in files)
    if total > 30_000_000:
        raise RuntimeError(f'Fixtures exceed 30 MB: {total}')
    print(f'Generated {len(files)+1} files, {total} bytes, {time.monotonic()-started:.2f}s', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=Path('tests/fixtures/synth'))
    parser.add_argument('--reference-out', type=Path, default=Path('tests/asset-sets/synth/references/synth1'))
    with threadpool_limits(limits=1):
        args = parser.parse_args()
        generate(args.out, args.reference_out)
