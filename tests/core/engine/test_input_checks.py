"""C-CHECK-2: input checks before computing. An imported set on another assembly stops the run, while one on the matrices'
assembly is not lifted; rows past chromosome ends are counted and said; chromosomes left out by `chroms` are said.
Synthetic assemblies; one-sample dataset: hg38, chr1 of 100 kb."""
import shutil

import numpy as np
import pandas as pd
import yaml

from hicagent import assembly_check, chrom_scope
from hicagent.assembly_check import fit
from hicagent.mcp_server import assembly_lines
from tests.helpers.engine import external_set_workspace
from tests.helpers.external_sets import SHIFT, SPACING, at, candidates, declaration, registry, run_file


def test_the_coordinates_alone_place_a_set_on_an_assembly_when_they_follow_its_tss_and_fit_its_chromosome_ends(tmp_path):
    cands = candidates(tmp_path)
    peaks = at(range(1000, 99_000, SPACING))                       # on hg38's TSSs, SHIFT bp off hg19's
    on_matrices = fit(peaks, cands, 'hg38', window=300)
    assert on_matrices['versus']['hg19']['near_only_matrices'] == len(peaks)
    assert on_matrices['likely'] == 'hg38' and on_matrices['candidates']['hg38']['tss_reading'] == 'above_chance'
    assert fit(peaks, cands, 'hg19', window=300)['likely'] == 'hg38'          # from either side
    random = at(sorted(np.random.default_rng(0).integers(500, 99_500, 40)))   # not enriched at TSSs: concludes nothing
    assert fit(random, cands, 'hg19', window=300)['likely'] is None
    left, right = at(range(1000, 50_000, SPACING)), at(range(51_000, 99_000, SPACING))
    loops = pd.DataFrame({'chrom1': 'chr1', 'start1': left.start, 'end1': left.end, 'chrom2': 'chr1',
                          'start2': right.start.to_numpy(), 'end2': right.end.to_numpy()})
    evidence = fit(loops, cands, 'hg19', window=300)                          # a BEDPE is checked at both anchors
    assert evidence['candidates']['hg19']['rows'] == 2 * len(loops) and evidence['likely'] == 'hg38'
    longer = candidates(tmp_path / 'longer' if (tmp_path / 'longer').mkdir() is None else tmp_path, length_a=100_000, length_b=120_000)
    rows = at(sorted(np.random.default_rng(1).integers(500, 115_000, 60)))     # rows past one candidate's end rule it out
    evidence = fit(rows, longer, 'hg38', window=300)
    a, b = evidence['candidates']['hg38'], evidence['candidates']['hg19']
    assert not a['fits_lengths'] and a['start_past_end'] > 0 and b['fits_lengths'] and evidence['likely'] == 'hg19'


def workspace(tmp_path, monkeypatch, hg19_length=100_000, until=97_000):
    """The one-sample dataset with synthetic hg38 / hg19 candidates; a peak file on hg19's TSSs up to `until`, registered
    with no assembly."""
    monkeypatch.chdir(tmp_path)
    ws = external_set_workspace(tmp_path, type_='peak_set')
    candidates(ws.assets_dir / 'sets/core/references', length_b=hg19_length)
    monkeypatch.setattr(assembly_check, 'TSS_WINDOW', 300)
    ws.register_assets()
    source = tmp_path / 'peaks.bed'
    at(range(1000 + SHIFT, until, SPACING)).to_csv(source, sep='\t', header=False, index=False)
    record = declaration(source, 'peak_set', 'peak_bed')
    record['declare'].pop('assembly')
    return ws, source, record


def test_a_set_on_another_assembly_is_refused_once_before_computing_with_the_fix(tmp_path, monkeypatch):
    ws, source, record = workspace(tmp_path, monkeypatch)
    original = source.read_text()
    stopped = run_file(ws, tmp_path, source, record)
    assert stopped['status'] == 'needs_input' and not stopped.get('steps')            # before anything is computed
    [check] = [c for c in stopped['checks'] if c['check'] == 'assembly']
    assert check['result'] == 'mismatch' and not check.get('accepted') and check['sets'][0]['likely'] == 'hg19'
    message = '\n'.join(assembly_lines(check))
    assert 'supplied' in message and 'fit hg19' in message and "matrices' hg38" in message           # the set, its assembly, the matrices'
    assert 'UCSC liftOver or CrossMap to hg38 and declare it again' in message                         # the fix
    assert 'lifted' not in check and not list(tmp_path.rglob('lifted')) and source.read_text() == original
    assert run_file(ws, tmp_path, source, record)['status'] == 'needs_input'          # the same refusal again, nothing written


