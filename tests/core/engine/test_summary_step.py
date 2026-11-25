"""The summary step of a measure (stage 3, S3-5; DESIGN-IMPL §2.1, §2.3.1): the composer emits `<measure>_summary` from a measure's
`summary:`, beside its verdict step, the planner binds the objects the quality rows judged as the `judged` slot, and the executor and
the reuse key read the `quality` pseudo-fact of those objects.

The shipped measures declare `summary:` (S3-6, S3-7); the few that do not (UNDECLARED, a track of positions) plan no step. The tests
below make a private copy of the asset repository in which compartment_strength declares the summary of these tests (its first reading
in the summary), and, for the case of a library that declares none, a copy with every `summary:` removed."""
import copy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from hicagent import quality
from hicagent.compiler import reuse_key
from tests.helpers.engine import toy_workspace
from tests.helpers.library import REPO, copy_repository, shipped
from tests.helpers.library_tree import ROOT

MEASURE = 'compartment_strength'
UNDECLARED = 'directionality_index'     # a measure whose shipped declaration has no `summary:`
TABLES = ['full.strength.pairs', 'full.strength.saddle.metrics', 'full.strength.saddle.regions']
OWN_TABLES = ['full.strength.saddle_own.metrics', 'full.strength.saddle_own.regions', 'full.strength.own_pairs']      # the own-E1 reading's, planned beside (4b A1; its per-chromosome strengths too, lane A 11-24)
# the second formula's and the paper's own classes (4b STRP): the classes tables, the sign saddle's strengths, and the two pair tables its verdicts read
CLASS_TABLES = ['full.strength.saddle.classes', 'full.strength.saddle_sign.classes', 'full.strength.saddle_sign.metrics',
                'full.strength.saddle_sign.regions', 'full.strength.product_pairs', 'full.strength.sign_pairs']
CHROMS = {'chroms': ['chrA']}      # the toy registry has no autosomes to default to
SUMMARY = {'rows': [
    {'table': 'saddle/strength.tsv', 'where': {'metric': 'compartment_strength'}, 'value': 'value', 'by': ['condition'],
     'label': 'strength per sample', 'note': 'the words of the card, not of the key'},
    {'reading': 'e1_grouping:own', 'table': 'saddle_own_e1/strength.tsv', 'where': {'metric': 'compartment_strength_own_e1'},
     'value': 'value', 'by': ['condition']},
    # the readings computed beside that 4b STRP added (the second formula, the paper's own classes): a reading beside needs a row
    {'reading': 'strength_formula:class_product', 'table': 'saddle/classes.tsv', 'where': {'region': 'genome'},
     'value': 'strength_product', 'by': ['condition']},
    {'reading': 'e1_grouping:sign', 'table': 'saddle_sign/classes.tsv', 'where': {'region': 'genome'},
     'value': 'strength_product', 'by': ['condition']}]}


def declare(repo, summary=SUMMARY, measure=MEASURE):
    """The measure of the private repository copy declares `summary:`; its readings' own `rows` move into it (one list, not two).
    The templates generated from the registry (queries/*/query.yaml) are rendered again, as the library check requires."""
    path = repo / 'sets/core/measures' / f'{measure}.yaml'
    doc = yaml.safe_load(path.read_text())
    for axis in doc['readings'].values():
        for option in axis['options']:
            option.pop('rows', None)
    doc['summary'] = copy.deepcopy(summary)
    path.write_text(yaml.safe_dump(doc, sort_keys=False, width=10 ** 6))
    render_queries(repo)


def render_command(repo, *flags):
    """The one command that regenerates the library's generated parts, the templates queries/*/query.yaml among them (and, with
    --check, checks them without writing): scripts/assets/render.py over an asset repository."""
    return subprocess.run([sys.executable, str(ROOT / 'scripts/assets/render.py'), *flags, '--repository', str(repo)],
                          capture_output=True, text=True, cwd=ROOT)


def render_queries(repo):
    """Write the templates generated from the registry again, as the library check requires after a measure changes."""
    done = render_command(repo)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.fixture(scope='module')
