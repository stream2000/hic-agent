"""A typed interval output feeds the signal and gene rank-sum measures in one flow."""
import pandas as pd
import pytest

from tests.helpers.engine import toy_workspace


def test_measure_includes_read_generated_interval_labels(tmp_path):
    ws = toy_workspace(tmp_path)
    script = tmp_path / 'segments.py'
    script.write_text("""
from pathlib import Path
import pandas as pd
from hicagent.asset_api import StepOutput

def run(ctx, inputs, params):
    output = ctx.staging / 'segments.parquet'
    labels = pd.DataFrame({
        'chrom': ['chrA'] * 4, 'start': [0, 10, 0, 10], 'end': [10, 20, 10, 20],
        'name': ['C1', 'C2', 'C2', 'C1'], 'fit': ['odd'] * 4,
        'sample': ['map1', 'map1', 'map2', 'map2'],
    })
    labels.to_parquet(output, index=False)
    return StepOutput(files={'segments': output}, facts={'segments': {}})
""")
    manifest = tmp_path / 'operator.yaml'
    manifest.write_text("""
operators:
  synthetic_segments:
    does: Supply a labelled partition with two sample identities.
    impl: segments.py
    inputs: {}
    outputs:
      segments: {type: domain_set, files: [segments.parquet]}
    params: {}
    reads_facts: {}
    reference: {source: none, basis: Synthetic data.}
""")
    ws.register_operator(manifest)
    signal = tmp_path / 'track.bedGraph'
    signal.write_text('chrA\t0\t5\t2\nchrA\t5\t10\t6\nchrA\t10\t19\t1\n')
    genes = tmp_path / 'genes.tsv'
    genes.write_text('chrom\tstart\tend\tgene_id\tstrand\tvalue\n'
                     'chrA\t2\t18\tplus\t+\t8\nchrA\t4\t11\tminus\t-\t2\n'
                     'chrA\t20\t22\toutside\t+\t100\n')
    declare = dict(assembly='synth1', coordinate_system='0-based-half-open',
                   condition='Control', cell='toy', source='synthetic', role='test')
    external = {
        'track': dict(path=str(signal), type='signal_track', adapter='signal_bedgraph',
                      declare={**declare, 'sample': 'track', 'signal_name': 'mark',
                               'signal_unit': 'count', 'signal_normalization': 'raw'}),
        'genes': dict(path=str(genes), type='gene_set', adapter='gene_bed', declare=declare),
    }
    flow = {
        'format': 1, 'name': 'class-intervals',
        'steps': [
            {'id': 'fit', 'operator': 'synthetic_segments', 'in': {}},
            {'include': {'measure': 'signal_by_compartment'}, 'as': 'signal',
             'bind': {'signal_intervals': 'fit.segments'}},
            {'include': {'measure': 'expression_by_compartment'}, 'as': 'expression',
             'bind': {'expression_intervals': 'fit.segments'}},
        ],
        'outputs': {name: {'type': 'metric_table', 'from': port} for name, port in {
            'means': 'signal.interval_means', 'signal_stats': 'signal.comparison',
            'genes': 'expression.genes', 'gene_stats': 'expression.comparison',
        }.items()},
    }
    result = ws.run(flow=flow, params={'signal_sets': ['track'], 'gene_table_sets': ['genes'], 'chroms': ['chrA']},
                    external_sets=external)
    assert result['status'] == 'completed', repr(result.get('errors') or result.get('failed_steps'))
    receipt = ws.store.read_receipt(result['run_id'])
    table = {row['name']: pd.read_parquet(ws.store.resolve(row['object_id']).path) for row in receipt['outputs']
             if row['name'] in flow['outputs']}

    means = table['means'].set_index(['interval_sample', 'interval_class'])
    assert means.loc[('map1', 'C1'), 'value'] == pytest.approx(4)
    assert means.loc[('map1', 'C2'), 'covered_bp'] == 9
    assert means.loc[('map2', 'C2'), 'value'] == pytest.approx(4)
    signal_stats = table['signal_stats'].set_index(['interval_sample', 'class_a'])
    assert signal_stats.loc[('map1', 'C1'), 'auc'] == 1
    assert signal_stats.loc[('map2', 'C1'), 'auc'] == 0
    placement = table['genes'].set_index(['sample', 'gene_id'])
    assert placement.loc[('map1', 'plus'), 'class'] == 'C1'
    assert placement.loc[('map1', 'minus'), 'class'] == 'C2'
    assert pd.isna(placement.loc[('map1', 'outside'), 'class'])
    genes = table['gene_stats'].set_index(['sample', 'class_a'])
    assert genes.loc[('map1', 'C1'), 'auc'] == 1
    assert genes.loc[('map2', 'C1'), 'auc'] == 0
    assert (genes.n_unclassified == 1).all()
