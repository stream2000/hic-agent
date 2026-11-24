"""tad_endpoints takes a fixed TAD set's coordinates only when the reference maps it reads are the samples the domains were called
on (coverage wave Q07). The recorded Q07 facts: the registered set declares reference_members [Control_merged]; the plan's
reference input once held Control_1..6 beside Control_merged. The operator keeps refusing that mix (it protects against domains
called on one set of reads being carried over to a reference made of other reads); the plan now never builds it by default."""
import pandas as pd
import pytest

from assets.operators import tad_endpoints
from hicagent.schema import StepContext, StepInput

REPLICATES = [f'Control_{i}' for i in range(1, 7)]


def run(tmp_path, samples, declared=('Control_merged',)):
    tads = tmp_path / 'tads.parquet'
    pd.DataFrame([('chr1', 0, 100)], columns=['chrom', 'start', 'end']).to_parquet(tads)
    reference = {'assembly': 'hg38'}
    inputs = {'tads': [StepInput('tads', 'tad_set', tads, None, {'reference_members': list(declared), 'reference': reference})],
              'reference_matrix': [StepInput(s, 'matrix', tmp_path / f'{s}.cool', None, {'sample': s, 'reference': reference})
                                   for s in samples]}
    return tad_endpoints.run(StepContext(tmp_path / 'out', tmp_path / 'tmp', 1, {}), inputs, {'bin_size': 10, 'chroms': []})


def test_the_merged_map_beside_its_replicates_is_not_the_reference_a_merged_control_tad_set_was_called_on(tmp_path):
    with pytest.raises(ValueError, match='TAD reference_members must match the caller-pooled reference members'):
        run(tmp_path, [*REPLICATES, 'Control_merged'])        # the recorded first call of Q07 r2: 7 maps against [Control_merged]


def test_the_merged_map_alone_is_that_reference_and_the_set_passes_the_check(tmp_path):
    result = run(tmp_path, ['Control_merged'])                 # what the plan now reads (and what r1 and the r2 recompose gave)
    assert result.stats['n_tads'] == 1 and result.files['boundaries'].exists()
