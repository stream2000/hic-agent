"""A flow's script step: where its script is found, and the table helpers it writes with (dogfood K9, R8 of core-set B)."""
import json

import pandas as pd
import pyarrow.parquet as pq
import pytest
import yaml

SCRIPT = '''import numpy as np
import pandas as pd
from hicagent.schema import StepOutput
from assets.operators._common import write_json, write_table


def run(ctx, inputs, params):
    frame = pd.DataFrame({"contact_class": ["AA", "BB"], "oe": [1.5, 0.5]})
    meta = {"n_pixels": 12, "capped": False, "share": 0.25}
    if params["numpy"]:
        meta = {"n_pixels": np.int64(12), "capped": np.bool_(False), "share": np.float32(0.25)}
    path = write_table(ctx, params["table"], frame, meta, tsv=True)
    write_json(ctx, params["summary"], {"n": np.int64(2) if params["numpy"] else 2})
    return StepOutput(files={"result": path}, facts={"result": {}}, stats={})
'''


def _flow(folder, script="classes.py", **params):
    flow = {'format': 1, 'kind': 'query', 'name': 'contact-classes', 'question': 'Contacts by class.',
            'questions': ['Contacts by class.'], 'inputs': {}, 'parameters': {},
            'steps': [{'id': 'classes', 'script': script, 'in': {}, 'inputs': {},
                       'outputs': {'result': {'type': 'metric_table'}},
                       'parameters': {'table': {'type': 'string'}, 'summary': {'type': 'string'},
                                      'numpy': {'type': 'bool'}},
                       'params': {'table': 'classes.parquet', 'summary': 'summary.json', 'numpy': False, **params}}],
            'outputs': {'result': {'type': 'metric_table', 'from': 'classes'}}}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'classes.py').write_text(SCRIPT)
    path = folder / 'flow.yaml'
    path.write_text(yaml.safe_dump(flow))
    return path, flow


def _table(ws, receipt):
    [job] = [row for row in ws.store.read_receipt(receipt['run_id'])['steps'] if row['id'] == 'classes']
    return ws.store.resolve(job['outputs'][0]).path


def test_write_table_and_write_json_create_the_folders_of_the_path_they_write(project):
    """K9 t15: write_table(ctx, 'result/contact_classes/sample.parquet', ...) failed because only ctx.staging existed."""
    ws, _, _, _ = project
    flow, _ = _flow(ws.store.root.parent / 'caller', table='result/contact_classes/sample.parquet',
                    summary='result/contact_classes/summary.json')
    receipt = ws.run(flow=flow)
    assert receipt['status'] == 'completed', receipt.get('errors')
    path = _table(ws, receipt)
    assert path.parts[-3:] == ('result', 'contact_classes', 'sample.parquet')
    assert pd.read_parquet(path)['oe'].tolist() == [1.5, 0.5]
    assert (path.parent / 'summary.json').is_file()


def test_numpy_scalars_in_table_metadata_and_json_are_written_as_numbers(project):
    """R8 t7: an np.int64 in the meta given to write_table stopped the step (not JSON serializable)."""
    ws, _, _, _ = project
    flow, _ = _flow(ws.store.root.parent / 'caller', numpy=True)
    receipt = ws.run(flow=flow)
    assert receipt['status'] == 'completed', receipt.get('errors')
    path = _table(ws, receipt)
    meta = json.loads(pq.read_schema(path).metadata[b'hicagent.operator'])
    assert meta == {'n_pixels': 12, 'capped': False, 'share': 0.25}
    assert type(meta['n_pixels']) is int and type(meta['capped']) is bool


def test_a_script_runs_the_asset_helpers_its_version_hashes(project):
    """Every script step runs one frozen bundle: its local helpers and the asset modules it imports (here
    assets.operators._common) are embedded, so editing such a helper gives the step another version and it is
    computed again, never reused from the bytes of the earlier helper."""
    ws, _, assets, _ = project
    flow, _ = _flow(ws.store.root.parent / 'caller')
    first = ws.run(flow=flow)
    assert first['status'] == 'completed', first.get('errors')
    common = assets / 'sets/core/operators' / '_common.py'
    common.write_text(common.read_text() + '\n# an edit of a helper the script imports\n')
    ws.register_assets()
    second = ws.run(flow=flow)
    assert second['status'] == 'completed', second.get('errors')
    [old] = [s for s in ws.store.read_receipt(first['run_id'])['steps'] if s['id'] == 'classes']
    [new] = [s for s in ws.store.read_receipt(second['run_id'])['steps'] if s['id'] == 'classes']
    assert not new.get('reused_from') and new['reuse_key'] != old['reuse_key']


def test_a_script_path_is_relative_to_the_flow_file_and_an_inline_flow_to_the_working_directory(project, monkeypatch):
    """A flow file's script: is found beside the flow, wherever the caller's working directory is; an inline flow
    (a mapping, no file) resolves it against the working directory; a path leaving that folder is refused."""
    ws, _, _, _ = project
    root = ws.store.root.parent
    flow, document = _flow(root / 'elsewhere' / 'analysis')
    (root / 'cwd').mkdir()
    monkeypatch.chdir(root / 'cwd')
    first = ws.run(flow=flow)
    assert first['status'] == 'completed', json.dumps(first.get('errors'))

    # a redo of that run reads the frozen copy of the flow and its script, beside each other
    redo = ws.run(like=first['run_id'])
    assert redo['status'] == 'completed', json.dumps(redo.get('errors'))

    monkeypatch.chdir(flow.parent)
    inline = ws.run(flow=dict(document, name='contact-classes-inline'))
    assert inline['status'] == 'completed', inline.get('errors')

    outside, _ = _flow(root / 'other', script='../elsewhere/analysis/classes.py')
    with pytest.raises(ValueError):
        ws.run(flow=outside)
