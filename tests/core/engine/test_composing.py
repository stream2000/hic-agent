"""C-COMP-5: composing by measure names builds the template those measures need.

Switches turn on only what a named measure sits under, presets apply with the caller's values winning, wrong names are
reported, plots are off by default, a measure's fixed parameters are what runs, switch order does not depend on the
hash seed, and the lab-standard chromosome defaults apply. Synthetic toy registry; plan only, nothing runs."""
import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from hicagent.chrom_scope import chrom_scope_lines, records, standard_default_lines
from hicagent.compiler import compile_query, parameter_default
from hicagent.composing import generate, request_of
from tests.helpers.engine import render_module, shipped_rules, toy_workspace


ROOT = Path(__file__).resolve().parents[3]
from tests.helpers.library import SET as ASSETS  # the library tree: core + lab + the test set
render = render_module()

@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('compose')
    before = os.getcwd()
    ws = toy_workspace(tmp)
    yield ws
    os.chdir(before)


def values(plan):
    return {v['name']: v for v in plan['how']['params']}


def measures(plan):
    return plan['composed']['measures']


def test_compose_refuses_a_bin_size_missing_from_a_family_input(ws):
    plan = ws.compose(['compartment_strength', 'decay_ratio'], params={'bin_size': 123456}, plan_only=True)
    assert plan['status'] == 'needs_input', plan['errors']
    resolutions = [e['where'] for e in plan['errors'] if 'resolution' in e['what']]
    assert any(where.startswith('inputs.decay_') for where in resolutions)
    assert not any(where.startswith('inputs.compartment_') for where in resolutions)


def test_composing_adds_what_the_named_measure_needs_and_asks_only_for_what_was_named():
    out = render.compose({'name': 'c1', 'question': 'loop count', 'measures': ['loop_count_change']})
    asked = out['query']['parameters']['measures']['default']
    assert out['added'] == ['reference_loops']
    assert 'loop_count_change' in asked and 'reference_loops' not in asked


def test_wrong_measure_names_are_reported_together_with_the_composition_not_started(ws):
    out = ws.compose(['no_such_measure', 'loop_count_change', 'also_missing'], plan_only=True)
    assert out['status'] == 'needs_input'
    assert {e['measure'] for e in out['errors']} == {'no_such_measure', 'also_missing'}


def test_composition_does_not_advertise_an_automatic_measure_whose_producer_is_pruned(ws):
    from hicagent.mcp_server import plan_page

    # the insulation caller alone: the DI-HMM reading computed beside it (lane C) runs in its own image, which a test host has no copy of
    plan = ws.compose(['boundary_consensus_retention'], plan_only=True, params={'boundary_callers': ['insulation']})
    assert plan['status'] == 'completed', plan['errors']
    receipt = ws.store.read_receipt(plan['run_id'])
    assert not any('.reference.' in step['id'] for step in receipt['expanded'])
    assert 'reference_boundaries' not in {m['measure'] for m in measures(plan)}
    assert 'set_retention/summary.tsv' not in {table for m in measures(plan) for table in m['tables']}
    assert not next(row for row in receipt['left_out_measures'] if row['measure'] == 'reference_boundaries')['produced']
    assert 'reference_boundaries |' not in plan_page(plan)

    run = ws.run_plan(plan['plan_id'])
    assert run['status'] == 'completed', run['errors']
    executed = ws.store.read_receipt(run['run_id'])
    assert not next(row for row in executed['left_out_measures'] if row['measure'] == 'reference_boundaries')['produced']
    assert any('not computed' in line and 'reference_boundaries' in line for line in run['cards'].splitlines())


def test_plan_with_no_checks_makes_no_claim_that_checks_passed(ws):
    from hicagent.mcp_server import plan_page

    plan = ws.compose(['boundary_consensus_retention'], plan_only=True)
    assert plan['status'] == 'completed', plan['errors']
    plan = dict(plan, checks=[])      # the page of a plan whose check list is empty
    assert not any(line.startswith('Checks:') and 'passed' in line for line in plan_page(plan).splitlines())


