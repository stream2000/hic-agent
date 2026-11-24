"""I-full B2, the engine logic the interaction code audit found (CODE.tsv rows 21, 15, 14, 9, 10, 18): a table read pages,
orders and cuts to the top n and says where the rest is; a layer whose stored weights are all NaN is rebalanced by the
engine without being asked, said on the plan and flagged on the card; a plain chroms or reference_condition reaches every
family's renamed parameter of a composition; a declaration that leaves out cell, source, role or a signal's unit and
normalization is recorded as `not declared`, and the spellings of one coordinate convention are one; an optional output a
one-condition dataset cannot make leaves the measure planned and is named. Synthetic data; nothing runs."""
import copy
import re
import shutil
from pathlib import Path

import pandas as pd
import pytest
import yaml

from hicagent.api import table_text
from hicagent.compiler import compile_query, reuse_key
from hicagent.importing import HALF_OPEN_SPELLINGS, SIGNAL_COORDINATES, declare_sets, not_declared_notes
from hicagent.library import module_at
from hicagent.mcp_server import plan_page
from hicagent.workspace.store import Store
from tests.core.engine.test_bigwig_signal import signal_declaration, write_bigwig
from tests.core.engine.test_hic_conversion import with_store_nan
from tests.core.engine.test_levels_without_control import MEASURE, SUMMARY, no_default_control
from tests.core.engine.test_summary_step import render_queries
from tests.helpers.engine import env, toy_workspace  # noqa: F401  (the compile-test fixture)
from tests.helpers.external_sets import declaration, registry
from tests.helpers.library import copy_repository
from tests.helpers.library_tree import REPO

CALL = re.compile(r"Next rows: detail\(run_id=(?P<run>[^,]+), section=\"table\", path=(?P<path>'[^']+'), page=(?P<page>\d+), page_size=(?P<size>\d+)\); "
                  r"ordered: order_by=\"<column>\" \(prefix - for descending\), top=<n>; the whole file: read_file\(path=(?P<whole>'[^']+')\)\.$")


# ---- row 21: table reads --------------------------------------------------------------------------------------------

def pairs_table(tmp_path, rows=253, wide=0):
    frame = pd.DataFrame({'chrom1': [f'chr{i % 23}' for i in range(rows)], 'chrom2': [f'chr{(i * 7) % 23}' for i in range(rows)],
                          'oe': [((i * 37) % 101) / 10 + i / 1000 for i in range(rows)], 'note': ['x' * wide] * rows})
    path = tmp_path / 'chromosome_pairs' / 'pairs.tsv'
    path.parent.mkdir()
    frame.to_csv(path, sep='\t', index=False)
    return path, frame


def read_all(path, **kwargs):
    """The rows a reader gets by following the cut line's own call until it says nothing is left."""
    seen, text, call = [], table_text(path, run_id='run-x', given='chromosome_pairs/pairs.tsv', **kwargs), kwargs
    while True:
        lines = text.splitlines()
        cut = lines[-1] if lines[-1].startswith('… ') else None
        body = lines[2:-1] if cut else lines[2:]
        seen += body
        if not cut:
            return seen
        found = CALL.search(cut)
        assert found, cut
        call = dict(call, page=int(found['page']), page_size=int(found['size']))
        text = table_text(path, run_id='run-x', given='chromosome_pairs/pairs.tsv', **call)


@pytest.mark.parametrize('kwargs', [{'page_size': 20}, {'page_size': 7}, {}, {'page_size': 400}])
def test_a_table_read_by_the_cut_lines_call_gives_every_row_exactly_once(tmp_path, kwargs):
    path, frame = pairs_table(tmp_path, wide=40)             # wide rows: the character limit cuts a long page too
    rows = read_all(path, **kwargs)
    assert len(rows) == len(frame) and len(set(rows)) == len(rows)
    assert rows == frame.to_csv(sep='\t', index=False, float_format='%.6g').splitlines()[1:]


