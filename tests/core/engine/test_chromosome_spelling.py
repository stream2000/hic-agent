"""C-COMP-6: the same value written differently is one value.

chr9/9 and chrM/MT spellings (when the lengths agree) compile and reuse as one chromosome, a spelling the rule does not
know is refused instead of computed as empty, and a where/filter number matches however it is written. The rule lives
in the engine's copy and the asset set's copy (an asset set imports only hicagent.asset_api); both give the same answers."""
import shutil
from importlib import import_module
from pathlib import Path

import pandas as pd
import pytest
import yaml

from hicagent import chromnames, open_workspace
from hicagent.api import has_rows, same_cell, table_text
from hicagent.compiler import compile_query
from hicagent.composing import generate, request_of
from hicagent.importing import respell, rows_off_matrices
from hicagent.library import load
from hicagent.schema import sha256_file
from tests.helpers.engine import toy_registry
from tests.helpers.library import SET, copy_synth_set


ROOT = Path(__file__).resolve().parents[3]
SYNTH = ROOT / 'tests/asset-sets/synth/references/synth1'   # the synthetic assembly synth1 (the test set)
_LIBRARY = []


def asset_copy():
    """The asset set's own copy of the rule (operators/_chromnames.py), loaded as the engine loads the set."""
    if not _LIBRARY:
        _LIBRARY.append(load(SET))
    return import_module(_LIBRARY[0].package + '.operators._chromnames')


def asset_module(name):
    if not _LIBRARY:
        _LIBRARY.append(load(SET))
    return import_module(_LIBRARY[0].package + '.operators.' + name)


def rules_copy():
    """The rule file's own copy (rules/genomics.py): the module its rules were loaded from."""
    import sys
    if not _LIBRARY:
        _LIBRARY.append(load(SET))
    return sys.modules[_LIBRARY[0].rules['assembly.autosomes']['fn'].__module__]


def copies():
    return [('engine', chromnames), ('assets', asset_copy()), ('rules', rules_copy())]


KEYS = {'chr9': '9', '9': '9', 'chrX': 'X', 'X': 'X', 'chrY': 'Y', 'Chr22': '22', 'chrM': 'M', 'M': 'M', 'MT': 'M',
        'chrMT': 'M', 'chr2L': '2L', '2L': '2L', 'chrI': 'I',
        # unplaced and alternative contigs keep their own name
        'chrUn_gl000220': 'chrUn_gl000220', 'GL000220.1': 'GL000220.1', 'chr6_ssto_hap7': 'chr6_ssto_hap7',
        'NC_000009.11': 'NC_000009.11', 'KI270728.1': 'KI270728.1'}
HG19_UCSC = {'chr1': 249250621, 'chr9': 141213431, 'chrX': 155270560, 'chrM': 16571, 'chrUn_gl000220': 161802}
B37 = {'1': 249250621, '9': 141213431, 'X': 155270560, 'MT': 16569, 'GL000220.1': 161802}
HG38_UCSC = {'chr1': 248956422, 'chrX': 156040895, 'chrM': 16569}
GRCH38 = {'1': 248956422, 'X': 156040895, 'MT': 16569}
RENAMES = [
    # (names, target, lengths of names, expected rename)
    (list(HG19_UCSC), B37, HG19_UCSC, {'chr1': '1', 'chr9': '9', 'chrX': 'X'}),   # hg19 chrM is not MT
    (list(B37), HG19_UCSC, B37, {'1': 'chr1', '9': 'chr9', 'X': 'chrX'}),
    (list(HG38_UCSC), GRCH38, HG38_UCSC, {'chr1': '1', 'chrX': 'X', 'chrM': 'MT'}),  # GRCh38: both rCRS
    (list(GRCH38), HG38_UCSC, GRCH38, {'1': 'chr1', 'X': 'chrX', 'MT': 'chrM'}),
    (['chrM'], ['MT'], None, {}),               # M / MT only with both lengths known
    (['chr9'], ['9'], None, {'chr9': '9'}),      # a request's names carry no lengths
    (['chr9'], {'9': 100}, {'chr9': 101}, {}),   # lengths disagree
    (['9'], ['chr9', 'CHR9'], None, {}),         # two candidates: no guess
    (['chr9', '9'], ['9'], None, {'chr9': '9'}),  # already spelled alike: nothing to rename
    (['chrUn_gl000220', 'GL000220.1'], ['Un_gl000220', 'chrGL000220.1'], None, {}),
]
SHARED = [
    # (names, other, twins, raises)
    (['chr9'], ['9'], True, True),
    (['chr9'], ['chr9', '9'], True, False),
    (['chrM', 'chr1'], ['chr1', 'MT'], True, True),     # the hg19 trap: chrM would find no length
    (['chr1', 'chrM'], ['chr1', 'MT'], False, False),
    (['chr9'], [], True, False),
    (['GL000220.1'], ['chrUn_gl000220'], False, True),
]


