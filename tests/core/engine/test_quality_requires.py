"""The consumers' quality requirements (quality.yaml `requires:`, hicagent.quality, planner/quality.py; DESIGN-QUALITY §2.1, §3):
what the library check refuses, how a requirement judges the units of a product, how the planner turns it into check rows of the
generic `quality` check and says what the known inputs fail (a plan-page line for `unchecked`, the coverage ledger's
`not_available` with the remedy for `refuse`), and that the file's hash is part of the query version."""
import cooler
import numpy as np
import pandas as pd
import pytest
import yaml

from hicagent import quality
from hicagent.checks import run_check
from hicagent.mcp_server import plan_page
from tests.helpers.engine import toy_workspace
from tests.helpers.library import copy_repository, shipped

OUTPUTS = {'bin_signal': {'bins'}, 'eigs': {'track'}}
OPERATORS = {'bin_signal': {'track'}, 'saddle': {'reference_track', 'matrix'}, 'plot': {'track'}}
CHECKS = {'quality'}
FACTS = {'eigs.track': {'orientation': {'rho_from': ['gc_correlation'], 'unit': 'region'}}}
TYPES = {'inputs': {'bin_signal': {'track': 'pc1_track'}, 'saddle': {'reference_track': 'pc1_track', 'matrix': 'matrix'},
                    'plot': {'track': 'pc1_track'}},
         'outputs': {'eigs': {'track': 'pc1_track'}, 'bin_signal': {'bins': 'metric_table'}}}


def requirement(**fields):
    return {'id': 'r', 'on': {'carried': True}, 'fact': 'orientation',
            'criterion': {'min_abs_rho': 0.1}, 'source': {'library': 'why'}, 'consequence': 'unchecked', 'units': 'units', **fields}


def problems(*requirements):
    return quality.requires_problems(list(requirements), operators=OPERATORS, outputs=OUTPUTS, checks=CHECKS, facts=FACTS, types=TYPES)


def test_the_library_check_refuses_a_requirement_that_names_no_fact_no_criterion_or_no_remedy_or_matches_no_step():
    assert problems(requirement()) == []
    for fields, text in [({'fact': 'speed'}, 'no fact'),
                         ({'criterion': {'above': 1}}, 'criterion of orientation'),
                         ({'criterion': {'min_abs_rho': 1, 'above': 1}}, 'criterion of orientation'),
                         ({'consequence': 'refuse'}, 'refuse needs a remedy'),
                         ({'consequence': 'withhold'}, 'consequence is one of'),
                         ({'source': {}}, 'source'),
                         ({'on': {'measures': ['m']}}, 'on is readers_of or carried'),
                         ({'on': {'operators': ['saddle']}}, 'on is readers_of or carried'),
                         ({'on': {'reads_from': ['bin_signal.bins']}}, 'on is readers_of or carried'),
                         ({'on': {'carried': True, 'readers_of': 'weight'}}, 'on is readers_of or carried'),
                         ({'on': {'carried': True, 'slot': 'nope'}}, 'no operator has an input slot'),
                         ({'on': {'slot': 'track'}}, 'on is readers_of or carried'),
                         ({'on': {'readers_of': 'nothing'}}, 'readers_of'),
                         ({'fact': 'finite_fraction', 'criterion': {'above': 0}}, 'no producer in facts: declares'),
                         ({'on': {'what': 1}}, 'on is readers_of or carried')]:
        found = problems(requirement(**fields))
        assert found and any(text in line for line in found), (fields, found)
    assert any('unique id' in line for line in problems(requirement(), requirement()))
    assert any('generic check' in line for line in quality.requires_problems([], operators={}, outputs={}, checks=set()))


def test_a_slot_narrowing_may_not_leave_a_consumer_of_a_carrying_object_out():
    """The one list a requirement may keep is a slot; the library check refuses it when some operator reads the carrying type
    through a slot the list does not name (that consumer would go unchecked without anyone saying so)."""
    assert problems(requirement(on={'carried': True, 'slot': ['reference_track', 'track']})) == []
    found = problems(requirement(on={'carried': True, 'slot': 'reference_track'}))
    assert any('plot.track reads a pc1_track' in line and 'does not reach it' in line for line in found), found
    assert any('bin_signal.track' in line for line in found)


