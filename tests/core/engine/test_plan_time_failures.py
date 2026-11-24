"""Failures that come at plan time, not one run later (dogfood core-set/B, FRICTION N5, N7, K1; REPORT friction 5).

A long-form parameter name the template accepts is applied and the plan says it was given that way; an unknown name is
refused with the closest names; a named position set whose flag needs peaks of a condition no given peak set has is
refused before anything runs; plots is taken by a composition whose measures register no plot and is said to be read by
no step; the boundary-multifactor annotation steps are skipped, not run on nothing, when no annotation set is given.
Synthetic toy registry; plan only, nothing runs."""
import os

import pytest

from tests.helpers.engine import toy_workspace


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('plan-time')
    before = os.getcwd()
    ws = toy_workspace(tmp)
    yield ws, tmp
    os.chdir(before)


def rows(plan):
    return {p['name']: p for p in plan['how']['params']}


def peak_set(tmp, name, condition):
    """A declared peak BED on the synthetic chrA/chrB, of one condition."""
    path = tmp / f'{name}.bed'
    path.write_text(''.join(f'{c}\t{s}\t{s + 500}\n' for c, n in (('chrA', 19_000_000), ('chrB', 15_000_000))
                            for s in range(100_000, n, 400_000)))
    return dict(path=str(path), type='peak_set', adapter='peak_bed', options={'header': False},
                declare=dict(assembly='synth1', coordinate_system='0-based half-open', condition=condition, cell='toy',
                             source='provided BED', role='CTCF peaks'))


def test_n5_a_long_form_name_is_applied_and_said_given_so_and_an_unknown_name_is_refused(ws):
    # N5: compartment_bin_size (the long form of the compartment family's bin_size) was applied, but the plan row said
    # "data registry, same as the default", and the agent took it as ignored
    ws, _ = ws
    plan = ws.compose(['compartment_strength'], params={'compartment_bin_size': 100000}, plan_only=True)
    assert plan['status'] == 'completed', plan['errors']
    row = rows(plan)['bin_size']
    assert row['value'] == 100000 and row['from'] == 'caller' and row['given_as'] == 'compartment_bin_size'
    from hicagent.mcp_server import given_values
    assert 'compartment_bin_size' in ' '.join(given_values(plan['how'], ''))
    # given by its own name: nothing to say
    assert 'given_as' not in rows(ws.compose(['compartment_strength'], params={'bin_size': 100000}, plan_only=True))['bin_size']
    refused = ws.compose(['compartment_strength'], params={'compartment_bin_sze': 100000}, plan_only=True)
    [error] = [e for e in refused['errors'] if e['where'] == 'params.compartment_bin_sze']
    assert refused['status'] == 'needs_input' and error['what'] == 'unknown query parameter'


def test_n7_a_position_set_flagging_a_condition_without_peaks_is_refused_before_anything_runs(ws):
    # N7: the default "flag:<treated>" set with only the control's peaks given failed after 50 of 57 steps
    ws, tmp = ws
    rule = ['kept = retained_any:Treatment & !flag:Treatment']
    control = {'ctl': peak_set(tmp, 'ctl', 'Control')}
    params = {'peak_sets': ['ctl'], 'position_sets': rule, 'treated_condition': 'Treatment'}
    refused = ws.compose(['boundary_peak_fraction'], params=params, external_sets=control, plan_only=True)
    assert refused['status'] == 'needs_input' and not refused.get('steps')
    [error] = [e for e in refused['errors'] if e['what'] == 'position set cannot be made']
    assert error['where'] == 'params.position_sets' and error['got'] == rule[0]
    both = {**control, 'trt': peak_set(tmp, 'trt', 'Treatment')}
    given = ws.compose(['boundary_peak_fraction'], params={**params, 'peak_sets': ['ctl', 'trt']}, external_sets=both,
                       plan_only=True)
    assert given['status'] == 'completed', given['errors']
    left_out = ws.compose(['boundary_peak_fraction'], params={**params, 'position_sets': []}, external_sets=control,
                          plan_only=True)
    assert left_out['status'] == 'completed', left_out['errors']