def test_condition_list_arguments_on_pages_take_condition_names(ws):
    from hicagent.mcp_server import plan_page

    wanted = ["compartment_switching", "compartment_strength", "compartment_contact_classes"]
    plan = ws.compose(wanted, plan_only=True)
    assert plan["status"] == "completed", plan["errors"]
    page = plan_page(plan)
    assert "pair_contrast/between.tsv" in page
    pages = [page, ws.find("compare the compartments of two conditions")["page"],
             json.dumps(ws.catalog("measures", family="compartment"), ensure_ascii=False),
             *(json.dumps(ws.describe(name), ensure_ascii=False) for name in (*wanted, "usage"))]
    condition_lists = [
        concept["name"] for concept in render.load_vocabulary()["concepts"]
        if concept.get("type") == "list[condition]"
    ]
    for name in condition_lists:
        assignment = rf"""\b{re.escape(name)}["']?\s*[:=]\s*(?:\[\s*)?["']?enabled\b"""
        assert not any(re.search(assignment, text.replace('\\"', '"')) for text in pages)

    for name in ("between_conditions", "condition_order"):
        example = re.search(rf"\b{name}=(\[[^\]\n]+\])", page)
        assert example is not None, f"the plan shows a table gated by {name} without an argument example"
        names = json.loads(example.group(1))
        assert len(names) == 2 and all("condition name" in name for name in names)


def test_plots_are_off_by_default_and_on_adds_only_plot_steps(ws):
    params = {'registered_positions': ['enabled']}
    off = ws.run('treatment-factor-comparison', params=params, plan_only=True)['plan']
    on = ws.run('treatment-factor-comparison', params={**params, 'plots': ['enabled']}, plan_only=True)['plan']
    added = [line for line in on if line not in off]
    assert not any('plot_' in line for line in off)
    assert added and all('plot_' in line for line in added), added
    assert [line for line in on if 'plot_' not in line] == off


def _steps(steps):
    for s in steps:
        if s.get('operator'):
            yield s
        yield from _steps(s.get('steps') or [])


def test_switch_order_does_not_depend_on_string_hashing():
    script = ("import json; from hicagent.library import load; from hicagent.finding import switches;"
              f"lib = load({str(ASSETS)!r});"
              "print(json.dumps({n: switches(q) for n, q in sorted(lib.queries.items())}))")
    orders = [subprocess.run([sys.executable, '-c', script], check=True, capture_output=True, text=True,
                             env=dict(os.environ, PYTHONHASHSEED=str(seed))).stdout for seed in (1, 2)]
    assert json.loads(orders[0]) == json.loads(orders[1])


def toy(chroms, defaults=None):
    sizes = {c: 1000 for c in chroms}
    sample = {'condition': 'A', 'files': {'mcool': {'resolutions': {25000: {'chromsizes': sizes}}}}}
    return SimpleNamespace(samples={'A': sample, 'B': dict(sample)}, defaults=defaults or {}, raw={'assembly': 'hg38'})


def spec_of(query, name='chroms'):
    return yaml.safe_load((ASSETS / 'queries' / query / 'query.yaml').read_text())['parameters'][name]


def test_the_domain_question_takes_every_registered_chromosome_but_chrY_and_chrM():
    spec = spec_of('compartment-stratified-domains')
    got = parameter_default(SimpleNamespace(references={}, rules=shipped_rules()), toy(['chr1', 'chr2', 'chrX', 'chrY', 'chrM']), 'chroms', spec, {})
    assert got == (['chr1', 'chr2', 'chrX'], 'data')
    # the registry spells them 1, X, Y, MT: the same chromosomes are left out
    assert parameter_default(SimpleNamespace(references={}, rules=shipped_rules()), toy(['1', '2', 'X', 'Y', 'MT']), 'chroms', spec, {})[0] == ['1', '2', 'X']


def test_unplaced_and_alternative_contigs_are_not_chromosomes_of_an_all_but_chrY_chrM_default():
    spec = spec_of('compartment-stratified-domains')
    names = ['chr1', 'chr2', 'chrX', 'chrY', 'chrM', 'chrUn_gl000220', 'chr6_ssto_hap7', 'chr1_KI270706v1_random']
    assert parameter_default(SimpleNamespace(references={}, rules=shipped_rules()), toy(names), 'chroms', spec, {})[0] == ['chr1', 'chr2', 'chrX']
    # with the assembly's own table the primary chromosomes are those it lists (chrEBV, a decoy sequence, is not one)
    library = SimpleNamespace(references={'hg38': {'chroms': ['chr1', 'chr2', 'chrX', 'chrY', 'chrM']}}, rules=shipped_rules())
    assert parameter_default(library, toy([*names, 'chrEBV']), 'chroms', spec, {})[0] == ['chr1', 'chr2', 'chrX']