def test_page_and_page_size_count_rows_from_zero(tmp_path):
    path, frame = pairs_table(tmp_path)
    text = table_text(path, page=2, page_size=10, run_id='r')
    body = text.splitlines()[2:-1]
    assert text.splitlines()[0].endswith('rows 21 to 30') and body == frame.to_csv(sep='\t', index=False, float_format='%.6g').splitlines()[21:31]
    with pytest.raises(ValueError, match='starts after the last one'):
        table_text(path, page=26, page_size=10)


def test_the_cut_line_says_which_rows_it_shows_one_based_and_page_is_zero_based(tmp_path):
    path, _ = pairs_table(tmp_path)
    middle = table_text(path, page=2, page_size=10, run_id='r', given='t.tsv').splitlines()[-1]
    assert middle.startswith('… rows 21–30 of 253 shown. Next rows: detail(') and 'page=3, page_size=10)' in middle
    last = table_text(path, page=25, page_size=10, run_id='r').splitlines()
    assert last[0].endswith('rows 251 to 253') and not last[-1].startswith('…')
    source = (Path(__file__).resolve().parents[3] / 'src/hicagent/mcp_server.py').read_text()
    assert 'page counts from 0 (page=0 is the first rows' in source


def test_order_by_with_top_gives_the_n_largest_and_a_minus_is_descending(tmp_path):
    path, frame = pairs_table(tmp_path)
    largest = table_text(path, ['chrom1', 'oe'], order_by='-oe', top=5, run_id='r').splitlines()
    assert [float(r.split('\t')[1]) for r in largest[2:]] == pytest.approx(sorted(frame.oe, reverse=True)[:5], rel=1e-5) and 'shown.' not in largest[-1]
    smallest = table_text(path, ['oe'], order_by='oe', top=3).splitlines()
    assert [float(r) for r in smallest[2:]] == pytest.approx(sorted(frame.oe)[:3], rel=1e-5)
    with pytest.raises(ValueError, match='has no column nope'):
        table_text(path, order_by='-nope')


def test_the_cut_line_names_the_next_call_and_a_file_that_exists(tmp_path):
    path, frame = pairs_table(tmp_path)
    text = table_text(path, page_size=20, run_id='run-20261124-000000-abcdef', given='chromosome_pairs/pairs.tsv')
    found = CALL.search(text.splitlines()[-1])
    assert found and found['run'] == "'run-20261124-000000-abcdef'" and found['page'] == '1' and found['size'] == '20'
    assert text.splitlines()[-1].startswith('… rows 1–20 of 253 shown. Next rows: detail(run_id=')
    assert Path(eval(found['whole'])).is_file() and Path(eval(found['whole'])).read_text().count('\n') == 254


def test_the_detail_tool_lists_order_by_and_top():
    source = (Path(__file__).resolve().parents[3] / 'src/hicagent/mcp_server.py').read_text()
    assert 'order_by: str | None = None, top: int | None = None' in source and 'order_by=a column (a - in front for descending)' in source


# ---- row 15 (D149): a layer stored as NaN is rebalanced without being asked --------------------------------------------

EXPECTED_LINE = ('the stored balance of c1 at 25000 bp is unusable (the weight column weight has no finite value: the balance did not '
                 'converge and its weights were stored as NaN); the engine rebalanced it with cooler balance defaults, keeping the final '
                 'weights (--convergence-policy store_final). To avoid it: leave the sample out (exclude_samples=["c1"]) or use a bin '
                 'size where its stored weights are usable (bin_size one of: 50000, 100000).')


def test_a_nan_layer_is_rebalanced_by_default_and_the_plan_says_so(env):
    library, dataset, store, _ = env
    query = with_store_nan(library, dataset, store)
    result = compile_query(library, dataset, store, query, provide={"matrices": ["mat-c1", "mat-c2"]})     # no rebalance_samples
    assert not result["errors"], result["errors"]
    [step] = [s for s in result["steps"] if s.get("operator") == "rebalance_matrix"]
    assert result["inputs"][step["for_each"]] == ["mat-c1"]
    assert result["rebalance_notes"] == [EXPECTED_LINE]


