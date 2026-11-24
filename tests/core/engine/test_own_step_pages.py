"""The pages an agent reads when the library lacks a step (gap-fill 11-21, D126): the failure page of its own script
says what the script received, and the pages say how to write the step and that it stays in the workspace."""
from pathlib import Path

import cooler
import numpy as np
import pandas as pd

from hicagent.executor import _inputs_seen
from hicagent.schema import StepInput


def test_a_failed_script_is_told_the_balancing_columns_and_table_columns_it_received(tmp_path):
    bins = pd.DataFrame({'chrom': ['c1'] * 4, 'start': np.arange(4) * 10, 'end': np.arange(1, 5) * 10,
                         'weight': np.ones(4), 'juicer_kr_mult': np.ones(4)})
    pixels = pd.DataFrame({'bin1_id': [0, 1], 'bin2_id': [1, 2], 'count': [3, 4]})
    cool = tmp_path / 'map.cool'
    cooler.create_cooler(str(cool), bins, pixels)
    table = tmp_path / 'track.parquet'
    pd.DataFrame({'chrom': ['c1'], 'start': [0], 'end': [10], 'di': [1.0]}).to_parquet(table)
    seen = _inputs_seen({
        'matrices': [StepInput('mat-1', 'matrix', cool, None, {'sample': 'S1', 'matrix_format': 'cooler'})],
        'tracks': [StepInput(f'di-{i}', 'di_track', table, None, {'sample': f'S{i}'}) for i in range(5)]})
    assert 'inputs.matrices: matrix (S1), bins columns (balancing weights): juicer_kr_mult, weight' in seen
    assert 'inputs.tracks: di_track (S0), columns: chrom, start, end, di' in seen
    assert 'inputs.tracks: 2 more' in seen                      # at most three objects per slot
    # an unreadable input is named by its type only, never raised
    broken = _inputs_seen({'x': [StepInput('t', 'metric_table', tmp_path / 'missing.parquet', None, {})]})
    assert broken == 'inputs.x: metric_table'


def test_the_pages_say_how_to_write_a_missing_step_and_that_it_stays_in_the_workspace():
    from hicagent.finding import FORMAT
    pages = dict(part.split('\n', 1) for part in FORMAT.read_text().split('## ')[1:])
    assert set(pages) == {'authoring', 'script', 'operators'}
    assert 'Your own steps compute what the library does not' in pages['authoring']
    assert 'not added to the library' in pages['authoring'] and 'not added to the library' in pages['operators']
    # the template: a measure include without bind, one script step with defines and no for_each
    template = pages['script'].split('Template:', 1)[1].split('```yaml', 1)[1].split('```', 1)[0]
    import yaml
    flow = yaml.safe_load(template)
    include, call = flow['steps']
    assert 'bind' not in include and include['include'] == {'measure': 'directionality_index'}
    assert call['defines'] and 'for_each' not in call
    assert call['outputs']['domains']['identity'] == {'reference': 'inherit'}
    assert 'interpreter' in pages['operators'] and 'job.json' in pages['operators']


def test_register_operator_text_carries_a_manifest_example_that_parses():
    import yaml
    from hicagent import mcp_server
    source = Path(mcp_server.__file__).read_text()
    text = source.split('async def register_operator', 1)[1].split('"""', 2)[1]
    example = text.split('YAML file like:\n', 1)[1].split('The code runs', 1)[0]
    manifest = yaml.safe_load(example)
    (name, spec), = manifest['operators'].items()
    assert {'impl', 'does', 'inputs', 'outputs', 'params', 'reference'} <= set(spec)
    images = yaml.safe_load(text.split('in the same manifest, pinned by digest, and run the tool\'s own script:\n', 1)[1]
                            .split('\nwith, on the operator', 1)[0])
    (image,) = images['images'].values()
    assert '@sha256:' in image['path'] and image['source']