def repository(tmp_path_factory):
    """A private copy of the asset repository in which MEASURE declares `summary:` (rendered once; the tests that change another file copy it)."""
    repo = copy_repository(tmp_path_factory.mktemp('declared') / 'assets')
    declare(repo)
    return repo


def plan_of(tmp_path, measures=(MEASURE,), edit=None, base=None, parts=None, chroms=CHROMS, **params):
    """The receipt of a plan-only call on the toy registry over `base` (a repository copy; None: the shipped one), with `edit(repo)`
    applied to a private copy of it first."""
    repo = base or REPO
    tmp_path.mkdir(parents=True, exist_ok=True)
    if edit or base is None:
        repo = Path(shutil.copytree(repo, tmp_path / 'assets', ignore=shutil.ignore_patterns('deferred', '__pycache__', '.git')))
        if edit:
            edit(repo)
    ws = toy_workspace(tmp_path, assets_dir=repo)
    plan = ws.compose(list(measures), plan_only=True, params={**chroms, **params}, **({'parts': parts} if parts else {}))
    assert plan['status'] == 'completed', plan.get('errors')
    return {**plan, 'expanded': ws.store.read_receipt(plan['run_id'])['expanded']}


def steps_of(receipt):
    return {s['id']: s for s in receipt['expanded']}


@pytest.fixture(scope='module')
def declared(tmp_path_factory, repository):
    return plan_of(tmp_path_factory.mktemp('plan'), base=repository)


def param(plan, name):
    return next((row for row in plan['how']['params'] if row['name'] == name), None)


def refs(binding):
    from hicagent.compiler import input_refs
    return list(input_refs(binding))


def test_a_library_whose_measures_declare_no_summary_plans_no_summary_step_and_no_design_parameter(tmp_path):
    def strip(repo):
        for path in (repo / 'sets/core/measures').glob('*.yaml'):
            doc = yaml.safe_load(path.read_text())
            if doc.pop('summary', None) is not None:
                path.write_text(yaml.safe_dump(doc, sort_keys=False, width=10 ** 6))
        render_queries(repo)
    plan = plan_of(tmp_path, edit=strip)
    assert not [s for s in steps_of(plan) if s.endswith('_summary')]
    assert param(plan, 'comparison_design') is None and param(plan, 'comparison_test') is None   # nothing reads them: they are dropped


def test_a_measure_that_declares_summary_gets_its_step_beside_its_verdict_step_reading_its_tables_and_verdicts(declared):
    steps = steps_of(declared)
    step = steps[MEASURE + '_summary']
    assert step['operator'] == 'measure_summary'
    assert steps[MEASURE]['operator'] == 'pair_contrast'
    # its verdict step, and the readings' beside it: the own-E1 one (4b A1), the second formula and the paper's own classes (4b STRP)
    assert sorted(refs(step['in']['contrast'])) == sorted([MEASURE, MEASURE + '_own_e1', MEASURE + '_product_corners', MEASURE + '_product_sign'])
    # the tables it serves, of every type the slot takes (the pair table, and the saddle's own metrics and per-chromosome strengths:
    # types of another kind than metric_table, which the slot named before it took every table type)
    assert sorted(refs(step['in']['tables'])) == sorted(TABLES + OWN_TABLES + CLASS_TABLES)
    assert list(steps).index(MEASURE + '_summary') > list(steps).index(MEASURE)


def test_the_composed_template_has_the_summary_outputs_marked_and_in_no_entry_of_measure_outputs(repository, tmp_path):
    from hicagent.library import load
    from hicagent.library.sets import assemble_sources
    from hicagent.planner.compose import compose
    from tests.helpers.library_tree import TEST_SETS
    library = load(assemble_sources(repository, list(TEST_SETS), tmp_path / 'assets'))
    query = compose(library, {'measures': [MEASURE, 'boundary_count_change'], 'name': 'x', 'question': 'x'})['query']
    called = {MEASURE, 'boundary_count_change'}          # a measure the composer pulls in (the batch check's) may declare a summary too
    assert {k: v['summary_of'] for k, v in query['outputs'].items() if v.get('summary_of') in called} == {
        MEASURE + '_summary_levels': MEASURE, MEASURE + '_summary_contrasts': MEASURE,
        'boundary_count_change_summary_levels': 'boundary_count_change', 'boundary_count_change_summary_contrasts': 'boundary_count_change'}
    assert query['outputs'][MEASURE + '_summary_levels']['from'] == MEASURE + '_summary.levels'
    assert not [o for names in query['measure_outputs'].values() for o in names if 'summary' in o]
    assert query['parameters']['comparison_design']['type'] == 'mapping' and 'comparison_test' in query['parameters']
    # the step is built once, whatever else the call names
    ids = [s['id'] for s in query['steps'] if s.get('id', '').endswith('_summary')]
    assert sorted(i for i in ids if i[:-len('_summary')] in called) == sorted([MEASURE + '_summary', 'boundary_count_change_summary'])
    assert len(ids) == len(set(ids))


