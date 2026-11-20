"""Count the reference boundaries in a summary table."""
from hicagent.schema import StepOutput
from assets.operators._common import read_table, write_table


def run(ctx, inputs, params):
    import pandas as pd

    boundaries, meta = read_table(inputs['reference_set'][0].path)
    count = len(boundaries)
    frame = pd.DataFrame({'metric': ['boundary_count'], 'value': [count]})
    path = write_table(ctx, 'summary.parquet', frame, meta, tsv=True)
    return StepOutput(files={'summary': path}, facts={'summary': meta}, stats={'n_reference': count})
