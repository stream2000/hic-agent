"""What a run does not produce is said with its true reason, before running (explain's will_not_produce) and after
(not_produced, the README), and a step with nothing to compute from is not run. The run README is the
delivery's page for the person who asked. Real runs of a small script flow on the synthetic registry."""
import json

import pytest
import yaml

from hicagent import __version__
from hicagent.mcp_server import lifecycle_wire, wire
from hicagent.planning import keyword_v1
from tests.helpers.engine import toy_workspace

QUESTION = 'How many declared peaks fall in each sample, and how deep is it?'
OVERLAP = '''from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    dest = ctx.staging / 'result/overlap'
    dest.mkdir(parents=True)
    (dest / 'hits.tsv').write_text('peak\\thits\\n' + ''.join(f'{p.object_id}\\t1\\n' for p in inputs['peaks']))
    path = dest / 'depth.tsv'
    path.write_text('sample\\tvalue\\n' + inputs['source'][0].facts['sample'] + '\\t1\\n')
    return StepOutput(files={'result': path}, facts={'result': {}}, stats={})
'''
TALLY = '''from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    raise AssertionError('a step whose every input is empty must not run')
'''
PEAKS = {'type': 'peak_set', 'count': {'min': 0}}


def flow(tmp_path):
    (tmp_path / 'overlap.py').write_text(OVERLAP)
    (tmp_path / 'tally.py').write_text(TALLY)
    path = tmp_path / 'peak-overlap.yaml'
    path.write_text(yaml.safe_dump(dict(
        format=1, kind='query', name='peak-overlap', title='Peaks per sample', question=QUESTION,
        parameters={'peak_sets': {'type': 'list[string]', 'default': []}},
        inputs={'source': {'type': 'matrix', 'select': {'samples': ['C1'], 'bin_size': 50000}},
                'peaks': dict(PEAKS, select={'external_sets': '$peak_sets'})},
        steps=[dict(id='overlap', script='overlap.py', **{'in': {'source': 'source', 'peaks': 'peaks'}},
                    inputs={'source': 'matrix', 'peaks': PEAKS}, outputs={'result': 'metric_table'}),
               dict(id='tally', script='tally.py', **{'in': {'peaks': 'peaks'}}, inputs={'peaks': PEAKS},
                    outputs={'counts': 'metric_table'})],
        outputs={'result': {'type': 'metric_table', 'from': 'overlap'}, 'counts': {'type': 'metric_table', 'from': 'tally'}},
        delivers=[{'quantity': 'declared peaks per sample', 'table': 'overlap/hits.tsv', 'columns': ['hits']},
                  {'quantity': 'sample depth', 'table': 'overlap/depth.tsv', 'columns': ['value']}])))
    return path