def test_the_rebalanced_layers_reuse_key_is_not_the_stored_weights_key(env):
    library, dataset, store, _ = env
    query = with_store_nan(library, dataset, store)
    provide = {"matrices": ["mat-c1"]}
    first = compile_query(library, dataset, store, query, provide=provide)
    rebalance, score, _ = first["steps"]
    store.add("reb-c1", "matrix", "c1", "Control", source_matrices=["mat-c1"])
    store.hits[reuse_key(library, store, rebalance, {"matrix": ["mat-c1"], "like": []})] = {"objects": ["reb-c1"]}
    stored_key = reuse_key(library, store, score, {"matrix": ["mat-c1"]})
    rebalanced_key = reuse_key(library, store, score, {"matrix": ["reb-c1"]})
    assert rebalanced_key != stored_key
    store.hits[rebalanced_key] = {"objects": ["track-c1"]}
    again = compile_query(library, dataset, store, query, provide=provide)
    assert next(s for s in again["steps"] if s["id"] == "score")["reuse"]["status"] == "reuse"      # it reads the rebalanced copy's key
    dataset.nan_weights = {}
    stored = compile_query(library, dataset, store, query, provide=provide)
    assert next(s for s in stored["steps"] if s["id"] == "score")["reuse"]["status"] != "reuse"      # the stored weights' key has no hit


def test_a_named_sample_with_usable_weights_is_rebalanced_and_its_key_is_not_the_stored_weights_key(env):
    library, dataset, store, _ = env
    query = with_store_nan(library, dataset, store)
    provide = {"matrices": ["mat-c1", "mat-c2"]}
    result = compile_query(library, dataset, store, query, params={"rebalance_samples": ["c1", "c2", "k1"]}, provide=provide)
    assert not result["errors"], result["errors"]
    [step] = [s for s in result["steps"] if s.get("operator") == "rebalance_matrix"]
    assert result["inputs"][step["for_each"]] == ["mat-c1", "mat-c2"]          # c1 (NaN, and named) and c2 (usable, named); k1 is not read
    notes = result["rebalance_notes"]
    assert notes[0] == EXPECTED_LINE
    assert notes[1].startswith("c2 is in rebalance_samples: the engine rebalanced its layer at 25000 bp") and "in place of the stored weights" in notes[1]
    assert any("k1, whose matrices this plan does not read: nothing rebalanced" in n for n in notes) and len(notes) == 3
    # c2's usable layer: its reader takes the rebalanced copy, whose reuse key differs from the stored-weights key
    dataset.nan_weights = {}
    only = compile_query(library, dataset, store, query, params={"rebalance_samples": ["c2"]}, provide={"matrices": ["mat-c2"]})
    [rebalance, score, _] = only["steps"]
    assert rebalance["operator"] == "rebalance_matrix" and only["inputs"][rebalance["for_each"]] == ["mat-c2"]
    assert only["rebalance_notes"][0].startswith("c2 is in rebalance_samples")
    store.add("reb-c2", "matrix", "c2", "Control", source_matrices=["mat-c2"])
    store.hits[reuse_key(library, store, rebalance, {"matrix": ["mat-c2"], "like": []})] = {"objects": ["reb-c2"]}
    assert reuse_key(library, store, score, {"matrix": ["reb-c2"]}) != reuse_key(library, store, score, {"matrix": ["mat-c2"]})
    assert only["rebalanced"] == ["mat-c2"]
    unnamed = compile_query(library, dataset, store, query, provide={"matrices": ["mat-c2"]})
    assert all(s.get("operator") != "rebalance_matrix" for s in unnamed["steps"])