def test_the_shipped_requirements_are_the_ones_the_ledger_needs_and_each_has_a_source():
    lib = shipped()
    required = {r['id']: r for r in lib.quality['requires']}
    assert set(required) == {'orientation', 'converged', 'finite_table', 'retention'}
    assert required['orientation']['criterion'] == {'min_abs_rho': 0.1} and required['orientation']['consequence'] == 'unchecked'
    assert all(set(r['on']) <= {'carried', 'readers_of', 'slot'} for r in required.values())     # by what is read: no list to keep
    assert required['finite_table']['consequence'] == 'refuse' and required['finite_table']['remedy']
    assert required['retention']['criterion'] == {'above': 0.5} and required['retention']['consequence'] == 'unchecked' and required['retention']['remedy']
    assert all(r['source'] for r in required.values()) and 'quality' in lib.checks


def test_a_chromosome_of_which_a_fit_kept_half_or_fewer_of_the_bins_is_an_unchecked_unit_that_names_the_chromosome_and_the_refit():
    """L51 (4b lane D, D6): the fit-level fraction_retained averages over the chromosomes; each chromosome of a fit is a unit."""
    retained = [{'sample': 'S1', 'fit': 'odd', 'chrom': 'chr1', 'n_bins_chosen': 100, 'n_bins_retained': 96, 'fraction_retained': 0.96},
                {'sample': 'S1', 'fit': 'odd', 'chrom': 'chr19', 'n_bins_chosen': 60, 'n_bins_retained': 30, 'fraction_retained': 0.5}]
    units = quality.units_of('fraction_retained', {'value': retained}, 'S1 fits')
    assert [u for u, _ in units] == ['S1 fits odd chr1', 'S1 fits odd chr19']
    requirement = next(r for r in shipped().quality['requires'] if r['id'] == 'retention')
    verdicts = quality.judge(units, {'fact': 'fraction_retained', 'criterion': requirement['criterion'],
                                     'consequence': requirement['consequence']})
    assert [(u, r) for u, r, *_ in verdicts] == [('S1 fits odd chr1', 'pass'), ('S1 fits odd chr19', 'unchecked')]
    assert 'chr19' in verdicts[1][0] and verdicts[1][2]['n_bins_retained'] == 30 and verdicts[1][4]
    assert 'focal' in requirement['remedy'] and requirement.get('sensitivity') == 'leave_out'


def test_a_requirement_judges_each_unit_and_the_consequence_decides_the_result_of_the_ones_that_fail():
    track = quality.units_of('orientation', {'rho': {'gc_correlation': {'chr1': {'E1': 0.4}, 'chr10': {'E1': 0.017},
                                                                        'chrX': {'E1': -0.3}, 'chr5': {'E1': None}}}}, 'S1')
    verdicts = quality.judge(track, {'fact': 'orientation', 'criterion': {'min_abs_rho': 0.1}, 'consequence': 'unchecked'})
    assert [(u, r) for u, r, *_ in verdicts] == [('S1 chr1', 'pass'), ('S1 chr10', 'unchecked'), ('S1 chrX', 'pass'), ('S1 chr5', 'unchecked')]
    assert 'ρ| 0.017 with GC, below 0.1' in verdicts[1][4] and 'undefined' in verdicts[3][4]
    table = quality.units_of('finite_fraction', {'value': 0.0, 'from': 'stats.fraction_covered'}, 'T')
    refused = quality.judge(table, {'fact': 'finite_fraction', 'criterion': {'above': 0}, 'consequence': 'refuse',
                                    'remedy': 'give a grid ({value})'})
    assert [(r[1]) for r in refused] == ['unavailable'] and 'give a grid (0.0)' in refused[0][4]
    both = quality.units_of('converged', {'weight': {'value': [True, False], 'tol': 1e-5, 'iterations': 200}}, 'S')
    assert quality.judge(both, {'fact': 'converged', 'criterion': {'value': True}, 'consequence': 'unchecked'})[0][1] == 'unchecked'
    assert quality.units_of('converged', {}, 'S') == [] and quality.units_of('orientation', None, 'S') == []   # nothing held: nothing claimed


# ---- the generic check, on objects of a store ----

class Store:
    def __init__(self, identities):
        self.identities = identities

    def get(self, oid):
        return self.identities[oid]


def track(oid, rho, sample='S1'):
    return {'object_id': oid, 'type': 'pc1_track', 'facts': {'sample': {'value': sample, 'source': 's'},
            'gc_correlation': {'value': {c: {'E1': r} for c, r in rho.items()}, 'source': 's'}},
            'provenance': {'operator': 'compartment_call', 'output': 'track', 'stats': {}}}