def test_the_boundary_classes_and_the_drf_regions_take_the_autosomes_as_the_authors_did():
    for name in ('boundary-multifactor-enrichment', 'reference-drf-segments'):
        got = parameter_default(SimpleNamespace(references={}, rules=shipped_rules()), toy(['chr1', 'chr19', 'chrX', 'chrY', 'chrM', 'chrUn_gl000220']), 'chroms',
                                spec_of(name), {})
        assert got == (['chr1', 'chr19'], 'data')


def test_the_datasets_own_chroms_still_win():
    spec = spec_of('compartment-stratified-domains')
    assert parameter_default(SimpleNamespace(references={}, rules=shipped_rules()), toy(['chr1', 'chrX'], {'chroms': ['chr1']}), 'chroms', spec, {}) == (['chr1'], 'dataset')


def test_the_default_is_said_with_its_rule_and_a_narrower_call_keeps_the_excluded_note():
    line, = standard_default_lines([{'param': 'chroms', 'value': ['chr1', 'chr2', 'chrX'], 'name': 'Published CustardPy standard (Nakato et al. 2023 Fig. 6)',
                                     'rule': 'every chromosome but chrY and chrM', 'source': 'the authors saved chrX classes'}])
    assert 'chr1, chr2, chrX' in line
    sets = [{'input': 'fixed_tads', 'set': 'tads', 'type': 'tad_set', 'counts': {'chr1': 4, 'chrX': 3}}]
    row, = records({'chroms': ['chr1']}, sets, ['chr1', 'chrX'])
    assert 'excluded_by_chroms' in chrom_scope_lines([row])[0]
    assert records({'chroms': ['chr1', 'chrX']}, sets, ['chr1', 'chrX']) == []


def test_the_dots_view_can_be_set_and_requires_a_registered_arm_table(ws, monkeypatch):
    measure = 'loop_count_per_sample'
    lib = ws.library()
    flow = generate(lib, request_of([measure]))['flow']
    call = {'registered_sample_loops': [], 'hiccups_sample_loops': []}
    for params, want in [({}, 'chrom'), ({'view': 'arms'}, 'arms')]:
        plan = compile_query(lib, ws.dataset, ws.store, copy.deepcopy(flow), {**call, **params})
        assert not plan['errors'], plan['errors']
        steps = list(_steps(plan['steps']))
        for operator in ('expected', 'call_loops'):
            selected = [s for s in steps if s['operator'] == operator]
            assert selected and {s['params']['view'] for s in selected} == {want}
        assert any(r['id'] == f'{measure}[view="{want}"]' for r in plan['how']['measure_recipes'])

    monkeypatch.delitem(lib.references['synth1'], 'arms')
    refused = compile_query(lib, ws.dataset, ws.store, flow, {**call, 'view': 'arms'})
    assert any(e.get('assembly') == 'synth1' and e.get('track') == 'arms'
               and 'arm table' in e['what'] for e in refused['errors']), refused['errors']


def test_the_domain_overlap_threshold_is_forwarded_and_names_the_recipe(ws):
    measure = 'domain_retention_overlap'
    lib = ws.library()
    flow = generate(lib, request_of([measure]))['flow']
    for params, want in [({}, 0.9), ({'overlap_fraction': 0.8}, 0.8)]:
        plan = compile_query(lib, ws.dataset, ws.store, copy.deepcopy(flow), params)
        assert not plan['errors'], plan['errors']
        steps = [s for s in _steps(plan['steps']) if s['operator'] == 'domain_pair_retention']
        assert steps and {s['params']['overlap_fraction'] for s in steps} == {want}
        ids = [r['id'] for r in plan['how']['measure_recipes'] if r['measure'] == measure]
        assert ids and all(f'overlap_fraction={want}' in i for i in ids)


def test_a_mixed_composition_records_the_dots_view_under_the_loop_recipe(ws):
    measure = 'loop_count_per_sample'
    plan = ws.compose([measure, 'compartment_strength'], plan_only=True,
                      params={'loop_view': 'arms', 'compartment_view': 'chrom'})
    assert plan['status'] == 'completed', plan.get('errors')
    assert any(r['id'] == f'{measure}[view="arms"]' for r in plan['how']['measure_recipes'])