def test_accepting_the_assembly_runs_on_the_coordinates_as_given_and_a_set_the_check_cannot_place_is_not_stopped(tmp_path, monkeypatch):
    ws, source, record = workspace(tmp_path, monkeypatch)
    result = run_file(ws, tmp_path, source, record, accept=['assembly'])
    assert result['status'] == 'completed', result.get('errors')
    assert [c.get('accepted') for c in result['checks'] if c['check'] == 'assembly'] == [True]
    assert ws.store.get(result['external_sets'][0]['object_id'])['facts']['assembly_fit']['value']['likely'] == 'hg19'
    random = at(sorted(np.random.default_rng(0).integers(500, 99_500, 40)))          # random positions: the check places nothing
    random.to_csv(source, sep='\t', header=False, index=False)
    result = run_file(ws, tmp_path, source, record)
    assert result['status'] == 'completed' and not [c for c in result['checks'] if c['check'] == 'assembly']


def test_rows_past_the_matrices_ends_on_an_assembly_they_fit_reach_the_stop_and_accepting_does_not_take_them(tmp_path, monkeypatch):
    # chromosome lengths differ between assemblies: rows past the matrices' chr1 end are not refused at import when the
    # coordinates fit the other assembly; the run stops at the assembly check
    ws, source, record = workspace(tmp_path, monkeypatch, hg19_length=120_000, until=117_000)
    stopped = run_file(ws, tmp_path, source, record)
    assert stopped['status'] == 'needs_input' and not stopped.get('errors'), stopped.get('errors')
    [check] = [c for c in stopped['checks'] if c['check'] == 'assembly']
    assert check['past_end'] == ['supplied'] and 'start past a chromosome end' in check['line']
    refused = run_file(ws, tmp_path, source, record, accept=['assembly'])            # accepting does not take rows no position holds
    assert refused['status'] == 'needs_input' and [c.get('accepted') for c in refused['checks'] if c['check'] == 'assembly'] == [None]


def test_rows_starting_past_a_chromosome_end_stop_the_import_also_when_they_fit_no_candidate(tmp_path, monkeypatch):
    ws, source, record = workspace(tmp_path, monkeypatch)
    at([1000, 150_000]).to_csv(source, sep='\t', header=False, index=False)
    result = run_file(ws, tmp_path, source, record)
    assert result['status'] == 'needs_input' and result['errors'] and not result.get('steps')
    plain = tmp_path / 'plain'
    plain.mkdir()
    monkeypatch.chdir(plain)
    ws = external_set_workspace(plain, type_='peak_set')
    shutil.rmtree(ws.assets_dir / 'sets/core/references/assembly_check')
    peaks = plain / 'peaks.bed'
    peaks.write_text('chr1\t10\t20\nchr1\t100500\t100700\nchr1\t120000\t120200\n')   # chr1 is 100,000 bp
    result = run_file(ws, plain, peaks, declaration(peaks, 'peak_set', 'peak_bed'))
    assert result['status'] != 'completed' and result['errors'] and not (ws.store.root / 'external_sets.json').exists()