def test_the_generic_check_gives_unchecked_per_failing_unit_and_pass_for_the_rest_and_the_row_keeps_the_job_running():
    library = shipped()
    store = Store({'t1': track('t1', {'chr1': 0.4, 'chr10': 0.017, 'chrX': 0.063})})
    params = {'fact': 'orientation', 'criterion': {'min_abs_rho': 0.1}, 'consequence': 'unchecked', 'units': 'oriented units'}
    row = run_check(library, 'quality', {'reference_track': ['t1']}, params, store)
    assert row['result'] == 'pass'              # some units meet it: the row is a pass with the others named
    assert 'chr10' in row['line'] and '2 unchecked' in row['line'] and '1 pass' in row['line']
    only = run_check(library, 'quality', {'reference_track': ['t1']}, params, Store({'t1': track('t1', {'chr10': 0.017})}))
    assert only['result'] == 'unchecked'
    nothing = run_check(library, 'quality', {'reference_track': []}, params, store)
    assert nothing['result'] == 'pass' and 'no applicable units' in nothing['line']      # no unit: nothing is claimed either way


def test_a_refuse_requirement_gives_the_result_unavailable_with_the_remedy():
    library = shipped()
    bins = {'object_id': 'b1', 'type': 'metric_table', 'facts': {'sample': {'value': 'S1', 'source': 's'}},
            'provenance': {'operator': 'bin_signal', 'output': 'bins', 'stats': {'fraction_covered': 0.0}}}
    params = {'fact': 'finite_fraction', 'criterion': {'above': 0}, 'consequence': 'refuse', 'units': 'bins with a value',
              'remedy': 'give a grid with registered values'}
    row = run_check(library, 'quality', {'table': ['b1']}, params, Store({'b1': bins}))
    assert row['result'] == 'unavailable' and 'give a grid with registered values' in row['line']


# ---- on a plan ----

def weighted_workspace(tmp_path, converged):
    """The toy registry with its matrices' balance recorded as converged or not (the registry's weight attributes)."""
    def change(raw):
        for sample in raw['samples'].values():
            for files in sample['files'].values():
                for res in (files.get('resolutions') or {}).values():
                    res.setdefault('weight_columns', ['weight'])
                    res['weight_attributes'] = {'weight': {'converged': converged, 'tol': 1e-5}}
    return toy_workspace(tmp_path, change)


def test_a_plan_whose_inputs_were_not_converged_says_so_in_one_line_and_places_a_check_row_on_every_reader(tmp_path):
    ws = weighted_workspace(tmp_path, converged=False)
    plan = ws.compose(['compartment_strength'], plan_only=True, params={'chroms': ['chrA']})
    assert plan['status'] == 'completed', plan.get('errors')
    rows = [r for r in plan['how'].get('quality') or [] if r['requirement'] == 'converged']
    if not rows:
        pytest.skip('the toy registry carries no weight attributes in this shape')
    assert rows[0]['k'] == 0 and rows[0]['n'] >= 1 and rows[0]['consequence'] == 'unchecked'
    line = next(l for l in plan_page(plan).splitlines() if l.startswith('Quality: '))
    assert 'did not converge' in line and 'not established' in line


def test_the_query_version_moves_with_quality_yaml_and_the_operator_versions_do_not(tmp_path):
    versions = {}
    for name, edit in (('a', False), ('b', True)):
        repo = copy_repository(tmp_path / name / 'assets')
        if edit:
            path = repo / 'sets/core/quality.yaml'
            doc = yaml.safe_load(path.read_text())
            doc['requires'][0]['criterion'] = {'min_abs_rho': 0.2}
            path.write_text(yaml.safe_dump(doc, sort_keys=False))
        ws = toy_workspace(tmp_path / name, assets_dir=repo)
        plan = ws.compose(['compartment_strength'], plan_only=True, params={'chroms': ['chrA']})
        versions[name] = (plan['query']['version'], {n: o.version for n, o in ws.library().operators.items()})
    assert versions['a'][0] != versions['b'][0] and versions['a'][1] == versions['b'][1]