def test_k1_plots_is_taken_by_a_composition_whose_measures_draw_none_and_said_unused(ws):
    # K1: plots=["enabled"] for the quality measures was refused ("plots is not a parameter")
    ws, _ = ws
    plan = ws.compose(['replicate_scc', 'condition_separation', 'sample_grouping'], params={'plots': ['enabled']},
                      plan_only=True)
    assert plan['status'] == 'completed', plan['errors']
    assert rows(plan)['plots']['from'] == 'caller' and rows(plan)['plots']['unused'] is True
    drawn = ws.compose(['compartment_strength'], params={'plots': ['enabled']}, plan_only=True)
    assert drawn['status'] == 'completed' and not rows(drawn)['plots'].get('unused')



def test_boundary_multifactor_annotation_steps_are_skipped_without_an_annotation_set_and_run_with_one(ws):
    # delivery-report DECISIONS 4: the annotation and background steps ran on empty peak, loop, gene and DE sets (they
    # also read the boundary positions, so the engine's empty-input rule did not leave them out)
    ws, tmp = ws
    params = {'reference_condition': 'Control', 'conditions': ['Treatment'], 'factor_groups': {'loader': ['Treatment']},
              'chroms': ['chrA', 'chrB'], 'bin_size': 50000, 'random_draws': 10}
    plan = ws.run(query='boundary-multifactor-enrichment', params=params, plan_only=True)
    assert plan['status'] == 'completed', plan['errors']
    skipped = {step for row in plan['skipped'] for step in row['steps']}
    assert skipped == {'full.chain.annotations', 'full.chain.background'}
    ids = {line.split(' = ')[0] for line in plan['plan']}
    assert 'full.chain.enrichment' not in ids and 'full.chain.classes' in ids      # the classes still computed
    rows = {r['measure']: r for r in plan['will_not_produce']}
    assert rows['custard_boundary_class_annotation_enrichment']['kind'] == 'skipped'
    # the multi-scale tracks are a side product, off until scale_windows names windows; the classes are whole
    scales = rows['custard_boundary_multifactor_classes']
    assert scales['outputs'] == ['scales'] and 'scale_windows' in scales['give'] and not scales['whole']
    given = ws.run(query='boundary-multifactor-enrichment', params={**params, 'peak_sets': ['ctl']},
                   external_sets={'ctl': peak_set(tmp, 'ctl', 'Control')}, plan_only=True)
    ids = {line.split(' = ')[0] for line in given['plan']}
    assert given['status'] == 'completed' and not given['skipped']
    assert {'full.chain.annotations', 'full.chain.background', 'full.chain.enrichment'} <= ids


def test_a_list_given_to_a_single_window_names_the_templates_list_parameter_of_that_concept(ws):
    # coverage wave call-hints (2), Q07: a window sweep given to the classifier's single window was refused only with
    # "should be 'int'"; the template's scale_windows (concept of: window) holds that list
    ws, tmp = ws
    params = {'reference_condition': 'Control', 'conditions': ['Treatment'], 'factor_groups': {'loader': ['Treatment']},
              'chroms': ['chrA', 'chrB'], 'bin_size': 50000, 'window': [100000, 200000]}
    plan = ws.run(query='boundary-multifactor-enrichment', params=params, plan_only=True)
    [error] = [e for e in plan['errors'] if e['where'] == 'params.window']
    assert error['what'] == 'wrong parameter type'
    assert 'scale_windows=[100000, 200000]' in error['hint'] and 'give window one value' in error['hint']
    single = ws.run(query='boundary-multifactor-enrichment', params={**params, 'window': 'x'}, plan_only=True)
    assert 'scale_windows' not in next(e for e in single['errors'] if e['where'] == 'params.window')['hint']


def test_a_partner_site_set_without_the_first_site_set_is_refused_not_ignored(ws):
    # core-set/D G6 F5: site_pair_partner_sets alone was read by no step and only listed as given-but-unused
    ws, tmp = ws
    sets = {'a': peak_set(tmp, 'a', 'Control'), 'b': peak_set(tmp, 'b', 'Control')}
    alone = ws.compose(['site_pair_contacts'], params={'site_pair_partner_sets': ['b']}, external_sets=sets, plan_only=True)
    assert alone['status'] == 'needs_input' and not alone.get('steps')
    [error] = [e for e in alone['errors'] if e['where'] == 'params.site_pair_partner_sets']
    assert 'site_pair_sets' in error['hint']
    both = ws.compose(['site_pair_contacts'], params={'site_pair_sets': ['a'], 'site_pair_partner_sets': ['b']}, external_sets=sets,
                      plan_only=True)
    assert not [e for e in both['errors'] if e['where'] == 'params.site_pair_partner_sets'], both['errors']


