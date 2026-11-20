"""Toy candidate: the signed treatment-minus-control insulation depth difference in A versus B."""
import numpy as np
import pandas as pd
from hicagent.schema import StepOutput
from summary_stat import typical_pair


def run(ctx, inputs, params):
    changes = pd.read_parquet(inputs['changes'][0].path)
    axis = pd.read_parquet(inputs['axis'][0].path)
    coords = changes.feature_id.str.extract(r'^(.*):(\d+)-(\d+)$')
    midpoint = (coords[1].astype(int) + coords[2].astype(int)) // 2
    sign = pd.Series(np.nan, index=changes.index)
    for chrom, points in midpoint.groupby(coords[0]):
        bins = axis.loc[axis.chrom == chrom].sort_values('start')
        intervals = pd.IntervalIndex.from_arrays(bins.start, bins.end, closed='left')
        index = intervals.get_indexer(points)
        covered = index >= 0
        sign.loc[points.index[covered]] = np.sign(bins.E1.to_numpy()[index[covered]])
    rows = []
    for (control, treated), frame in changes.groupby(['sample_a', 'sample_b']):
        # pair_classes marks positions outside the jointly evaluable set as not_evaluable.
        evaluable = frame.loc[frame['class'] != 'not_evaluable'].dropna(subset=['delta'])
        strata = sign.loc[evaluable.index]
        a, b = evaluable.delta[strata == 1], evaluable.delta[strata == -1]
        rows.append(dict(pair_label=f'{control}/{treated}', n_A=len(a), n_B=len(b),
                         n_unassigned=len(evaluable) - len(a) - len(b), median_A=a.median(),
                         median_B=b.median(), delta_A_minus_B=a.median() - b.median()))
    pairs = pd.DataFrame(rows)
    estimate = pd.DataFrame([dict(estimate=typical_pair(pairs.delta_A_minus_B), pairs=pairs.delta_A_minus_B.count())])
    dest = ctx.staging / 'result' / 'boundary_difference'
    dest.mkdir(parents=True)
    files = {}
    for name, frame in [('estimate', estimate), ('pairs', pairs)]:
        files[name] = dest / (name + '.parquet')
        frame.to_parquet(files[name], index=False)
        frame.to_csv(dest / (name + '.tsv'), sep='\t', index=False)
    return StepOutput(files=files, facts={}, stats={})
