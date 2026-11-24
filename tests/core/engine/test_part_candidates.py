"""M3 (I-full): a part given by its words alone, or one no measure of the plan answers, gets the candidates the asset set's
catalog search (listing.search) finds for its words (they only propose: nothing in the plan changes); the reason is one text on the
plan page, the receipt row, explain's coverage and the README. Toy workspace; outcomes only."""
import json

from hicagent.finding import listing_module
from hicagent.mcp_server import needs_page, plan_page
from hicagent.planner.coverage import coverage_line, readme_lines
from tests.helpers.engine import toy_workspace

PARAMS = {'chroms': ['chrA'], 'registered_sample_loops': []}
WORDS = 'Association with responsive gene expression'      # the Q12 part that was refused
NO_HIT = 'zzzz qqq'
ROUTE = 'compute it as your own script step in a flow (describe(names=["script"]))'
HEAD = ('no measure of this plan answers it. Measures whose catalog entries match these words (not chosen; check them with '
        'describe): ')


def plan(ws, parts):
    result = ws.compose(['loop_count_per_sample'], params=PARAMS, plan_only=True, parts=parts)
    assert result['status'] == 'completed', result.get('errors')
    return result, ws.store.read_receipt(result['run_id'])


def test_a_part_with_only_its_words_is_not_planned_and_lists_the_catalogs_candidates(tmp_path):
    ws = toy_workspace(tmp_path)
    _, receipt = plan(ws, [{'part': WORDS}])
    [row] = receipt['coverage']
    assert row['status'] == 'not_planned' and row['measures'] == []
    names = [c['measure'] for c in row['candidates']]
    assert 'feature_association' in names and 'loop_count_per_sample' not in names and len(names) <= 8
    found = listing_module(ws.library()).search(ws.library(), ws.dataset, WORDS)     # the same search, the same order
    assert names == [m for m, _ in found][:len(names)]
    assert {c['measure']: c['missing'] for c in row['candidates']}['feature_association'] == []
    line = coverage_line(receipt['coverage'])
    assert line.startswith(f'Coverage: {WORDS} → not_planned: {HEAD}')
    assert line.endswith(f'. Give one in measures=[…] for this part, or {ROUTE}.')
    assert row['reason'] in line


def test_the_reason_is_the_same_text_on_the_receipt_row_the_plan_page_and_the_readme(tmp_path):
    ws = toy_workspace(tmp_path)
    result, receipt = plan(ws, [{'part': WORDS}])
    [row] = receipt['coverage']
    assert row['reason'].startswith(HEAD)
    assert readme_lines(receipt['coverage']) == [f"- {WORDS}: not_planned: {row['reason']}"]
    assert row['reason'] in plan_page(result)


def test_words_the_catalog_finds_nothing_for_say_so_and_point_to_an_own_step(tmp_path):
    ws = toy_workspace(tmp_path)
    _, receipt = plan(ws, [{'part': NO_HIT}])
    [row] = receipt['coverage']
    assert row['status'] == 'not_planned' and row['candidates'] == []
    assert coverage_line(receipt['coverage']) == (
        f'Coverage: {NO_HIT} → not_planned: no measure of this plan answers it, and the catalog finds none for these words. '
        'Compute it as your own script step in a flow (describe(names=["script"])).')


def test_an_asset_set_without_a_catalog_search_says_so(tmp_path, monkeypatch):
    ws = toy_workspace(tmp_path)
    monkeypatch.delattr(listing_module(ws.library()), 'search')
    _, receipt = plan(ws, [{'part': WORDS}])
    assert coverage_line(receipt['coverage']) == (
        f'Coverage: {WORDS} → not_planned: no measure of this plan answers it; this asset set has no catalog search '
        f'(listing.search), so no candidates are listed: catalog(kind="measures", keywords=[...]) searches by hand, or {ROUTE}.')


