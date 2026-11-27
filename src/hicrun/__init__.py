"""hicrun: verified Hi-C queries and measures, run as plain Python.

    import hicrun as hic
    hic.find('compartments tumour vs normal')          # verified queries first, then measures
    print(hic.describe('compartment_comparison'))      # what it computes, parameters (default, source), limits
    ds = hic.dataset('johnstone_colorectal')           # the registration: samples, conditions, units, cohorts, pairs
    out = hic.query('compartment_comparison', ds, reference='Normal colon', condition='Primary colorectal tumour')
    print(out.report())                                # REPORT.md: every number with its table and definition

    e1 = hic.measure('compartment_eigenvector', ds, samples=['BRD3179N', 'BRD3179'])
    print(e1.card())                                   # values, facts to read, limits, files
    hic.compare(strength, ds, value='strength', reference='Normal colon')

Every job runs a registered recipe in its registered image; the ledger (<work>/ledger.jsonl) records recipe and image
digests, inputs, parameters (default or changed) and output digests."""
from hicrun.api import CompareResult, MeasureError, MeasureResult, QueryResult, compare, measure, query
from hicrun.catalog import find
from hicrun.data import Dataset, Sample, dataset, datasets
from hicrun.describe import describe
from hicrun import config, ledger

__all__ = ['find', 'describe', 'dataset', 'datasets', 'measure', 'compare', 'query', 'ledger', 'config',
           'MeasureResult', 'CompareResult', 'MeasureError', 'Dataset', 'Sample']
