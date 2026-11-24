"""Typed targets of the caller's parts, stage 2.3b-a (planner/part_targets.py): the shape of a target, its resolution per
type against the dataset (coordinates by the region grammar and the chromosome lengths; names exactly, case-sensitive; the
registry's conditions, aliases and series; the registered external sets), `how.targets` and the coverage row. Nothing is
bound yet: a resolved target changes no step, value or reuse key. Toy registry; outcomes only (statuses, intervals)."""
import pytest

from hicagent.planner import coverage, part_targets
from tests.helpers.engine import toy_workspace


def gene_table(tmp_path, rows, header='chrom\tstart\tend\tname\talias'):
    path = tmp_path / 'genes.tsv'
    path.write_text(header + '\n' + '\n'.join('\t'.join(map(str, r)) for r in rows) + '\n')
    return path


def declare(ws, path, name='genes', **options):
    ws.dataset.external_sets[name] = {'type': 'gene_set', 'adapter': 'gene_bed', 'declare': {}, 'file': {'path': str(path)},
                                      'options': {'header': True, **options}}


def resolved(ws, target, part='the part'):
    [row] = part_targets.resolve([{'part': part, 'measures': [], 'target': target}], ws.dataset)
    return row


@pytest.fixture
def ws(tmp_path):
    return toy_workspace(tmp_path, lambda raw: raw['conditions']['Treatment'].update(aliases=['drug']))


# ---- the shape ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('target', [
    {'type': 'region'}, {'type': 'region', 'region': 5}, {'type': 'domain'}, {'type': 'element'}, {'type': 'nothing'},
    {'type': 'contrast', 'conditions': ['a']}, {'type': 'contrast', 'conditions': 'ab'}, {'type': 'features', 'sets': []},
    {'type': 'region', 'region': 'chrA', 'name': 'x'}, {'type': 'element', 'name': 'X', 'partners': [{'what': 'Y'}]},
    {'type': 'element', 'name': 'X', 'partners': []}, 'region', None])
def test_a_target_of_the_wrong_shape_is_a_call_error(target):
    with pytest.raises(ValueError, match='parts is a list'):
        coverage.check_parts([{'part': 'x', 'target': target}])


def test_measures_may_be_left_out_when_a_target_is_given_and_a_part_needs_one_of_them():
    [row] = coverage.check_parts([{'part': 'x', 'target': {'type': 'series'}}])
    assert row == {'part': 'x', 'measures': [], 'target': {'type': 'series'}}
    assert coverage.check_parts([{'part': 'x'}]) == [{'part': 'x', 'measures': []}]      # M3: the words alone are allowed now


# ---- regions and domains: the caller's coordinates -------------------------------------------------------------------

def test_a_region_is_resolved_by_the_region_grammar_and_a_chromosome_alone_is_all_of_it(ws):
    assert resolved(ws, {'type': 'region', 'region': 'chrA:1,000,000-2,000,000'})['resolved'] == {'intervals': ['chrA:1000000-2000000']}
    from hicagent import contract
    length = contract.dataset_chroms(ws.dataset)['chrB']
    assert resolved(ws, {'type': 'domain', 'region': 'chrB'})['resolved'] == {'intervals': [f'chrB:0-{length}']}


@pytest.mark.parametrize('region', ['chrA:5-1', 'chrZ:1-100', 'chrA:1-99999999', 'the first arm', 'chrA:1-'])
def test_a_region_that_is_not_one_is_unresolved_with_a_reason_and_the_field_to_give(ws, region):
    row = resolved(ws, {'type': 'region', 'region': region})
    assert row['status'] == 'unresolved' and row['resolved'] is None and row['reason']
    assert row['give'] == [{'param': 'region', 'value': 'chrom:start-end'}]


# ---- elements: a name matched exactly in a table that names its rows -------------------------------------------------

def test_an_element_is_found_by_its_exact_name_in_the_name_column_and_by_an_alias(ws, tmp_path):
    declare(ws, gene_table(tmp_path, [('chrA', 1000, 4000, 'DXZ4', 'D1,D2'), ('chrA', 90000, 91000, 'FIRRE', '')]),
            name_column='name', alias_column='alias')
    row = resolved(ws, {'type': 'element', 'name': 'DXZ4', 'partners': [{'name': 'FIRRE'}]})
    assert row['status'] == 'resolved' and row['resolved'] == {'intervals': ['chrA:1000-4000'], 'partners': ['chrA:90000-91000']}
    assert resolved(ws, {'type': 'element', 'name': 'D2'})['resolved']['intervals'] == ['chrA:1000-4000']


def test_an_element_name_is_case_sensitive_and_a_missing_or_doubled_one_is_unresolved(ws, tmp_path):
    declare(ws, gene_table(tmp_path, [('chrA', 1000, 4000, 'DXZ4', ''), ('chrB', 10, 20, 'TWICE', ''), ('chrA', 10, 20, 'TWICE', '')]),
            name_column='name')
    missing = resolved(ws, {'type': 'element', 'name': 'dxz4'})
    assert missing['status'] == 'unresolved' and missing['give'] == [{'param': 'region', 'value': 'chrom:start-end'}]
    doubled = resolved(ws, {'type': 'element', 'name': 'TWICE'})
    assert doubled['status'] == 'unresolved' and 'ambiguous: 2 rows' in doubled['reason']
    # the caller's coordinates settle it, and the name is then only a label
    assert resolved(ws, {'type': 'element', 'name': 'TWICE', 'region': 'chrB:0-20'})['resolved']['intervals'] == ['chrB:0-20']


