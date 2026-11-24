"""C-CHECK-2 (declared files): a file the caller declares through `run` is imported by its adapter, identified by content
(so a moved file reuses and a changed one recomputes), and every error of the declarations comes back together without
importing anything."""
import gzip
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


def test_declared_gtf_preserves_strand_values_and_source_rows_while_converting_coordinates(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = external_set_workspace(tmp_path, type_='gene_set')
    path = tmp_path / 'genes.gtf.gz'
    with gzip.open(path, 'wt') as source:
        source.write(
            '1\tlab\tgene\t1\t10\t.\t+\t.\tgene_id "a.1"; gene_name "Alpha"; RPKM1 "1.5"; RPKM2 "NA";\n'
            '1\tlab\ttranscript\t2\t10\t.\t+\t.\tgene_id "a.1";\n'
            '1\tlab\tgene\t11\t20\t.\t-\t.\tgene_id "b.2"; gene_type "coding"; RPKM1 "0"; RPKM2 "2";\n'
            '1\tlab\tgene\t21\t30\t.\t+\t.\tgene_id "c.3"; RPKM1 "";\n'
        )
    record = declaration(path, adapter='gene_gtf')
    record.pop('type')
    record['declare']['coordinate_system'] = '1-based closed'
    record['options'] = {'attributes': ['RPKM1', 'RPKM2']}
    result = run_file(ws, tmp_path, path, record)
    assert result['status'] == 'completed', result
    imported = result['external_sets'][0]
    assert imported['rows_left_out'] == imported['rows_other_features'] == 1
    assert imported['sha256'] == sha256_file(path)
    payload = ws.store.resolve(imported['object_id']).path
    table = pd.read_parquet(payload)
    extra = pd.read_parquet(payload.with_name('annotations.parquet'))
    assert table.to_dict('list') == {
        'chrom': ['chr1'] * 3, 'start': [0, 10, 20], 'end': [10, 20, 30], 'source_chrom': ['1'] * 3,
    }
    assert extra[['name', 'strand', 'source_row']].to_dict('list') == {
        'name': ['a.1', 'b.2', 'c.3'], 'strand': ['+', '-', '+'], 'source_row': [0, 2, 3],
    }
    assert extra.loc[0, 'gene_name'] == 'Alpha' and extra.loc[1, 'gene_type'] == 'coding'
    assert extra.RPKM1.iloc[:2].tolist() == [1.5, 0.0] and pd.isna(extra.RPKM1.iloc[2])
    assert extra.RPKM2.iloc[1] == 2.0 and extra.RPKM2.isna().tolist() == [True, False, True]
    assert pd.api.types.is_float_dtype(extra.RPKM2)
    assert set(imported['columns']) == set(table) | (set(extra) - {'source_row'})


@pytest.mark.parametrize('options, directive', [({}, '##gff-version 3\n'), ({'format': 'gff3'}, '')])
def test_gff3_import_decodes_attributes_and_rejects_duplicate_selected_keys(tmp_path, options, directive):
    path = tmp_path / 'genes.gff3'
    row = 'chr1\tsrc\tpseudogene\t7\t12\t.\t-\t.\tID=gene%3Ax;gene_name=Name%3Balias;TPM=1.5\n'
    opts = {**options, 'feature': 'pseudogene', 'id_attribute': 'ID', 'attributes': ['TPM']}
    path.write_text(directive + row + '##FASTA\n>chr1\nACGT\n')
    _, table, side = plan_import(path, {}, opts, 'gene_gtf')
    assert table.to_dict('records') == [{'chrom': 'chr1', 'start': 6, 'end': 12}]
    assert side[['name', 'strand', 'gene_name', 'TPM']].to_dict('records') == [
        {'name': 'gene:x', 'strand': '-', 'gene_name': 'Name;alias', 'TPM': 1.5}
    ]
    path.write_text(directive + row * 2)
    with pytest.raises(ValueError, match='gene:x'):
        plan_import(path, {}, opts, 'gene_gtf')



def test_gtf_keeps_one_gene_id_on_two_chromosomes_and_counts_it(tmp_path):
    """GENCODE v19 gives a pseudoautosomal gene one gene_id on chrX and chrY: one gene placed twice, both loci kept."""
    path = tmp_path / 'par.gtf'
    path.write_text('chrX\tg\tgene\t60001\t61000\t.\t+\t.\tgene_id "ENSG1.1";\n'
                    'chrY\tg\tgene\t10001\t11000\t.\t+\t.\tgene_id "ENSG1.1";\n'
                    'chrX\tg\tgene\t70001\t71000\t.\t-\t.\tgene_id "ENSG2.1";\n')
    _, table, side = plan_import(path, {}, {}, 'gene_gtf')
    assert table.chrom.tolist() == ['chrX', 'chrY', 'chrX'] and side.name.tolist() == ['ENSG1.1', 'ENSG1.1', 'ENSG2.1']
    assert side.attrs['ids_on_several_chromosomes'] == 1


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


def test_preview_refuses_gtf_attribute_absent_from_gene_rows(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = external_set_workspace(tmp_path, type_='gene_set')
    path = tmp_path / 'genes.gtf'
    path.write_text(
        'chr1\tlab\tgene\t1\t10\t.\t+\t.\tgene_id "a"; RPKM1 "2"; RPKM2 "4";\n'
        'chr1\tlab\tgene\t11\t20\t.\t+\t.\tgene_id "b"; RPKM1 "0";\n'
        'chr1\tlab\tgene\t21\t30\t.\t-\t.\tgene_id "c";\n'
        'chr1\tlab\ttranscript\t1\t10\t.\t+\t.\tgene_id "a"; FPKM "8";\n'
    )
    record = declaration(path, 'gene_set', 'gene_gtf')
    record['declare']['coordinate_system'] = '1-based closed'
    record['options'] = {'attributes': ['FPKM']}
    result = run_file(ws, tmp_path, path, record, plan_only=True)
    assert result['status'] == 'needs_input', result
    message = result['errors'][0]['what']
    assert 'FPKM' in message and message.index('RPKM1') < message.index('RPKM2')
    record['options']['attributes'] = ['RPKM1']
    result = run_file(ws, tmp_path, path, record)
    assert result['status'] == 'completed', result
    payload = ws.store.resolve(result['external_sets'][0]['object_id']).path
    values = pd.read_parquet(payload.with_name('annotations.parquet')).RPKM1
    assert values.iloc[:2].tolist() == [2.0, 0.0] and pd.isna(values.iloc[2])


def test_failed_batch_explains_why_the_selected_signal_was_held_back(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = external_set_workspace(tmp_path, type_='signal_track')
    genes = tmp_path / 'genes.gtf'
    genes.write_text('chr1\tlab\tgene\t1\t10\t.\t+\t.\tgene_id "a"; TPM "2";\n')
    gene_set = declaration(genes, 'gene_set', 'gene_gtf')
    gene_set['declare']['coordinate_system'] = '1-based closed'
    gene_set['options'] = {'attributes': ['missing_attribute']}
    signal = tmp_path / 'signal.bedGraph'
    signal.write_text('chr1\t0\t10\t2\n')
    signal_set = declaration(signal, 'signal_track', 'signal_bedgraph')
    signal_set['declare'].update(coordinate_system='0-based-half-open', sample='Control_1',
                                 signal_unit='count', signal_normalization='raw')
    external_sets = {'track': signal_set, 'genes': gene_set}
    call = dict(flow=tmp_path / 'flow.yaml', params={'sets': ['track']}, external_sets=external_sets, plan_only=True)

    result = ws.run(**call)
    assert result['status'] == 'needs_input', result
    error, = result['errors']
    assert error['where'] == 'external_sets.genes.path'
    assert all(field in error['what'] for field in ('missing_attribute', 'TPM', 'options.attributes'))
    # F1 item 5: the refused declaration refuses itself only; the signal set that was declared beside it is registered
    assert "'track'" in error['then'] and 'Declare the files' not in str(error)
    assert set(json.loads((ws.store.root / 'external_sets.json').read_text())) == {'track'}

    gene_set['options']['attributes'] = ['TPM']
    result = ws.run(**call)
    assert result['status'] == 'completed', result
    assert {entry['name'] for entry in result['external_sets']} == {'track', 'genes'}


@pytest.mark.parametrize('column', ['name', 'score'])
def test_bed_refuses_explicit_mapping_to_empty_annotation_column(tmp_path, column):
    path = tmp_path / 'intervals.tsv'
    path.write_text('chrom\tstart\tend\tlabel\tblank\nchr1\t0\t10\tC1\t\n')
    options = {'columns': dict(chrom='chrom', start='start', end='end', **{column: 'blank'})}
    with pytest.raises(ValueError, match="blank.*label"):
        plan_import(path, {}, options, 'peak_bed')


@pytest.mark.parametrize('line', ['chr1\t0\t10\n', 'chr1\t0\t10\tNA\n'])
def test_bedgraph_refuses_when_no_row_has_a_signal_value(tmp_path, line):
    path = tmp_path / 'track.bedGraph'
    path.write_text(line)
    with pytest.raises(ValueError, match="No row has.*options.columns.value"):
        plan_import(path, {}, {}, 'signal_bedgraph')


@pytest.mark.parametrize(('adapter', 'text', 'attributes'), [
    ('gene_gtf', 'chrA\tlab\tgene\t1\t10\t.\t+\t.\tgene_id "a"; RPKM1 "2";\n', []),
    ('gene_bed', 'chrom\tstart\tend\tname\tstrand\tRPKM1\nchrA\t0\t10\ta\t+\t2\n', []),
])
def test_expression_preview_refuses_a_missing_gene_value_column(tmp_path, adapter, text, attributes):
    from tests.helpers.engine import toy_workspace
    ws = toy_workspace(tmp_path)
    path = tmp_path / 'genes.tsv'
    path.write_text(text)
    record = declaration(path, 'gene_set', adapter, assembly='synth1')
    record['options'] = {'attributes': attributes} if attributes else {}
    result = ws.compose(['expression_by_compartment'], params={'gene_table_sets': ['genes'], 'gene_value_column': 'FPKM'},
                        external_sets={'genes': record}, plan_only=True)
    assert result['status'] == 'needs_input', result
    assert any(e['where'] == 'params.gene_value_column' and all(c in str(e) for c in ('FPKM', 'RPKM1'))
               for e in result['errors'])


def test_interval_class_preview_refuses_a_column_with_no_labels(tmp_path):
    from tests.helpers.engine import toy_workspace
    ws = toy_workspace(tmp_path)
    path = tmp_path / 'classes.tsv'
    path.write_text('chrom\tstart\tend\tlabels\tother\nchrA\t0\t10\t\tC1\n')
    record = declaration(path, 'domain_set', 'peak_bed', assembly='synth1')
    record['options'] = {'columns': dict(chrom='chrom', start='start', end='end', label='labels')}
    # Bind the file directly to bin_signal so preview can check its selected labels.
    flow = {'format': 1, 'name': 'class-labels', 'inputs': {
        'intervals': {'type': 'domain_set', 'select': {'external_sets': ['classes']}}},
        'steps': [{'id': 'bin', 'operator': 'bin_signal', 'in': {'intervals': 'intervals'}, 'params': {'interval_class_column': 'label'}}],
        'outputs': {'bins': {'type': 'metric_table', 'from': 'bin.bins'}}}
    result = ws.run(flow=flow, external_sets={'classes': record}, plan_only=True)
    assert result['status'] == 'needs_input', result
    assert any(all(c in str(e) for c in ('labels', 'other')) for e in result['errors'])


def test_external_selection_refusal_names_same_call_and_reusable_matching_ids(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = external_set_workspace(tmp_path)
    path = tmp_path / 'loops.bedpe'
    path.write_text('chr1\t0\t10\tchr1\t40\t50\n')
    first = run_file(ws, tmp_path, path)
    oid = first['external_sets'][0]['object_id']
    result = ws.run(flow=tmp_path / 'flow.yaml', params={'sets': ['missing']}, plan_only=True)
    assert result['status'] == 'needs_input', result
    hint = next(e['hint'] for e in result['errors'] if e.get('external_set') == 'missing')
    assert 'same call' in hint and 'provide' in hint and oid in hint
    rebound = ws.run(flow=tmp_path / 'flow.yaml', provide={'source': oid}, plan_only=True)
    assert rebound['status'] == 'completed', rebound


def test_class_comparison_preview_refuses_missing_values_in_an_imported_table(tmp_path):
    from tests.helpers.engine import toy_workspace
    ws = toy_workspace(tmp_path)
    path = tmp_path / 'groups.tsv'
    path.write_text('group\tobserved\nA\t1\nB\t2\n')
    record = declaration(path, 'metric_table', 'processed_table', assembly='synth1')
    record['options'] = {'header': True}
    flow = {'format': 1, 'name': 'compare-imported-values', 'inputs': {
        'table': {'type': 'metric_table', 'select': {'external_sets': ['groups']}}},
        'steps': [{'id': 'compare', 'operator': 'class_comparison', 'in': {'table': 'table'},
                   'params': {'value_column': 'unobserved', 'class_column': 'group'}}],
        'outputs': {'results': {'type': 'metric_table', 'from': 'compare.comparison'}}}
    result = ws.run(flow=flow, external_sets={'groups': record}, plan_only=True)
    assert result['status'] == 'needs_input', result
    assert any(e['where'].endswith('.value_column') and "No row has 'unobserved'" in e['what']
               and "'observed'" in e['what'] for e in result['errors'])
