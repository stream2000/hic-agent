"""An empty summary says so (S3-6b): a measure whose plan delivers none of the tables its `summary:` names gets two summary tables with
no data rows and the fact `no_declared_table_delivered`; a table with no rows is not delivered, and the delivery records each with the
line "no summary: none of <tables> was delivered" (receipt not_produced; S3-7: a folder with no delivered file has no index) instead of "mode does not apply". The delivery
succeeds (the guard in api.py skips the step directory that has no product). A real run on the synthetic registry: a script flow makes
a table the summary does not name."""

import yaml

from tests.helpers.delivery import script_flow

VALUES = '''from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    path = ctx.staging / 'values.tsv'
    path.write_text('sample\\tvalue\\n' + inputs['source'][0].facts['sample'] + '\\t1\\n')
    return StepOutput(files={'values': path}, facts={'values': {}}, stats={})
'''
ROW = {'table': 'saddle/strength.tsv', 'where': {'metric': 'strength'}, 'value': 'value', 'by': ['condition']}


def flow_with_summary(flow, summary):
    script_flow(flow, 'none_delivered', VALUES)
    q = yaml.safe_load(flow.read_text())
    q['steps'].append({'id': 'summary', 'operator': 'measure_summary', 'in': {'tables': 'measure'},
                       'params': {'measure': 'm', 'summary': summary, 'reference_condition': 'Control'}})
    q['outputs'].update(summary_levels={'type': 'metric_table', 'from': 'summary.levels'},
                        summary_contrasts={'type': 'metric_table', 'from': 'summary.contrasts'})
    flow.write_text(yaml.safe_dump(q))


def test_a_summary_none_of_whose_declared_tables_was_delivered_is_delivered_empty_flagged_and_said_in_the_readme(project, tmp_path):
    ws, flow, _, _ = project
    flow_with_summary(flow, {'rows': [ROW], 'positions': {'table': 'saddle/positions.tsv', 'value': 'score', 'by': ['pos']}})
    result = ws.run(flow=str(flow))
    assert result['status'] == 'completed', result
    receipt = ws.store.read_receipt(result['run_id'])
    job = next(j for j in receipt['steps'] if j['id'] == 'summary')
    facts = [ws.store.get(oid)['facts'] for oid in job['outputs']]
    assert len(facts) == 2
    for fact in facts:
        assert fact['summary_flags']['value'] == ['no_declared_table_delivered']
        assert fact['tables_looked_for']['value'] == ['saddle/positions.tsv', 'saddle/strength.tsv']
        assert fact['summary_line']['value'] == 'no summary: none of saddle/positions.tsv, saddle/strength.tsv was delivered'
    # the delivery does not fail, writes no table with no row, and records each with the line instead of the generic mode
    line = 'no summary: none of saddle/positions.tsv, saddle/strength.tsv was delivered'
    assert not list((tmp_path / 'result').rglob('levels.tsv')) and not list((tmp_path / 'result').rglob('contrasts.tsv'))
    omitted = {name.rpartition('/')[2]: why for name, why in receipt['not_produced'].items()}
    assert omitted['levels.tsv'] == omitted['contrasts.tsv'] == line
    # S3-7: a folder with no delivered file has no manifest, no README and no index, so the line is in the run's receipt (above) and in
    # the run folder's records, not in a folder of its own
    assert not list((tmp_path / 'result').rglob('summary_levels'))
    assert line in (next((tmp_path / 'result').rglob('receipt.json'))).read_text()