def test_the_declaration_goes_in_without_its_labels_and_the_design_test_and_reading_values_are_parameters(declared):
    params = steps_of(declared)[MEASURE + '_summary']['params']
    assert params['measure'] == MEASURE and params['unit'] == 'ratio (saddle strength)'
    rows = params['summary']['rows']
    assert not any({'label', 'note'} & set(r) for r in rows)
    assert [r['table'] for r in rows] == ['saddle/strength.tsv', 'saddle_own_e1/strength.tsv', 'saddle/classes.tsv', 'saddle_sign/classes.tsv']
    assert rows[1]['reading'] == 'e1_grouping:own'
    assert params['test'] == 'default' and params['reference_condition'] == 'Control'
    # the design rule's value (the registry's conditions, replicates, the floor of the exact test), written with the rule as its origin
    row = param(declared, 'comparison_design')
    assert params['design'] == row['value'] and row['origin'] == 'rule:design'
    [comparison] = row['value']['comparisons']
    assert (comparison['reference'], comparison['condition'], comparison['design']) == ('Control', 'Treatment', 'replicated')
    assert comparison['floor'] == pytest.approx(2 / 6)         # 2 against 2: C(4, 2) = 6 assignments
    # the template parameters the reading axes set, with the values the plan bound
    assert params['reading_values'] == {'orientation_track': param(declared, 'orientation_track')['value'],
                                        'saddle_groupings': param(declared, 'saddle_groupings')['value']}


def test_a_caller_given_design_and_test_are_kept(tmp_path, repository):
    design = {'comparisons': [{'reference': 'Control', 'condition': 'Treatment', 'design': 'replicated'}]}
    plan = plan_of(tmp_path, base=repository, comparison_design=design, comparison_test='rank_sum_samples')
    params = steps_of(plan)[MEASURE + '_summary']['params']
    assert params['design'] == design and params['test'] == 'rank_sum_samples'
    assert param(plan, 'comparison_design')['origin'] == 'caller'


def test_the_summary_step_follows_its_measure_in_what_the_call_asks_for(tmp_path, repository):
    plan = plan_of(tmp_path / 'both', base=repository, measures=(MEASURE, 'boundary_count_change'))
    assert MEASURE + '_summary' in steps_of(plan) and 'boundary_count_change_summary' in steps_of(plan)
    other = plan_of(tmp_path / 'other', base=repository, measures=('boundary_count_change',))
    assert 'boundary_count_change_summary' in steps_of(other) and MEASURE + '_summary' not in steps_of(other)


def test_the_summary_step_has_the_judged_slot_and_the_requirements_of_the_rows_placed_on_the_way_to_it(declared):
    step = steps_of(declared)[MEASURE + '_summary']
    requirements = {r['id']: r for r in step['params']['requirements']}
    assert list(requirements) == ['orientation', 'converged', 'finite_table']          # the library's order
    assert requirements['orientation'] == {'id': 'orientation', 'fact': 'orientation', 'criterion': {'min_abs_rho': 0.1},
                                           'consequence': 'unchecked', 'units': 'oriented units', 'sensitivity': 'leave_out'}
    assert requirements['converged']['sensitivity'] == 'leave_out'
    # what the consumers of the E1 track and of the balancing weights read, as references the plan already has
    judged = refs(step['in']['judged'])
    assert sorted(judged) == sorted(['reference_track.call.track', 'full.strength.own_e1.track', 'full.strength.sign_e1.track',
                                     'reference_matrices', 'reference_track.pooled.raw', 'matrices'])      # the own E1 tracks are judged beside the pooled one
    assert sorted(refs(step['in']['tables'])) == sorted(TABLES + OWN_TABLES + CLASS_TABLES) and not set(judged) & {MEASURE}