def test_round2_h_a_plan_only_receipt_says_it_did_not_run(ws):
    # coverage wave round 2 H: a plan-only receipt read "completed" with nothing else saying nothing ran
    import json
    ws, _ = ws
    plan = ws.compose(['compartment_strength'], plan_only=True)
    assert plan['status'] == 'completed' and plan['plan_only'] is True and plan['plan']
    stored = json.loads((ws.store.root / 'runs' / plan['run_id'] / 'receipt.json').read_text())
    assert stored['plan_only'] is True and not stored['outputs']


@pytest.mark.parametrize('operator,binding,output', [
    ('boundary_multifactor_annotation', {'positions': 'table', 'genes': 'genes'}, 'summary'),
    ('boundary_multifactor_background', {'positions': 'table', 'genes': 'genes'}, 'random'),
    ('boundary_annotation_adapter', {'annotation': 'genes', 'processed': 'table'}, 'genes'),
])
def test_gene_namespace_must_match_the_bound_registry_sets_to_explain(ws, operator, binding, output):
    ws, tmp = ws
    gene = tmp / 'gene-namespaces.bed'
    gene.write_text('chrA\t10\t20\tG1\n')
    table = tmp / 'gene-namespaces.tsv'
    table.write_text('gene_id\tlog2FoldChange\tpadj\nG1\t1.0\t0.001\n')
    facts = dict(assembly='synth1', coordinate_system='BED0', condition='Control', cell='toy',
                 source='a long and detailed source description ' * 10, role='annotation',
                 gene_id_namespace='ensembl_gene')
    sets = {
        'genes': dict(path=str(gene), type='gene_set', adapter='gene_bed', declare=facts),
        'table': dict(path=str(table), type='metric_table', adapter='processed_table', declare=facts),
        'other_genes': dict(path=str(gene), type='gene_set', adapter='gene_bed',
                            declare=dict(facts, gene_id_namespace='another_namespace')),
    }
    # The adapter walks the processed tables and takes coordinates only from the first annotation.
    adapter = operator == 'boundary_annotation_adapter'
    gene_sets = ['genes', 'other_genes'] if adapter else ['genes']
    flow = {
        'name': 'toy-gene-namespace',
        'parameters': {'gene_id_namespace': {'type': ['string', 'null'], 'default': None}},
        'inputs': {
            'genes': {'type': 'gene_set', 'select': {'external_sets': gene_sets}},
            'table': {'type': 'metric_table', 'select': {'external_sets': ['table']}},
        },
        'steps': [{'id': 'check', 'operator': operator, 'in': binding,
                   **({'for_each': 'table'} if adapter else {}),
                   'params': {'gene_id_namespace': '$gene_id_namespace'}}],
        'outputs': {'result': {'type': 'gene_set' if adapter else 'metric_table', 'from': f'check.{output}'}},
    }
    for params in ({'gene_id_namespace': 'ensembl_gene'}, {'gene_id_namespace': ''}, {}):
        accepted = ws.explain(flow=flow, params=params, external_sets=sets)
        assert accepted['status'] == 'ready', accepted['receipt']['errors']

    refused = ws.explain(flow=flow, params={'gene_id_namespace': 'ensembl'}, external_sets=sets)
    assert refused['status'] == 'needs_input', refused['receipt']['errors']
    [error] = refused['receipt']['errors']
    assert error['where'] == 'params.gene_id_namespace'
    assert error['hint'] == ('gene_id_namespace=ensembl was given; the registry declares ensembl_gene on every '
                             'gene set: give gene_id_namespace=ensembl_gene or leave it empty')
    assert not ws.store.read_receipt(refused['explain_run_id'])['steps']
