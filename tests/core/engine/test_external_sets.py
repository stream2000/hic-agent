"""C-CHECK-2 (declared files): a file the caller declares through `run` is imported by its adapter, identified by content
(so a moved file reuses and a changed one recomputes), and every error of the declarations comes back together without
importing anything."""
import json

import pandas as pd
import pytest

from hicagent import open_workspace
from hicagent.importing import ADAPTERS, adapter_types, default_type, plan_import
from hicagent.schema import sha256_file
from tests.helpers.engine import external_set_workspace
from tests.helpers.external_sets import declaration, run_file


def test_a_declared_file_survives_reopening_and_a_moved_path_but_a_changed_file_recomputes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = external_set_workspace(tmp_path)
    source = tmp_path / 'loops.bedpe'
    content = b'chr1\t0\t10\tchr1\t40\t50\nchr1\t20\t30\tchr1\t60\t70\n'
    source.write_bytes(content)
    registered = ws.dataset.path.read_bytes()
    first = run_file(ws, tmp_path, source)
    assert first['status'] == 'completed', first
    oid = first['external_sets'][0]['object_id']
    assert pd.read_parquet(ws.store.resolve(oid).path).iloc[0].tolist() == ['chr1', 0, 10, 'chr1', 40, 50]
    assert ws.dataset.path.read_bytes() == registered and source.read_bytes() == content        # nothing of the caller's is changed
    assert json.loads((ws.store.root / 'external_sets.json').read_text())['supplied']['file']['sha256'] == sha256_file(source)
    from hicagent.importing import import_set                                                    # the same rules as a registered set
    assert import_set('registered-name', ws.dataset.external_sets['supplied'], ws.store, 'toy') == oid
    reopened = open_workspace('toy', root=ws.store.root, assets_dir=ws.assets_dir, registry_dir=tmp_path)
    again = reopened.run(flow=tmp_path / 'flow.yaml', params={'sets': ['supplied']})
    assert again['status'] == 'completed' and again['how']['steps']['reused'] == 1
    moved = tmp_path / 'other' / 'renamed.bedpe'
    moved.parent.mkdir()
    source.rename(moved)
    changed_path = run_file(reopened, tmp_path, moved)
    assert changed_path['status'] == 'completed' and changed_path['external_sets'][0]['object_id'] == oid
    assert changed_path['how']['steps']['reused'] == 1
    jobs = [ws.store.read_receipt(r['run_id'])['steps'][0] for r in (first, changed_path)]
    assert jobs[0]['reuse_key'] == jobs[1]['reuse_key']
    moved.write_bytes(content + b'chr1\t70\t80\tchr1\t90\t100\n')                                # a different file: a different identity
    changed = run_file(reopened, tmp_path, moved)
    assert changed['status'] == 'completed' and changed['external_sets'][0]['object_id'] != oid and changed['how']['steps']['reused'] == 0
    assert pd.read_parquet(ws.store.resolve(changed['outputs'][0]['object_id']).path).rows.item() == 3


@pytest.mark.parametrize('adapter, type_', [('boundary_table', 'boundary_set')])
def test_the_interval_adapters_accept_declarations(tmp_path, monkeypatch, adapter, type_):
    monkeypatch.chdir(tmp_path)
    ws = external_set_workspace(tmp_path, type_=type_)
    source = tmp_path / 'intervals.bed'
    source.write_text('chr1\t0\t10\nchr1\t20\t30\n')
    result = run_file(ws, tmp_path, source, declaration(source, type_, adapter))
    assert result['status'] == 'completed', result
    oid = result['external_sets'][0]['object_id']
    assert ws.store.get(oid)['type'] == type_
    assert pd.read_parquet(ws.store.resolve(oid).path).to_dict('list') == {'chrom': ['chr1', 'chr1'], 'start': [0, 20], 'end': [10, 30]}