def test_the_summary_waits_for_the_rebalance_of_a_sample_and_judges_its_rebalanced_copy(tmp_path, repository):
    """Q06: the judged slot was bound to the stored matrices, so a stored balance that did not converge flagged every number of a
    sample the engine had rebalanced (and converged). The summary now waits for the same rebalance steps its consumers wait for
    (`in.converted`), and `bind_inputs` swaps the stored matrix for the rebalanced copy in every slot, `judged` too."""
    from hicagent.conversion import CONVERTED, is_rebalance
    plain = steps_of(plan_of(tmp_path / 'plain', base=repository))[MEASURE + '_summary']
    assert CONVERTED not in plain['in']
    asked = steps_of(plan_of(tmp_path / 'asked', base=repository, rebalance_samples=['C1']))
    summary = asked[MEASURE + '_summary']
    rebalances = {i for i in asked if is_rebalance(i)}
    waits = refs(summary['in'][CONVERTED])
    assert rebalances and waits and all(r.split('.')[0] in rebalances for r in waits)
    # it waits for rebalances its consumers wait for, so the stored matrices of the judged slot are the ones the swap replaces
    consumers = {r for i, s in asked.items() if i != MEASURE + '_summary' and isinstance(s.get('in'), dict)
                 for r in refs(s['in'].get(CONVERTED) or [])}
    assert set(waits) <= consumers


def test_a_criterion_change_changes_the_requirements_the_summary_carries(tmp_path, repository):
    def stricter(repo):
        path = repo / 'sets/core/quality.yaml'
        doc = yaml.safe_load(path.read_text())
        doc['requires'][0]['criterion'] = {'min_abs_rho': 0.2}
        path.write_text(yaml.safe_dump(doc, sort_keys=False))
    first = plan_of(tmp_path / 'a', base=repository)
    second = plan_of(tmp_path / 'b', base=repository, edit=stricter)
    one, two = (steps_of(p)[MEASURE + '_summary']['params']['requirements'] for p in (first, second))
    assert one != two and [r['id'] for r in one] == [r['id'] for r in two]
    assert next(r for r in two if r['id'] == 'orientation')['criterion'] == {'min_abs_rho': 0.2}


def test_a_library_with_no_requirements_gives_the_summary_no_judged_slot_and_no_requirements(tmp_path, repository):
    def none(repo):
        path = repo / 'sets/core/quality.yaml'
        doc = yaml.safe_load(path.read_text())
        doc['requires'] = []
        path.write_text(yaml.safe_dump(doc, sort_keys=False))
    step = steps_of(plan_of(tmp_path, base=repository, edit=none))[MEASURE + '_summary']
    assert not step['in'].get('judged') and step['params']['requirements'] == []


# ---- the pseudo-fact `quality` of a judged object, and the key that hashes it ----

class Store:
    def __init__(self, identities):
        self.identities = identities

    def get(self, oid):
        return self.identities[oid]

    def resolve(self, oid):
        from types import SimpleNamespace
        return SimpleNamespace(internal=None, path=None)


def track(rho, sample='S1', oid='t1'):
    return {'object_id': oid, 'type': 'pc1_track',
            'facts': {'sample': {'value': sample, 'source': 's'},
                      'gc_correlation': {'value': {c: {'E1': r} for c, r in rho.items()}, 'source': 's'}},
            'content': {'hash': 'h-' + oid, 'files': [{'path': 'data/t.parquet', 'hash': 'x'}]},
            'provenance': {'operator': 'compartment_call', 'output': 'track', 'stats': {}}}


REQUIREMENT = {'id': 'orientation', 'fact': 'orientation', 'criterion': {'min_abs_rho': 0.1}, 'consequence': 'unchecked',
               'units': 'oriented units'}


