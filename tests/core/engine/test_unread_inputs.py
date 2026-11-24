"""Unread inputs (planner/unread.py):
- empty_slot: a registered or call-declared set of an accepted type that no asked measure reads while one has an empty
  optional slot it could fill;
- not_selected (M2): a slot with some sets selected lists the other registered/declared sets of an accepted type;
- no_reader (M1): a registered/declared set read by no step of the plan lists the library measures that read its type,
  with what this dataset lacks (same missing logic as the find listing), uncapped on the receipt and capped at 6 on the
  plan page.
Information only: parameters, steps and reuse keys do not move."""
from hicagent.mcp_server import plan_page
from hicagent.planner.unread import unread_line
from hicagent.schema.core import sha256_file
from tests.helpers.engine import one_sample, toy_workspace
from tests.helpers.synthetic import corner_loops

PARAMS = {'chroms': ['chrA'], 'registered_sample_loops': [], 'sample_loop_calls': ['enabled']}


def _file_meta(path):
    return {'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size, 'mtime_ns': path.stat().st_mtime_ns}


def _gene_record(path):
    return {
        'adapter': 'gene_bed', 'type': 'gene_set', 'options': {'header': False}, 'file': _file_meta(path),
        'declare': {'assembly': 'synth1', 'coordinate_system': '0-based half-open', 'condition': 'Control',
                    'cell': 'toy', 'source': 'synthetic genes', 'role': 'gene expression table'},
    }


def _signal_record(path, name):
    return {
        'adapter': 'signal_bedgraph', 'type': 'signal_track', 'options': {'header': False}, 'file': _file_meta(path),
        'declare': {'assembly': 'synth1', 'coordinate_system': '0-based-half-open', 'condition': 'Control',
                    'sample': 'C1', 'cell': 'toy', 'source': f'synthetic {name}', 'role': f'signal {name}',
                    'signal_unit': 'count', 'signal_normalization': 'raw'},
    }


def workspace(tmp_path):
    path = corner_loops(tmp_path / 'fixed.bedpe')

    def registered(raw):
        raw['external_sets'] = {'toy_loops': {
            'adapter': 'loop_bedpe', 'options': {'header': False}, 'file': _file_meta(path),
            'declare': {'assembly': 'synth1', 'coordinate_system': '0-based half-open', 'condition': 'Control', 'cell': 'toy',
                        'source': 'synthetic corners', 'role': 'fixed loops'}}}
    return toy_workspace(tmp_path, registered)


def planned(ws, measures, params):
    result = ws.compose(measures, params=params, plan_only=True)
    assert result['status'] == 'completed', result.get('errors')
    return ws.store.read_receipt(result['run_id'])


def _page(receipt):
    return plan_page({**receipt, 'plan': ['x'], 'run_id': 'r', 'query': {'name': 'q', 'status': 'composed'}})


def test_a_registered_set_that_no_asked_measure_reads_is_listed_with_the_slot_it_could_fill(tmp_path):
    ws = workspace(tmp_path)
    own = planned(ws, ['loop_count_per_sample'], PARAMS)
    assert own['unread_inputs'] == [
        {'set': 'toy_loops', 'type': 'loop_set', 'could_fill': ['loop_count_per_sample.anchor_sets'], 'kind': 'empty_slot'}
    ]
    assert unread_line(own['unread_inputs']) == 'Unread inputs: toy_loops could fill loop_count_per_sample.anchor_sets'
    assert 'Unread inputs: toy_loops could fill loop_count_per_sample.anchor_sets' in _page(own)


def test_a_set_the_plan_reads_is_not_listed_and_a_plan_with_no_empty_slot_has_no_key(tmp_path):
    ws = workspace(tmp_path)
    read = planned(ws, ['loop_strength'], {'chroms': ['chrA']})
    assert 'unread_inputs' not in read
    named = planned(ws, ['loop_count_per_sample'], {**PARAMS, 'anchor_sets': ['toy_loops']})
    assert 'unread_inputs' not in named


def test_listing_an_unread_set_changes_no_step_parameter_or_reuse_key(tmp_path):
    for name in 'ab':
        (tmp_path / name).mkdir()
    with_set = planned(workspace(tmp_path / 'a'), ['loop_count_per_sample'], PARAMS)
    without = planned(toy_workspace(tmp_path / 'b'), ['loop_count_per_sample'], PARAMS)
    key = lambda r: [(s['id'], s.get('operator'), s['params'], s.get('reuse_key')) for s in r['expanded']]
    assert 'unread_inputs' in with_set and 'unread_inputs' not in without
    assert key(with_set) == key(without)


def test_a_gene_set_read_by_no_asked_measure_lists_library_measures_not_in_plan(tmp_path):
    genes = tmp_path / 'genes.bed'
    genes.write_text('chrA\t100000\t120000\tg1\t10.0\t+\nchrA\t300000\t320000\tg2\t2.0\t-\n')

    def registered(raw):
        raw['external_sets'] = {'toy_genes': _gene_record(genes)}

    ws = toy_workspace(tmp_path, registered)
    receipt = planned(ws, ['boundary_retention'], {'chroms': ['chrA']})
    rows = receipt['unread_inputs']
    assert len(rows) == 1
    row = rows[0]
    assert row['set'] == 'toy_genes'
    assert row['type'] == 'gene_set'
    assert row['kind'] == 'no_reader'
    assert 'expression_by_compartment.gene_table_sets' in row['measures_not_in_plan']
    assert 'expression_change_by_compartment_switch.gene_change_table_sets' in row['measures_not_in_plan']
    # Measures whose required dataset input is missing are listed with what they lack, not hidden.
    assert 'custard_boundary_class_annotation_enrichment.gene_sets' in row['measures_not_in_plan']
    assert 'tad_sets' in (row.get('missing') or {}).get('custard_boundary_class_annotation_enrichment', [])
    # Fixed order: boundary-multifactor before integration before interval-enrichment.
    idx = lambda item: row['measures_not_in_plan'].index(item)
    assert idx('custard_boundary_class_annotation_enrichment.deg_sets') < idx('expression_by_compartment.gene_table_sets')
    assert idx('expression_by_compartment.gene_table_sets') < idx('interval_class_enrichment.enrichment_annotation_sets')
    line = unread_line(rows)
    assert line.startswith('Unread inputs: toy_genes (gene_set) is read by no step of this plan; '
                           'measures that read it, not in this plan: ')
    # The page names the first six measures of the row, in its order, with what each lacks, and counts the rest. Which
    # measures read a gene set grows with the library, so the list is read from the row, not pinned.
    names = list(dict.fromkeys(x.partition('.')[0] for x in row['measures_not_in_plan']))
    assert len(names) > 6
    for name in names[:6]:
        assert f'{name} (' in line, name
        if lacking := (row.get('missing') or {}).get(name):
            assert f"also needs {', '.join(lacking)}, which this dataset lacks" in line, name
    assert not any(f'{name} (' in line for name in names[6:])
    assert f'… and {len(names) - 6} more: catalog(kind="measures", needs="gene_set"). Add one to measures=[…] if it serves the question.' in line
    assert 'missing:' not in line
    assert line in _page(receipt)


def test_no_reader_caps_page_at_six_measures_and_marks_missing_samples_on_one_sample_data(tmp_path):
    sig = tmp_path / 's1.bedGraph'
    sig.write_text('chrA\t0\t50000\t1.5\n')
    genes = tmp_path / 'genes.bed'
    genes.write_text('chrA\t100000\t120000\tg1\t10.0\t+\n')

    def registered(raw):
        one_sample(raw)
        # two gene annotations: the plan fills no orientation slot from them (it does from a single one), so both stay unread
        raw['external_sets'] = {
            'sig1': _signal_record(sig, 'sig1'),
            'toy_genes': _gene_record(genes),
            'more_genes': _gene_record(genes),
        }

    ws = toy_workspace(tmp_path, registered)
    receipt = planned(ws, ['compartment_sign'], {'chroms': ['chrA']})
    by_set = {r['set']: r for r in receipt['unread_inputs']}
    # signal_track has >6 library measures: uncapped on receipt, capped at 6 on the plan page.
    sig_row = by_set['sig1']
    assert sig_row['kind'] == 'no_reader'
    sig_measures = list(dict.fromkeys(x.partition('.')[0] for x in sig_row['measures_not_in_plan']))
    assert len(sig_measures) > 6
    sig_line = unread_line([sig_row])
    extra = len(sig_measures) - 6
    assert f', … and {extra} more: catalog(kind="measures", needs="signal_track"). Add one to measures=[…] if it serves the question.' in sig_line
    # On one-sample data, a gene measure that compares samples is listed with missing: samples, not hidden.
    for name in ('toy_genes', 'more_genes'):
        gene_row = by_set[name]
        assert gene_row['kind'] == 'no_reader'
        assert gene_row['type'] == 'gene_set'
        measures = list(dict.fromkeys(x.partition('.')[0] for x in gene_row['measures_not_in_plan']))
        needs_samples = [m for m, lacking in (gene_row.get('missing') or {}).items() if 'samples' in lacking]
        assert needs_samples and set(needs_samples) <= set(measures), name
        gene_line = unread_line([gene_row])
        for measure in needs_samples:
            if measure in measures[:6]:
                assert f'{measure} (' in gene_line and 'also needs' in gene_line and 'samples' in gene_line, (name, measure)
        assert len(measures) <= 6 or '… and' in gene_line


def test_partly_selected_signal_slot_lists_unselected_tracks_with_counts(tmp_path):
    tracks = {}
    for name in ('sig1', 'sig2', 'sig3'):
        p = tmp_path / f'{name}.bedGraph'
        p.write_text(f'chrA\t0\t50000\t{1.0 + len(tracks)}\n')
        tracks[name] = _signal_record(p, name)

    def registered(raw):
        raw['external_sets'] = tracks

    ws = toy_workspace(tmp_path, registered)
    part = planned(ws, ['signal_by_compartment'], {'chroms': ['chrA'], 'signal_sets': ['sig1']})
    assert part['unread_inputs'] == [
        {'set': 'sig2', 'type': 'signal_track', 'could_fill': ['signal_by_compartment.signal_sets'],
         'kind': 'not_selected', 'selected': 1, 'total': 3},
        {'set': 'sig3', 'type': 'signal_track', 'could_fill': ['signal_by_compartment.signal_sets'],
         'kind': 'not_selected', 'selected': 1, 'total': 3},
    ]
    expected = ('Unread inputs: signal_by_compartment.signal_sets takes 1 of the 3 registered signal_track sets; '
                'not selected: sig2, sig3 (add them to that parameter to read them).')
    assert unread_line(part['unread_inputs']) == expected          # one line for the parameter, not one per set
    assert expected in _page(part)

    # Selecting all three tracks leaves nothing unread.
    whole = planned(ws, ['signal_by_compartment'], {'chroms': ['chrA'], 'signal_sets': ['sig1', 'sig2', 'sig3']})
    assert 'unread_inputs' not in whole


def test_a_parameter_with_more_than_six_unselected_sets_names_six_and_counts_the_rest(tmp_path):
    tracks = {}
    for name in [f'sig{i}' for i in range(1, 10)]:
        p = tmp_path / f'{name}.bedGraph'
        p.write_text('chrA\t0\t50000\t1.0\n')
        tracks[name] = _signal_record(p, name)

    ws = toy_workspace(tmp_path, lambda raw: raw.update(external_sets=tracks))
    part = planned(ws, ['signal_by_compartment'], {'chroms': ['chrA'], 'signal_sets': ['sig1']})
    assert len([r for r in part['unread_inputs'] if r['kind'] == 'not_selected']) == 8            # the receipt keeps every set
    assert unread_line(part['unread_inputs']) == (
        'Unread inputs: signal_by_compartment.signal_sets takes 1 of the 9 registered signal_track sets; not selected: '
        'sig2, sig3, sig4, sig5, sig6, sig7, … and 2 more (add them to that parameter to read them).')


def test_the_unread_lines_reach_the_plan_page_the_agent_reads_not_only_the_receipt(tmp_path):
    ws = workspace(tmp_path)
    result = ws.compose(['loop_count_per_sample'], params=PARAMS, plan_only=True)      # the reply of the tool, not the stored receipt
    assert result['unread_inputs'] and 'Unread inputs: toy_loops could fill loop_count_per_sample.anchor_sets' in plan_page(result)