def test_view_dependent_loop_callers_follow_their_branch_in_a_mixed_composition(tmp_path, monkeypatch):
    import cooler
    import numpy as np
    import pandas as pd

    from hicagent.schema import sha256_file
    from tests.helpers.external_sets import declaration

    path = tmp_path / 'maps.mcool'
    chromsizes = {'chrA': 20_000_000, 'chrB': 16_000_000}
    for size in (5_000, 10_000, 25_000):
        bins = pd.concat([pd.DataFrame(dict(chrom=chrom, start=np.arange(0, length, size)))
                          for chrom, length in chromsizes.items()], ignore_index=True)
        bins['end'], bins['weight'] = bins.start + size, 1.0
        index = np.arange(len(bins))
        pixels = pd.DataFrame(dict(bin1_id=index, bin2_id=index, count=10))
        cooler.create_cooler(f'{path}::/resolutions/{size}', bins, pixels, ordered=True)
    mcool = dict(path=str(path), sha256=sha256_file(path), size=path.stat().st_size,
                 mtime_ns=path.stat().st_mtime_ns,
                 resolutions={size: dict(chromsizes=chromsizes, weight_columns=['weight'])
                              for size in (5_000, 10_000, 25_000)})

    def change(raw):
        raw['defaults']['bin_size'] = 25_000
        for sample in raw['samples'].values():
            sample['files']['mcool'] = mcool

    domains = tmp_path / 'domains.bed'
    domains.write_text('chrA\t1000000\t2000000\n')
    with monkeypatch.context() as cwd:
        cwd.chdir(tmp_path)
        workspace = toy_workspace(tmp_path, change)
        measures = ['domain_strength', 'loop_strength', 'loop_count_per_sample']
        params = dict(bin_size=25_000, loop_domain_positions=['enabled'], loop_domain_sets=['domains'],
                      anchor_sets=[], registered_sample_loops=[])
        external = {'domains': declaration(domains, 'tad_set', 'boundary_table', 'synth1')}
        default = workspace.compose(measures, params=params, external_sets=external, plan_only=True)
        assert default['status'] == 'completed', default['errors']
        assert any('.corner_calls.loops = call_loops(' in step for step in default['plan'])
        assert any('positions.pooled.loops = hiccups_loops(' in step for step in default['plan'])
        assert any('.calls.hiccups = hiccups_loops(' in step for step in default['plan'])

        explicit = workspace.compose(measures, params={**params, 'reference_loop_caller': 'cooltools'},
                                     external_sets=external, plan_only=True)
        assert explicit['status'] == 'completed', explicit['errors']
        assert any('positions.pooled.loops = call_loops(' in step for step in explicit['plan'])
        assert any('.corner_calls.loops = call_loops(' in step for step in explicit['plan'])

        from hicagent.mcp_server import plan_page

        # rebalance_samples does not move the panel to another caller: every sample keeps its HiCCUPS call, the steps
        # of the others are the plan without the request, and the rebalanced sample's call reads its raw counts like
        # theirs (the rebalance feeds the steps that read weights, not the Juicer KR route)
        sample = next(iter(workspace.dataset.samples))
        monkeypatch.setitem(workspace.dataset.nan_weights, (sample, 25_000), ['weight'])
        rebalanced = workspace.compose(measures, params={**params, 'rebalance_samples': [sample]},
                                       external_sets=external, plan_only=True)
        assert rebalanced['status'] == 'completed', rebalanced['errors']
        calls = lambda plan: [step for step in plan['plan'] if '.calls.hiccups = hiccups_loops(' in step]
        assert calls(rebalanced) and calls(rebalanced) == calls(default)
        assert not any('.calls.calls = call_loops(' in step for step in rebalanced['plan'])
        assert any('positions.pooled.loops = hiccups_loops(' in step for step in rebalanced['plan'])
        basis, = [row['basis'] for row in rebalanced['how']['params'] if row['name'] == 'hiccups_cooler_loops']
        assert f'{sample} is in rebalance_samples' in basis and 'like every other sample' in basis
        assert 'Per-sample cooler HiCCUPS is off' not in plan_page(rebalanced)


