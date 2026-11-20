"""Flow builders for delivery tests: a one-step script flow that writes `result/<directory>/measurement.json`."""
import yaml


def delivery_flow(flow, directory='analysis', value=1):
    script = flow.parent / 'deliver.py'
    script.write_text('''from hicagent.schema import StepOutput
import json

def run(ctx, inputs, params):
    dest = ctx.staging / 'result' / params['directory']
    dest.mkdir(parents=True)
    path = dest / 'measurement.json'
    path.write_text(json.dumps({'value': VALUE}))
    return StepOutput(files={'result': path}, facts={'result': {}}, stats={})
'''.replace('VALUE', str(value)))
    q = {'format': 1, 'kind': 'query', 'name': 'learned-delivery', 'question': 'A measurement',
         'parameters': {'directory': {'type': 'string', 'default': directory}},
         'inputs': {'source': {'type': 'matrix', 'select': {'samples': ['C1'], 'bin_size': 50000}}},
         'steps': [{'id': 'deliver', 'script': 'deliver.py', 'in': {'source': 'source'}, 'inputs': {'source': 'matrix'},
                    'outputs': {'result': 'grouping_record'}, 'params': {'directory': '$directory'}}],
         'outputs': {'delivery': {'type': 'grouping_record', 'from': 'deliver'}}}
    flow.write_text(yaml.safe_dump(q))
    return script


def root_delivery(flow, value=1):
    """The same flow delivering straight into result/<name>/, beside a README the engine also writes there."""
    script = delivery_flow(flow, directory='.', value=value)
    script.write_text(script.read_text().replace(
        "    path = dest / 'measurement.json'", "    (dest / 'README.md').write_text('engine report')\n    path = dest / 'measurement.json'"))


def script_flow(flow, name, script_text, samples=('C1',), for_each=False, outputs=None, **extra):
    """A flow `name` of one script step `measure` over `samples` (bin 50 kb); the script is written beside the flow."""
    (flow.parent / f'{name}.py').write_text(script_text)
    step = dict(id='measure', script=f'{name}.py', **{'in': {'source': 'source'}}, inputs={'source': 'matrix'},
                outputs=outputs or {'values': 'metric_table'})
    if for_each:
        step['for_each'] = 'source'
    flow.write_text(yaml.safe_dump(dict(
        format=1, kind='query', name=name, question='values', inputs={'source': {'type': 'matrix', 'select': {'samples': list(samples), 'bin_size': 50000}}},
        steps=[step], outputs={name_: {'type': 'metric_table', 'from': 'measure'} for name_ in (outputs or {'values': 0})}, **extra)))
    return step
