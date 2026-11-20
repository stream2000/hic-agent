"""The image CLI receives every domain even when a class has only one."""
import csv
import io
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from hicagent.library import load
from tests.helpers.library import SET
from hicagent.schema import StepInput


@pytest.mark.parametrize('count', [1, 3])
def test_pileup_preserves_single_and_multiple_domains(tmp_path, monkeypatch, count):
    library = load(SET)
    operator = library.operators['compartment_domain_pileup']
    module = __import__(operator.run.__module__, fromlist=['run'])
    monkeypatch.setattr(module.cooler, 'Cooler', lambda _: SimpleNamespace(chromnames=['chrA']))
    annotation = tmp_path / 'annotations.parquet'
    pd.DataFrame({'chrom': ['chrA'] * count, 'start': np.arange(count) * 1000000,
                  'end': (np.arange(count) + 1) * 1000000,
                  'annotation': ['StrongA'] * count}).to_parquet(annotation)
    staging, scratch = tmp_path / 'stage', tmp_path / 'scratch'
    staging.mkdir(); scratch.mkdir()
    seen = []

    def image_command(name, fields, **kwargs):
        if name == 'pileup':
            # coolpuppy 1.1.0 sniffs the header before parsing the coordinates.
            text = Path(fields['bed']).read_text()
            has_header = csv.Sniffer().has_header(text)
            table = pd.read_csv(io.StringIO(text), sep='\t', header=0 if has_header else None,
                                names=None if has_header else ['chrom', 'start', 'end'])
            if not {'chrom', 'start', 'end'} <= set(table.columns):
                raise ValueError('Column names must include chrom, start, and end')
            seen.extend(table[['start', 'end']].itertuples(index=False, name=None))
        elif name == 'dump':
            np.savetxt(fields['matrix'], np.ones((9, 9)))
            Path(fields['info']).write_text(json.dumps({'n': len(seen)}))
        return scratch / 'command.log', []

    context = SimpleNamespace(staging=staging, tmp=scratch, nproc=1,
                              container=SimpleNamespace(run=image_command))
    inputs = {'matrix': [StepInput('matrix', 'matrix', tmp_path / 'map.cool', None,
                                  {'sample': 'sample', 'condition': 'condition'})],
              'annotations': [StepInput('annotations', 'metric_table', annotation, None, {})]}
    params = {key: value['default'] for key, value in operator.spec['params'].items() if 'default' in value}
    params.update(classes=['StrongA'], chroms=['chrA'])
    operator.run(context, inputs, params)
    result = pd.read_parquet(staging / 'result/compartment_domain_pileup/sample/summary.parquet')
    assert seen == [(i * 1000000, (i + 1) * 1000000) for i in range(count)]
    assert result.n_features.eq(count).all()
    assert result.n_eligible.eq(count).all()
