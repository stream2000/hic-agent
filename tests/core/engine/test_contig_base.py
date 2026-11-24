"""A dataset's haplotype contigs read their base chromosome's assembly tracks when it declares them (contig_base).

Allele-resolved maps name their homologs as contigs (phased chrXmat / chrXpat) that the assembly table lacks; every
step reading an assembly track (GC, arms, sizes) found nothing for them. A registry entry contig_base: {contig: base}
makes the contig read the base's rows on the same coordinates, after the compile checked the two lengths agree; with
another length the compile refuses and names both. Here the toy assembly lists chrA and chrZ, the matrices chrA and
chrB (chrB stands for a phased contig of chrZ)."""
from types import SimpleNamespace

import pytest

from hicagent import open_workspace
from hicagent.compiler import compile_query
from hicagent.composing import generate, request_of
from hicagent.dataset import RegistryError
from tests.helpers.engine import toy_registry
from tests.helpers.library import copy_synth_set
from tests.core.engine.test_chromosome_spelling import _respell_assembly, asset_module


def _workspace(tmp_path, monkeypatch, contig_base, lengths=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(tmp_path)
    synth = copy_synth_set(tmp_path / 'synth-set')
    _respell_assembly(synth, {'chrB': 'chrZ'}, lengths)
    registry = toy_registry(tmp_path, lambda raw: raw.update(contig_base=contig_base) if contig_base else None)
    return open_workspace('toy', root=tmp_path / 'workspace', asset_sets=['lab', str(synth)], registry_dir=registry)


def _compile(ws, chroms):
    lib = ws.library()
    query = generate(lib, request_of(['reference_pc1', 'compartment_sign']))['flow']
    return compile_query(lib, ws.dataset, ws.store, query, {'chroms': chroms})


def _matrix(ws, bin_size):
    """The C1 matrix as an operator sees it (fact values)."""
    oid = ws.dataset.matrix('C1', bin_size, ws.store)
    facts = {k: v['value'] for k, v in ws.store.get(oid)['facts'].items()}
    return SimpleNamespace(facts=facts, type='matrix', object_id=oid)


def test_a_declared_contig_of_the_same_length_reads_its_base_chromosomes_tracks(tmp_path, monkeypatch):
    ws = _workspace(tmp_path, monkeypatch, {'chrB': 'chrZ'})
    compiled = _compile(ws, ['chrB'])
    assert not compiled['errors'], compiled['errors']
    rows = compiled['how']['chroms_source']
    assert {'kind': 'contig_base', 'assembly': 'synth1', 'bases': {'chrZ': ['chrB']}} in rows
    assert not [r for r in rows if r['kind'] == 'outside_assembly']

    common = asset_module('_common')
    ctx = SimpleNamespace(references=ws.library().references)
    obj = _matrix(ws, 50000)
    assert obj.facts['reference']['contig_base'] == {'chrB': 'chrZ'}
    gc = common.gc_track(ctx, obj)
    base = gc.loc[gc.chrom.eq('chrZ')].drop(columns='chrom').reset_index(drop=True)
    contig = gc.loc[gc.chrom.eq('chrB')].drop(columns='chrom').reset_index(drop=True)
    assert len(contig) and contig.equals(base)          # same coordinates, same values
    sizes = common.chromsizes(ctx, obj)
    assert sizes['chrB'] == sizes['chrZ'] == 16_000_000

    # without the key nothing changes: chrB is outside the table, its GC is absent and the plan says how to declare it
    plain = _workspace(tmp_path / 'plain', monkeypatch, None)
    rows = _compile(plain, ['chrB'])['how']['chroms_source']
    assert [r for r in rows if r['kind'] == 'outside_assembly' and r['chroms'] == ['chrB']]
    obj = _matrix(plain, 50000)
    assert 'contig_base' not in obj.facts['reference']
    assert 'chrB' not in set(common.gc_track(SimpleNamespace(references=plain.library().references), obj).chrom)


def test_a_declared_contig_whose_length_differs_from_its_base_is_refused_at_compile(tmp_path, monkeypatch):
    ws = _workspace(tmp_path, monkeypatch, {'chrB': 'chrZ'}, lengths={'chrZ': 15_000_000})
    errors = [e for e in _compile(ws, ['chrB'])['errors'] if e['where'] == 'dataset.contig_base']
    assert errors and '16,000,000' in errors[0]['detail'] and '15,000,000' in errors[0]['detail']
    # a contig no matrix has is a registry error
    with pytest.raises(RegistryError, match='chrQ'):
        _workspace(tmp_path / 'absent', monkeypatch, {'chrQ': 'chrZ'}).dataset
