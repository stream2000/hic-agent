"""Chromosome scope at compile when the assembly table does not decide it.

A dataset whose assembly has no table in the asset library takes the numbered chromosomes every matrix has (no
KeyError); a panel whose maps spell chrA and A takes either spelling and each job gets its own inputs' names; a contig
every matrix has but the assembly table lacks (phased chrXmat) is accepted and said on the plan."""
import shutil
from types import SimpleNamespace

import cooler
import pytest

from hicagent import open_workspace
from hicagent.compiler import compile_query, parameter_default
from hicagent.composing import generate, request_of
from hicagent.executor import job_params
from hicagent.schema import sha256_file
from tests.helpers.engine import shipped_rules, toy_registry
from tests.helpers.library import copy_synth_set
from tests.core.engine.test_chromosome_spelling import _respell_assembly


def _dataset(assembly, *spellings):
    samples = {f's{i}': {'files': {'hic': {'chromsizes': sizes}}} for i, sizes in enumerate(spellings)}
    return SimpleNamespace(raw={'assembly': assembly}, defaults={}, samples=samples)


def test_an_assembly_without_a_table_defaults_to_the_numbered_chromosomes_every_matrix_has():
    library = SimpleNamespace(references={}, rules=shipped_rules())
    dataset = _dataset('Sscrofa11.1', {'1': 10, '2': 20, 'X': 30, 'AEMK02000452.1': 5},
                       {'chr1': 10, 'chr2': 20, 'chrX': 30})
    value, source = parameter_default(library, dataset, 'chroms', {'default_from': 'assembly.autosomes'}, {})
    assert (value, source) == (['1', '2'], 'data')


def _compile(ws, chroms):
    lib = ws.library()
    query = generate(lib, request_of(['reference_pc1', 'compartment_sign']))['flow']
    return compile_query(lib, ws.dataset, ws.store, query, {'chroms': chroms} if chroms is not None else {})


def _respelled_copy(tmp_path, source, name):
    """source's mcool with chrA / chrB written A / B (another sample spelled otherwise, as Juicer archives are)."""
    path = tmp_path / f'{name}.mcool'
    shutil.copy(source, path)
    for uri in cooler.fileops.list_coolers(str(path)):
        cooler.rename_chroms(cooler.Cooler(f'{path}::{uri}'), {'chrA': 'A', 'chrB': 'B'})
    return path


def test_a_panel_spelling_its_chromosomes_two_ways_takes_either_list_and_each_job_its_own(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def mixed(raw):
        for name in ('C2', 'T2'):
            file = raw['samples'][name]['files']['mcool']
            path = _respelled_copy(tmp_path, file['path'], name)
            file.update(path=str(path), sha256=sha256_file(path), size=path.stat().st_size, mtime_ns=path.stat().st_mtime_ns)
            for entry in file['resolutions'].values():
                entry['chromsizes'] = {k.removeprefix('chr'): v for k, v in entry['chromsizes'].items()}
    ws = open_workspace('toy', root=tmp_path / 'ws', registry_dir=toy_registry(tmp_path, mixed))
    for chroms in (['chrA'], ['A']):
        compiled = _compile(ws, chroms)
        assert not [e for e in compiled['errors'] if 'chromosomes absent' in e['what']], compiled['errors']
    # a job's names are its own inputs' spelling
    step = {'params': {'chroms': ['chrA'], 'region': 'chrA:0-100'}, 'spec': {'params': {'region': {'type': 'region'}}}}
    store = SimpleNamespace(get=lambda oid: {'facts': {'reference': {'value': {
        'assembly': 'synth1', 'chroms': [['A', 1000], ['B', 900]] if oid == 'bare' else [['chrA', 1000], ['chrB', 900]]}}}})
    lib = SimpleNamespace(references={}, rules=shipped_rules())
    assert job_params(lib, store, step, {'matrix': ['bare']}) == {'chroms': ['A'], 'region': 'A:0-100'}
    assert job_params(lib, store, step, {'matrix': ['prefixed']}) == step['params']
    assert job_params(lib, store, step, {'matrix': ['bare', 'prefixed']}) == step['params']   # mixed job: unchanged


def test_a_contig_every_matrix_has_but_the_assembly_lacks_is_accepted_and_said(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    synth = copy_synth_set(tmp_path / 'synth-set')
    _respell_assembly(synth, {'chrB': 'chrZ'})   # the assembly table lists chrA and chrZ; the matrices chrA and chrB
    ws = open_workspace('toy', root=tmp_path / 'workspace', asset_sets=['lab', str(synth)], registry_dir=toy_registry(tmp_path))
    compiled = _compile(ws, ['chrB'])
    assert not [e for e in compiled['errors'] if e['where'].endswith('.chroms')], compiled['errors']
    rows = compiled['how']['chroms_source']
    assert {'param': 'chroms', 'assembly': 'synth1', 'chroms': ['chrB'], 'kind': 'outside_assembly'} in rows
    # a name neither the table nor the matrices have is still refused
    assert [e for e in _compile(ws, ['chrQ'])['errors'] if e['what'] == 'chromosomes absent from assembly']


def test_a_dataset_whose_assembly_has_no_table_compiles_and_names_the_missing_tracks(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = open_workspace('toy', root=tmp_path / 'ws',
                        registry_dir=toy_registry(tmp_path, lambda raw: raw.update(assembly='untabled1')))
    # the matrices name no numbered chromosome: the default asks for chroms instead of crashing
    refused = _compile(ws, None)
    assert [e for e in refused['errors'] if e['where'] == 'params.chroms' and e['what'] == 'no autosomes to default to']
    compiled = _compile(ws, ['chrA'])
    assert not [e for e in compiled['errors'] if e['where'].endswith('.chroms')], compiled['errors']
    assert compiled['errors'] and all(e['what'] == 'assembly has no registered GC at resolution' and 'steps.' not in e['where']
                                      for e in compiled['errors']), compiled['errors']      # said at the measure, not at an internal step (item 3)