def test_the_quality_fact_of_an_object_is_the_requirements_verdict_per_unit_as_the_check_gives_them():
    store = Store({'t1': track({'chr1': 0.4, 'chr10': 0.017})})
    record = quality.object_record(shipped(), store, 't1', [REQUIREMENT])
    assert record == {'orientation': [['S1 chr1', 'pass', {'rho': 0.4, 'basis': 'GC', 'region': 'chr1', 'sample': 'S1'}],
                                      ['S1 chr10', 'unchecked', {'rho': 0.017, 'basis': 'GC', 'region': 'chr10', 'sample': 'S1'}]]}
    assert quality.object_record(shipped(), store, 't1', []) == {}
    # an object that holds no such fact has no units: nothing is claimed for it
    other = Store({'m': {'object_id': 'm', 'type': 'matrix', 'facts': {'sample': {'value': 'S2', 'source': 's'}}, 'provenance': {}}})
    assert quality.object_record(shipped(), other, 'm', [REQUIREMENT]) == {'orientation': []}


def test_the_quality_fact_of_an_e1_track_carries_its_evaluable_fraction_for_the_finite_table_requirement(tmp_path):
    import numpy as np
    import pandas as pd
    from types import SimpleNamespace
    path = tmp_path / 'track.parquet'
    pd.DataFrame({'E1': [1.0, np.nan, 2.0, np.nan]}).to_parquet(path)

    class Real(Store):
        def resolve(self, oid):
            return SimpleNamespace(internal=None, path=path)
    finite = {'id': 'finite_table', 'fact': 'finite_fraction', 'criterion': {'above': 0}, 'consequence': 'refuse', 'units': 'bins with a value'}
    record = quality.object_record(shipped(), Real({'t1': track({'chr1': 0.4})}), 't1', [finite])
    assert record == {'finite_table': [['S1', 'pass', {'value': 0.5, 'n_bins': 4, 'n_finite': 2, 'from': 'track_column.E1'}]]}


def key_of(requirements, rho, sample='S1', library=None):
    library = library or shipped()
    store = Store({'t1': track(rho, sample)})
    step = {'operator': 'measure_summary', 'version': 'v', 'code': 'c', 'runtime': 'r', 'execution': {'e': 1}, 'params': {'requirements': requirements},
            'spec': {'reads_facts': {'judged': ['sample', 'quality']}, 'inputs': {'judged': {'type': 'pc1_track'}}, 'params': {}}}
    return reuse_key(library, store, step, {'judged': ['t1']})


def test_the_reuse_key_hashes_the_quality_fact_so_a_criterion_or_a_measurement_that_changes_a_verdict_changes_the_key():
    base = key_of([REQUIREMENT], {'chr1': 0.4, 'chr10': 0.017})
    assert key_of([REQUIREMENT], {'chr1': 0.4, 'chr10': 0.017}) == base
    stricter = dict(REQUIREMENT, criterion={'min_abs_rho': 0.5})
    assert key_of([stricter], {'chr1': 0.4, 'chr10': 0.017}) != base          # the criterion moved a verdict (and the parameter)
    assert key_of([REQUIREMENT], {'chr1': 0.4, 'chr10': 0.2}) != base         # a unit that failed now passes
    assert key_of([REQUIREMENT], {'chr1': 0.41, 'chr10': 0.017}) != base      # the measurement is part of the record


# --- the scoped targets (`part_scopes`, DESIGN-IMPL §2.3): the how.targets rows with scoped tables, read by a summary step ----------------

def drop_region_counts_summary(repo):
    """region_contact_counts declares a summary of its own (4B-C3); a library where it declares none."""
    path = repo / 'sets/core/measures/region_contact_counts.yaml'
    doc = yaml.safe_load(path.read_text())
    doc.pop('summary')
    path.write_text(yaml.safe_dump(doc, sort_keys=False, width=10 ** 6))
    render_queries(repo)