def test_the_search_ranks_by_the_words_a_measure_matches_and_leaves_out_unimplemented_ones(tmp_path):
    ws = toy_workspace(tmp_path)
    lib = ws.library()
    module = listing_module(lib)
    found = [m for m, _ in module.search(lib, ws.dataset, 'association gene expression')]
    assert found and module.search(lib, ws.dataset, NO_HIT) == []
    rows = {r[1]: r for r in module._rows(lib, ws.dataset, 'measures')}
    assert not [m for m in found if 'NOT IMPLEMENTED' in rows[m][6]]
    words = ['association', 'gene', 'expression']
    hits = [sum(1 for w in words if module._matches(rows[m], [w])) for m in found]
    assert hits[0] >= max(hits) - 1 and hits[0] >= hits[-1]              # the best match first (a concept can add to a count)


def test_more_than_eight_candidates_are_cut_with_the_count_and_the_call_that_lists_them_all(tmp_path):
    ws = toy_workspace(tmp_path)
    _, receipt = plan(ws, [{'part': 'loop'}])
    [row] = receipt['coverage']
    found = listing_module(ws.library()).search(ws.library(), ws.dataset, 'loop')
    assert len(row['candidates']) == 8 and row['candidates_more'] == len(found) - 8
    call = row['candidates_catalog']
    assert call == 'catalog(kind="measures", keywords=["loop"])'
    assert f"; {row['candidates_more']} more: {call}. Give one in measures=" in coverage_line(receipt['coverage'])


def test_a_part_with_measures_the_plan_has_by_name_is_not_searched(tmp_path):
    ws = toy_workspace(tmp_path)
    _, receipt = plan(ws, [{'part': 'how many loops?', 'measures': ['loop_count_per_sample']}])
    assert receipt['coverage'][0]['measures'] == ['loop_count_per_sample'] and 'candidates' not in receipt['coverage'][0]


def test_candidates_change_no_step_value_or_reuse_key(tmp_path):
    ws = toy_workspace(tmp_path)
    a = ws.compose(['loop_count_per_sample'], params=PARAMS, plan_only=True)
    b, with_part = plan(ws, [{'part': WORDS}])
    without = ws.store.read_receipt(a['run_id'])
    key = lambda r: sorted((s['id'], s.get('operator'), json.dumps(s['params'], sort_keys=True, default=str), s.get('reuse_key'))
                           for s in r['expanded'])
    assert key(without) == key(with_part) and without['how']['params'] == with_part['how']['params']
    assert without['plan_identity'] == with_part['plan_identity'] and without['coverage_ledger'] == with_part['coverage_ledger']


def test_the_part_shape_refusal_has_no_sentence_about_empty_measures():
    import pytest
    from hicagent.planner import coverage
    assert coverage.check_parts([{'part': 'x'}]) == [{'part': 'x', 'measures': []}]          # the words alone are accepted
    with pytest.raises(ValueError, match='parts is a list') as refused:
        coverage.check_parts([{'part': 'x', 'measure': []}])
    assert 'A part no measure answers yet' not in str(refused.value) and 'measures: []' not in str(refused.value)


def test_a_candidate_the_plan_already_computes_is_named_first_as_in_this_plan(tmp_path):
    # Q12 I-full page: a part given by its words was told "no measure of this plan answers it" beside the very measure
    # the plan computed (compartment_switching), and its script skeleton was built for that measure
    ws = toy_workspace(tmp_path)
    words = 'loop count per sample'
    _, receipt = plan(ws, [{'part': words}])
    [row] = receipt['coverage']
    assert row['status'] == 'not_planned'
    marked = [c['measure'] for c in row['candidates'] if c.get('in_plan')]
    assert marked == ['loop_count_per_sample']
    assert row['reason'].startswith('this part names no measure. In this plan already: loop_count_per_sample; ')
    assert '"measures": ["loop_count_per_sample"]' in row['reason']
    assert 'no measure of this plan answers it' not in row['reason']
    if row.get('step_skeleton'):
        assert 'loop_count_per_sample-step.py' not in row['step_skeleton']['file']
