"""The loop_domains summary names the caller of the loops its corners were matched to, with the loops given and the
loop domains found (F-Q03-1: domains matched to dots calls, 722, beside domains matched to HiCCUPS calls, 661). The
overlap of two such sets is the summary step's `cross_source` row (stage 3), not a core function: it is not tested here."""
import pandas as pd
import pytest

from hicagent.schema import StepInput
from tests.helpers.library import context, defaults, shipped


@pytest.fixture
def tables(tmp_path):
    domains = pd.DataFrame({'chrom': ['chr1', 'chr1'], 'start': [100_000, 1_000_000], 'end': [400_000, 1_100_000]})
    loops = pd.DataFrame({'chrom1': '1', 'start1': [140_000, 160_000], 'end1': [150_000, 170_000], 'chrom2': '1',
                          'start2': [390_000, 390_000], 'end2': [400_000, 400_000]})
    dpath, lpath = tmp_path / 'domains.parquet', tmp_path / 'loops.parquet'
    domains.to_parquet(dpath)
    loops.to_parquet(lpath)
    return dpath, lpath


def _run(tmp_path, name, tables, loop_facts):
    lib = shipped()
    dpath, lpath = tables
    out = lib.operators['loop_domains'].run(context(tmp_path, name), {
        'domains': [StepInput('d', 'tad_set', dpath, None, {})],
        'loops': [StepInput('l', 'loop_set', lpath, None, loop_facts)]}, defaults(lib, 'loop_domains'))
    return pd.read_parquet(out.files['summary'])


def test_summary_names_the_caller_with_its_counts(tmp_path, tables):
    summary = _run(tmp_path, 'ld', tables, {'detector': 'HiCCUPS'})
    assert set(summary.caller) == {'HiCCUPS'} and set(summary.n_calls) == {2} and set(summary.n_domains) == {1}
    assert {'metric', 'value', 'rule'} <= set(summary.columns)
    # the counts are on every row, and agree with the metric rows
    by = dict(zip(summary.metric, summary.value))
    assert by['loops'] == 2 and by['loop_domains'] == 1


def test_a_dots_call_is_named_from_its_derivation(tmp_path, tables):
    summary = _run(tmp_path, 'ld2', tables, {'derivation': {'method': 'cooltools.dots'}})
    assert set(summary.caller) == {'cooltools dots'}


def test_an_unnamed_caller_is_stated_as_unknown(tmp_path, tables):
    assert set(_run(tmp_path, 'ld3', tables, {}).caller) == {'unknown'}