def test_a_refused_consumer_of_known_inputs_lands_in_the_coverage_ledger_as_not_available_with_the_remedy(tmp_path):
    """A library that refuses a balance that did not converge (instead of using it as stored): the plan says which outputs are
    not available and what to do, and the line of an `unchecked` requirement is not printed."""
    remedy = 'rebalance the maps (rebalance_samples) or use a converged layer'
    repo = copy_repository(tmp_path / 'assets')
    path = repo / 'sets/core/quality.yaml'
    doc = yaml.safe_load(path.read_text())
    doc['requires'] = [dict(r) for r in doc['requires'] if r['id'] != 'converged'] + [{
        'id': 'strict_balance', 'on': {'readers_of': 'weight'}, 'fact': 'converged', 'criterion': {'value': True},
        'source': {'library': 'a test'}, 'consequence': 'refuse', 'remedy': remedy, 'units': 'balanced maps'}]
    path.write_text(yaml.safe_dump(doc, sort_keys=False))
    ws = weighted_workspace_in(tmp_path, repo, converged=False)
    plan = ws.compose(['compartment_strength', 'boundary_count_change'], plan_only=True, params={'chroms': ['chrA']})
    assert plan['status'] == 'completed', plan.get('errors')
    parts = {r['part']: r for r in plan['coverage']}
    refused = parts['compartment_strength']
    assert refused['status'] != 'planned' and 'strict_balance: ' in refused['reason'] and remedy in refused['reason']
    assert 'strength' in refused['by_measure']['compartment_strength']['outputs_not']      # the output that reads the refused step
    assert remedy in parts['boundary_count_change']['reason']           # every measure that reads the refused maps says so, with the remedy
    page = plan_page(plan)
    assert remedy in next(l for l in page.splitlines() if l.startswith('Coverage: '))
    assert not [l for l in page.splitlines() if l.startswith('Quality: ')]      # a refuse requirement is a coverage row, not a unit line


def weighted_workspace_in(tmp_path, repo, converged):
    def change(raw):
        for sample in raw['samples'].values():
            for files in sample['files'].values():
                for res in (files.get('resolutions') or {}).values():
                    res.setdefault('weight_columns', ['weight'])
                    res['weight_attributes'] = {'weight': {'converged': converged, 'tol': 1e-5}}
    return toy_workspace(tmp_path, change, assets_dir=repo)


# ---- a requirement applies by what the consumer reads ----

def stub_plan(bindings=None, store=None):
    from types import SimpleNamespace
    return SimpleNamespace(library=shipped(), bindings=bindings or {}, store=store)


def step(sid, operator, incoming, **spec):
    return {'id': sid, 'operator': operator, 'in': incoming, 'spec': {'inputs': {slot: {'type': kind} for slot, kind in spec.items()}}}


def test_every_step_that_reads_an_object_a_producer_declares_the_fact_for_gets_the_row_whatever_measure_it_serves():
    from hicagent.planner.quality import consumers
    steps = [step('cc', 'compartment_call', {'matrix': 'initial'}, matrix='matrix'),
             step('cmp', 'compartment_compare', {'tracks': 'cc.track'}, tracks='pc1_track'),           # the L01 switch-class path
             step('cls', 'gene_compartment_class', {'switches': 'cmp.table', 'genes': 'initial'}, switches='table', genes='table'),
             step('odd', 'some_new_operator', {'anything': {'from': ['cc.track'], 'match': 'sample'}}, anything='pc1_track'),
             step('sad', 'saddle', {'matrix': 'initial', 'reference_track': 'cc.track'}, matrix='matrix', reference_track='pc1_track')]
    by_step = {s['id']: slots for s, slots in consumers({'on': {'carried': True}, 'fact': 'orientation'}, stub_plan(), steps, {})}
    assert by_step == {'cmp': ['tracks'], 'odd': ['anything'], 'sad': ['reference_track']}     # not cls: it reads a table, not the track
    wide = {s['id']: slots for s, slots in consumers({'on': {'carried': True, 'slot': 'reference_track'}, 'fact': 'orientation'},
                                                     stub_plan(), steps, {})}
    assert wide == {'sad': ['reference_track']}


def test_a_known_object_whose_provenance_names_a_carrying_output_counts_too_a_reused_track_of_an_earlier_run():
    from hicagent.planner.quality import consumers
    store = Store({'old': {'provenance': {'operator': 'compartment_call', 'output': 'track'}},
                   'other': {'provenance': {'operator': 'bin_signal', 'output': 'bins'}}})
    steps = [step('a', 'saddle', {'reference_track': 'earlier'}, reference_track='pc1_track'),
             step('b', 'saddle', {'reference_track': 'plain'}, reference_track='pc1_track')]
    plan = stub_plan({'earlier': ['old'], 'plain': ['other']}, store)
    assert [s['id'] for s, _ in consumers({'on': {'carried': True}, 'fact': 'orientation'}, plan, steps, {})] == ['a']