def _mcool_panel(tmp_path, lacking=False):
    """A toy workspace whose samples share one .mcool with raw 5/10/25 kb layers; with lacking=True the first sample's
    file lacks the 10 kb layer. Returns (workspace, first sample, measure, params, callers)."""
    import cooler
    import numpy as np
    import pandas as pd

    from hicagent.schema import sha256_file

    path = tmp_path / 'maps.mcool'
    chromsizes = {'chrA': 20_000_000, 'chrB': 16_000_000}
    for size in (5_000, 10_000, 25_000):
        bins = pd.concat([pd.DataFrame(dict(chrom=chrom, start=np.arange(0, length, size)))
                          for chrom, length in chromsizes.items()], ignore_index=True)
        bins['end'], bins['weight'] = bins.start + size, 1.0
        index = np.arange(len(bins))
        pixels = pd.DataFrame(dict(bin1_id=index, bin2_id=index, count=10))
        cooler.create_cooler(f'{path}::/resolutions/{size}', bins, pixels, ordered=True)
    layers = {size: dict(chromsizes=chromsizes, weight_columns=['weight']) for size in (5_000, 10_000, 25_000)}
    mcool = dict(path=str(path), sha256=sha256_file(path), size=path.stat().st_size, mtime_ns=path.stat().st_mtime_ns)
    first = []

    def change(raw):
        raw['defaults']['bin_size'] = 25_000
        for name, sample in raw['samples'].items():
            first.append(name)
            has = {size: spec for size, spec in layers.items() if not (lacking and name == first[0] and size == 10_000)}
            sample['files']['mcool'] = {**mcool, 'resolutions': has}

    (tmp_path / 'ws').mkdir()
    workspace = toy_workspace(tmp_path / 'ws', change)
    sample = next(iter(workspace.dataset.samples))
    assert sample == first[0]
    measure = ['loop_count_per_sample']
    params = dict(bin_size=25_000, anchor_sets=[], registered_sample_loops=[])
    # the per-sample calling steps (a for_each: one plan line each); the pooled reference has its own HiCCUPS step
    callers = lambda plan: {'hiccups_loops': any('.calls.hiccups = hiccups_loops(' in step for step in plan['plan']),
                            'call_loops': any('.calls.calls = call_loops(' in step for step in plan['plan'])}
    return workspace, sample, measure, params, callers


def test_a_rebalanced_sample_keeps_the_panels_hiccups_route_and_a_same_depth_request_says_it_is_not_applied(
        tmp_path, monkeypatch):
    with monkeypatch.context() as cwd:
        cwd.chdir(tmp_path)
        everyone, sample, measure, params, callers = _mcool_panel(tmp_path)
        monkeypatch.setitem(everyone.dataset.nan_weights, (sample, 25_000), ['weight'])
        plain = everyone.compose(measure, params=params, plan_only=True)
        asked = everyone.compose(measure, params={**params, 'rebalance_samples': [sample]}, plan_only=True)
        for plan in (plain, asked):
            assert plan['status'] == 'completed', plan['errors']
            assert callers(plan) == {'hiccups_loops': True, 'call_loops': False}

        # an explicit same-depth request is not met by the full-depth HiCCUPS calls: the plan says so and how to get it
        seeded = everyone.compose(measure, params={**params, 'loop_depth_seeds': [0, 1, 2]}, plan_only=True)
        assert seeded['status'] == 'completed', seeded['errors']
        basis, = [row['basis'] for row in seeded['how']['params'] if row['name'] == 'hiccups_cooler_loops']
        assert 'same-depth request is not applied' in basis and 'hiccups_cooler_loops=[]' in basis
        # the route's basis says the Juicer pre heap is sized from each input, that a chromosome that does not fit is skipped and
        # stated on the cards, and that the plan cannot list them
        assert 'Java heap is sized from each input' in basis and 'is stated on the cards' in basis and 'cannot list them' in basis


