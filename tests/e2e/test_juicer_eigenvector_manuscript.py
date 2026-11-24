"""Real data: compartment_call method=juicer_eigenvector, run in the registered CustardPy image on the original .hic of the
paper's merged control map, reproduces the manuscript's saved 25 kb PC1 of chr21 (eigen.VC_SQRT.chr21.txt.gz) byte for byte.

Skipped unless the data and the image are there:
  HICAGENT_MANUSCRIPT_HIC=<the merged control's inter_30.hic>   (bare chromosome names, VC_SQRT stored)
  HICAGENT_REFERENCES=<references root holding hg38/gc.25000.parquet>
  HICAGENT_IMAGES=<images root holding the registered custardpy SIF>   (default ~/.local/share/hicagent/images)
Run through labrun on a host that has them, with HICAGENT_TEST_KEEP_ENV=1 (the test conftest otherwise clears these); about 70 s for chr21 (the whole map takes hours, tools/ cost run in the report).
The same comparison with the stand-in image is tests/core/engine/test_juicer_eigenvector.py."""
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from hicagent.container import image_unavailable
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import shipped

ROOT = Path(__file__).resolve().parents[2]
SAVED = ROOT / 'tests/fixtures/juicer_eigenvector/eigen.VC_SQRT.chr21.txt'
HIC = os.environ.get('HICAGENT_MANUSCRIPT_HIC')
REFERENCES = os.environ.get('HICAGENT_REFERENCES')
BIN, LENGTH = 25000, 46709983


def test_chr21_of_the_merged_control_equals_the_manuscripts_saved_vector(tmp_path):
    if not HIC or not Path(HIC).is_file() or not REFERENCES:
        pytest.skip('needs HICAGENT_MANUSCRIPT_HIC (the merged control .hic) and HICAGENT_REFERENCES (hg38 GC)')
    gc = Path(REFERENCES) / 'hg38' / 'gc.25000.parquet'
    if not gc.is_file():
        pytest.skip(f'no {gc}')
    operator = shipped().operators['compartment_call'].for_params({'method': 'juicer_eigenvector'})
    if missing := image_unavailable(operator.container.registration, operator.container.image, operator.container.digest):
        pytest.skip(missing)
    matrix = StepInput('matrix-Control_merged', 'matrix', Path(HIC), None, {
        'sample': 'Control_merged', 'condition': 'Control', 'matrix_format': 'juicer_hic',
        'normalizations': ['NONE', 'VC_SQRT', 'KR'], 'resolutions': [BIN],
        'reference': {'assembly': 'hg38', 'chroms': [['21', LENGTH]], 'lengths': 'exact'}, 'binning': {'bin_size': BIN}})
    values = {k: v['default'] for k, v in operator.spec['params'].items() if 'default' in v} | {
        'view': 'chrom', 'chroms': [], 'method': 'juicer_eigenvector', 'normalization': 'VC_SQRT'}
    ctx = StepContext(tmp_path / 'step', tmp_path, 1, {'hg38': {'gc': {BIN: gc}}}, container=operator.container.bind(
        tmp_path / 'step', tmp_path))
    ctx.staging.mkdir(parents=True)
    out = operator.run(ctx, {'matrix': [matrix]}, values)
    track = pd.read_parquet(out.files['track'])
    written = '\n'.join('nan' if np.isnan(v) else f'{v:0.6f}' for v in track.E1) + '\n'
    saved = SAVED.read_text()
    same = sum(a == b for a, b in zip(written.split(), saved.split()))
    assert written == saved, f'{same} of {len(saved.split())} bins equal the manuscript vector'
    assert 'eigenvector' in out.stats['container_commands']