def test_the_plan_page_carries_the_line_and_no_page_text_has_a_d_number(tmp_path, monkeypatch):
    ws = toy_workspace(tmp_path)
    sample = next(iter(ws.dataset.samples))
    monkeypatch.setitem(ws.dataset.nan_weights, (sample, 50_000), ['weight'])
    plan = ws.compose(['library_batches'], plan_only=True)
    assert plan['status'] == 'completed', plan['errors']
    page = plan_page(plan)
    assert f'the stored balance of {sample} at 50000 bp is unusable' in page and f'exclude_samples=["{sample}"]' in page
    assert not re.search(r'\bD\d{2,3}\b', page), re.findall(r'.{30}\bD\d{2,3}\b.{10}', page)
    assert ws.store.read_receipt(plan['run_id'])['weights_recomputed'] == {'library_batches': [sample]}


def test_a_layer_with_nan_attributes_is_still_refused_and_the_refusal_names_no_d_number(tmp_path):
    from tests.core.engine.test_registry_data import scalar_registry
    dataset = scalar_registry(tmp_path, converged=False, var=float('nan'))
    with pytest.raises(ValueError, match='cannot be used') as refused:
        dataset.matrix('Control_1', 25000, Store(tmp_path / 'workspace'))
    assert not re.search(r'\bD\d{2,3}\b', str(refused.value)) and 'rebalance_samples' not in str(refused.value)


def test_a_number_of_a_rebalanced_sample_carries_the_flag_and_the_others_do_not(tmp_path):
    from tests.core.library.test_card_validity_flags import CONTRASTS, LEVELS, _measure, _write
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    kind = 'metric=strength'
    base = dict(measure='compartment_strength', reading='primary', row_kind=kind, quantity='value', n=2)
    levels = [dict(base, condition='old', samples='C1;C2', value=1.7), dict(base, condition='young', samples='T1;T2', value=2.1)]
    folder = 'result/toy'
    _write(tmp_path / folder / 'compartment_strength_summary_levels/levels.tsv', LEVELS, levels)
    summary = cards._summary_of('compartment_strength', tmp_path, folder, {})
    made = cards.card(_measure(cards), {}, [], tmp_path, {}, {3}, cards._catalog(), [], depth='full depth only', summary=summary,
                      recomputed=['C1'])
    lines = [x for x in made['full'] if x.startswith('- ')]
    assert '[weights recomputed by the engine]' in next(x for x in lines if x.startswith('- old:'))
    assert 'recomputed' not in next(x for x in lines if x.startswith('- young:'))


def test_a_pooled_row_with_no_sample_column_carries_the_flag_when_the_engine_rebalanced_a_sample_it_read(tmp_path):
    """Q06: a summary row of a pooled table names no sample, so the sample-matched flag never printed on it; it rests on every
    sample the measure read, the rebalanced ones too. With nothing rebalanced the row carries no flag."""
    from tests.core.library.test_card_validity_flags import LEVELS, _measure, _write
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    base = dict(measure='compartment_strength', reading='primary', row_kind='metric=strength', quantity='value', n=2, samples='')
    levels = [dict(base, condition='old', value=1.7, units_ok=3, units_total=3),
              dict(base, condition='young', value=2.1, units_ok=3, units_total=3)]
    folder = 'result/toy'
    _write(tmp_path / folder / 'compartment_strength_summary_levels/levels.tsv', LEVELS, levels)
    summary = cards._summary_of('compartment_strength', tmp_path, folder, {})
    for recomputed, shown in ((['C1'], True), ([], False)):
        made = cards.card(_measure(cards), {}, [], tmp_path, {}, {3}, cards._catalog(), [], depth='full depth only', summary=summary,
                          recomputed=recomputed)
        lines = [x for x in made['full'] if x.startswith(('- old:', '- young:'))]
        assert len(lines) == 2 and all(('[weights recomputed by the engine]' in x) is shown for x in lines), lines


# ---- row 14: plain names reach every family -----------------------------------------------------------------------------