def test_a_panel_that_cannot_take_the_hiccups_route_is_called_with_one_caller_and_says_which_sample_and_why(
        tmp_path, monkeypatch):
    from hicagent.mcp_server import plan_page

    with monkeypatch.context() as cwd:
        cwd.chdir(tmp_path)
        # one sample whose file lacks a layer: the whole panel falls back together, and the page names the sample,
        # the missing layers and the caller every sample then gets
        short, sample, measure, params, callers = _mcool_panel(tmp_path, lacking=True)
        monkeypatch.setitem(short.dataset.nan_weights, (sample, 25_000), ['weight'])
        plan = short.compose(measure, params={**params, 'rebalance_samples': [sample]}, plan_only=True)
        assert plan['status'] == 'completed', plan['errors']
        assert callers(plan) == {'hiccups_loops': False, 'call_loops': True}
        basis, = [row['basis'] for row in plan['how']['params'] if row['name'] == 'hiccups_cooler_loops']
        assert f'Reason: {sample} lacks the raw' in basis and 'one caller across the compared samples' in basis
        assert 'Rao 2014' in basis and 'is not checked at compile' in basis
        assert 'Rao 2014' in plan_page(plan)


def test_domain_rescaled_pileup_plot_uses_the_existing_matrices_on_request(ws):
    measures = ['domain_rescaled_pileup']
    default = ws.compose(measures, plan_only=True)
    enabled = ws.compose(measures, params={'plots': ['enabled']}, plan_only=True)
    for plan in (default, enabled):
        assert plan['status'] == 'completed', plan['errors']
    extra = [step for step in enabled['plan'] if step not in default['plan']]
    figure, = extra
    assert 'plot_domain_pileup(cells<-' in figure and 'pileup.pileups' in figure
    assert [step for step in enabled['plan'] if step != figure] == default['plan']


def test_pooled_dots_refuses_a_grid_without_a_default_kernel(ws):
    plan = ws.compose(['loop_strength'], params={'anchor_sets': [], 'reference_loop_caller': 'cooltools'},
                      plan_only=True)
    assert plan['status'] == 'needs_input'
    assert any(error['what'] == 'cooltools dots has no default kernel at the pooled reference resolution'
               and error['got'] == [50_000] for error in plan['errors']), plan['errors']


def test_site_pair_shift_controls_can_override_the_default(ws, tmp_path):
    from tests.helpers.external_sets import declaration

    sites = tmp_path / 'sites.bed'
    sites.write_text('chrA\t200000\t200100\nchrA\t400000\t400100\n')
    external = {'toy_sites': declaration(sites, type_='peak_set', adapter='peak_bed', assembly='synth1')}
    measure = 'site_pair_contacts'
    for params, want in [({}, 10), ({'shift_controls': 3}, 3)]:
        plan = ws.compose([measure], plan_only=True, params={'site_pair_sets': ['toy_sites'], **params},
                          external_sets=external)
        assert plan['status'] == 'completed', plan.get('errors')
        assert values(plan)['shift_controls']['value'] == want
        assert any(r['id'] == f'{measure}[shift_controls={want}]' for r in plan['how']['measure_recipes'])


def test_cis_only_oci_needs_a_cutoff_to_compile(ws):
    measure = ['local_distal_ratio']
    cis = {'oci_distal_scope': 'cis'}
    refused = ws.compose(measure, params=cis, plan_only=True)
    assert refused['status'] == 'needs_input'
    error, = refused['errors']
    assert error['where'].endswith('.local_distance_bp')
    assert '20000000' in error['hint'] and 'S1E–F' in error['hint']
    assert not ws.store.read_receipt(refused['run_id'])['steps']

    for params in ({}, {**cis, 'local_distance_bp': 20_000_000}):
        plan = ws.compose(measure, params=params, plan_only=True)
        assert plan['status'] == 'completed', plan.get('errors')


def test_contact_classes_read_distance_bands_only_when_a_call_gives_them(ws):
    """D3 follow-up: the banded saddle of compartment_contact_classes added a saddle pass per sample to every call;
    it is opt-in (distance_bands default []), and without it the plan is the one before D3."""
    measure = 'compartment_contact_classes'
    lib = ws.library()
    flow = generate(lib, request_of([measure]))['flow']
    banded = lambda plan: [s for s in _steps(plan['steps']) if s['operator'] == 'saddle' and s['params'].get('distance_bands')]
    plain = compile_query(lib, ws.dataset, ws.store, copy.deepcopy(flow), {})
    assert not plain['errors'], plain['errors']
    assert not banded(plain) and {r['name']: r for r in plain['how']['params']}['distance_bands']['value'] == []
    bands = [[0, 2000000], [2000000, -1]]
    asked = compile_query(lib, ws.dataset, ws.store, copy.deepcopy(flow), {'distance_bands': bands})
    assert not asked['errors'], asked['errors']
    assert banded(asked) and all(s['params']['distance_bands'] == bands for s in banded(asked))
    assert len(list(_steps(asked['steps']))) > len(list(_steps(plain['steps'])))