def test_every_copy_gives_one_key_to_the_spellings_of_one_chromosome():
    for name, expected in KEYS.items():
        assert {label: module.key(name) for label, module in copies()} == {label: expected for label, _ in copies()}, name


def test_every_copy_renames_alike():
    for names, target, lengths, expected in RENAMES:
        for label, module in copies():
            assert module.rename(names, target, lengths) == expected, (label, names)
            assert module.spell(names, target, lengths) == [expected.get(n, n) for n in names], (label, names)


def test_the_asset_copy_refuses_a_spelling_it_does_not_know_and_names_both():
    module = asset_copy()
    for names, other, twins, raises in SHARED:
        if raises:
            with pytest.raises(ValueError) as error:
                module.require_shared(names, other, 'the matrix', 'the table', twins=twins)
            assert repr(names[0]) in str(error.value) or repr(names[1]) in str(error.value)
        else:
            module.require_shared(names, other, 'the matrix', 'the table', twins=twins)


def test_a_set_with_no_row_on_the_analysed_chromosomes_is_refused_not_computed_as_empty():
    common = asset_module('_common')
    bed = pd.DataFrame({'chrom': ['NC_000009.11', 'NC_000022.10'], 'start': [0, 5], 'end': [1, 6]})
    with pytest.raises(ValueError, match="none on the analysed chromosomes 'chr9'"):
        common.on_analysed(bed, ['chr9'], 'the peaks')
    # some rows on them: those rows (a set covering more chromosomes is fine); no chroms: every row; an empty set stays empty
    partial = bed.assign(chrom=['chr9', 'chrX'])
    assert common.on_analysed(partial, ['chr9'], 'the peaks').chrom.tolist() == ['chr9']
    assert len(common.on_analysed(bed, [], 'the peaks')) == 2
    assert common.on_analysed(bed.iloc[:0], ['chr9'], 'the peaks').empty


def test_an_import_writes_the_matrices_spelling_keeps_the_original_and_names_rows_off_the_matrices():
    spelling = {'9': 141213431, '22': 51304566, 'MT': 16569}
    bed = pd.DataFrame({'chrom': ['chr9', 'chr22', 'chrM', 'chrUn_gl000220'], 'start': [0, 1, 2, 3], 'end': [5, 6, 7, 8]})
    renamed, mapping = respell(bed, spelling)
    assert mapping == {'chr22': '22', 'chr9': '9'}       # chrM has no length to check against MT: kept
    assert renamed.chrom.tolist() == ['9', '22', 'chrM', 'chrUn_gl000220']
    assert renamed.source_chrom.tolist() == bed.chrom.tolist()
    same, none = respell(bed.assign(chrom=['9', '22', 'MT', 'GL000220.1']), spelling)
    assert none == {} and 'source_chrom' not in same
    assert rows_off_matrices(renamed, spelling) == {'chrM': {'rows': 1, 'matrices_spell_it': ['MT']},
                                                    'chrUn_gl000220': {'rows': 1, 'matrices_spell_it': []}}


# ---- the assembly tables spell the chromosomes otherwise than the matrices ---------------------------------------

def _record(path):
    return {'path': f'synth1/{path.name}', 'size': path.stat().st_size, 'sha256': sha256_file(path)}


