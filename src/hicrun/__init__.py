"""hicrun: verified Hi-C queries and measures, run as plain Python.

    import hicrun as hic
    print(hic.catalog.list_text())                     # every query and measure by analysis keyword, one line each
    print(hic.describe('compartment_comparison', 'e1_concordance'))   # what tells the candidates apart (choosing)
    print(hic.describe('compartment_comparison', detail=True))   # before its call: parameters, readings, limits
    ds = hic.dataset('johnstone_colorectal')           # the registration: samples, conditions, units, cohorts, pairs
    out = hic.query('compartment_comparison', ds, reference='Normal colon', condition='Primary colorectal tumour')
    # each call the agent makes prints its result (out.text, RESULT.md in its folder) when it ends: status, problems,
    # choices, the result and the files; read it after each call. A query's records: out.gates, out.readings, out.forks
    e1 = hic.measure('compartment_eigenvector', ds, samples=['BRD3179N', 'BRD3179'])
    e1.values()                                        # the per-sample values table (values.tsv)
    hic.compare(strength, ds, value='strength', reference='Normal colon')
    with hic.outputs.use(sections=(), collectors=()):   # skip optional figures and session copies
        out = hic.measure('map_depth', ds)

Every job runs a registered recipe in its registered image; the ledger (<work>/ledger.jsonl) records recipe and image
digests, inputs, parameters (default or changed) and output digests."""
from hicrun.api import CompareResult, MeasureError, MeasureResult, QueryResult, compare, measure, query
from hicrun.data import Dataset, Sample, dataset, datasets
from hicrun.describe import describe
from hicrun import config, ledger, outputs
from hicrun import result as result  # noqa: F401  (also available as hicrun.result)
from hicrun.page import fork, gate, reading
from hicrun.problems import problem
from hicrun.schedule import parallel

__all__ = ['describe', 'dataset', 'datasets', 'measure', 'compare', 'query', 'parallel', 'ledger', 'config', 'outputs',
           'MeasureResult', 'CompareResult', 'MeasureError', 'Dataset', 'Sample', 'problem', 'gate', 'reading', 'fork']