def test_rows_only_ending_past_the_end_are_imported_and_said_and_rows_on_chromosomes_the_matrices_lack_are_counted(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = external_set_workspace(tmp_path, type_='peak_set')
    source = tmp_path / 'peaks.bed'
    source.write_text('chr1\t10\t20\nchr1\t99900\t100300\n')
    result = run_file(ws, tmp_path, source, declaration(source, 'peak_set', 'peak_bed'))
    assert result['status'] == 'completed', result.get('errors')
    assert ws.store.get(result['external_sets'][0]['object_id'])['facts']['rows_past_chrom_end']['value'] == {
        'chr1': {'rows': 1, 'length': 100000, 'max_end': 100300}}
    assert [n['set'] for n in result['how']['coordinates']] == ['supplied']
    source.write_text('1\t10\t20\nchr1\t30\t40\nchrY\t10\t20\nchrY\t30\t40\n')     # 1 is chr1 (alias rule)
    result = run_file(ws, tmp_path, source, declaration(source, 'peak_set', 'peak_bed'))
    assert result['status'] == 'completed', result.get('errors')
    assert result['how']['rows_off_matrices'] == [{'input': 'source', 'set': 'supplied', 'chrom': 'chrY', 'rows': 2, 'matrices_spell_it': []}]


def registered(tmp_path, declare):
    """The one-sample dataset with one registered peak set declaring `declare` (the assembly left out or other)."""
    from hicagent.schema import sha256_file
    dataset, _ = registry(tmp_path)
    source = tmp_path / 'peaks.bed'
    source.write_text('chr1\t10\t20\nchr1\t50\t60\n')
    raw = dataset.raw
    raw['external_sets'] = {'p': {'adapter': 'peak_bed', 'options': {'header': False}, 'declare': declare, 'file': {
        'path': str(source), 'size': source.stat().st_size, 'mtime_ns': source.stat().st_mtime_ns, 'sha256': sha256_file(source)}}}
    dataset.path.write_text(yaml.safe_dump(raw))
    return external_set_workspace(tmp_path, registry_dir=tmp_path, type_='peak_set')


BASE = dict(coordinate_system='0-based half-open', condition='c', cell='x', source='lab peaks', role='peaks')


def test_a_registered_set_without_an_assembly_runs_and_says_so_while_one_declaring_another_assembly_stops_early(tmp_path, monkeypatch):
    for name, declare, says in (('none', BASE, True), ('same', dict(BASE, assembly='hg38'), False)):
        root = tmp_path / name
        root.mkdir()
        monkeypatch.chdir(root)
        result = registered(root, declare).run(flow=root / 'flow.yaml', params={'sets': ['p']})
        assert result['status'] == 'completed', result.get('errors')
        assert bool(result['how'].get('coordinates')) is says                       # said only when the assembly is not named
    root = tmp_path / 'other'
    root.mkdir()
    monkeypatch.chdir(root)
    result = registered(root, dict(BASE, assembly='hg19')).run(flow=root / 'flow.yaml', params={'sets': ['p']})
    assert result['status'] == 'needs_input' and result['errors'] and not result.get('steps')


def test_a_set_read_as_the_matrices_assembly_is_said_as_a_fact_and_not_refused(tmp_path, monkeypatch):
    ws, source, record = workspace(tmp_path, monkeypatch)
    at(range(1000, 97_000, SPACING)).to_csv(source, sep='\t', header=False, index=False)    # on hg38's TSSs
    result = run_file(ws, tmp_path, source, record)
    assert result['status'] == 'completed', result.get('errors')
    [note] = result['how']['coordinates']
    assert note['agrees'] and not [c for c in result['checks'] if c['check'] == 'assembly']


# ---- chromosomes the run leaves out --------------------------------------------------------------------------------------

MATRICES = ['chr1', 'chr2', 'chr3', 'chrX']


def test_chromosomes_the_set_has_and_chroms_leaves_out_are_counted_per_chromosome_and_an_empty_list_is_every_chromosome():
    counts = {'chr1': 10, 'chr2': 8, 'chrX': 5, 'chrY': 2, 'chrUn_x': 1}
    assert chrom_scope.excluded(['chr1', 'chr2'], counts, MATRICES) == {'chrX': 5}    # chrY and the contig are not in the matrices
    assert chrom_scope.excluded(['1', '2'], {'chr1': 3, 'chrX': 4}, ['chr1', 'chrX']) == {'chrX': 4}   # X / chrX: one chromosome
    assert chrom_scope.excluded(['chr1', 'chr2', 'chrX'], counts, MATRICES) == {}
    values = {'chroms': ['chr1'], 'qc_chroms': ['chr1', 'chr2'], 'exclude_chroms': ['chrX'], 'chroms_note': ['x'], 'window': 5}
    assert chrom_scope.chroms_params(values) == {'chroms': ['chr1'], 'qc_chroms': ['chr1', 'chr2']}    # only the chroms parameters count
    assert chrom_scope.chroms_params({'chroms': []}) == {}
    sets = [{'input': 'fixed_tads', 'set': 'tads', 'type': 'tad_set', 'counts': {'chr1': 4, 'chrX': 3}}]
    [row] = chrom_scope.records({'chroms': ['chr1']}, sets, MATRICES)
    assert (row['excluded'], row['rows'], row['rows_in_set']) == ({'chrX': 3}, 3, 7)
    assert chrom_scope.records({'chroms': []}, sets, MATRICES) == []


def test_the_compile_names_the_chromosomes_of_a_registered_set_that_chroms_leaves_out(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = external_set_workspace(tmp_path, type_='peak_set')
    flow = yaml.safe_load((tmp_path / 'flow.yaml').read_text())
    flow['parameters']['chroms'] = {'type': 'list[string]', 'default': ['chr2'], 'basis': 'Chromosomes analysed.'}
    flow['steps'][0]['params'] = {'chroms': '$chroms'}
    (tmp_path / 'flow.yaml').write_text(yaml.safe_dump(flow))
    source = tmp_path / 'peaks.bed'
    source.write_text('chr1\t10\t20\nchr1\t30\t40\nchr1\t50\t60\n')
    sets = {'supplied': declaration(source, 'peak_set', 'peak_bed')}
    result = ws.run(flow=tmp_path / 'flow.yaml', params={'sets': ['supplied']}, external_sets=sets, plan_only=True)
    [row] = result['how']['chroms_excluded']
    assert (row['param'], row['set'], row['excluded'], row['rows'], row['rows_in_set']) == ('chroms', 'supplied', {'chr1': 3}, 3, 3)
    result = ws.run(flow=tmp_path / 'flow.yaml', params={'sets': ['supplied'], 'chroms': ['chr1']}, external_sets=sets, plan_only=True)
    assert 'chroms_excluded' not in result['how']                                       # chroms includes chr1: nothing to say