def test_the_scoped_targets_of_the_parts_reach_the_summary_step_as_part_scopes_and_only_where_a_summary_reads_them(tmp_path):
    from hicagent.planner.part_targets import scopes_of
    # the rows of how.targets: a region and an element (its partners are not scoped), one unresolved, one with no scoped table
    rows = [{'part': 'the region', 'type': 'region', 'status': 'bound', 'resolved': {'intervals': ['chrA:0-1000']},
             'scoped': [{'measure': 'region_contact_counts', 'table': 'region_contact_counts/samples.tsv'},
                        {'measure': 'region_contact_counts', 'table': 'region_contact_counts/conditions.tsv'}]},
            {'part': 'the element', 'type': 'element', 'status': 'scoped', 'resolved': {'intervals': ['chrA:200-300'], 'partners': ['chrA:900-950']},
             'scoped': [{'measure': 'virtual_4c_profile', 'table': 'viewpoint_profile/observed.tsv'}]},
            {'part': 'unknown', 'type': 'element', 'status': 'unresolved', 'resolved': None, 'scoped': []},
            {'part': 'a contrast', 'type': 'contrast', 'status': 'bound', 'resolved': {'conditions': ['a', 'b']}, 'scoped': []}]
    assert scopes_of(rows) == [
        {'part': 'the region', 'type': 'region', 'measure': 'region_contact_counts', 'intervals': [['chrA', 0, 1000]]},
        {'part': 'the element', 'type': 'element', 'measure': 'virtual_4c_profile', 'intervals': [['chrA', 200, 300]]}]
    assert scopes_of([]) == scopes_of(None) == []
    # end to end: a measure that declares summary: and a region part naming it
    parts = [{'part': 'the region', 'measures': ['region_contact_counts'], 'target': {'type': 'region', 'region': 'chrA:0-1000'}}]
    plan = plan_of(tmp_path / 'with', measures=('region_contact_counts',), parts=parts, chroms={})
    step = steps_of(plan)['region_contact_counts_summary']
    assert step['params']['scopes'] == [{'part': 'the region', 'type': 'region', 'measure': 'region_contact_counts',
                                         'intervals': [['chrA', 0, 1000]]}]
    assert param(plan, 'part_scopes')['origin'] == 'rule:part_targets'
    # no summary step reads it: no such parameter, nothing else changes
    bare = copy_repository(tmp_path / 'bare' / 'assets')
    drop_region_counts_summary(bare)
    without = plan_of(tmp_path / 'without', measures=('region_contact_counts',), base=bare, parts=parts, chroms={})
    assert param(without, 'part_scopes') is None


# ---- the `tables` slot takes every table type, and the templates regenerate with the one command (S3-6a) ----

POSITIONAL = 'directionality_index'     # its served output is a di_track: a table of positions (chrom, start, end), no metric_table
POSITIONAL_SUMMARY = {'rows': [{'table': 'tracks/directionality_index.tsv', 'value': 'di', 'by': ['condition']}]}
TEMPLATED = 'reference_pc1'             # a pc1_track too, and named by three shipped templates (the toy data cannot plan it: no GC for synth1)
TEMPLATED_SUMMARY = {'rows': [{'table': 'reference_track/pc1.tsv', 'value': 'E1', 'by': ['sample']}]}


def declare_positional(repo):
    for measure, summary in ((POSITIONAL, POSITIONAL_SUMMARY), (TEMPLATED, TEMPLATED_SUMMARY)):
        path = repo / 'sets/core/measures' / f'{measure}.yaml'
        doc = yaml.safe_load(path.read_text())
        doc['summary'] = copy.deepcopy(summary)
        path.write_text(yaml.safe_dump(doc, sort_keys=False, width=10 ** 6))