def test_loop_anchor_contacts_measure_each_coordinate_pair_once_and_keep_primary_links(ws, tmp_path):
    import pandas as pd

    from tests.helpers.external_sets import declaration

    loops = tmp_path / 'primary-loops.bedpe'
    coordinates = [
        (1_000_000, 1_400_000), (1_000_000, 1_800_000),
        (1_300_000, 1_500_000), (1_600_000, 1_800_000),
        (1_900_000, 4_000_000), (2_500_000, 4_100_000),
    ]
    loops.write_text(''.join(
        f'chrA\t{left}\t{left + 10_000}\tchrA\t{right}\t{right + 10_000}\n'
        for left, right in coordinates
    ))
    measure = 'loop_anchor_pair_contacts'
    plan = ws.compose([measure], params={'anchor_sets': ['primary'], 'chroms': ['chrA']},
                      external_sets={'primary': declaration(loops, assembly='synth1')}, plan_only=True)
    assert plan['status'] == 'completed', plan.get('errors')
    result = ws.run_plan(plan['plan_id'])
    assert result['status'] == 'completed', (result.get('errors'), result.get('failed_steps'))
    folder = Path(result['delivery_folder'])
    readings, = folder.glob('measure_loops/**/values.tsv')
    sample_means, = folder.glob('measure_loops/**/summary.tsv')
    table = pd.read_csv(readings, sep='\t')
    summary = pd.read_csv(sample_means, sep='\t')
    expected = {
        (1_000_000, 1_400_000, 1_500_000, 1),
        (1_000_000, 1_400_000, 4_000_000, 2),
        (1_000_000, 1_800_000, 4_000_000, 1),
        (1_300_000, 1_500_000, 1_800_000, 1),
        (1_300_000, 1_500_000, 4_000_000, 2),
        (1_300_000, 1_500_000, 4_100_000, 3),
        (1_600_000, 1_800_000, 4_000_000, 1),
        (1_600_000, 1_800_000, 4_100_000, 2),
        (1_900_000, 4_000_000, 4_100_000, 1),
    }
    assert set(table.metric) == {'center_oe'}
    for sample, pairs in table.groupby('sample'):
        columns = ['start1', 'primary_start2', 'start2', 'target_rank']
        assert set(pairs[columns].itertuples(index=False, name=None)) == expected
        distinct = pairs.drop_duplicates('feature_id').value.dropna()
        reading = summary.loc[summary['sample'].eq(sample)].iloc[0]
        assert reading.n_features == 8 and reading.n_eligible == len(distinct)
        assert reading.value == pytest.approx(distinct.mean())


@pytest.mark.parametrize("measure", ["compartment_switching", "pc1_correlation"])
def test_compartment_comparison_delivers_axis_orientation_of_the_tracks_it_compares(ws, measure):
    from hicagent.library import load
    from hicagent.planner.compose.lower import lower_measure_plan

    lib = load(ASSETS)
    flow = generate(lib, request_of([measure]))["flow"]
    lowered = lower_measure_plan(lib, flow)
    plan = compile_query(lib, ws.dataset, ws.store, flow, {"depth_seeds": [0, 1, 2]}, lowering=lowered)
    assert not plan["errors"], plan["errors"]
    refs = [port["from"] for port in plan["outputs"].values() if ".calls.orientation" in port["from"]]
    assert len(refs) == 4, refs
    assert any(item["table"] == "compartment_orientation/orientation.tsv" and "chosen_index" in item["columns"]
               for item in lowered.query["delivers"])


def test_compartment_composition_shares_the_orientation_table(ws):
    asked = ["pc1_correlation", "compartment_switching", "compartment_strength"]
    plan = ws.compose(asked, plan_only=True)
    assert plan["status"] == "completed", plan["errors"]
    table = "compartment_orientation/orientation.tsv"
    assert {row["measure"] for row in measures(plan) if table in row["tables"]} == set(asked[:2])