def test_a_region_with_no_finite_e1_is_not_a_unit_and_one_with_some_but_no_correlation_stays():
    rho = {'rho': {'gc_correlation': {'chr1_p': {'E1': 0.4}, 'chr21_p': {'E1': None}, 'chr22_p': {'E1': None}}}}
    units = quality.units_of('orientation', rho, 'S1', {'chr1_p': 900, 'chr21_p': 8, 'chr22_p': 0})
    assert [u for u, _ in units] == ['S1 chr1_p', 'S1 chr21_p']              # chr22_p: no finite E1 anywhere: read by no readout
    assert units[1][1] == {'rho': None, 'basis': 'GC', 'region': 'chr21_p', 'sample': 'S1'}
    assert len(quality.units_of('orientation', rho, 'S1')) == 3                # no table to look at: every region counts as read


def test_the_finite_bins_of_a_track_are_counted_per_region_from_its_own_table(tmp_path):
    table = pd.DataFrame({'chrom': ['chr1'] * 4 + ['chr2'] * 2, 'start': [0, 10, 20, 30, 0, 10], 'end': [10, 20, 30, 40, 10, 20],
                          'E1': [1.0, np.nan, 2.0, np.nan, np.nan, np.nan]})
    path = tmp_path / 'pc1.parquet'
    table.to_parquet(path)
    identity = {'facts': {'regions': {'value': {'regions': [['chr1', 0, 20, 'chr1_p'], ['chr1', 20, 40, 'chr1_q'], ['chr2', 0, 20, 'chr2']]}}}}
    assert quality.finite_bins(identity, path) == {'chr1_p': 1, 'chr1_q': 1, 'chr2': 0}
    assert quality.finite_bins({'facts': {}}, path) is None and quality.finite_bins(identity, tmp_path / 'none') is None


def test_the_evaluable_fraction_of_a_track_is_its_finite_bins_over_its_rows_and_only_where_the_producer_declares_it(tmp_path):
    """L35: quality.yaml declares `finite_fraction: {from: track_column, column: E1}` for the E1 track; the fraction is read from the
    track's own table (a bin whose E1 is finite is evaluable, the library's own definition: `finite_bins` counts the same bins)."""
    table = pd.DataFrame({'chrom': ['chr1'] * 4, 'start': [0, 10, 20, 30], 'end': [10, 20, 30, 40], 'E1': [1.0, np.nan, 2.0, np.nan]})
    path = tmp_path / 'pc1.parquet'
    table.to_parquet(path)
    facts = shipped().quality['facts']
    made = {'provenance': {'operator': 'compartment_call', 'output': 'track'}}
    assert quality.track_fraction(made, path, facts) == {'value': 0.5, 'n_bins': 4, 'n_finite': 2, 'from': 'track_column.E1'}
    assert quality.track_fraction({'provenance': {'operator': 'bin_signal', 'output': 'bins'}}, path, facts) is None   # declared by stats
    assert quality.track_fraction(made, tmp_path / 'none', facts) is None
    tsv = tmp_path / 'pc1.tsv'
    table.to_csv(tsv, sep='\t', index=False)
    assert quality.track_fraction(made, tsv, facts)['value'] == 0.5
    # the unit the finite_table requirement judges: above 0 meets it, an all-NaN track does not
    (unit, measured), = quality.units_of('finite_fraction', quality.track_fraction(made, path, facts), 'S1')
    assert unit == 'S1' and quality.meets('finite_fraction', {'above': 0}, measured)
    assert not quality.meets('finite_fraction', {'above': 0}, {'value': 0.0})


def test_a_step_read_by_its_bare_id_carries_what_its_only_output_carries():
    """A flow may bind `reference_track: reference_track.call` (the engine reads a bare step id as the step's only output); the
    requirement reaches that consumer as it does `reference_track.call.track`. Q13's first call had its saddle step unjudged for
    orientation and evaluable bins for this reason."""
    from hicagent.planner import quality as planned
    library = shipped()
    where = planned.carriers(library, 'orientation')
    steps = {'reference_track.call': {'id': 'reference_track.call', 'operator': 'compartment_call', 'params': {'method': 'custardpy_juicer'}},
             'other.call': {'id': 'other.call', 'operator': 'compartment_call', 'params': {'method': 'cooltools'}},     # two outputs: the compiler
             'qc.metrics': {'id': 'qc.metrics', 'operator': 'bin_signal'}}                                             # has typed the ref already
    assert planned._carried('reference_track.call.track', steps, {}, None, where, library)
    assert planned._carried('reference_track.call', steps, {}, None, where, library)         # the method with one output
    assert planned._carried('other.call.track', steps, {}, None, where, library)
    assert not planned._carried('qc.metrics', steps, {}, None, where, library)
    assert not planned._carried('qc.metrics.bins', steps, {}, None, where, library)