def test_the_tables_slot_takes_the_types_that_declare_the_table_shape_and_no_hand_list_names_them():
    library = shipped()
    slot = library.operators['measure_summary'].spec['inputs']['tables']
    tables = {name for name, spec in library.types.items() if spec.get('shape') == 'table'}
    assert set(slot['type']) == tables and slot['shape'] == 'table'
    # the positional and the sample tables, the sets read as tables; not a matrix, a pointer, a report or a figure
    assert {'metric_table', 'compartment_pairs', 'di_track', 'pc1_track', 'feature_values', 'boundary_set'} <= tables
    assert not tables & {'matrix', 'hic_file', 'qc_report', 'figure'}
    assert library.operators['measure_summary'].spec['inputs']['contrast']['type'] == slot['type']
    # the operator's version covers the shape, not the list the sets around it give: the same version with and without the lab set
    from hicagent.library.load import operator_behaviour
    spec = library.operators['measure_summary'].spec
    assert 'type' not in operator_behaviour(spec)['inputs']['tables'] and operator_behaviour(spec)['inputs']['tables']['shape'] == 'table'
    # a slot that names a shape no type declares, and an output that names one, do not load
    from hicagent.library.load import expand_shapes
    with pytest.raises(ValueError, match='no type of the library declares'):
        expand_shapes({'inputs': {'t': {'shape': 'ledger'}}}, library.types)
    with pytest.raises(ValueError, match='one concrete type'):
        expand_shapes({'inputs': {}, 'outputs': {'t': {'shape': 'table'}}}, library.types)
    assert expand_shapes({'inputs': {'t': {'type': 'matrix'}}}, library.types) == {'inputs': {'t': {'type': 'matrix'}}}


def test_a_measure_with_a_positional_table_declares_summary_and_its_templates_regenerate_with_the_one_command(tmp_path):
    repo = copy_repository(tmp_path / 'declared' / 'assets')
    declare_positional(repo)
    queries = sorted(p.parent.name for p in (repo / 'sets').glob('*/queries/*/query.yaml')
                     if f'measure: {TEMPLATED}' in p.read_text().split('generated below')[0])
    assert len(queries) == 3, 'three templates name the measure'
    # the generated tail of every template that names it is now stale: the library check says so and writes nothing
    before = {p: p.read_text() for p in (repo / 'sets').glob('*/queries/*/query.yaml')}
    stale = render_command(repo, '--check')
    assert stale.returncode != 0 and 'differs from the generated text' in stale.stdout
    assert before == {p: p.read_text() for p in before}
    # the one command rewrites them, and only them
    done = render_command(repo)
    assert done.returncode == 0, done.stdout + done.stderr
    changed = {p.parent.name for p, text in before.items() if p.read_text() != text}
    assert changed == set(queries) and f'{len(changed)} file(s) rewritten' in done.stdout
    assert all(TEMPLATED + '_summary' in p.read_text() for p in before if p.parent.name in changed)
    # the library check passes (nothing differs from the generated text any more)
    assert render_command(repo, '--check').returncode == 0
    # the plan carries the positional table in `tables`: before the slot took every table type this list was empty
    plan = plan_of(tmp_path / 'plan', measures=(POSITIONAL,), base=repo)
    step = steps_of(plan)[POSITIONAL + '_summary']
    assert step['operator'] == 'measure_summary' and step['params']['summary']['rows'][0]['table'] == 'tracks/directionality_index.tsv'
    tables = refs(step['in']['tables'])
    assert tables and all('tracks' in t for t in tables), tables
    # no verdict step to compare conditions with: no control, design or test is read, so nothing is asked for them
    assert step['params'].get('reference_condition') is None and not step['params'].get('design'), step['params']
    assert step['params'].get('test') in (None, 'default')
    assert param(plan, 'comparison_design') is None and param(plan, 'comparison_test') is None


def test_a_measure_without_verdict_steps_gets_its_summary_on_a_dataset_of_one_condition(tmp_path):
    """There is no control to give with one condition, and the levels need none: the step is planned (a measure that compares
    conditions has its step left out, and the plan says it needs a second condition)."""
    def one_condition(raw):
        raw['samples'] = {name: raw['samples'][name] for name in ('C1', 'C2')}
        raw['conditions'] = {'Control': {'aliases': []}}
    repo = copy_repository(tmp_path / 'declared' / 'assets')
    declare_positional(repo)
    render_queries(repo)
    (tmp_path / 'one').mkdir()
    ws = toy_workspace(tmp_path / 'one', one_condition, assets_dir=repo)
    plan = ws.compose([POSITIONAL], plan_only=True, params=CHROMS)
    assert plan['status'] == 'completed', plan.get('errors')
    assert POSITIONAL + '_summary' in steps_of({**plan, 'expanded': ws.store.read_receipt(plan['run_id'])['expanded']})
    assert not [s for s in steps_of(plan_of(tmp_path / 'shipped', measures=(POSITIONAL,))) if s.endswith('_summary')]