def _respell_assembly(assets, rename, lengths=None):
    """synth1's chromosome sizes, arms and GC tables rewritten in the copied test set `assets`, with rename ({'chrA': 'A'}), lengths overriding some."""
    tables = assets / 'references/synth1'
    sizes = pd.read_csv(SYNTH / 'chromsizes.tsv', sep='\t', header=None, names=['chrom', 'length'])
    sizes['chrom'] = sizes.chrom.map(lambda c: rename.get(c, c))
    sizes['length'] = [int((lengths or {}).get(c, n)) for c, n in zip(sizes.chrom, sizes.length)]
    sizes.to_csv(tables / 'chromsizes.tsv', sep='\t', header=False, index=False)
    arms = pd.read_csv(SYNTH / 'arms.tsv', sep='\t')
    arms['chrom'] = arms.chrom.map(lambda c: rename.get(c, c))
    arms.to_csv(tables / 'arms.tsv', sep='\t', index=False)
    path = assets / 'references/assemblies/synth1.yaml'
    record = yaml.safe_load(path.read_text())
    record['chromsizes'] = dict(_record(tables / 'chromsizes.tsv'), chromsizes=dict(zip(sizes.chrom, map(int, sizes.length))))
    record['arms'] = _record(tables / 'arms.tsv')
    record['fasta']['path'] = 'synth1/synth1.fa'
    for size, entry in record.get('gc', {}).items():
        gc = pd.read_parquet(SYNTH / Path(entry['path']).name)
        gc['chrom'] = gc.chrom.astype(str).map(lambda c: rename.get(c, c))
        gc.to_parquet(tables / f'gc.{size}.parquet', index=False)
        record['gc'][size] = dict(entry, **_record(tables / f'gc.{size}.parquet'))
    path.write_text(yaml.safe_dump(record))


def respelled_workspace(tmp_path, monkeypatch, rename, lengths=None):
    monkeypatch.chdir(tmp_path)
    synth = copy_synth_set(tmp_path / 'synth-set')
    _respell_assembly(synth, rename, lengths)
    return open_workspace('toy', root=tmp_path / 'workspace', asset_sets=['lab', str(synth)], registry_dir=toy_registry(tmp_path))


def steps_for(ws, chroms):
    lib = ws.library()
    query = generate(lib, request_of(['reference_pc1', 'compartment_sign']))['flow']
    compiled = compile_query(lib, ws.dataset, ws.store, query, {'chroms': chroms})
    assert not compiled['errors'], compiled['errors']
    return [(s['id'], s.get('params')) for s in compiled['steps']]


def test_matrices_spelled_chr_with_an_unprefixed_assembly_compile_like_matching_names(tmp_path, monkeypatch):
    ws = respelled_workspace(tmp_path, monkeypatch, {'chrA': 'A', 'chrB': 'B'})
    by_matrix, by_assembly = steps_for(ws, ['chrA']), steps_for(ws, ['A'])
    # either spelling is one request: every step gets the matrices' spelling and so one reuse key
    assert by_matrix == by_assembly
    assert ['chrA'] in [params['chroms'] for _, params in by_assembly if params and params.get('chroms')]
    assert not any(params['chroms'] == ['A'] for _, params in by_assembly if params and params.get('chroms'))


def test_a_chromosome_whose_lengths_disagree_is_refused_at_compile(tmp_path, monkeypatch):
    # As hg19 chrM (16571 bp) is not MT (16569 bp): same name without the prefix, different sequence.
    ws = respelled_workspace(tmp_path, monkeypatch, {'chrA': 'A', 'chrB': 'B'}, lengths={'B': 15_000_000})
    refused = ws.run('treatment-factor-comparison', params={'chroms': ['chrB']}, plan_only=True)
    assert refused['status'] == 'needs_input'
    error = next(e for e in refused['errors'] if e['what'] == 'chromosomes absent from assembly')
    assert error['got'] == ['chrB'] and error['matrix_chroms'] == ['chrA', 'chrB']
    assert not [e for e in ws.run('treatment-factor-comparison', params={'chroms': ['A']}, plan_only=True)['errors']
                if e['what'] == 'chromosomes absent from assembly']


def test_a_where_number_matches_however_it_is_written(tmp_path):
    assert same_cell('200000.0', 200000) and same_cell(200000.0, '200000') and same_cell('2e5', [1, 200000])
    assert not same_cell('200000.5', 200000) and not same_cell('chr1', 1) and not same_cell('', 0)
    assert same_cell('True', True) and not same_cell('1', True)
    path = tmp_path / 'contrast.tsv'
    pd.DataFrame({'analysis': ['new_boundaries', 'new_boundaries', 'lost'], 'window_bp': [200000.0, 400000.0, 200000.0],
                  'clear': [True, False, True], 'value': [1.5, 2.5, 3.5]}).to_csv(path, sep='\t', index=False)
    text = table_text(path, ['value'], {'analysis': 'new_boundaries', 'window_bp': 200000})
    assert text.splitlines()[-1] == '1.5'
    assert has_rows(path, {'window_bp': 400000}) and not has_rows(path, {'window_bp': 300000})