COMPOSED = ['cis_trans_probability', 'chromosome_pair_enrichment']        # no plain chroms: cis-trans-probability_chroms, qc_chroms


def param_rows(plan, ending):
    return {p['name']: p for p in plan['how']['params'] if p['name'].endswith(ending) and p['name'] != ending}


def test_a_plain_chroms_reaches_every_familys_chroms_of_a_composition(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(COMPOSED, params={'chroms': ['chrA']}, plan_only=True)
    assert plan['status'] == 'completed', plan['errors']
    rows = {n: p for n, p in param_rows(plan, '_chroms').items() if n in ('cis-trans-probability_chroms', 'qc_chroms')}
    assert set(rows) == {'cis-trans-probability_chroms', 'qc_chroms'} and all(p['value'] == ['chrA'] for p in rows.values())
    assert all(p['given_as'] == 'chroms, applied to: cis-trans-probability_chroms, qc_chroms' for p in rows.values())
    own = ws.compose(COMPOSED, params={'chroms': ['chrA'], 'qc_chroms': ['chrB']}, plan_only=True)
    values = {n: p['value'] for n, p in param_rows(own, '_chroms').items()}
    assert values['qc_chroms'] == ['chrB'] and values['cis-trans-probability_chroms'] == ['chrA']     # the family's own name wins


def test_a_plain_reference_condition_reaches_every_familys_control(tmp_path):
    plan = toy_workspace(tmp_path).compose(['compartment_switching', 'expression_change_by_compartment_switch'],
                                           params={'reference_condition': 'Treatment'}, plan_only=True)
    assert not [e for e in plan['errors'] if e['where'] == 'params.reference_condition'], plan['errors']
    controls = {n: p['value'] for n, p in param_rows(plan, '_reference_condition').items()}
    assert set(controls) == {'compartment_reference_condition', 'integration_reference_condition', 'qc_reference_condition'}
    assert set(controls.values()) == {'Treatment'}, controls


# ---- rows 9, 10: declarations -------------------------------------------------------------------------------------------

def bed_declaration(tmp_path, **removed):
    path = tmp_path / 'peaks.bed'
    path.write_text('1\t20000\t30000\n')
    record = declaration(path, 'peak_set', 'peak_bed')
    for field in removed:
        del record['declare'][field]
    return record


def test_a_missing_cell_source_or_role_is_recorded_as_not_declared_and_named(tmp_path):
    dataset, _ = registry(tmp_path)
    store = Store(tmp_path / 'workspace')
    imported, errors = declare_sets({'peaks': bed_declaration(tmp_path, cell=1, role=1)}, dataset, store)
    assert not errors
    facts = store.get(imported[0]['object_id'])['facts']
    assert facts['cell']['value'] == 'not declared' and facts['role']['value'] == 'not declared' and facts['source']['value'] == 'provided BEDPE'
    assert facts['called_on']['value'][0]['cell'] == 'not declared'
    assert not_declared_notes(imported) == ['peaks declares no cell, role; recorded as not declared.']


def test_condition_and_coordinate_system_stay_required(tmp_path):
    dataset, _ = registry(tmp_path)
    _, errors = declare_sets({'peaks': bed_declaration(tmp_path, condition=1, coordinate_system=1)}, dataset, Store(tmp_path / 'workspace'))
    assert {e['where'] for e in errors} == {'external_sets.peaks.declare.condition', 'external_sets.peaks.declare.coordinate_system'}


def test_a_signal_without_unit_or_normalization_is_recorded_as_not_declared(tmp_path):
    dataset, _ = registry(tmp_path)
    store = Store(tmp_path / 'workspace')
    record = signal_declaration(write_bigwig(tmp_path / 'a.bw', {'chr1': 100000}))
    del record['declare']['signal_unit'], record['declare']['signal_normalization']
    imported, errors = declare_sets({'track': record}, dataset, store)
    assert not errors
    facts = store.get(imported[0]['object_id'])['facts']
    assert facts['signal_unit']['value'] == facts['signal_normalization']['value'] == 'not declared'
    assert not_declared_notes(imported) == ['track declares no signal_unit, signal_normalization; recorded as not declared.']
    del record['declare']['sample']
    _, errors = declare_sets({'track': record}, dataset, store)
    assert [e['where'] for e in errors if e['what'] == 'required processed-signal declaration'] == ['external_sets.track.declare.sample']


def test_the_spellings_of_one_coordinate_convention_are_one_and_another_is_refused_with_the_accepted_ones(tmp_path):
    dataset, _ = registry(tmp_path)
    store = Store(tmp_path / 'workspace')
    ids = set()
    for index, spelling in enumerate(['0-based half-open', '0-based-half-open', 'BED0', '0_BASED_Half Open', 'bed0']):
        record = signal_declaration(write_bigwig(tmp_path / 'a.bw', {'chr1': 100000}))
        record['declare']['coordinate_system'] = spelling
        imported, errors = declare_sets({'track': record}, dataset, store)
        assert not errors, (spelling, errors)
        ids.add(imported[0]['object_id'])
        assert store.get(imported[0]['object_id'])['facts']['coordinate_system']['value'] == SIGNAL_COORDINATES
    assert len(ids) == 1
    record['declare']['coordinate_system'] = '1-based closed'
    _, errors = declare_sets({'track': record}, dataset, store)
    [error] = [e for e in errors if e['where'].endswith('coordinate_system')]
    assert error['accepted'] == list(HALF_OPEN_SPELLINGS) and error['what'] == f'processed signal requires {SIGNAL_COORDINATES}'


def test_the_plan_names_a_set_that_declares_less(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = toy_workspace(tmp_path)
    track = write_bigwig(tmp_path / 'track.bw', {'chrA': 20_000_000})
    external = signal_declaration(track)
    external['declare'].update(assembly='synth1')
    del external['declare']['signal_unit'], external['declare']['cell']
    plan = ws.compose(['oci_feature_association'], external_sets={'accessibility': external}, plan_only=True,
                      params={'signal_track': 'registered', 'signal_sets': ['accessibility']})
    assert plan['status'] == 'completed', plan['errors']
    line = 'accessibility declares no cell, signal_unit; recorded as not declared.'
    assert line in plan['dataset_notes'] and f'- data: {line}' in plan_page(plan)


# ---- row 18: an optional output a one-condition dataset cannot make -----------------------------------------------------

def test_an_optional_output_that_needs_a_control_leaves_the_measure_planned_and_is_named(tmp_path):
    repo = copy_repository(tmp_path / 'assets0')
    path = repo / 'sets/core/measures' / f'{MEASURE}.yaml'
    doc = yaml.safe_load(path.read_text())
    doc['summary'] = copy.deepcopy(SUMMARY)
    path.write_text(yaml.safe_dump(doc, sort_keys=False, width=10 ** 6))
    render_queries(repo)
    copied = Path(shutil.copytree(repo, tmp_path / 'assets', ignore=shutil.ignore_patterns('deferred', '__pycache__', '.git')))
    ws = toy_workspace(tmp_path, no_default_control, assets_dir=copied)
    plan = ws.compose([MEASURE], plan_only=True, params={'chroms': ['chrA']})
    assert plan['status'] == 'completed', plan['errors']
    [row] = plan['coverage']
    said = 'optional output not made: chromosome_pair_change needs a control; this dataset has one condition'
    assert row['status'] == 'planned' and row['optional_not_made'] == [said] and row['by_measure'][MEASURE]['outputs_not'] == []
    page = plan_page(plan)
    assert f'{MEASURE} → planned ({said})' in page and said + '\n' in page
    assert 'partial' not in page.split('\n')[1] and not any('Preconditions not met' in line and said in line for line in page.split('\n'))
