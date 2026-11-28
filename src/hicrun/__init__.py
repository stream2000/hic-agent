"""hicrun: verified Hi-C queries and measures, run as plain Python.

    import hicrun as hic
    hic.find('compartments tumour vs normal')          # verified queries first, then measures
    print(hic.catalog.catalog_text())                  # analysis families: sub-questions and which asset answers each
    print(hic.describe('compartment_comparison'))      # what it computes, parameters (default, source), limits
    ds = hic.dataset('johnstone_colorectal')           # the registration: samples, conditions, units, cohorts, pairs
    out = hic.query('compartment_comparison', ds, reference='Normal colon', condition='Primary colorectal tumour')
    # each call the agent makes appends one entry to the run log, <work>/RUNLOG.md, and prints one line naming it:
    # status, changed parameters, findings, facts, and for a query its result answer block; read it after each call
    e1 = hic.measure('compartment_eigenvector', ds, samples=['BRD3179N', 'BRD3179'])
    e1.values()                                        # the per-sample values table (values.tsv)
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