@pytest.fixture(scope='module')
def runs(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp('not-produced')
    ws = toy_workspace(tmp_path)
    path = flow(tmp_path)
    plan = ws.run(flow=str(path), plan_only=True, question=QUESTION)
    ran = ws.run(flow=str(path), question=QUESTION)
    return ws, plan, ran, tmp_path


# These assertions inspect the same explained and completed run.
@pytest.mark.xdist_group('not-produced-run')
def test_explain_names_what_these_inputs_will_not_produce_and_what_would_produce_it(runs):
    _, plan, _, _ = runs
    rows = {o: row for row in plan['will_not_produce'] for o in row['outputs']}
    # runs on its matrix without the peaks: a part of a result, not a result that will not come
    assert rows['result']['kind'] == 'computed without' and rows['result']['give'] == ['peak_sets']
    assert not rows['result']['whole'] and rows['result']['unchanged']   # no other result reads the peaks
    # every input empty: left out; what to give is the parameter, not a sentence
    assert rows['counts']['kind'] == 'skipped' and rows['counts']['give'] == ['peak_sets'] and rows['counts']['whole']


@pytest.mark.xdist_group('not-produced-run')
def test_an_empty_table_records_that_its_input_was_not_given_and_an_all_empty_step_is_not_run(runs):
    ws, _, ran, _ = runs
    assert ran['status'] == 'completed', ran.get('errors')
    receipt = ws.store.read_receipt(ran['run_id'])
    assert [s['id'] for s in receipt['steps']] == ['overlap']
    folder = ran['delivery_folder']
    why = receipt['not_produced'][f'{folder}/overlap/hits.tsv']
    assert why == 'no rows: computed without peaks (peak_sets empty)'
    assert [d['table'] for d in ran['delivers']] == ['overlap/depth.tsv']


@pytest.mark.xdist_group('not-produced-run')
def test_the_run_readme_is_a_recorded_engine_page_with_the_question_the_gap_and_a_citable_version(runs):
    ws, _, ran, root = runs
    info = ran['delivery_info']
    [name] = info['readme_files']
    assert name == f"{ran['delivery_folder']}/README.md" and name in info['engine_records']
    recorded = json.loads((ws.store.root / 'runs' / ran['run_id'] / 'delivery-files.json').read_text())['files']
    from hicagent.schema import sha256_file
    assert recorded[name] == sha256_file(root / name)
    text = (root / name).read_text()
    assert QUESTION in text and 'peak_sets' in text and __version__ in text and ran['run_id'] in text
    assert ran['engine_version'] == __version__ and ran['question'] == QUESTION


def test_function_words_do_not_make_a_match():
    context = {'assets': {'templates': {
        'loops': {'title': 'Loop calls', 'question': 'Which loops change and how are they called?'},
        'decay': {'title': 'Contact decay', 'question': 'How does contact decay change?'}}}}
    matches = keyword_v1('Which of these are the boundaries, and how?', context)
    assert matches == []
    [row] = keyword_v1('How do loops change?', context)[:1]
    assert row['matched_terms'] == ['change', 'loops'] and row['name'] == 'loops'


def test_a_switch_written_not_x_is_turned_on_by_x_off_and_partial_results_are_marked():
    from hicagent.planner.coverage import will_not_produce
    query = {'measure_outputs': {'strength': ['table', 'plot'], 'pooled': ['pooled']}}
    rows = {r['measure']: r for r in will_not_produce(query, [], {}, {'plot': ['plots'], 'pooled': ['not registered_positions']},
                                                      {}, {}, {}, {})}
    assert rows['pooled']['give'] == ['registered_positions off'] and rows['pooled']['whole']
    assert rows['strength']['give'] == ['plots'] and not rows['strength']['whole']


PARAPHRASES = [   # a request in other words -> the shipped question it should rank first
    ('What changes after washout and does it recover?', 'structure-change-recovery'),
    ('Do boundaries, loops and compartments come back after the treatment is washed out?', 'structure-change-recovery'),
    ('Which boundaries change under several factor perturbations, and are the classes enriched for peaks?',
     'boundary-multifactor-enrichment'),
    ('How does ChIP signal inside fixed TADs differ between strong and weak A compartments?',
     'compartment-stratified-domains'),
    ('Which regions show directional contact changes, and which samples change alike there?', 'reference-drf-segments'),
]


@pytest.mark.parametrize('request_text,expected', PARAPHRASES)
def test_a_paraphrase_ranks_its_shipped_question_first(request_text, expected):
    from tests.helpers.library import shipped
    from hicagent.planning import TEMPLATE_FIELDS
    lib = shipped()
    templates = {n: {k: lib.queries[n][k] for k in TEMPLATE_FIELDS if k in lib.queries[n]} for n in lib.requests()}
    ranked = keyword_v1(request_text, {'assets': {'templates': templates}})
    assert ranked and ranked[0]['name'] == expected, ranked[:3]
    assert len(ranked) < 2 or ranked[0]['score'] > ranked[1]['score'], ranked[:3]   # first, not by a tie


REPORT = '''from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    dest = ctx.staging / 'result/report'
    dest.mkdir(parents=True)
    path = dest / 'report.tsv'
    path.write_text('what\\tn\\n' + f'tables\\t{len(inputs["table"])}\\n' + f'counts\\t{len(inputs["counts"])}\\n')
    return StepOutput(files={'report': path}, facts={'report': {}}, stats={})
'''


def test_a_step_reading_a_skipped_step_through_an_optional_slot_runs_on_its_other_inputs(tmp_path):
    """The step left out for want of the caller's files is an empty input downstream, not a reason to leave out a
    step that has data of its own (review finding 1)."""
    ws = toy_workspace(tmp_path)
    path = flow(tmp_path)
    spec = yaml.safe_load(path.read_text())
    (tmp_path / 'report.py').write_text(REPORT)
    spec['steps'].append(dict(id='report', script='report.py', **{'in': {'table': 'overlap', 'counts': 'tally'}},
                              inputs={'table': 'metric_table', 'counts': {'type': 'metric_table', 'count': {'min': 0}}},
                              outputs={'report': 'metric_table'}))
    spec['outputs']['report'] = {'type': 'metric_table', 'from': 'report'}
    spec['delivers'].append({'quantity': 'report', 'table': 'report/report.tsv', 'columns': ['n']})
    path.write_text(yaml.safe_dump(spec))
    plan = ws.run(flow=str(path), plan_only=True, question=QUESTION)
    [row] = [r for r in plan['will_not_produce'] if 'report' in r['outputs']]
    assert row['kind'] == 'computed without' and not row['whole']     # it comes out, without the peak counts
    ran = ws.run(flow=str(path), question=QUESTION)
    assert ran['status'] == 'completed', ran.get('errors')
    receipt = ws.store.read_receipt(ran['run_id'])
    assert [s['id'] for s in receipt['steps']] == ['overlap', 'report']
    report = next(s for s in receipt['expanded'] if s['id'] == 'report')
    assert report['without'] == {'counts': ['peak_sets']}
    rows = (tmp_path / ran['delivery_folder'] / 'report/report.tsv').read_text()
    assert rows == 'what\tn\ntables\t1\ncounts\t0\n'


def test_a_shipped_query_labels_its_objects_shipped():
    from hicagent.executor import _origin
    assert _origin({'status': 'shipped'}, [], False) == 'shipped_query'
    assert _origin({'status': 'shipped'}, [{'label': {'origin': 'ran_query'}}], False) == 'ran_query'   # the weakest upstream
    assert _origin({'status': 'reviewed'}, [{'label': {'origin': 'shipped_query'}}], False) == 'shipped_query'


SCRIPT_ROUTE = 'describe(names=["script"])'


@pytest.mark.xdist_group('not-produced-run')
def test_plan_and_explain_point_to_a_cached_output_for_a_missing_part(runs):
    ws, _, ran, root = runs
    [oid] = ws.store.read_receipt(ran['run_id'])['steps'][0]['outputs']
    call = dict(flow=str(root / 'peak-overlap.yaml'))
    preview = wire(ws.run(**call, plan_only=True)).content[0].text
    assert any(SCRIPT_ROUTE in line and oid in line for line in preview.splitlines())
    page = lifecycle_wire(ws.explain(**call)).structured_content
    [part] = page['will_not_produce']['parts']
    assert SCRIPT_ROUTE in part['fix'] and oid in part['fix']


@pytest.mark.xdist_group('not-produced-run')
def test_missing_measure_refusal_names_the_earlier_output_the_caller_bound(runs):
    ws, _, ran, _ = runs
    [oid] = ws.store.read_receipt(ran['run_id'])['steps'][0]['outputs']
    refusal = ws.compose(['unimplemented_example'], provide={'table': {'object': oid}}, plan_only=True)
    assert refusal['status'] == 'needs_input'
    assert any(SCRIPT_ROUTE in line and oid in line for line in refusal['hint'].splitlines())
    refusal = ws.run(query='reference-drf-segments', params={'measures': ['unimplemented_example']},
                     provide={'table': {'object': oid}}, plan_only=True)
    page = wire(refusal).content[0].text
    assert refusal['status'] == 'needs_input'
    assert any(SCRIPT_ROUTE in line and oid in line for line in page.splitlines())


@pytest.mark.xdist_group('not-produced-run')
def test_missing_output_notes_name_an_existing_delivery(runs):
    _, _, ran, root = runs
    [delivered] = ran['delivers']
    [readme] = ran['delivery_info']['readme_files']
    notes = (root / readme).read_text().split('## Not answered')[1].split('## How far to trust it')[0]
    assert any(SCRIPT_ROUTE in line and delivered['path'] in line for line in notes.splitlines())
    index = json.loads((root / delivered['path']).with_name('index.json').read_text())
    assert 'hits.tsv' in index['not_produced']
    assert SCRIPT_ROUTE in index['script_step'] and delivered['path'] in index['script_step']