def test_all_declaration_errors_come_back_together_without_importing_and_a_failed_set_is_one_error_with_no_cascade(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = external_set_workspace(tmp_path)
    bad = tmp_path / 'bad.tsv'
    bad.write_text('chrom1\tstart1\tend1\tchrom2\tstart2\nchr1\tbad\t2.5\tchr1\talso bad\n')
    record = declaration(bad, type_='peak_set', assembly='mm9')
    record['options'] = {}
    missing = declaration(tmp_path / 'missing.bedpe')
    missing['adapter'] = 'unknown'
    missing['declare'].pop('coordinate_system')
    result = ws.run(flow=tmp_path / 'flow.yaml', params={'sets': ['supplied']}, external_sets={'supplied': record, 'missing': missing})
    assert result['status'] == 'needs_input', result
    # the declaration's own fields of every set come back together; in the file, the first problem stops that set
    assert {e['where'] for e in result['errors']} == {
        'external_sets.supplied.declare.assembly', 'external_sets.supplied.type', 'external_sets.supplied.columns',
        'external_sets.missing.path', 'external_sets.missing.adapter', 'external_sets.missing.declare.coordinate_system'}
    assert not (ws.store.root / 'external_sets.json').exists() and not ws.store.read_receipt(result['run_id'])['steps']
    broken = tmp_path / 'loops.bedpe'
    broken.write_text('chr1\t0\t10\tchr1\tx\t50\nchr1\t20\t30\tchr1\ty\tz\n')
    result = run_file(ws, tmp_path, broken)
    assert result['status'] == 'needs_input'
    assert [e['where'] for e in result['errors']] == ['external_sets.supplied.columns.start2']   # the first bad column only; no "no such set" cascade
    error = result['errors'][0]
    assert error['rows'] == [0, 1] and error['n_rows'] == 2 and error['hint'] and error['then']


def test_require_imports_only_the_rows_with_a_value_and_counts_the_rest(tmp_path):
    # a DESeq2 results table: genes DESeq2 did not test have padj empty; options.require=[padj] keeps the tested ones
    path = tmp_path / 'genes.tsv'
    path.write_text('chromosome\tstart\tend\tgenename\tpadj\nchr1\t0\t100\tA\t0.5\nchr1\t200\t300\tB\t\nchr2\t0\t50\tC\t0.001\n')
    options = {'columns': {'chrom': 'chromosome', 'start': 'start', 'end': 'end'}, 'require': ['padj']}
    type_, table, side = plan_import(path, {}, options, 'gene_bed')
    assert type_ == 'gene_set' and table.chrom.tolist() == ['chr1', 'chr2'] and table.start.tolist() == [0, 0]
    assert side.genename.tolist() == ['A', 'C'] and side.source_row.tolist() == [0, 2] and side.attrs['rows_left_out'] == 1
    assert len(plan_import(path, {}, dict(options, require=[]), 'gene_bed')[1]) == 3
    with pytest.raises(ValueError, match='options.require'):
        plan_import(path, {}, dict(options, require=['pvalue']), 'gene_bed')
    assert adapter_types('boundary_table') == ['boundary_set', 'tad_set'] and default_type('gene_bed') == 'gene_set'
    assert default_type('nothing') is None and set(ADAPTERS) >= {'loop_bedpe', 'peak_bed', 'gene_bed', 'motif_bed'}


def test_a_registered_loop_set_is_chosen_only_when_a_measure_reads_the_fixed_positions(tmp_path):
    """R4/R11 (11-19): with only each sample's own calls asked for, the registered loop set was filled in as the fixed
    positions, loaded and checked (185 loops nothing read). Now it is left out; a strength measure still takes it."""
    from tests.helpers.engine import toy_workspace
    from tests.helpers.synthetic import corner_loops
    path = corner_loops(tmp_path / 'fixed.bedpe')

    def registered(raw):
        raw['external_sets'] = {'toy_loops': {
            'adapter': 'loop_bedpe', 'options': {'header': False},
            'file': {'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size, 'mtime_ns': path.stat().st_mtime_ns},
            'declare': {'assembly': 'synth1', 'coordinate_system': '0-based half-open', 'condition': 'Control', 'cell': 'toy',
                        'source': 'synthetic corners', 'role': 'fixed loops'}}}
    ws = toy_workspace(tmp_path, registered)
    params = {'chroms': ['chrA'], 'registered_sample_loops': [], 'sample_loop_calls': ['enabled']}
    values = lambda plan: {p['name']: (p['value'], p['from']) for p in plan['how']['params']}
    own = ws.compose(['loop_count_per_sample'], params=params, plan_only=True)
    assert own['status'] == 'completed', own.get('errors')
    assert values(own)['anchor_sets'] == ([], 'data')
    assert not [r for r in own.get('used_registered') or [] if r.get('parameter') == 'anchor_sets']
    fixed = ws.compose(['loop_strength'], params={'chroms': ['chrA']}, plan_only=True)
    assert fixed['status'] == 'completed', fixed.get('errors')
    assert values(fixed)['anchor_sets'] == (['toy_loops'], 'data')
    assert [r['value'] for r in fixed['used_registered'] if r.get('parameter') == 'anchor_sets'] == [['toy_loops']]


def test_a_plan_that_still_needs_input_narrows_no_registered_set():
    """B review (11-19): a needs-input compose showed a registered peak set as [] (its plan has no steps to read it)."""
    from hicagent.compiler import sets_unread
    assert sets_unread({'needs': [{'input': 'peak_sets'}], 'steps': []}, None, None) == {}
