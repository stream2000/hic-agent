"""The equal-depth values reach the full-depth rows also when a registry field (replicate) is set on some samples only:
the full-depth rows carry it on those samples, the equal-depth rows read back from values.tsv carry it empty on the
others (Q18 insulation_variance, 11-27: variance_equal_depth came out empty)."""
from hicrun import api


def test_field_on_some_samples_only():
    rows = [{'sample': 'a', 'condition': 'A', 'unit': 'a', 'window_bp': '250000', 'variance': '0.15'},
            {'sample': 'b', 'condition': 'B', 'unit': 'b', 'window_bp': '250000', 'variance': '0.08', 'replicate': '1'}]
    branch = [{'sample': 'a', 'condition': 'A', 'unit': 'a', 'window_bp': '250000', 'variance': '0.2', 'replicate': ''},
              {'sample': 'b', 'condition': 'B', 'unit': 'b', 'window_bp': '250000', 'variance': '0.09', 'replicate': '1'}]
    cols = api._merge_equal(rows, [branch], ['window_bp', 'variance'], {'a', 'b'})
    assert cols == ['variance']
    assert rows[0]['variance' + api.EQUAL] == 0.2 and rows[1]['variance' + api.EQUAL] == 0.09


def test_rows_of_other_settings_do_not_match():
    rows = [{'sample': 'a', 'window_bp': '250000', 'variance': '0.15'}]
    branch = [{'sample': 'a', 'window_bp': '500000', 'variance': '0.2'}]
    api._merge_equal(rows, [branch], ['variance'], {'a'})
    assert rows[0]['variance' + api.EQUAL] == ''


def test_columns_in_another_order():
    """A field set on one condition only (paired_control) sits before the settings in a row built in memory and
    after them in a row read back from values.tsv (ge2021 boundary_comparison, 11-28: the paired condition's
    variance_equal_depth came out empty)."""
    rows = [{'sample': 't', 'condition': 'T', 'unit': 't', 'paired_control': 'c', 'window_bp': '500000',
             'variance': '0.25'}]
    branch = [{'sample': 't', 'condition': 'T', 'unit': 't', 'window_bp': '500000', 'variance': '0.28',
               'paired_control': 'c'}]
    api._merge_equal(rows, [branch], ['window_bp', 'variance'], {'t'})
    assert rows[0]['variance' + api.EQUAL] == 0.28