def test_no_table_that_names_its_rows_means_no_name_resolves_and_a_partner_that_fails_fails_the_row(ws, tmp_path):
    declare(ws, gene_table(tmp_path, [('chrA', 1000, 4000, 'DXZ4', '')]))          # no name_column declared
    assert resolved(ws, {'type': 'element', 'name': 'DXZ4'})['status'] == 'unresolved'
    declare(ws, gene_table(tmp_path, [('chrA', 1000, 4000, 'DXZ4', '')]), name_column='name')
    partner = resolved(ws, {'type': 'element', 'name': 'DXZ4', 'partners': [{'name': 'FIRRE'}]})
    assert partner['status'] == 'unresolved' and 'partner FIRRE' in partner['reason']


# ---- contrasts, series, features ---------------------------------------------------------------------------------------

def test_a_contrast_matches_condition_names_and_aliases_and_one_side_the_control_is_against_the_reference(ws):
    both = resolved(ws, {'type': 'contrast', 'conditions': ['Control', 'drug']})
    assert both['status'] == 'against_reference' and both['resolved']['conditions'] == ['Control', 'Treatment']
    # neither side is the control in a dataset with a third condition; here the reference is not named
    ws.dataset.defaults = {**ws.dataset.defaults, 'reference_condition': 'Elsewhere'}
    assert resolved(ws, {'type': 'contrast', 'conditions': ['Control', 'drug']})['status'] == 'resolved'
    for bad in (['Control', 'Control'], ['Control', 'control'], ['Control', 'Mystery']):
        assert resolved(ws, {'type': 'contrast', 'conditions': bad})['status'] == 'unresolved'


def test_a_series_target_is_unresolved_when_the_registry_declares_no_series(ws):
    row = resolved(ws, {'type': 'series'})
    assert row['status'] == 'unresolved' and 'no series' in row['reason']


def test_a_features_target_names_registered_or_declared_sets_exactly(ws, tmp_path):
    declare(ws, gene_table(tmp_path, [('chrA', 1, 2, 'g', '')]), 'genes')
    ok = resolved(ws, {'type': 'features', 'sets': ['genes']})
    assert ok['resolved'] == {'sets': [{'name': 'genes', 'type': 'gene_set'}]}
    bad = resolved(ws, {'type': 'features', 'sets': ['genes', 'Genes']})
    assert bad['status'] == 'unresolved' and 'Genes' in bad['reason']


# ---- the plan: how.targets, the coverage row, no change in steps ------------------------------------------------------

def test_a_part_with_an_unresolved_target_is_never_planned_and_a_resolved_one_changes_no_step(tmp_path):
    from tests.core.engine.test_not_produced import QUESTION, flow
    ws = toy_workspace(tmp_path)
    path = str(flow(tmp_path))
    plain = ws.run(flow=path, plan_only=True, question=QUESTION)
    parts = [{'part': 'where?', 'measures': ['peak-overlap'], 'target': {'type': 'region', 'region': 'chrZ:1-5'}},
             {'part': 'there?', 'measures': ['peak-overlap'], 'target': {'type': 'region', 'region': 'chrA:1000-5000'}},
             {'part': 'plain', 'measures': ['peak-overlap']}]
    named = ws.run(flow=path, plan_only=True, question=QUESTION, parts=parts)
    a, b = (ws.store.read_receipt(r['run_id']) for r in (plain, named))
    key = lambda r: [(s['id'], s.get('operator'), s['params'], s.get('reuse_key')) for s in r['expanded']]
    assert key(a) == key(b) and a['how']['params'] == b['how']['params'] and a['plan_identity'] == b['plan_identity']
    assert [(t['index'], t['status']) for t in b['how']['targets']] == [(0, 'unresolved'), (1, 'not_taken')]
    by = {r['part']: r for r in b['coverage']}
    assert by['where?']['status'] != 'planned' and by['where?']['targets'][0]['status'] == 'unresolved'
    assert by['there?']['status'] != 'planned' and 'no asked measure takes a region target' in by['there?']['reason']
    assert 'targets' not in by['plain'] and by['plain']['status'] == a['coverage'][0]['status']
    assert 'targets' not in a['how'] and b['call']['parts'] == coverage.check_parts(parts)


def test_a_target_only_part_is_decided_by_its_target(tmp_path):
    from tests.core.engine.test_not_produced import QUESTION, flow
    ws = toy_workspace(tmp_path)
    run = ws.run(flow=str(flow(tmp_path)), plan_only=True, question=QUESTION,
                 parts=[{'part': 'contrast', 'target': {'type': 'contrast', 'conditions': ['Control', 'Treatment']}}])
    [row] = ws.store.read_receipt(run['run_id'])['coverage']
    assert row['measures'] == [] and row['status'] == 'planned' and row['targets'][0]['status'] == 'against_reference'


def test_a_registered_set_that_names_no_type_is_read_as_the_type_its_adapter_imports(ws, tmp_path):
    declare(ws, gene_table(tmp_path, [('chrA', 1, 2, 'g', '')]), 'registered')
    del ws.dataset.external_sets['registered']['type']
    assert resolved(ws, {'type': 'features', 'sets': ['registered']})['resolved'] == {'sets': [{'name': 'registered', 'type': 'gene_set'}]}
    assert part_targets.set_types({'adapter': 'peak_bed'}) == ['peak_set', 'domain_set'] and part_targets.set_types({'adapter': 'x'}) == []
