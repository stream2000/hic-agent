"""A measure names the output table it reads from a given result (`input_tables:`); otherwise the first declared."""
from pathlib import Path

import pytest

from hicrun import api
from hicrun.run import JobResult


def _split_half(tmp_path, with_halves=True):
    tables = {'split': str(tmp_path / 'split.tsv'), **({'halves': str(tmp_path / 'halves.tsv')} if with_halves else {})}
    job = JobResult('S1', tmp_path, tables, {}, {}, [], 0., False)
    record = {'outputs': {'split': {}, 'halves': {}}}
    return api.MeasureResult('compartment_split_half', record, {}, {}, {'S1': job}, Path(tmp_path))


def test_the_named_table_else_the_first(tmp_path):
    given = _split_half(tmp_path)
    reads = {'name': 'e1_concordance', 'input_tables': {'halves': 'halves'}}
    assert api._input_tables(reads, 'halves', given) == {'S1': tmp_path / 'halves.tsv'}
    assert api._input_tables(reads, 'tracks', given) == {'S1': tmp_path / 'split.tsv'}
    assert api._input_tables({}, 'halves', given) == {'S1': tmp_path / 'split.tsv'}


def test_a_result_without_the_named_table_is_refused(tmp_path):
    with pytest.raises(api.MeasureError, match='reads the halves table of the given compartment_split_half result'):
        api._input_tables({'name': 'e1_concordance', 'input_tables': {'halves': 'halves'}}, 'halves',
                          _split_half(tmp_path, with_halves=False))
